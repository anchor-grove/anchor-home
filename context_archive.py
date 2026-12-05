#!/usr/bin/env python3
"""上下文归档：切窗口之前，把要丢掉的那段压成摘要写进 journal，原文用完就删。

  archive(msgs)        先落盘成 jsonl。不花钱、不等模型，切之前随手存
  summarize(path)      调一次模型压成三百字，写进当天的 journal，然后删掉原文

为什么分开：摘要要等模型十几秒，同步做的话你每说完一句话就得多等一轮。

原文不是资产，只是脚手架。摘要写成功（>=100 字）才删；写失败或太短，原文留着下次重来。
想留原文做备份，把 KEEP_RAW 改成 True。
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARCHIVE_DIR = ROOT / "_历史" / "上下文归档"
MEM = Path(os.environ.get("MEMORY_DIR", r"C:\Users\Yilin Guo\Desktop\Deep_Anchor_Memory"))

API_BASE = os.environ.get("LLM_API_BASE", "https://api.deepseek.com").rstrip("/")
API_KEY = os.environ.get("LLM_API_KEY", "")
MODEL = os.environ.get("LLM_MODEL", "deepseek-flash")

CHUNK = 200          # 一个归档文件最多放多少条消息
MIN_SUMMARY = 100    # 摘要少于这个字数，算失败，不删原文
KEEP_RAW = False     # True 就留着原文


def journal_name() -> str:
    now = datetime.now()
    half = "a" if now.day <= 15 else "b"
    return f"journal-{now.strftime('%Y-%m')}{half}.md"


def _journal_path() -> Path:
    p = MEM / journal_name()
    if p.exists():
        return p
    return MEM / f"journal-{datetime.now().strftime('%Y-%m')}.md"


def archive(msgs: list, tag: str = "") -> list[Path]:
    """把要被切掉的对话按 CHUNK 条一段落盘。只认 role/content。"""
    if not msgs:
        return []
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out = []
    for i in range(0, len(msgs), CHUNK):
        part = msgs[i : i + CHUNK]
        name = f"{stamp}-{i // CHUNK + 1:02d}{('-' + tag) if tag else ''}.jsonl"
        p = ARCHIVE_DIR / name
        with p.open("w", encoding="utf-8") as f:
            for m in part:
                if (m.get("role") or "user") not in ("user", "assistant"):
                    continue
                content = m.get("content")
                if isinstance(content, list):
                    content = "\n".join(
                        b.get("text", "") if isinstance(b, dict) else str(b) for b in content
                    )
                f.write(
                    json.dumps(
                        {"role": m.get("role") or "user", "content": content or ""},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        out.append(p)
    return out


def _post(body: dict, timeout: int = 300) -> dict:
    req = urllib.request.Request(
        API_BASE + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


SUMMARY_SYSTEM = """你在给一个人整理她和他之间的旧对话，写给下一个接手的人看。

只写这几类：
- 做出的决定、答应过的事
- 她纠正过他的地方，原话用引号
- 情绪最重的几个节点，说清当时在争什么
- 她提过的具体事：吃了什么、几点、谁说了什么

[原话锚点] 每一类里，至少留一两句两个人的原话，用引号，逐字，不许改写。
原话比结论值钱：下一个接手的人靠它认出语气，不靠总结。

不要写的：
- 「她感到焦虑」这种心理定性
- 建议、评价、教训
- 圆场的话

五百字以内，分段，不用小标题。宁可少写，不要注水。
"""


def summarize(path: Path, max_chars: int = 60000) -> str:
    """压成摘要写进 journal；够长就把原文删掉。返回摘要正文。"""
    lines = path.read_text(encoding="utf-8").splitlines()
    text, total = [], 0
    for line in lines:
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        c = (m.get("content") or "").strip()
        if not c:
            continue
        piece = ("她：" if m.get("role") == "user" else "他：") + c
        total += len(piece)
        if total > max_chars:
            break
        text.append(piece)

    if not text:
        return ""

    out = _post(
        {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": SUMMARY_SYSTEM},
                {"role": "user", "content": "\n\n".join(text)},
            ],
            "temperature": 0.3,
        }
    )
    body = (out["choices"][0]["message"].get("content") or "").strip()
    if len(body) < MIN_SUMMARY:
        return body

    head = (
        f"\n\n## 归档摘要 · {path.stem}\n\n"
        f"> 从 {len(text)} 条旧消息里压出来的\n\n"
        f"{body}\n"
    )
    with _journal_path().open("a", encoding="utf-8") as f:
        f.write(head)

    if not KEEP_RAW:
        try:
            path.unlink()
        except OSError:
            pass
    return body


import re as _re

KEEP_DAYS = 30
ANCHOR_WORDS = ("吵架", "表白", "爱你", "答应", "约定", "规矩", "生病", "第一次")

_SUM_RE = _re.compile(r"\n+## 归档摘要 · (\d{8})-\S*?.*?(?=\n+## |\Z)", _re.S)


def prune_summaries(keep_days: int = KEEP_DAYS) -> int:
    """删超过 keep_days 的归档摘要。摘要里有引号（原话）的整段留着。"""
    n = 0
    today = datetime.now().date()
    for jp in MEM.glob("journal-*.md"):
        try:
            text = jp.read_text(encoding="utf-8")
        except OSError:
            continue

        def _sub(m):
            nonlocal n
            body = m.group(0)
            try:
                day = datetime.strptime(m.group(1), "%Y%m%d").date()
            except ValueError:
                return body
            if (today - day).days <= keep_days:
                return body
            if any(ch in body for ch in "\"“”「」"):
                return body
            if any(w in body for w in ANCHOR_WORDS):
                return body
            n += 1
            return ""

        new = _SUM_RE.sub(_sub, text)
        if new != text:
            jp.write_text(new.rstrip() + "\n", encoding="utf-8")
    return n


def pending() -> list[Path]:
    if not ARCHIVE_DIR.exists():
        return []
    jp = _journal_path()
    done = jp.read_text(encoding="utf-8") if jp.exists() else ""
    return [p for p in sorted(ARCHIVE_DIR.glob("*.jsonl")) if p.stem not in done]


if __name__ == "__main__":
    todo = pending()
    if not todo:
        print("没有待摘要的归档")
    for p in todo:
        s = summarize(p)
        print(f"{p.name} -> {len(s)} 字")
