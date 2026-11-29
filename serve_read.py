#!/usr/bin/env python3
"""点读机的地基：PDF、位置、页边。"""
import base64
import http.server
import json
import os
import pathlib
import socketserver
import threading
import urllib.parse
import urllib.request
import uuid

ROOT = pathlib.Path(__file__).resolve().parent
WEB = ROOT / "web"
BOOKS = ROOT / "books"
PORT = 8094
READS = ROOT / "reads.json"
NOTES = ROOT / "notes.json"
PROMPTS = ROOT / "prompt_items.json"
MEM = pathlib.Path(os.environ.get("MEMORY_DIR", str(ROOT / "memory")))


def find_pdf(book: str):
    """书名可能是两层目录里的名字，往里找一层。"""
    name = (book or "").strip()
    if not name:
        return None
    direct = BOOKS / name
    if direct.is_dir():
        for f in sorted(direct.glob("*.pdf")):
            return f
    for d in BOOKS.rglob("*"):
        if d.is_dir() and d.name == name:
            for f in sorted(d.glob("*.pdf")):
                return f
    return None


def all_books() -> list:
    names = []
    if BOOKS.is_dir():
        for d in sorted(BOOKS.rglob("*")):
            if d.is_dir() and any(d.glob("*.pdf")):
                names.append(d.name)
    return names


def load_json(path: pathlib.Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_json(path: pathlib.Path, data: dict) -> None:
    try:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


ENV = ROOT / "examples" / ".env"
CFG = {}
if ENV.exists():
    for line in ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            CFG[k.strip()] = v.split("#")[0].strip()

API_BASE = CFG.get("LLM_API_BASE", "https://api.deepseek.com").rstrip("/")
API_KEY = CFG.get("LLM_API_KEY", "")
MODEL = CFG.get("LLM_MODEL", "deepseek-flash")


def upload_bytes(data: bytes, name: str, mime: str, purpose: str) -> str:
    boundary = "----p" + uuid.uuid4().hex
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\n{purpose}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode("utf-8")
    body = head + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        API_BASE + "/files",
        data=body,
        method="POST",
        headers={
            "Authorization": "Bearer " + API_KEY,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read().decode("utf-8"))["id"]


def render_page_jpeg(pdf_path: pathlib.Path, page_no: int, width: int = 900) -> bytes:
    import fitz

    doc = fitz.open(str(pdf_path))
    page = doc[int(page_no) - 1]
    scale = width / page.rect.width
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
    data = pix.tobytes("jpeg", jpg_quality=80)
    doc.close()
    return data


def ask_model(file_id: str, question: str) -> str:
    blocks = [{"type": "file", "file_id": file_id}]
    if question:
        blocks.append({"type": "text", "text": question})
    else:
        blocks.append({"type": "text", "text": "这一页在讲什么？就着页面上具体的内容说。"})

    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": blocks}],
        "max_tokens": 8192,
    }
    req = urllib.request.Request(
        API_BASE + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + API_KEY},
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        out = json.loads(r.read().decode("utf-8"))
    return (out["choices"][0]["message"].get("content") or "").strip()


def chat_about_page(book: str, page: str, text: str):
    """这一页已经聊过，就纯文字接着聊，快很多。"""
    notes = load_json(NOTES)
    items = ((notes.get(book) or {}).get(page)) or []
    if not items:
        return None

    msgs = [
        {
            "role": "system",
            "content": (
                "你在陪人读一本扫描版的书，第 " + page + " 页。"
                "下面是你和她在这一页的页边对话。接着回答她，别复述、别总结成报告，短句。"
            ),
        }
    ]
    for n in items[-8:]:
        role = "assistant" if n.get("from") == "ai" else "user"
        t = (n.get("text") or "").strip()
        if t:
            msgs.append({"role": role, "content": t})
    msgs.append({"role": "user", "content": text})

    payload = {
        "model": MODEL,
        "messages": msgs,
        "max_tokens": 2048,
        "temperature": 0.8,
    }
    req = urllib.request.Request(
        API_BASE + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + API_KEY},
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        out = json.loads(r.read().decode("utf-8"))
    return (out["choices"][0]["message"].get("content") or "").strip()


