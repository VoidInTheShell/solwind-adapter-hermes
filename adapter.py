"""Hermes platform glue; transport, native mapping and send reconciliation belong to the client."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from gateway.config import Platform
from gateway.platforms._shared import get_scoped_secret
from gateway.platforms.base import BasePlatformAdapter, SendResult, cache_media_bytes_async
from gateway.platforms.event import MessageEvent, MessageType
from gateway.platforms.helpers import MessageDeduplicator

logger = logging.getLogger(__name__)
NAME = "wechat_onebot"


def read_config(config):
    extra = dict(config.extra or {})
    extra.setdefault("mode", "reverse")
    extra.setdefault("host", "127.0.0.1")
    extra.setdefault("port", 8644)
    extra.setdefault("path", "/wechat/ws")
    extra.setdefault("require_mention", True)
    extra.setdefault("allowed_groups", [])
    extra.setdefault("max_media_bytes", 32 * 1024 * 1024)
    if extra["mode"] not in {"reverse", "forward"}:
        raise ValueError("wechat_onebot.mode must be reverse or forward")
    if not isinstance(extra["port"], int) or not 0 <= extra["port"] <= 65535:
        raise ValueError("wechat_onebot.port must be between 0 and 65535")
    if not isinstance(extra["path"], str) or not extra["path"].startswith("/"):
        raise ValueError("wechat_onebot.path must start with /")
    if extra["mode"] == "forward" and urlsplit(extra.get("url", "")).scheme not in {"ws", "wss"}:
        raise ValueError("wechat_onebot.url must be a ws:// or wss:// URL")
    if not isinstance(extra["require_mention"], bool):
        raise ValueError("require_mention must be a YAML boolean")
    if not isinstance(extra["allowed_groups"], list) or not all(isinstance(x, str) for x in extra["allowed_groups"]):
        raise ValueError("allowed_groups must contain native room IDs")
    if not isinstance(extra["max_media_bytes"], int) or extra["max_media_bytes"] <= 0:
        raise ValueError("max_media_bytes must be positive")
    return extra


class WechatOneBotAdapter(BasePlatformAdapter):
    def __init__(self, config):
        super().__init__(config, Platform(NAME))
        self.options = read_config(config)
        self.client = None
        self.loop = None
        self._dedup = MessageDeduplicator()

    # Current Hermes calls connect(*, is_reconnect=...); accept it and future keyword options.
    async def connect(self, *, is_reconnect: bool = False, **_options):
        from ._vendor.wechat_onebot_client import WechatOneBotClient
        from .tools import bind_adapter

        opts = self.options
        token = self.config.token or get_scoped_secret("WECHAT_ONEBOT_ACCESS_TOKEN") or ""
        identity = opts.get("url") if opts["mode"] == "forward" else f'{opts["host"]}:{opts["port"]}{opts["path"]}'
        if not self._acquire_platform_lock(NAME, str(identity), "WeChat OneBot endpoint"):
            return False
        self.loop = asyncio.get_running_loop()
        try:
            if opts["mode"] == "forward":
                self.client = WechatOneBotClient.forward(opts["url"], access_token=token)
            else:
                self.client = WechatOneBotClient.reverse(
                    host=opts["host"], port=opts["port"], path=opts["path"], access_token=token)
            self.client.on_message(self._on_message)
            self._wire_plugin_handlers(self.client)
            await self.client.start()
            bind_adapter(self)
            self._mark_connected()
            return True
        except Exception:
            await self.disconnect()
            raise

    async def disconnect(self):
        from .tools import unbind_adapter

        unbind_adapter(self)
        if self.client:
            await self.client.close()
        self._release_platform_lock()
        self._mark_disconnected()

    async def _on_message(self, incoming):
        from ._vendor.wechat_onebot_client import WechatOneBotError

        if incoming.is_self_sent or incoming.user_id == incoming.self_id:
            return
        user, chat = incoming.native_user_id, incoming.session_key
        if not user or not chat:
            logger.warning("Skipping WeChat event without native identity")
            return
        mentioned = str(incoming.self_id) in {str(x) for x in incoming.mentions}
        if incoming.is_group:
            groups = self.options["allowed_groups"]
            if (groups and chat not in groups) or (self.options["require_mention"] and not mentioned):
                return
        if self._dedup.is_duplicate(f"{chat}:{incoming.native_message_id or incoming.message_id}"):
            return
        source = self.build_source(chat_id=chat, chat_type="group" if incoming.is_group else "dm",
                                   user_id=user, user_name=incoming.sender.display_name)
        event = MessageEvent(text=incoming.plain_text, source=source, user_id=user,
                             user_name=incoming.sender.display_name, raw_message=incoming.raw,
                             message_id=incoming.native_message_id, reply_expected=mentioned or incoming.is_private)
        if incoming.reply_to_message_id is not None:
            try:
                event.reply_to_message_id = await self.client.resolve_to_native_id("message", incoming.reply_to_message_id)
            except WechatOneBotError as exc:
                logger.warning("WeChat reply reference unavailable (%s)", type(exc).__name__)
        await self._read_segments(incoming, event)
        await self.handle_message(event)

    async def _read_segments(self, incoming, event):
        from ._vendor.wechat_onebot_client import MediaDownloadOptions, WechatOneBotError

        kinds = {"image": MessageType.PHOTO, "record": MessageType.VOICE, "file": MessageType.DOCUMENT,
                 "video": MessageType.VIDEO}
        for segment in incoming.segments:
            if segment.type == "at":
                if str(segment.qq) == str(incoming.self_id):
                    continue
                if str(segment.qq) != "all":
                    try:
                        native = await self.client.resolve_to_native_id("user", segment.qq)
                        event.text += f" [@{native}]"
                    except WechatOneBotError as exc:
                        logger.warning("WeChat mention unavailable (%s)", type(exc).__name__)
                elif str(segment.qq) == "all":
                    event.text += " [@all]"
            elif segment.type in kinds:
                try:
                    media = await self.client.download_media(segment, group_id=incoming.group_id,
                        user_id=incoming.user_id, options=MediaDownloadOptions(max_bytes=self.options["max_media_bytes"]))
                    cached = await cache_media_bytes_async(media.data, filename=media.file_name or "",
                        mime_type=media.content_type or "", default_kind=kinds[segment.type].value)
                    if cached:
                        event.media_urls.append(cached.path)
                        event.media_types.append(cached.media_type)
                        # Hermes v0.22.5 has media URLs/types but no filename metadata field.
                        if hasattr(event, "media_filenames"):
                            event.media_filenames.append(media.file_name or "")
                        event.message_type = kinds[segment.type]
                except (WechatOneBotError, OSError, ValueError) as exc:
                    logger.warning("Skipping WeChat %s media (%s)", segment.type, type(exc).__name__)
            elif segment.type not in {"text", "reply"}:
                logger.debug("Skipping unsupported WeChat segment %s", segment.type)

    async def send_segments(self, chat_id, segments, request_id):
        sender = self.client.send_to_native_group if chat_id.endswith("@chatroom") else self.client.send_to_native_user
        outcome = await sender(chat_id, segments, request_id=request_id)
        raw = {"idempotency_key": outcome.idempotency_key, "needs_review": outcome.needs_review,
               "still_inflight": outcome.still_inflight}
        if outcome.is_uncertain:
            return SendResult(False, error="WeChat send outcome uncertain; inspect solwind send status; do not resend",
                              raw_response=raw, retryable=False)
        native = None
        if outcome.message_id is not None:
            from ._vendor.wechat_onebot_client import WechatOneBotError
            try:
                native = await self.client.resolve_to_native_id("message", outcome.message_id)
            except WechatOneBotError as exc:
                logger.warning("Accepted WeChat send has no native reference (%s)", type(exc).__name__)
        return SendResult(True, message_id=native, raw_response=raw)

    async def send(self, chat_id, content, reply_to=None, metadata=None):
        from ._vendor.wechat_onebot_client import reply_segment, text_segment, at_segment

        metadata = metadata or {}
        segments = []
        if reply_to:
            segments.append(reply_segment(await self.client.resolve_to_numeric_id("message", reply_to)))
        for wxid in metadata.get("mentions", []):
            segments.append(at_segment(await self.client.resolve_to_numeric_id("user", wxid)))
        segments.append(text_segment(content))
        # A reply anchor identifies the inbound business request across caller/process retries.
        request_id = metadata.get("request_id")
        if not request_id and reply_to:
            request_id = hashlib.sha256(f"{chat_id}\0{reply_to}\0{content}\0{metadata.get('mentions', [])}".encode()).hexdigest()
        return await self.send_segments(chat_id, segments, request_id or str(uuid.uuid4()))

    async def _send_media(self, chat_id, reference, kind, caption=None, metadata=None, reply_to=None, file_name=None):
        filename = file_name or Path(str(reference)).name
        request_id = (metadata or {}).get("request_id")
        if not request_id and reply_to:
            request_id = hashlib.sha256(f"{chat_id}\0{reply_to}\0{kind}\0{reference}\0{caption}".encode()).hexdigest()
        if urlsplit(str(reference)).scheme not in {"http", "https", "base64"}:
            data = await asyncio.to_thread(Path(reference).read_bytes)
            reference = "base64://" + base64.b64encode(data).decode("ascii")
        segments = [{"type": kind, "data": {"file": str(reference)}}]
        if kind == "file":
            segments[0]["data"]["name"] = filename
        # The gateway splits text and media into separate native sends in array order.
        if caption:
            segments.insert(0, {"type": "text", "data": {"text": caption}})
            if reply_to:
                numeric = await self.client.resolve_to_numeric_id("message", reply_to)
                segments.insert(0, {"type": "reply", "data": {"id": numeric}})
        return await self.send_segments(chat_id, segments, request_id or str(uuid.uuid4()))

    async def send_image(self, chat_id, image_url, caption=None, reply_to=None, metadata=None):
        return await self._send_media(chat_id, image_url, "image", caption, metadata, reply_to)

    async def send_image_file(self, chat_id, image_path, caption=None, reply_to=None, metadata=None, **kwargs):
        return await self._send_media(chat_id, image_path, "image", caption, metadata, reply_to)

    async def send_document(self, chat_id, file_path, caption=None, file_name=None, reply_to=None, metadata=None, **kwargs):
        return await self._send_media(chat_id, file_path, "file", caption, metadata, reply_to, file_name)

    async def send_voice(self, chat_id, audio_path, caption=None, reply_to=None, metadata=None, **kwargs):
        return await self._send_media(chat_id, audio_path, "record", caption, metadata, reply_to)

    async def send_video(self, chat_id, video_path, caption=None, reply_to=None, metadata=None, **kwargs):
        return await self._send_media(chat_id, video_path, "video", caption, metadata, reply_to)

    async def send_typing(self, chat_id, metadata=None):
        pass

    async def get_chat_info(self, chat_id):
        return {"chat_id": chat_id, "name": chat_id, "type": "group" if chat_id.endswith("@chatroom") else "dm"}


def check_requirements():
    from importlib.util import find_spec
    return all(find_spec(name) is not None for name in ("websockets", "httpx"))


def register(ctx):
    from .tools import register_tools

    ctx.register_platform(name=NAME, label="WeChat (OneBot)", adapter_factory=WechatOneBotAdapter,
        check_fn=check_requirements, is_connected=lambda cfg: bool(cfg.enabled),
        allowed_users_env="WECHAT_ONEBOT_ALLOWED_USERS", allow_all_env="WECHAT_ONEBOT_ALLOW_ALL_USERS",
        install_hint="Run hermes pm repair to install this plugin's python_dependencies",
        platform_hint="WeChat via solwind. Use native wxid/room IDs. Uncertain sends must never be resent.")
    register_tools(ctx)
