"""Profile-owned live adapters; tools execute on the transport's asyncio loop."""

import asyncio
import json
import inspect
from dataclasses import asdict

from hermes_constants import get_hermes_home

_adapters = {}
_TOOLS = {
    "wechat_send_image": ("send", "image", "Send an image to a native WeChat chat ID."),
    "wechat_send_file": ("send", "file", "Send a file to a native WeChat chat ID."),
    "wechat_group_history": ("get_group_msg_history", None, "Read WeChat group history using a native room ID."),
    "wechat_recall": ("delete_msg", None, "Recall an own WeChat message using its native message ID."),
}


def bind_adapter(adapter):
    _adapters[str(get_hermes_home())] = adapter


def unbind_adapter(adapter):
    for home, current in list(_adapters.items()):
        if current is adapter:
            del _adapters[home]


def available(name):
    adapter = _adapters.get(str(get_hermes_home()))
    if not adapter or not supports(adapter, "wechat_resolve_id"):
        return False
    action, media, _ = _TOOLS[name]
    if action == "send":
        return any(supports(adapter, a, media) for a in ("send_private_msg", "send_group_msg"))
    return supports(adapter, action)


def supports(adapter, action, segment=None):
    caps = adapter.client.capabilities if adapter.client else None
    return bool(caps and caps.supports_action(action) and
                (segment is None or (caps.supports_segment(segment) and caps.supports_media(segment))))


async def execute(adapter, name, args):
    if name in {"wechat_send_image", "wechat_send_file"}:
        kind = "image" if name == "wechat_send_image" else "file"
        result = await adapter._send_media(args["chat_id"], args["file"], kind, args.get("caption"),
                                          {"request_id": args["request_id"]})
        return asdict(result)
    if name == "wechat_group_history":
        from ._vendor.wechat_onebot_client import parse_message, extract_plain_text

        group = await adapter.client.resolve_to_numeric_id("group", args["group_id"])
        result = await adapter.client.call_action("get_group_msg_history", {"group_id": group, "count": 20})
        messages = []
        for message in result.get("messages", []):
            native = message.get("wechat", {})
            sender = message.get("sender", {})
            messages.append({"message_id": native.get("message_id"),
                "user_id": native.get("user") or sender.get("wechat", {}).get("user"),
                "group_id": native.get("group") or args["group_id"], "time": message.get("time"),
                "text": extract_plain_text(parse_message(message.get("message", [])))})
        return {"messages": messages}
    message = await adapter.client.resolve_to_numeric_id("message", args["message_id"])
    await adapter.client.call_action("delete_msg", {"message_id": message})
    return {"success": True}


def invoke(name, args):
    from ._vendor.wechat_onebot_client import WechatOneBotError

    if not available(name):
        return json.dumps({"error": "WeChat gateway capability unavailable"})
    adapter = _adapters[str(get_hermes_home())]
    future = asyncio.run_coroutine_threadsafe(execute(adapter, name, args), adapter.loop)
    try:
        return json.dumps(future.result(timeout=180))
    except (TimeoutError, WechatOneBotError, OSError, ValueError) as exc:
        # A timed-out send may still complete: never label it retryable or start another send.
        return json.dumps({"error": type(exc).__name__, "request_id": args.get("request_id"),
                           "instruction": "Inspect solwind status before retrying; retain the same request_id."})


def register_tools(ctx):
    scope = ({"default_platforms": ("wechat_onebot",)}
             if "default_platforms" in inspect.signature(ctx.register_tool).parameters else {})
    for name, (_, _, description) in _TOOLS.items():
        required = (["chat_id", "file", "request_id"] if name.startswith("wechat_send_") else
                    ["group_id"] if name == "wechat_group_history" else ["message_id"])
        properties = {key: {"type": "string"} for key in required}
        if name.startswith("wechat_send_"):
            properties["caption"] = {"type": "string"}
            properties["request_id"]["description"] = "Stable business request ID; reuse exactly on retries."
        ctx.register_tool(name=name, toolset="wechat_onebot", description=description,
            schema={"name": name, "description": description,
                    "parameters": {"type": "object", "properties": properties, "required": required}},
            handler=lambda args, _name=name, **kw: invoke(_name, args),
            check_fn=lambda _name=name: available(_name), **scope)
