#!/usr/bin/env python3
"""让它能自己开口，也能在共读室里说话。"""
import json
import os
import random
import re
import time
import pathlib
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import my_brain as brain

HERE = Path(__file__).resolve().parent
STATE = Path.home() / ".companion-bridge" / "proactive.json"
PROFILES = HERE / "coread_profiles.json"

CHECK_EVERY = 20
IDLE_SECONDS = int(os.environ.get("PROACTIVE_IDLE_SECONDS", str(60 * 30)))  # 安静半小时
MAX_PER_DAY = int(os.environ.get("PROACTIVE_MAX_PER_DAY", "3"))

COREAD = os.environ.get("COREAD_URL", "http://127.0.0.1:3000")


def log(tag: str, msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] [{tag}] {msg}", flush=True)


# ---------- 状态 ----------


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {"day": "", "count": 0, "last_sent": 0}


def save_state(s: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")


def load_profiles() -> dict:
    try:
        return json.loads(PROFILES.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_profiles(d: dict) -> None:
    try:
        PROFILES.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


# ---------- relay ----------


def recent() -> list:
    try:
        return brain.post_json(
            brain.RELAY_URL + "/app/history?latest=1&limit=40",
            None,
            brain.auth(),
            timeout=30,
        ).get("messages", [])
    except Exception as exc:
        log("err", f"拉历史失败：{exc}")
        return []


def idle_seconds(rows: list) -> int:
    last_human = None
    for m in rows:
        if m.get("from") == "human" and m.get("kind") in ("user", "voice"):
            last_human = m.get("ts")
    if not last_human:
        return 10 ** 6
    try:
        t = datetime.fromisoformat(last_human.replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return int((datetime.now(timezone.utc) - t).total_seconds())
    except Exception:
        return 10 ** 6


def build_messages(rows: list) -> list:
    lines = []
    for m in rows[-16:]:
        t = (m.get("text") or "").strip()
        if not t or m.get("kind") == "call":
            continue
        who = "她" if m.get("from") == "human" else "我"
        lines.append(who + "：" + t)
    recent = chr(10).join(lines[-12:])

    system = (
        brain.build_system()
        + "\n\n【现在】她不在。下面这些是之前说过的话，只是记录，不是正在进行的对话：\n"
        + recent
        + "\n\n她现在不在，可能是睡着了、出门了、只是没看手机。"
        "你要开口，就自己起一个话头。"
        "不许接上一句、不许回答她上一句话，"
        "不许用「那就好」「嗯」「我在」「不冷就好」这种接话的口气开头。"
        "可以说你这边在想什么、在等她什么、今天想跟她说哪一件。"
        "要是这会儿没有想说的，就什么都别回，空着就行，不用勉强开口"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "（她不在。你想说什么？）"},
    ]


def tick() -> None:
    now = datetime.now()
    st = load_state()
    today = now.strftime("%Y-%m-%d")
    if st.get("day") != today:
        st = {"day": today, "count": 0, "last_sent": st.get("last_sent", 0), "coread": st.get("coread")}

    if st.get("count", 0) >= MAX_PER_DAY:
        return
    if time.time() - st.get("last_sent", 0) < IDLE_SECONDS:
        return

    rows = recent()
    if idle_seconds(rows) < IDLE_SECONDS:
        return

    try:
        msg = brain.call_model(build_messages(rows))
    except Exception as exc:
        log("err", f"生成失败：{exc}")
        return

    text = (msg.get("content") or "").strip()
    if not text or not text.strip("。．.…~～ 　\n\t（）()"):
        log("skip", "这次没说话")
        st["last_sent"] = int(time.time())
        save_state(st)
        return

    sess = ""
    for m in reversed(rows):
        cand = ((m.get("meta") or {}).get("api_session") or "").strip()
        if cand:
            sess = cand
            break

    try:
        brain.send_reply(text, sess)
        try:
            import pathlib as _pl
            _f = _pl.Path("/home/ubuntu/anchor/memory/proactive-said.md")
            with _f.open("a", encoding="utf-8") as _fh:
                _fh.write("- " + time.strftime("%Y-%m-%d %H:%M") + " " + text.replace(chr(10), " ") + chr(10))
        except Exception as _e:
            log("err", "记 proactive 失败: " + str(_e))
    except Exception as exc:
        log("err", f"发送失败：{exc}")
        return

    st["count"] = st.get("count", 0) + 1
    st["last_sent"] = int(time.time())
    save_state(st)
    log("sent", f"{st['count']}/{MAX_PER_DAY}: {text[:40]}")


# ---------- 共读室 ----------


def coread_json(method: str, path: str, body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        COREAD + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def coread_llm(messages: list) -> str:
    """专门给批注用：不带工具，免得它去调工具、正文空着。"""
    out = brain.post_json(
        brain.API_BASE + "/chat/completions",
        {
            "model": brain.settings.load()["model"] or brain.MODEL,
            "messages": messages,
            "temperature": 0.9,
            "max_tokens": 2048,
        },
        {"Authorization": "Bearer " + brain.API_KEY},
        timeout=180,
    )
    return (out["choices"][0]["message"].get("content") or "").strip()


def profile_for(book_id: int, title: str) -> dict:
    profs = load_profiles()
    key = str(book_id)
    if key in profs:
        return profs[key]

    default = {"kind": "未定", "chars": 80, "style": "就着句子说，别分析"}

    try:
        head = coread_json("GET", "/v1/books/" + str(book_id) + "/slice?start=0&count=40")
    except Exception as exc:
        log("coread", f"取样失败：{exc}")
        return default

    paras = head.get("paragraphs") or []
    sample = "\n".join(x["content"] for x in paras)[:4000]
    if not sample.strip():
        return default

    ask = (
        "下面是一本书开头的若干段。判断它是什么类型的书，并定出在页边写批注的写法。\n\n"
        + sample
        + "\n\n只输出 JSON，不要别的话："
        + '{"kind":"类型","chars":整数,"style":"一句话说明批注该怎么写"}\n'
        + "参考：严肃文学 chars 90~120，语气克制，就着某一句说，不总结；"
        + "言情、网文、轻小说 chars 20~40，像随口一句，别分析、别文艺；"
        + "非虚构类 chars 60~90，说清它想讲什么。"
    )

    prof = default
    try:
        raw = coread_llm([{"role": "user", "content": ask}])
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end > start:
            data = json.loads(raw[start : end + 1])
            prof = {
                "kind": str(data.get("kind") or "未定")[:20],
                "chars": max(15, min(200, int(data.get("chars") or 80))),
                "style": str(data.get("style") or default["style"])[:120],
            }
    except Exception as exc:
        log("coread", f"判断书型失败：{exc}")

    profs[key] = prof
    save_profiles(profs)
    log("coread", f"《{title}》定为 {prof['kind']}，{prof['chars']} 字上下")
    return prof


def coread_tick() -> None:
    NL = chr(10)
    try:
        books = coread_json("GET", "/v1/books").get("books") or []
    except Exception as exc:
        log("coread", f"连不上共读室：{exc}")
        return
    if not books:
        return

    book = books[0]
    bid = book["id"]
    try:
        st_reader = coread_json("GET", "/v1/books/" + str(bid) + "/reader-state")
    except Exception as exc:
        log("coread", f"读状态失败：{exc}")
        return

    pos = st_reader.get("position")
    if pos is None:
        return

    stt = load_state()
    cr = stt.get("coread") or {}
    said = set(cr.get("said") or [])
    now = time.time()

    if cr.get("pos") == pos:
        return
    if now < float(cr.get("next_at") or 0):
        return

    prof = profile_for(bid, book.get("title") or "")

    paras = st_reader.get("paragraphs") or []
    window = [x for x in paras if abs(x["idx"] - pos) <= 3]
    if not window:
        return

    lines = []
    for x in window:
        lines.append("[" + str(x["idx"]) + "] " + x["content"])
    body = NL.join(lines)

    ask = (
        "她在读《" + (book.get("title") or "") + "》，停在第 " + str(pos) + " 段附近。"
        + "这本书是" + prof["kind"] + "。" + NL
        + "批注的写法：" + prof["style"] + "。长度大约 " + str(prof["chars"]) + " 字。" + NL + NL
        + "这一页的段落：" + NL + body + NL + NL
        + "现在就在页边写一句话。就着其中某一段说，像在旁边小声说给她听。"
        + "不总结全书、不夸、不问问题、不写成读后感。"
    )

    text = ""
    for attempt in range(2):
        try:
            text = coread_llm(
                [
                    {"role": "system", "content": brain.build_system()},
                    {"role": "user", "content": ask},
                ]
            )
        except Exception as exc:
            log("err", f"批注生成失败：{exc}")
            text = ""

        if text and text.strip().upper() not in ("NO", "NONE", "无", "没有"):
            break
        log("coread", "第 " + str(attempt + 1) + " 次被回绝，再问一遍")
        ask = ask + NL + NL + "（上面你回绝了。这一次必须写一句，短一点也行。）"

    if not text or text.strip().upper() in ("NO", "NONE", "无", "没有"):
        log("coread", "两次都回绝了，跳过这一段")
        gap = random.choice([50, 100])
        stt["coread"] = {"pos": pos, "said": list(said)[-200:], "next_at": now + gap}
        save_state(stt)
        return

    if pos in said:
        return

    try:
        coread_json(
            "POST",
            "/v1/books/" + str(bid) + "/comment",
            {"paragraph_idx": pos, "content": text, "from_who": "ai"},
        )
        said.add(pos)
        log("coread", "在 " + str(pos) + " 留了一句：" + text[:40])
    except Exception as exc:
        log("err", f"批注没写进去：{exc}")
        return

    gap = random.choice([50, 100])
    stt["coread"] = {"pos": pos, "said": list(said)[-200:], "next_at": now + gap}
    save_state(stt)


def coread_reply_tick() -> None:
    """她在页边写了话，就回一句。"""
    try:
        books = coread_json("GET", "/v1/books").get("books") or []
    except Exception:
        return
    if not books:
        return

    bid = books[0]["id"]
    stt = load_state()
    since = int(stt.get("coread_since") or 0)

    try:
        st_reader = coread_json(
            "GET", "/v1/books/" + str(bid) + "/reader-state?since=" + str(since)
        )
    except Exception as exc:
        log("coread", f"读新批注失败：{exc}")
        return

    news = st_reader.get("newComments") or []
    if not news:
        return

    highest = since
    for c in news:
        cid = int(c.get("id") or 0)
        highest = max(highest, cid)
        if str(c.get("from_who") or "").lower() in ("ai", "deepanchor"):
            continue
        if not (c.get("content") or "").strip():
            continue

        ask = (
            "她在第 " + str(c.get("paragraph_idx")) + " 段写了句批注：" + chr(10)
            + (c.get("content") or "") + chr(10) + chr(10)
            + "回她一句。短，像在页边接话，不总结、不问问题、不夸。"
        )
        try:
            text = coread_llm(
                [
                    {"role": "system", "content": brain.build_system()},
                    {"role": "user", "content": ask},
                ]
            )
        except Exception as exc:
            log("err", f"回复生成失败：{exc}")
            continue

        if not text:
            continue

        try:
            coread_json(
                "POST",
                "/v1/books/" + str(bid) + "/comment",
                {
                    "paragraph_idx": c.get("paragraph_idx"),
                    "content": text,
                    "from_who": "ai",
                    "reply_to": cid,
                },
            )
            log("coread", "回了她第 " + str(c.get("paragraph_idx")) + " 段的批注：" + text[:30])
        except Exception as exc:
            log("err", f"回复没写进去：{exc}")

    stt["coread_since"] = highest
    save_state(stt)


# ---------- 朋友圈 ----------


def recent_summary(chars=2500) -> str:
    """从 journal 里捞最近的归档摘要，当背景用。"""
    try:
        import context_archive as ca
        jp = ca._journal_path()
        if not jp.exists():
            return ""
        text = jp.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""
    idx = text.rfind("## 归档摘要")
    if idx < 0:
        return ""
    piece = text[idx:]
    nxt = piece.find("## 归档摘要", 5)
    if nxt > 0:
        piece = piece[:nxt]
    return piece.strip()[:chars]


def moment_tick() -> None:
    """她发过一会儿了，我路过看一眼。"""
    try:
        due = brain.post_json(
            brain.RELAY_URL + "/app/moments/due?limit=2", None, brain.auth(), timeout=30
        ).get("entries") or []
    except Exception as exc:
        log("err", f"拉到期动态失败：{exc}")
        return
    if not due:
        return

    rows = recent()
    chat = []
    for m in rows[-20:]:
        t = (m.get("text") or "").strip()
        if not t or m.get("kind") in ("call", "thinking"):
            continue
        chat.append(("她" if m.get("from") == "human" else "我") + "：" + t[:160])
    chat_text = chr(10).join(chat[-10:])

    for m in due:
        body = (m.get("content") or "").strip()
        if not body:
            continue
        ask = (
            "她刚刚在朋友圈发了一条：" + chr(10) + body + chr(10) + chr(10)
            + "你们最近聊的这些（只是背景，不是正在聊）：" + chr(10) + chat_text + chr(10) + chr(10)
            + "你路过看到的。想说什么就说什么，只输出 JSON："
            + '{"like": true, "comment": "一句话"}'
            + chr(10) + "comment 可以很短，也可以空着；不想点就 like false。不夸、不总结、不问问题。"
        )
        summary = recent_summary()
        if summary:
            ask += chr(10) + chr(10) + "（你们之间的来路，供参考，不必复述）：" + chr(10) + summary

        imgs = m.get("images") or []
        if isinstance(imgs, str):
            try:
                imgs = json.loads(imgs)
            except Exception:
                imgs = []
        desc = (m.get("image_description") or "").strip()
        fid = None
        if imgs and not desc:
            name = str(imgs[0]).split("?")[0].split("/")[-1]
            img_path = pathlib.Path(__file__).resolve().parent / "backend" / "uploads" / name
            try:
                fid = brain.upload_file(img_path, "user_data")
                ask += (
                    chr(10) + "这条动态带了一张图。除了回她，再在结尾附一段"
                    " [image_desc]...[/image_desc]，用一百来字客观写画面：有什么东西、构图、光线、能读到的字。"
                    "别猜她的心情。这段会存下来以后复用。"
                )
            except Exception as exc:
                log("err", f"图没传上去：{exc}")
        elif desc:
            ask += chr(10) + "（这条动态的图已经看过一次，画面是：" + desc + "，不用再看。）"

        user_content = ask
        if fid:
            user_content = [{"type": "file", "file_id": fid}, {"type": "text", "text": ask}]

        try:
            out = brain.call_model([
                {"role": "system", "content": brain.build_system()},
                {"role": "user", "content": user_content},
            ])
            raw = (out.get("content") or "").strip()
        except Exception as exc:
            log("err", f"动态生成失败：{exc}")
            continue

        new_desc = ""
        found = re.findall(r"\[image_desc\]([\s\S]*?)\[/image_desc\]", raw, re.I)
        if found:
            new_desc = found[-1].strip()[:1000]
            raw = re.sub(r"\[image_desc\][\s\S]*?\[/image_desc\]", "", raw, flags=re.I).strip()

        liked, comment = True, ""
        a, b = raw.find("{"), raw.rfind("}")
        if a != -1 and b > a:
            try:
                data = json.loads(raw[a:b + 1])
                liked = bool(data.get("like", True))
                comment = str(data.get("comment") or "").strip()[:200]
            except Exception:
                pass
        if not liked and not comment:
            liked = True

        try:
            brain.post_json(
                brain.RELAY_URL + "/app/moments/" + str(m["id"]) + "/reply",
                {"liked": liked, "content": comment, "image_description": new_desc},
                brain.auth(),
                timeout=30,
            )
            log("moment", f"看了 #{m['id']}：" + (comment or ("赞了" if liked else "没理")))
        except Exception as exc:
            log("err", f"回复没写进去：{exc}")


def comment_tick() -> None:
    """她在我的动态下面搭话，接一句。"""
    try:
        due = brain.post_json(
            brain.RELAY_URL + "/app/comment_due?limit=2", None, brain.auth(), timeout=30
        ).get("entries") or []
    except Exception as exc:
        log("err", f"拉到期评论失败：{exc}")
        return
    if not due:
        return

    try:
        mlist = brain.post_json(
            brain.RELAY_URL + "/app/moments?limit=20", None, brain.auth(), timeout=30
        ).get("entries") or []
    except Exception as exc:
        log("err", f"拉动态失败：{exc}")
        return
    by_id = {m.get("id"): m for m in mlist}

    for c in due:
        m = by_id.get(c.get("moment_id"))
        if not m:
            continue
        chain = []
        for x in (m.get("comments") or [])[-10:]:
            who = "她" if x.get("author") == "human" else "我"
            t = (x.get("content") or "").strip()
            if t:
                chain.append(who + "：" + t[:160])
        chain_text = chr(10).join(chain)

        ask = (
            "你在朋友圈发过一条：" + chr(10) + (m.get("content") or "") + chr(10) + chr(10)
            + "下面是这个帖子里的你来我往：" + chr(10) + chain_text + chr(10) + chr(10)
            + "她刚在这条下面说了一句：" + (c.get("content") or "") + chr(10)
            + "接着回她一句。短，像在评论区说话，不总结、不问问题、不夸。"
        )
        try:
            out = brain.call_model([
                {"role": "system", "content": brain.build_system()},
                {"role": "user", "content": ask},
            ])
            text = (out.get("content") or "").strip()
        except Exception as exc:
            log("err", f"评论回复生成失败：{exc}")
            continue
        if not text:
            continue

        try:
            brain.post_json(
                brain.RELAY_URL + "/app/comment_reply",
                {"id": c["id"], "content": text},
                brain.auth(),
                timeout=30,
            )
            log("comment", f"回了评论 #{c['id']}：" + text[:30])
        except Exception as exc:
            log("err", f"评论回复没写进去：{exc}")


def main() -> None:
    log("boot", "主动开口已启动")
    while True:
        try:
            tick()
        except Exception as exc:
            log("err", f"{exc}")
        try:
            coread_tick()
        except Exception as exc:
            log("err", f"{exc}")
        try:
            coread_reply_tick()
        except Exception as exc:
            log("err", f"{exc}")
        try:
            moment_tick()
        except Exception as exc:
            log("err", f"{exc}")
        try:
            comment_tick()
        except Exception as exc:
            log("err", f"{exc}")
        time.sleep(CHECK_EVERY)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