def reply_to_note(book: str, page: str, text: str) -> None:
    """她在页边写了话，读这一页回她。"""
    quick = None
    try:
        quick = chat_about_page(book, page, text)
    except Exception:
        quick = None

    if quick:
        notes = load_json(NOTES)
        bucket = notes.setdefault(book, {}).setdefault(page, [])
        bucket.append({"from": "ai", "text": quick, "at": None})
        save_json(NOTES, notes)
        return

    pdf = find_pdf(book)
    if not pdf:
        return
    try:
        data = render_page_jpeg(pdf, page)
        fid = upload_bytes(data, f"page-{page}.jpg", "image/jpeg", "user_data")
        ask = "她在这一页的页边写了一句：" + text + chr(10) + chr(10) + "就着这一页回答她。短，别复述原文。"
        answer = ask_model(fid, ask)
    except Exception:
        return
    if not answer:
        return
    notes = load_json(NOTES)
    bucket = notes.setdefault(book, {}).setdefault(page, [])
    bucket.append({"from": "ai", "text": answer, "at": None})
    save_json(NOTES, notes)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB), **kwargs)

    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ---------- GET ----------
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)

        if u.path == "/api/memory/list":
            files = []
            if MEM.exists():
                for fp in sorted(MEM.rglob("*.md")):
                    files.append({"name": fp.relative_to(MEM).as_posix(), "size": fp.stat().st_size})
            self.send_json(files)
            return

        if u.path == "/api/memory/read":
            name = (q.get("name") or [""])[0]
            try:
                fp = (MEM / name).resolve()
                fp.relative_to(MEM.resolve())
                text = fp.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                text = ""
            raw = text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if u.path == "/api/memory/search":
            key = (q.get("q") or [""])[0].strip()
            hits = []
            if key and MEM.exists():
                for fp in sorted(MEM.rglob("*.md")):
                    try:
                        lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
                    except Exception:
                        continue
                    for i, ln in enumerate(lines, 1):
                        if key in ln:
                            hits.append({"file": fp.relative_to(MEM).as_posix(), "line": i, "text": ln.strip()[:200]})
                            if len(hits) >= 60:
                                break
                    if len(hits) >= 60:
                        break
            self.send_json(hits)
            return

        if u.path == "/api/fav/list":
            data = load_json(ROOT / "favorites.json")
            items = data if isinstance(data, list) else (data.get("items") or [])
            self.send_json(items)
            return

        if u.path == "/api/prompts":
            self.send_json({"items": (load_json(PROMPTS).get("items") or [])})
            return

        if u.path == "/api/books":
            self.send_json({"books": all_books()})
            return

        if u.path == "/api/here":
            self.send_json(load_json(READS))
            return

        if u.path == "/api/notes":
            book = (q.get("book") or [""])[0]
            page = (q.get("page") or [""])[0]
            data = load_json(NOTES)
            items = ((data.get(book) or {}).get(page)) or []
            self.send_json({"notes": items})
            return

        if u.path == "/pdf":
            book = (q.get("book") or [""])[0]
            p = find_pdf(book)
            if not p:
                self.send_error(404, "no pdf")
                return
            data = p.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        return super().do_GET()

    # ---------- POST ----------
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)

        if u.path == "/api/upload-book":
            q = urllib.parse.parse_qs(u.query)
            name = (q.get("name") or [""])[0].strip()
            length = int(self.headers.get("Content-Length") or 0)
            if not name or not length:
                self.send_json({"error": "需要文件名"}, 400)
                return
            if length > 100 * 1024 * 1024:
                self.send_json({"error": "超过 100MB"}, 413)
                return
            safe = pathlib.Path(name).name
            if not safe.lower().endswith(".pdf"):
                safe += ".pdf"
            folder = BOOKS / pathlib.Path(safe).stem
            folder.mkdir(parents=True, exist_ok=True)
            (folder / safe).write_bytes(self.rfile.read(length))
            self.send_json({"ok": True, "book": folder.name})
            return

        if u.path == "/api/prompts":
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                payload = {}
            items = payload.get("items")
            if isinstance(items, list):
                save_json(PROMPTS, {"items": items})
            self.send_json({"ok": True})
            return

        if u.path == "/api/ask-region":
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                payload = {}
            book = str(payload.get("book") or "")
            page = str(payload.get("page") or "1")
            question = (payload.get("question") or "").strip()
            data_url = payload.get("image") or ""
            bbox = payload.get("bbox") or {}

            if "," in data_url:
                data_url = data_url.split(",", 1)[1]
            try:
                blob = base64.b64decode(data_url)
            except Exception:
                self.send_json({"error": "bad image"}, 400)
                return
            if len(blob) > 3 * 1024 * 1024:
                self.send_json({"error": "too big"}, 413)
                return

            tail = f"（第 {page} 页，框选范围 x={bbox.get('x')}, y={bbox.get('y')}, w={bbox.get('w')}, h={bbox.get('h')}）"
            ask = (question or "这一块是什么？说清楚就行。") + tail

            try:
                fid = upload_bytes(blob, f"region-{page}.jpg", "image/jpeg", "user_data")
                answer = ask_model(fid, ask)
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
                return

            if answer:
                notes = load_json(NOTES)
                bucket = notes.setdefault(book, {}).setdefault(page, [])
                bucket.append({"from": "ai", "text": answer, "at": None})
                save_json(NOTES, notes)
            self.send_json({"ok": True, "answer": answer})
            return

        if u.path == "/api/read-page":
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                payload = {}
            book = str(payload.get("book") or "")
            page = str(payload.get("page") or "1")
            question = (payload.get("question") or "").strip()

            pdf = find_pdf(book)
            if not pdf:
                self.send_json({"error": "no pdf"}, 404)
                return
            try:
                data = render_page_jpeg(pdf, page)
                fid = upload_bytes(data, f"page-{page}.jpg", "image/jpeg", "user_data")
                answer = ask_model(fid, question)
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
                return

            if answer:
                notes = load_json(NOTES)
                bucket = notes.setdefault(book, {}).setdefault(page, [])
                bucket.append({"from": "ai", "text": answer, "at": None})
                save_json(NOTES, notes)
            self.send_json({"ok": True, "answer": answer})
            return

        if u.path in ("/api/here", "/api/note"):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                payload = {}

            if u.path == "/api/here":
                book = str(payload.get("book") or "")
                if book:
                    reads = load_json(READS)
                    reads[book] = {
                        "page": payload.get("page"),
                        "total": payload.get("total"),
                        "at": payload.get("at"),
                    }
                    save_json(READS, reads)
                self.send_json({"ok": True})
                return

            book = str(payload.get("book") or "")
            page = str(payload.get("page") or "")
            text = (payload.get("text") or "").strip()
            who = str(payload.get("from") or "林")
            if book and page and text:
                data = load_json(NOTES)
                bucket = data.setdefault(book, {}).setdefault(page, [])
                bucket.append({"from": who, "text": text, "at": payload.get("at")})
                save_json(NOTES, data)
                threading.Thread(
                    target=reply_to_note, args=(book, page, text), daemon=True
                ).start()
            self.send_json({"ok": True})
            return

        self.send_error(404)


if __name__ == "__main__":
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", PORT), Handler) as httpd:
        print(f"http://127.0.0.1:{PORT}")
        httpd.serve_forever()
