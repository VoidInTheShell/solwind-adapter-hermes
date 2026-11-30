"""Exercise real client transports against synthetic solwind WS/HTTP peers only."""

import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import InvalidStatus

from gateway.config import PlatformConfig
from plugins.platforms.wechat_onebot.adapter import WechatOneBotAdapter, register
from plugins.platforms.wechat_onebot import tools


class Gateway:
    def __init__(self):
        self.actions = []
        self.pending = None
        self.reject_action = None
        self.status_count = 0
        self.send_count = 0
        self.caps = {"platform": "wechat", "actions": ["wechat_resolve_id", "send_private_msg", "send_group_msg",
            "get_group_msg_history", "delete_msg"], "segments": ["text", "at", "reply", "image", "file", "record"],
            "media": {"image": True, "file": True, "record": True}, "unsupported_actions": []}
        self.socket = None
        self.ready = asyncio.Event()

    async def handle(self, socket):
        self.socket = socket
        self.ready.set()
        async for frame in socket:
            request = json.loads(frame)
            action, params = request["action"], request.get("params", {})
            self.actions.append((action, params))
            code = 0
            if action == "get_version_info":
                data = {"platform": "wechat", "app_name": "solwind", "app_version": "test", "protocol_version": "v11"}
            elif action == "wechat_get_capabilities":
                data = self.caps
            elif action == "wechat_resolve_id":
                data = {"kind": params["kind"], "id": params.get("id", 123),
                        "wechat_id": params.get("wechat_id", "native-message")}
            elif action.startswith("send_"):
                self.send_count += 1
                code = 1504 if self.pending else 0
                data = {"state": self.pending} if code else {"message_id": 17, "wechat_message_ids": [17]}
            elif action == "wechat_get_send_status":
                self.status_count += 1
                data = {"idempotency_key": params["idempotency_key"], "state": "accepted", "needs_review": False,
                        "parts": [{"key": "part", "state": "accepted", "message_id": 17}]}
            elif action == "get_group_msg_history":
                data = {"messages": [{"message_id": 42, "sender": {"user_id": 10},
                    "wechat": {"message_id": "history-m1", "user": "wxid_alice", "group": "room@chatroom"},
                    "message": [{"type": "text", "data": {"text": "history"}}]}]}
            else:
                data = None
            if action == self.reject_action:
                code, data = 1404, None
            await socket.send(json.dumps({"echo": request["echo"], "status": "failed" if code else "ok",
                                          "retcode": code, "data": data, "message": "unsupported" if code == 1404 else ""}))

    async def emit(self, *, mentioned=True, native=True, segments=None):
        message = {"post_type": "message", "message_type": "group", "time": 1, "self_id": 9,
                   "user_id": 10, "group_id": 11, "message_id": 12, "sender": {"nickname": "Alice"},
                   "message": segments or ([{"type": "at", "data": {"qq": 9}}] if mentioned else []) +
                   [{"type": "text", "data": {"text": "hello"}}]}
        if native:
            message["wechat"] = {"platform": "wechat", "user": "wxid_alice", "group": "room@chatroom",
                                 "message_id": "native-inbound"}
        await self.socket.send(json.dumps(message))


def adapter(**extra):
    return WechatOneBotAdapter(PlatformConfig(enabled=True, token="test-token", extra=extra))


@pytest.mark.parametrize("scoped", [False, True])
def test_tool_scope_registration_across_hermes_versions(scoped):
    registered = []

    def legacy(*, name, toolset, description, schema, handler, check_fn):
        registered.append({"name": name})

    def modern(*, default_platforms=(), **kwargs):
        registered.append({**kwargs, "default_platforms": default_platforms})

    tools.register_tools(SimpleNamespace(register_tool=modern if scoped else legacy))
    assert {item["name"] for item in registered} == set(tools._TOOLS)
    if scoped:
        assert all(item["default_platforms"] == ("wechat_onebot",) for item in registered)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["reverse", "forward"])
@pytest.mark.parametrize("is_reconnect", [False, True])
async def test_native_ingress_transport_and_send(mode, is_reconnect):
    gateway = Gateway()
    server = None
    peer_task = None
    if mode == "forward":
        server = await serve(gateway.handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        bot = adapter(mode=mode, url=f"ws://127.0.0.1:{port}/")
    else:
        bot = adapter(port=0)
    bot.handle_message = AsyncMock()
    received = asyncio.Event()
    bot.handle_message.side_effect = lambda event: received.set()
    try:
        assert await bot.connect(is_reconnect=is_reconnect)
        if mode == "reverse":
            peer = await connect(bot.client.bound_url, additional_headers={"Authorization": "Bearer test-token",
                                 "X-Self-ID": "9", "X-Client-Role": "Universal"}, proxy=None)
            peer_task = asyncio.create_task(gateway.handle(peer))
        await asyncio.wait_for(bot.client.wait_until_ready(), 5)
        await gateway.ready.wait()
        await gateway.emit(mentioned=False)
        await gateway.emit(native=False)
        await gateway.emit()
        await asyncio.wait_for(received.wait(), 5)
        event = bot.handle_message.call_args.args[0]
        assert bot.handle_message.call_count == 1
        assert event.source.platform.value == "wechat_onebot"
        assert event.source.user_id == "wxid_alice"
        assert event.source.chat_id == "room@chatroom"
        assert event.message_id == "native-inbound"
        result = await bot.send("room@chatroom", "hello", reply_to="native-inbound",
                                metadata={"request_id": "business-1", "mentions": ["wxid_alice"]})
        assert result.success and result.message_id == "native-message"
        sent = next(p for a, p in gateway.actions if a == "send_group_msg")
        assert [s["type"] for s in sent["message"]] == ["reply", "at", "text"]
        assert sent["group_id"] == 11  # The client learned this mapping from the event.
        assert sent["idempotency_key"]
        await bot.send("room@chatroom", "hello", reply_to="native-inbound",
                       metadata={"request_id": "business-1", "mentions": ["wxid_alice"]})
        sends = [p for a, p in gateway.actions if a == "send_group_msg"]
        assert sends[0]["idempotency_key"] == sends[1]["idempotency_key"]
    finally:
        await bot.disconnect()
        if peer_task:
            await peer_task
        if server:
            server.close()
            await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["inflight", "needs_review"])
