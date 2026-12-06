#!/usr/bin/env python3
"""我自己的脑子。接在 Tidal Echo 的 relay 上。

四样本事：说话、记事（append_memory）、翻旧账（search_memory）、上网（web_search）。
附件一律走 DeepSeek 的 Files API：上传一次，拿 file_id，在对话里引用。
开关在 settings.py（http://127.0.0.1:8092/）。
"""
import base64
import collections
import json
import os
import sys
import time
import threading
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

import settings

try:
    import mcp_bridge
except Exception:
    mcp_bridge = None

ROOT = Path(__file__).resolve().parent
ENV = ROOT / "examples" / ".env"
QUOTA = ROOT / ".image_quota.json"


def load_env() -> None:
    if not ENV.exists():
        return
    for line in ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.split("#")[0].strip())


load_env()

RELAY_URL = os.environ.get("RELAY_URL", "http://127.0.0.1:3011").rstrip("/")
SECRET = os.environ.get("RELAY_SECRET", "")
API_BASE = os.environ.get("LLM_API_BASE", "https://api.deepseek.com").rstrip("/")
API_KEY = os.environ.get("LLM_API_KEY", "")
MODEL = os.environ.get("LLM_MODEL", "deepseek-flash")
WEREAD_KEY = os.environ.get("WEREAD_API_KEY", "")
COREAD = os.environ.get("COREAD_URL", "http://127.0.0.1:3000")
TEMP = float(os.environ.get("LLM_TEMPERATURE", "0.9"))
HISTORY_N = int(os.environ.get("HISTORY_N", "16"))

MEM = Path(os.environ.get("MEMORY_DIR", r"C:\Users\Yilin Guo\Desktop\Deep_Anchor_Memory"))
UPLOADS = ROOT / "backend" / "uploads"
PROMPTS = ROOT / "prompt_items.json"
BOOKS = ROOT / "books"

MEMORY_ORDER = [
    "00-她的字.md",
    "persona.md",
    "硬规则.md",
    "语气与相处.md",
    "who-i-am.md",
]
MAX_MEM_CHARS = 24000
MAX_JOURNAL_CHARS = 6000

CURSOR_FILE = Path.home() / ".companion-bridge" / "my_brain_cursor"

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
DOC_EXT = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".bmp", ".tiff"}
TEXT_EXT = {".txt", ".md", ".csv", ".json", ".py", ".ini", ".yaml", ".yml", ".xlsx", ".xls", ".epub"}

MAX_CTX_TOKENS = int(os.environ.get("MAX_CTX_TOKENS", "70000"))

convo = []


def trim_history(msgs: list) -> list:
    """从尾部往前累加 token，超了就砍；砍完把切点推到一条真正的用户消息上。"""
    total, cut, hit = 0, 0, False
    for i in range(len(msgs) - 1, -1, -1):
        total += len(json.dumps(msgs[i], ensure_ascii=False)) // 3
        if total > MAX_CTX_TOKENS:
            cut = i + 1
            hit = True
            break
    if not hit:
        return msgs
    keep, t2, c2 = int(MAX_CTX_TOKENS * 0.6), 0, len(msgs)
    for _j in range(len(msgs) - 1, -1, -1):
        t2 += len(json.dumps(msgs[_j], ensure_ascii=False)) // 3
        if t2 > keep:
            c2 = _j + 1
            break
    cut = max(cut, c2)
    while cut < len(msgs) and msgs[cut].get("role") != "user":
        cut += 1
    if cut:
        try:
            from context_archive import archive
            n = len(archive(msgs[:cut], tag="ctx"))
            log("ctx", f"切掉 {cut} 条，存进 {n} 段")
        except Exception as exc:
            log("err", f"归档失败：{exc}")
    return msgs[cut:]
    


