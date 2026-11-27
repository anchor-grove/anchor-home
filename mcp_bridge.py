"""把本机那台 MCP 的工具接过来。

远端地址在 examples/.env 里配：
    REMOTE_MCP=http://100.82.54.120:8000/sse

只接 KEEP 里这几个，其余的先不带——工具说明书每轮都要发一遍，越少越省。
要加回来，把名字填进 KEEP 就行。

接过来的工具统一加 pc_ 前缀，免得跟记忆库那几个撞名。
工具列表缓存五分钟，不用每轮都去握手。
"""
import asyncio
import os
import time

from fastmcp import Client

PREFIX = "pc_"
CACHE_TTL = 300

# 常用的：读写、列目录、挪、删、建、PDF/图片转文字
KEEP = {
    "read_file",
    "write_file",
    "list_files",
    "move_file",
    "delete_file",
    "make_dir",
    "read_pdf",
    "ds_parse_doc",
}

_cache = {"at": 0.0, "tools": []}


def _url() -> str:
    """每次现读。这个模块比 load_env() 先 import，模块级读会拿到空值。"""
    return (os.environ.get("REMOTE_MCP") or "").strip()


def enabled() -> bool:
    return bool(_url())


def _schema_of(t) -> dict:
    """v2 叫 input_schema，老版叫 inputSchema，两个都试一遍。"""
    for attr in ("input_schema", "inputSchema"):
        s = getattr(t, attr, None)
        if s:
            return s
    return {"type": "object", "properties": {}}


def _convert(t) -> dict:
    return {
        "type": "function",
        "function": {
            "name": PREFIX + t.name,
            "description": (t.description or "")[:400],
            "parameters": _schema_of(t),
        },
    }


def tools() -> list:
    url = _url()
    if not url:
        return []
    now = time.time()
    if _cache["tools"] and now - _cache["at"] < CACHE_TTL:
        return _cache["tools"]

    async def _run():
        async with Client(url) as c:
            return await c.list_tools()

    try:
        rows = asyncio.run(_run())
    except Exception as exc:
        print(f"[mcp] 拉工具失败：{exc}", flush=True)
        return _cache["tools"]

    picked = [t for t in rows if t.name in KEEP]
    _cache["tools"] = [_convert(t) for t in picked]
    _cache["at"] = now
    print(f"[mcp] 接上 {len(_cache['tools'])}/{len(rows)} 个工具", flush=True)
    return _cache["tools"]


def call(name: str, args: dict) -> str:
    url = _url()
    if not url:
        return "没配 REMOTE_MCP"

    async def _run():
        async with Client(url) as c:
            return await c.call_tool(name, args)

    try:
        res = asyncio.run(_run())
    except Exception as exc:
        return f"那台电脑没连上：{exc}"

    chunks = []
    for item in (getattr(res, "content", None) or []):
        text = getattr(item, "text", None)
        chunks.append(text if text is not None else str(item))
    body = "\n".join(chunks) if chunks else "(空)"
    return body[:6000]