async def test_pending_send_never_replays(state):
    gateway = Gateway()
    gateway.pending = state
    async with serve(gateway.handle, "127.0.0.1", 0) as server:
        bot = adapter(mode="forward", url=f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/")
        try:
            await bot.connect()
            result = await bot.send("wxid_alice", "test", metadata={"request_id": "pending-1"})
            assert gateway.send_count == 1
            assert gateway.status_count == (1 if state == "inflight" else 0)
            assert result.success == (state == "inflight")
            assert not result.retryable
            if state == "needs_review":
                assert result.raw_response["needs_review"]
        finally:
            await bot.disconnect()


@pytest.mark.asyncio
async def test_capability_tools_and_media(tmp_path, monkeypatch):
    gateway = Gateway()
    async with serve(gateway.handle, "127.0.0.1", 0) as server:
        bot = adapter(mode="forward", url=f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/")
        try:
            await bot.connect()
            ctx = SimpleNamespace(register_tool=lambda **kw: registered.append(kw), register_platform=lambda **kw: None)
            registered = []
            register(ctx)
            assert {t["name"] for t in registered} == set(tools._TOOLS)
            assert all(t["check_fn"]() for t in registered)
            result = await tools.execute(bot, "wechat_group_history", {"group_id": "room@chatroom"})
            assert result["messages"][0]["message_id"] == "history-m1"
            assert result["messages"][0]["user_id"] == "wxid_alice"
            assert result["messages"][0]["text"] == "history"
            await tools.execute(bot, "wechat_recall", {"message_id": "history-m1"})
            assert any(a == "delete_msg" and p["message_id"] == 123 for a, p in gateway.actions)
            file = tmp_path / "example.txt"
            file.write_text("test")
            result = await bot.send_document("wxid_alice", file, caption="caption", file_name="display.txt",
                                             reply_to="native-inbound", metadata={"request_id": "file-1"})
            assert result.success
            sent = next(p for a, p in gateway.actions if a == "send_private_msg")
            assert [s["type"] for s in sent["message"]] == ["reply", "text", "file"]
            assert sent["message"][2]["data"]["file"].startswith("base64://")
            assert sent["message"][2]["data"]["name"] == "display.txt"
            gateway.caps["unsupported_actions"] = ["get_group_msg_history", "delete_msg", "send_private_msg", "send_group_msg"]
            await bot.client.get_capabilities()
            assert not any(t["check_fn"]() for t in registered)
            before = len(gateway.actions)
            assert (await bot.send_document("wxid_alice", file)).success
            assert any(a == "send_private_msg" for a, _ in gateway.actions[before:])
            monkeypatch.setenv("HERMES_HOME", str(tmp_path / "another-profile"))
            assert not tools.available("wechat_send_image")
        finally:
            await bot.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("capabilities", [None, {"platform": "wechat", "actions": [], "segments": [], "media": {}}])
async def test_adapter_calls_gateway_without_capability_advertisement(capabilities):
    from plugins.platforms.wechat_onebot._vendor.wechat_onebot_client import parse_event, UnsupportedActionError

    gateway = Gateway()
    gateway.caps = capabilities
    async with serve(gateway.handle, "127.0.0.1", 0) as server:
        bot = adapter(mode="forward", url=f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/")
        bot.handle_message = AsyncMock()
        try:
            await bot.connect()
            assert not tools.available("wechat_send_image")
            event = parse_event({"time": 1, "post_type": "message", "message_type": "private", "self_id": 9,
                "user_id": 10, "message_id": 12, "wechat": {"user": "wxid_alice", "message_id": "m1"},
                "message": [{"type": "reply", "data": {"id": 13}},
                            {"type": "at", "data": {"qq": 14}}, {"type": "text", "data": {"text": "hello"}}]})
            await bot._on_message(event)
            incoming = bot.handle_message.call_args.args[0]
            assert incoming.reply_to_message_id == "native-message"
            assert "@native-message" in incoming.text
            assert {p["kind"] for a, p in gateway.actions if a == "wechat_resolve_id"} >= {"user", "message"}

            result = await bot.send("wxid_alice", "hello", reply_to="m1", metadata={"mentions": ["wxid_bob"]})
            assert result.success and result.message_id == "native-message"
            sent = next(p for a, p in gateway.actions if a == "send_private_msg")
            assert [s["type"] for s in sent["message"]] == ["reply", "at", "text"]
            assert (await bot.send_image("wxid_alice", "https://example.invalid/image", caption="caption", reply_to="m1")).success
            sent = [p for a, p in gateway.actions if a == "send_private_msg"][-1]
            assert [s["type"] for s in sent["message"]] == ["reply", "text", "image"]

            gateway.reject_action = "send_group_msg"
            with pytest.raises(UnsupportedActionError) as error:
                await bot.send("room@chatroom", "unsupported")
            assert error.value.retcode == 1404
            assert error.value.action == "send_group_msg"
            assert any(a == "send_group_msg" for a, _ in gateway.actions)
            assert (await bot.send("wxid_alice", "still connected")).success
        finally:
            await bot.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,mime,payload,expected", [
    ("record", "audio/mpeg", b"voice-data", "voice"),
    ("file", "text/plain", b"document-data", "document"),
    ("image", "image/png", base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWQAAAABJRU5ErkJggg=="), "photo"),
])
async def test_inbound_media_downloaded_from_gateway(kind, mime, payload, expected):
    from plugins.platforms.wechat_onebot._vendor.wechat_onebot_client import parse_event

    async def media(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: {mime}\r\nContent-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode() + payload)
        await writer.drain()
        writer.close()
        await writer.wait_closed()
    server = await asyncio.start_server(media, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/media/voice"
    from plugins.platforms.wechat_onebot._vendor.wechat_onebot_client import WechatOneBotClient
    bot = adapter(require_mention=False)
    bot.client = WechatOneBotClient.reverse()
    bot.handle_message = AsyncMock()
    event = parse_event({"time": 1, "post_type": "message", "message_type": "private", "self_id": 9,
        "user_id": 10, "message_id": 12, "wechat": {"user": "wxid_alice", "message_id": "m1"},
        "message": [{"type": kind, "data": {"url": url, "file": url}},
                    {"type": "unknown", "data": {}}]})
    try:
        await bot._on_message(event)
        received = bot.handle_message.call_args.args[0]
        assert received.message_type.value == expected
        assert len(received.media_types) == len(received.media_urls) == 1
        from pathlib import Path
        assert Path(received.media_urls[0]).is_file()
        if kind != "image":
            assert Path(received.media_urls[0]).read_bytes() == payload
    finally:
        await bot.client.close()
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize("options", [{"mode": "bad"}, {"port": -1}, {"mode": "forward", "url": "http://bad"},
                                     {"require_mention": "false"}, {"allowed_groups": "room"}])
def test_invalid_config(options):
    with pytest.raises(ValueError):
        adapter(**options)


@pytest.mark.asyncio
async def test_reverse_auth_and_path():
    bot = adapter(port=0)
    try:
        await bot.connect()
        for url, token in [(bot.client.bound_url, "wrong-token"),
                           (bot.client.bound_url.replace("/wechat/ws", "/wrong"), "test-token")]:
            with pytest.raises(InvalidStatus):
                async with connect(url, additional_headers={"Authorization": f"Bearer {token}",
                                   "X-Self-ID": "9", "X-Client-Role": "Universal"}, proxy=None):
                    pass
    finally:
        await bot.disconnect()


def test_native_admin_policy():
    from gateway.slash_access import policy_from_extra

    bot = adapter(allowed_users=["wxid_alice"], allow_admin_from=["wxid_admin"],
                  group_allow_admin_from=["wxid_group_admin"])
    source = bot.build_source(chat_id="room@chatroom", chat_type="group", user_id="wxid_group_admin")
    policy = policy_from_extra(bot.config.extra, "group")
    assert source.user_id in policy.admin_user_ids
    assert "123" not in policy.admin_user_ids
    assert "wxid_admin" not in policy.admin_user_ids


def test_plugin_import_without_external_client():
    """Load a fresh plugin with the public client import explicitly blocked."""
    import subprocess
    import sys

    subprocess.run([sys.executable, "-c", 'import importlib\nimport importlib.abc\nimport sys\nclass BlockExternalClient(importlib.abc.MetaPathFinder):\n    def find_spec(self, fullname, path=None, target=None):\n        if fullname == "wechat_onebot_client" or fullname.startswith("wechat_onebot_client."):\n            raise ModuleNotFoundError("External client forbidden in standalone plugin test")\nsys.meta_path.insert(0, BlockExternalClient())\nplugin = importlib.import_module("plugins.platforms.wechat_onebot.adapter")\nclient = importlib.import_module("plugins.platforms.wechat_onebot._vendor.wechat_onebot_client")\nassert client.WechatOneBotClient.__module__.startswith("plugins.platforms.wechat_onebot._vendor.")\nassert "wechat_onebot_client" not in sys.modules\nassert plugin.check_requirements()\n'], check=True)