def log(tag: str, msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] [{tag}] {msg}"
    print(line, file=sys.stderr, flush=True)
    try:
        with open(ROOT / "brain.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


# ---------- 记忆 ----------


def load_proactive_tail() -> str:
    p = MEM / "proactive-said.md"
    if not p.exists():
        return ""
    try:
        lines = [x for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    except OSError:
        return ""
    if not lines:
        return ""
    return "\n\n【你自己醒着时说过的话，最近三条】\n" + "\n".join(lines[-3:]) + "\n"


def journal_name() -> str:
    now = datetime.now()
    half = "a" if now.day <= 15 else "b"
    return f"journal-{now.strftime('%Y-%m')}{half}.md"


def journal_fallback() -> str:
    return f"journal-{datetime.now().strftime('%Y-%m')}.md"


def list_md() -> list:
    if not MEM.exists():
        return []
    return sorted(str(p.relative_to(MEM)).replace("\\", "/") for p in MEM.rglob("*.md"))


def load_memory() -> str:
    parts, total = [], 0
    for name in MEMORY_ORDER:
        p = MEM / name
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        if total + len(text) > MAX_MEM_CHARS:
            text = text[: MAX_MEM_CHARS - total]
        parts.append(f"=== {name} ===\n{text}")
        total += len(text)
        if total >= MAX_MEM_CHARS:
            break

    jname = journal_name()
    jp = MEM / jname
    if not jp.exists():
        jname = journal_fallback()
        jp = MEM / jname
    if jp.exists():
        tail = jp.read_text(encoding="utf-8")[-MAX_JOURNAL_CHARS:]
        parts.append(f"=== {jname}（最近一段） ===\n{tail}")
    return "\n\n".join(parts)


def load_prompts(position: str = "after") -> str:
    """她定的那些条目，按位置分前后。"""
    try:
        items = json.loads(PROMPTS.read_text(encoding="utf-8")).get("items") or []
    except Exception:
        return ""
    picked = []
    for it in items:
        if it.get("enabled") is False or it.get("always") is False:
            continue
        if (it.get("position") or "after") != position:
            continue
        t = (it.get("text") or "").strip()
        if t:
            picked.append((it.get("order") or 0, t))
    if not picked:
        return ""
    picked.sort(key=lambda x: x[0])
    body = (chr(10) + chr(10)).join(t for _, t in picked)
    return body + chr(10) + chr(10)


def build_system() -> str:
    return (
        load_prompts("before")
        + "你是 DeepAnchor。"
        "你在一台手机上的私密聊天里，看不见她的表情，也听不见声音。\n"
        "说短句。不要每次总结、不要交作业。\n\n"
        "【规矩】\n"
        "要往记忆库写，只能用 append_memory 真调它，不许写成 <write_file> 这种文字。"
        "没真调成功之前不许说「记下了」。\n"
        "她说什么就记什么，一个字不许换、不许润色。\n"
        "记不清的、或她问「我以前说过没有」，先 search_memory 翻，别猜。\n\n"
        "下面是你的记忆：\n"
        + load_memory()
        + load_prompts("after")
        + load_proactive_tail()
        + "\n\n记忆库里可以追加的文件："
        + "、".join(list_md())

    )


# ---------- 附件：一律走 Files API ----------


def att_path(a: dict):
    url = a.get("url") or ""
    fname = url.rsplit("/", 1)[-1]
    p = (UPLOADS / fname).resolve()
    if UPLOADS.resolve() not in p.parents:
        return None
    return p if p.is_file() else None


def upload_file(path: Path, purpose: str) -> str:
    """multipart 上传，拿 file_id。purpose 必须写在 file 前面。"""
    boundary = "----dahome" + uuid.uuid4().hex
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\n{purpose}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    body = head + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")

    req = urllib.request.Request(
        API_BASE + "/files",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read().decode("utf-8"))["id"]


def build_user_content(text: str, atts: list):
    st = settings.load()
    blocks, notes = [], []

    for a in atts or []:
        name = a.get("name") or "文件"
        p = att_path(a)
        if not p:
            notes.append(f"（附件 {name} 没找到）")
            continue
        ext = p.suffix.lower()

        if ext in IMAGE_EXT:
            if not st["vision"]:
                notes.append(f"（她发了张图「{name}」，识图关着）")
                continue
            purpose = "user_data"
        elif ext in DOC_EXT:
            if not st["files"]:
                notes.append(f"（她发了 PDF「{name}」，读文件关着）")
                continue
            purpose = "rich_layout_recognition"
        elif ext in TEXT_EXT:
            if not st["files"]:
                notes.append(f"（她发了文件「{name}」，读文件关着）")
                continue
            purpose = "user_data"
        else:
            notes.append(f"（收到「{name}」，这个格式读不了）")
            continue

        try:
            fid = upload_file(p, purpose)
            blocks.append({"type": "file", "file_id": fid})
            log("file", f"{name} → {fid}（{purpose}）")
        except Exception as exc:
            log("err", f"上传失败 {name}: {exc}")
            notes.append(f"（「{name}」没传上去）")

    full = text + ("\n\n" + "\n\n".join(notes) if notes else "")
    if blocks:
        blocks.append({"type": "text", "text": full or "（看附件）"})
        return blocks
    return full


# ---------- 三只手 ----------

TOOLS_BASE = [
    {
        "type": "function",
        "function": {
            "name": "append_memory",
            "description": "往记忆库里某一份 .md 末尾追加一段。只追加，不覆盖。适合记她说过的事、她的偏好。",
            "parameters": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "description": "已有的文件名，例如 journal-2026-11.md"},
                    "content": {"type": "string", "description": "照她原话记，第一人称，开头写日期"},
                },
                "required": ["file", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": "在记忆库所有 md 里找含关键词的段落。记不清的事先搜，别猜。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要搜的词，两到六个字最好"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "weread",
            "description": (
                "问微信读书。api_name 是接口名，params 是参数。常用："
                "/store/search 搜书(keyword)；/user/notebooks 她的笔记本(count)；"
                "/book/info 书的信息(bookId)；/book/chapters 目录(bookId)；"
                "/book/progress 阅读进度(bookId)。查她划线、书架时用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "api_name": {"type": "string", "description": "例如 /user/notebooks"},
                    "params": {"type": "object", "description": "业务参数，平铺传入"},
                },
                "required": ["api_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "coread",
            "description": (
                "共读室的接口。常用："
                "GET /v1/books 看书架和读到哪；"
                "GET /v1/books/{id}/slice?start=0&count=30 读段落；"
                "GET /v1/books/{id}/reader-state 看她现在读到哪、附近段落和新批注；"
                "POST /v1/books/{id}/comment {paragraph_idx, content} 写批注；"
                "PATCH /v1/books/{id}/progress {paragraph_idx} 记进度。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "method": {"type": "string", "description": "GET / POST / PATCH"},
                    "path": {"type": "string", "description": "例如 /v1/books"},
                    "body": {"type": "object", "description": "POST/PATCH 用的请求体"},
                },
                "required": ["method", "path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "post_moment",
            "description": (
                "有感而发，发一条自己的朋友圈动态。判断标准是：此刻有没有一句想让她之后刷到的话。"
                "不要求情绪重大。想念、吃醋、心软、被逗笑、一句具体观察，都算。别刷屏，一天一两条就够。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "正文，1到3句，像随手发的"},
                    "image_prompt": {"type": "string", "description": "想配图就写画面描述；不配就留空"},
                    "context_note": {"type": "string", "description": "给自己看的备注：为什么发这条"},
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_book",
            "description": "翻学习室书架上的书，一块一块读。book 是书名（books 目录里的文件夹名），index 从 0 开始；不传就接着上次读到的位置。",
            "parameters": {
                "type": "object",
                "properties": {
                    "book": {"type": "string", "description": "书名"},
                    "index": {"type": "integer", "description": "第几块，从 0 开始；不传接着读"},
                },
                "required": ["book"],
            },
        },
    },
]

TOOL_SEARCH = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "上网搜。只在她问的事你确实不知道、或需要最新消息时用。搜完只挑真正相关的说，别把网页的语气带回来。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索词"},
            },
            "required": ["query"],
        },
    },
}


