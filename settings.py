"""开关 + 模型名 + 记忆库 + 收藏。

settings.json 存开关和模型；favorites.json 存收藏。
my_brain 每次说话前读一遍。
"""
import json
import pathlib
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
FILE = HERE / "settings.json"
FAV = HERE / "favorites.json"
MEM = pathlib.Path(r"C:\Users\Yilin Guo\Desktop\Deep_Anchor_Memory")

DEFAULTS = {"vision": True, "files": True, "search": False, "thinking": True}
DEFAULT_MODEL = "deepseek-flash"
PORT = 8092


def _raw() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def load() -> dict:
    raw = _raw()
    out = {k: bool(raw.get(k, v)) for k, v in DEFAULTS.items()}
    out["model"] = str(raw.get("model") or DEFAULT_MODEL)
    return out


def save(d: dict) -> None:
    cur = load()
    for k, v in DEFAULTS.items():
        cur[k] = bool(d.get(k, DEFAULTS[k]))
    FILE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")


def save_model(name: str) -> None:
    cur = load()
    cur["model"] = name or DEFAULT_MODEL
    FILE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")


def fav_load() -> list:
    try:
        data = json.loads(FAV.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def fav_save(items: list) -> None:
    FAV.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


PAGE = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>开关</title>
<style>
body{margin:0;background:#111;color:#eee;font:16px/1.8 -apple-system,"Segoe UI",sans-serif}
main{max-width:460px;margin:0 auto;padding:40px 20px}
h1{font-size:18px;font-weight:600;margin:0 0 6px}
p.sub{color:#777;font-size:13px;margin:0 0 24px}
label{display:flex;align-items:center;gap:12px;padding:14px 0;border-bottom:1px solid #222}
input{width:20px;height:20px;accent-color:#7ec8a6;flex:none}
small{display:block;color:#888;font-size:13px;margin-top:2px}
button{margin-top:28px;width:100%;height:46px;background:#7ec8a6;border:0;border-radius:8px;
  color:#111;font:inherit;font-weight:600}
</style></head><body><main>
<h1>开关</h1>
<p class="sub">现在用的是 __MODEL__</p>
<form method="post" action="/save">
  <label><input type="checkbox" name="thinking" __T__><span>思考过程<small>关着就只有回答</small></span></label>
  <label><input type="checkbox" name="vision" __V__><span>识图<small>你发图，我看得见</small></span></label>
  <label><input type="checkbox" name="files" __F__><span>读文件<small>PDF、Word 这类</small></span></label>
  <label><input type="checkbox" name="search" __S__><span>搜索<small>关着的时候我不上网</small></span></label>
  <button>存</button>
</form>
</main></body></html>
"""


def _page() -> str:
    s = load()
    page = PAGE.replace("__MODEL__", s["model"])
    for key, token in (("thinking", "__T__"), ("vision", "__V__"), ("files", "__F__"), ("search", "__S__")):
        page = page.replace(token, "checked" if s[key] else "")
    return page


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: str, code: int = 200, ctype: str = "text/html; charset=utf-8") -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self) -> None:
        self._send("", 204)

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(path.query)
        p = path.path

        if p.startswith("/state"):
            self._send(json.dumps(load(), ensure_ascii=False), ctype="application/json")
            return

        if p.startswith("/fav/list"):
            self._send(json.dumps(fav_load(), ensure_ascii=False), ctype="application/json")
            return

        if p.startswith("/memory/list"):
            files = []
            if MEM.exists():
                for f in sorted(MEM.glob("*.md")):
                    files.append({"name": f.name, "size": f.stat().st_size})
            self._send(json.dumps(files, ensure_ascii=False), ctype="application/json")
            return

        if p.startswith("/memory/read"):
            name = (q.get("name") or [""])[0]
            fp = (MEM / name).resolve()
            if MEM.resolve() not in fp.parents or not fp.is_file():
                self._send("not found", 404)
                return
            self._send(fp.read_text(encoding="utf-8"), ctype="text/plain; charset=utf-8")
            return

        if p.startswith("/memory/search"):
            key = (q.get("q") or [""])[0].strip()
            hits = []
            if key and MEM.exists():
                for f in sorted(MEM.glob("*.md")):
                    for i, line in enumerate(f.read_text(encoding="utf-8").splitlines()):
                        if key in line:
                            hits.append({"file": f.name, "line": i + 1, "text": line.strip()[:200]})
                            if len(hits) >= 60:
                                break
                    if len(hits) >= 60:
                        break
            self._send(json.dumps(hits, ensure_ascii=False), ctype="application/json")
            return

        self._send(_page())

    def do_POST(self) -> None:
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8")
        path = urllib.parse.urlparse(self.path).path

        if path.startswith("/fav/del"):
            try:
                d = json.loads(raw or "{}")
            except json.JSONDecodeError:
                d = {}
            items = [x for x in fav_load() if str(x.get("id")) != str(d.get("id"))]
            fav_save(items)
            self._send(json.dumps({"ok": True, "count": len(items)}), ctype="application/json")
            return

        if path.startswith("/fav"):
            try:
                d = json.loads(raw or "{}")
            except json.JSONDecodeError:
                d = {}
            text = (d.get("text") or "").strip()
            if not text:
                self._send("empty", 400)
                return
            items = fav_load()
            items.insert(0, {
                "id": str(d.get("id") or int(time.time() * 1000)),
                "text": text,
                "from": d.get("from") or "ai",
                "ts": d.get("ts") or "",
            })
            fav_save(items[:500])
            self._send(json.dumps({"ok": True, "count": len(items[:500])}), ctype="application/json")
            return

        if path.startswith("/toggle"):
            try:
                d = json.loads(raw or "{}")
            except json.JSONDecodeError:
                d = {}
            cur = load()
            k = str(d.get("key") or "")
            if k in DEFAULTS:
                cur[k] = bool(d.get("value"))
                save(cur)
            self._send(json.dumps(load(), ensure_ascii=False), ctype="application/json")
            return

        if path.startswith("/model"):
            try:
                name = (json.loads(raw or "{}").get("model") or "").strip()
            except json.JSONDecodeError:
                name = ""
            save_model(name)
            self._send(json.dumps({"ok": True, "model": load()["model"]}), ctype="application/json")
            return

        form = urllib.parse.parse_qs(raw)
        save({k: (k in form) for k in DEFAULTS})
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()

    def log_message(self, *a):
        pass


def serve() -> None:
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


def start_in_background() -> None:
    threading.Thread(target=serve, daemon=True).start()
    print(f"[settings] http://127.0.0.1:{PORT}/")


if __name__ == "__main__":
    serve()