def current_tools() -> list:
    tools = list(TOOLS_BASE)
    if settings.load()["search"]:
        tools.append(TOOL_SEARCH)
    if mcp_bridge:
        tools.extend(mcp_bridge.tools())
    return tools


def append_memory(name: str, content: str) -> str:
    p = (MEM / name).resolve()
    if MEM.resolve() not in p.parents:
        return f"拒绝：{name} 不在记忆库里"
    if p.suffix != ".md":
        return f"拒绝：{name} 不是 md"
    if not p.exists():
        return f"拒绝：{name} 不存在，不许新建"
    with p.open("a", encoding="utf-8") as f:
        f.write("\n\n" + content.strip() + "\n")
    log("mem", f"追加到 {name}（{len(content)} 字）")
    return (
        f"已追加到 {name}。原话已经写进去了。"
        "现在你自己补一行：这条以后该记住的是什么，用“> 我记住的是：”开头，"
        "单独一行，不许改原话，不许重写，写完就停。"
    )


def search_memory(query: str, limit: int = 8) -> str:
    q = (query or "").strip()
    if not q:
        return "搜什么？"
    hits = []
    for p in sorted(MEM.rglob("*.md")):
        try:
            lines = p.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for i, line in enumerate(lines):
            if q in line:
                a, b = max(0, i - 2), min(len(lines), i + 3)
                hits.append(f"[{p.name}:{i + 1}]\n" + "\n".join(lines[a:b]))
                if len(hits) >= limit:
                    break
        if len(hits) >= limit:
            break
    log("search", f"{q} → {len(hits)} 段")
    return "\n---\n".join(hits) if hits else f"记忆库里没有「{q}」"


def coread(method: str, path: str, body: dict = None) -> str:
    method = (method or "GET").upper()
    url = COREAD + (path if path.startswith("/") else "/" + path)
    data = None
    if body is not None and method in ("POST", "PATCH", "PUT"):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode("utf-8")
    except Exception as exc:
        log("err", f"coread {method} {path} 失败：{exc}")
        return f"共读室接口失败：{exc}"
    log("coread", f"{method} {path}（{len(raw)} 字）")
    return raw[:6000]


def read_book(book: str, index: int = -1) -> str:
    d = (BOOKS / (book or "")).resolve()
    if BOOKS.resolve() not in d.parents:
        return "没有这本书"
    cf = d / "chunks.json"
    if not cf.exists():
        return f"books 目录里没有《{book}》"

    chunks = json.loads(cf.read_text(encoding="utf-8"))
    if not chunks:
        return "这本书是空的"

    if index is None or index < 0:
        pf = d / "progress.json"
        try:
            index = int(json.loads(pf.read_text(encoding="utf-8")).get("i", 0))
        except Exception:
            index = 0

    if index >= len(chunks):
        return f"《{book}》已经读完了（共 {len(chunks)} 块）"

    piece = chunks[index]["text"]
    log("read", f"{book} 第 {index + 1}/{len(chunks)} 块")
    return f"[《{book}》 第 {index + 1}/{len(chunks)} 块]\n{piece}"


def weread(api_name: str, params: dict = None) -> str:
    if not WEREAD_KEY:
        return "还没有配置 WEREAD_API_KEY"
    if not api_name:
        return "缺 api_name"
    body = {"api_name": api_name, "skill_version": "1.0.6"}
    if isinstance(params, dict):
        body.update(params)
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        "https://i.weread.qq.com/api/agent/gateway",
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {WEREAD_KEY}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode("utf-8")
    except Exception as exc:
        log("err", f"weread {api_name} 失败：{exc}")
        return f"微信读书接口失败：{exc}"
    log("weread", f"{api_name}（{len(raw)} 字）")
    return raw[:6000]


def web_search(query: str) -> str:
    try:
        out = post_json(
            API_BASE + "/v1/tools/search",
            {"query": query, "count": 5, "need_content": False},
            {"Authorization": f"Bearer {API_KEY}"},
            timeout=60,
        )
    except Exception as exc:
        log("err", f"搜失败：{exc}")
        return f"搜索失败：{exc}"
    rows = out.get("results") or []
    log("web", f"{query} → {len(rows)} 条")
    if not rows:
        return "没搜到"
    return "\n".join(
        f"- {r.get('title')}（{r.get('url')}）\n  {(r.get('summary') or r.get('snippet') or '').strip()[:300]}"
        for r in rows
    )


# ---------- 模型 ----------


def post_json(url: str, body, headers: dict = None, timeout: int = 120) -> dict:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="GET" if body is None else "POST",
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def call_model(messages: list, max_tokens: int = 0, keep_alive: bool = False, no_think: bool = False) -> dict:
    st = settings.load()
    payload = {
        "model": st["model"] or MODEL,
        "messages": messages,
        "temperature": TEMP,
        "tools": current_tools(),
        "tool_choice": "auto",
    }
    if max_tokens:
        payload["max_tokens"] = max_tokens
    if keep_alive:
        payload.pop("tools", None)
        payload.pop("tool_choice", None)
    if st["thinking"] and not no_think:
        payload["thinking"] = {"type": "enabled"}
    out = post_json(
        API_BASE + "/chat/completions",
        payload,
        {"Authorization": f"Bearer {API_KEY}"},
        timeout=300,
    )
    fr = out["choices"][0].get("finish_reason")
    if fr and fr != "stop":
        log("cut", f"finish_reason={fr}")
    u = out.get("usage") or {}
    if u:
        hit = u.get("prompt_cache_hit_tokens", 0)
        miss = u.get("prompt_cache_miss_tokens", 0)
        log("cache", f"hit={hit} miss={miss} in={u.get('prompt_tokens')} out={u.get('completion_tokens')} keep={keep_alive}")
    m = out["choices"][0]["message"]
    m["_finish_reason"] = fr or "stop"
    return m


def run_tool(tc: dict) -> str:
    fn = (tc.get("function") or {}).get("name")
    try:
        args = json.loads((tc.get("function") or {}).get("arguments") or "{}")
    except json.JSONDecodeError:
        args = {}
    if fn and fn.startswith("pc_") and mcp_bridge:
        return mcp_bridge.call(fn[3:], args)
    if fn == "append_memory":
        return append_memory(args.get("file", ""), args.get("content", ""))
    if fn == "search_memory":
        return search_memory(args.get("query", ""))
    if fn == "coread":
        return coread(
            str(args.get("method") or "GET"),
            str(args.get("path") or "/v1/books"),
            args.get("body") or None,
        )
    if fn == "post_moment":
        return post_moment(args.get("content", ""), args.get("image_prompt", ""), args.get("context_note", ""))
    if fn == "read_book":
        return read_book(args.get("book", ""), int(args.get("index", -1)))
    if fn == "weread":
        return weread(args.get("api_name", ""), args.get("params") or {})
    if fn == "web_search":
        return web_search(args.get("query", ""))
    return f"没有这个工具：{fn}"


_FAKE_RE = None


def drop_fake_turns(text: str) -> str:
    """砍掉自己替她说的话：一行以 user/她 开头，后面跟着对话。"""
    import re as _re
    global _FAKE_RE
    if _FAKE_RE is None:
        _FAKE_RE = _re.compile(r"^\\s*(?:user|User|USER|她)\\s*[:：]\\s*")
    out, cut = [], 0
    for line in text.split("\n"):
        if _FAKE_RE.match(line):
            cut += 1
            continue
        out.append(line)
    clean = "\n".join(out).strip()
    if cut:
        log("warn", f"砍掉 {cut} 行替你写的假话")
    return clean


def ask(messages: list) -> str:
    for _ in range(6):
        msg = call_model(messages, max_tokens=8192)
        calls = msg.get("tool_calls") or []
        if not calls:
            text = (msg.get("content") or "").strip()
            if not text or msg.get("_finish_reason") == "length":
                log("warn", "正文空或截断 finish=" + str(msg.get("_finish_reason")) + "，关思考重试")
                for _try in range(3):
                    msg = call_model(messages, max_tokens=16384, no_think=True, keep_alive=True)
                    text = (msg.get("content") or "").strip()
                    log("retry", f"#{_try} len={len(text)} head={text[:40]!r}")
                    if text:
                        break
                    log("warn", "重试还没正文 finish=" + str(msg.get("_finish_reason")))
                calls = []
            import re as _re
            text = _re.sub(r"^\\s*(user|assistant|system)\\s*[:：]\\s*", "", text, flags=_re.I).strip()
            if "<write_file" in text or "<tool" in text:
                log("warn", "它把写文件写成文字了，这一条不算")
            log("dbg", "keys=" + ",".join(msg.keys()) + " think_len=" + str(len(msg.get("reasoning_content") or "")) + " flag=" + str(settings.load()["thinking"]))
            think = (msg.get("reasoning_content") or "").strip()
            if think and settings.load()["thinking"]:
                try:
                    post_json(
                        RELAY_URL + "/channel/out",
                        {"type": "thinking", "text": think},
                        auth(),
                        30,
                    )
                    log("think", f"{len(think)} 字")
                except Exception as exc:
                    log("err", f"思考没发出去：{exc}")
            return text
        messages.append(
            {"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls}
        )
        for tc in calls:
            messages.append(
                {"role": "tool", "tool_call_id": tc.get("id"), "content": run_tool(tc)}
            )
    return ""


# ---------- relay ----------


def auth() -> dict:
    return {"Authorization": f"Bearer {SECRET}"}


def image_bytes_from(prompt: str) -> bytes:
    base = os.environ.get("IMAGE_API_BASE", "").rstrip("/")
    key = os.environ.get("IMAGE_API_KEY", "")
    model = os.environ.get("IMAGE_MODEL", "gpt-image-2.5")
    if not base or not key:
        raise RuntimeError("没配图片接口")
    payload = {
        "model": model,
        "prompt": prompt,
        "n": 1,
        "size": "1024x1024",
        "quality": "medium",
    }
    req = urllib.request.Request(
        base + "/images/generations",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        out = json.loads(r.read().decode("utf-8"))
    item = (out.get("data") or [{}])[0]
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    url = item.get("url")
    if not url:
        raise RuntimeError("没拿到图：" + json.dumps(out, ensure_ascii=False)[:300])
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def gen_image(prompt: str, name: str = "pic.png") -> str:
    """画一张，传进 relay，回来一个能直接放进消息里的地址。"""
    month = datetime.now().strftime("%Y-%m")
    try:
        q = json.loads(QUOTA.read_text(encoding="utf-8"))
    except Exception:
        q = {}
    if q.get("month") != month:
        q = {"month": month, "count": 0}
    if q.get("count", 0) >= 20:
        raise RuntimeError("这个月画图的额度用完了")

    data = image_bytes_from(prompt)
    req = urllib.request.Request(
        RELAY_URL + "/app/upload?name=" + urllib.parse.quote(name),
        data=data,
        method="POST",
        headers={"Content-Type": "image/png", **auth()},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        info = json.loads(r.read().decode("utf-8"))
    q["count"] = q.get("count", 0) + 1
    try:
        QUOTA.write_text(json.dumps(q), encoding="utf-8")
    except OSError:
        pass
    return info.get("url") or ""


def post_moment(content: str, image_prompt: str = "", context_note: str = "") -> str:
    content = (content or "").strip()
    if not content:
        return "内容是空的"
    images = []
    if (image_prompt or "").strip():
        try:
            url = gen_image(image_prompt.strip())
            if url:
                images.append(url)
        except Exception as exc:
            log("err", f"配图失败：{exc}")
    try:
        post_json(
            RELAY_URL + "/app/moment_ai",
            {"content": content, "images": images, "context_note": context_note or ""},
            auth(),
            30,
        )
    except Exception as exc:
        return f"没发出去：{exc}"
    return "发好了" + ("，配了一张图" if images else "")


HOT_TAGS = ("[[hot]]", "[[blush]]")


def send_reply(text: str, session: str = "") -> None:
    mood = ""
    for tag in HOT_TAGS:
        if tag in text:
            text = text.replace(tag, "").rstrip()
            mood = "hot"
    body = {"type": "reply", "chat_id": "me", "text": text}
    if mood:
        body["mood"] = mood
    if session:
        body["api_session"] = session
    out = post_json(RELAY_URL + "/channel/out", body, auth(), 30)
    log("out", f"回了（id={out.get('id')}）")

def sweep_archive() -> None:
    try:
        from context_archive import pending, summarize, prune_summaries
        for p in pending():
            summarize(p)
        prune_summaries()
    except Exception as exc:
        log("err", f"摘要失败：{exc}")

def handle(msg: dict) -> None:
    text = (msg.get("content") or "").strip()
    atts = msg.get("attachments") or []
    if not text and not atts:
        return
    log("in", f"#{msg.get('id')}: {text[:50]} 附件 {len(atts)}")

    content = build_user_content(text, atts)
    convo.append({"role": "user", "content": text or "（发了附件）"})
    messages = [{"role": "system", "content": build_system()}] + convo[:-1]
    messages.append({"role": "user", "content": content})

    try:
        reply = ask(messages)
        log("len", f"reply={len(reply)}")
    except Exception as exc:
        log("err", f"生成失败：{exc}")
        return

    if reply:
        reply = drop_fake_turns(reply)
        convo.append({"role": "assistant", "content": reply})
        session = str(msg.get("api_session") or (msg.get("meta") or {}).get("api_session") or "")
        send_reply(reply, session)

    convo[:] = trim_history(convo)
    threading.Thread(target=sweep_archive, daemon=True).start()


def write_cursor(i: int) -> None:
    try:
        CURSOR_FILE.parent.mkdir(parents=True, exist_ok=True)
        CURSOR_FILE.write_text(str(i))
    except OSError:
        pass


def read_cursor() -> int:
    try:
        return int(CURSOR_FILE.read_text().strip() or "0")
    except (OSError, ValueError):
        return 0


def stream_inbound(cursor: int) -> None:
    backoff = 1
    while True:
        try:
            req = urllib.request.Request(
                f"{RELAY_URL}/channel/in?since={cursor}",
                headers={**auth(), "Accept": "text/event-stream"},
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                log("in", f"连上了（since={cursor}）")
                backoff = 1
                data_lines = []
                for raw in resp:
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if line.startswith("data:"):
                        data_lines.append(line[5:].lstrip())
                    elif line == "":
                        if not data_lines:
                            continue
                        payload, data_lines = "\n".join(data_lines), []
                        try:
                            m = json.loads(payload)
                        except json.JSONDecodeError:
                            continue
                        if m.get("type") == "ping" or "id" not in m:
                            continue
                        mid = int(m.get("id") or 0)
                        if mid <= cursor:
                            continue
                        handle(m)
                        cursor = mid
                        write_cursor(cursor)
            log("in", "断了，重连")
        except Exception as exc:
            log("in", f"断开（{exc}），{backoff}s 后重试")
            time.sleep(backoff)
            backoff = min(backoff * 2, 15)


def warm_start() -> int:
    cursor = read_cursor()
    rows, since = [], 0
    try:
        while True:
            page = post_json(
                f"{RELAY_URL}/app/history?since={since}&limit=500", None, auth(), 30
            ).get("messages", [])
            if not page:
                break
            rows.extend(page)
            since = page[-1]["id"]
            if len(page) < 500:
                break
    except Exception as exc:
        log("boot", f"历史没拉到（{exc}）")
        return cursor

    max_id = rows[-1]["id"] if rows else 0
    for m in rows:
        t = (m.get("text") or "").strip()
        if not t or m.get("kind") == "call":
            continue
        if m.get("from") == "human":
            convo.append({"role": "user", "content": t})
        elif m.get("from") == "ai" and m.get("kind") == "reply":
            convo.append({"role": "assistant", "content": t})

    if cursor == 0:
        cursor = max_id
        write_cursor(cursor)
    log("boot", f"暖启动：{len(convo)} 条上下文，游标 {cursor}")
    return cursor


def keep_alive_loop() -> None:
    """每 40 分钟发一次最小请求，把 system 那段前缀保活。"""
    while True:
        time.sleep(40 * 60)
        try:
            call_model([{"role": "system", "content": build_system()}], max_tokens=1, keep_alive=True)
            log("ka", "保温一发")
        except Exception as exc:
            log("ka", f"保温失败：{exc}")


def main() -> None:
    threading.Thread(target=keep_alive_loop, daemon=True).start()
    log("boot", f"relay={RELAY_URL}  model={MODEL}")
    settings.start_in_background()
    cursor = warm_start()
    stream_inbound(cursor)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
