"""本地跑 Tidal Echo：一个进程里同时起后端(3011)和前端(8090)。
顺便给 index.html 打一个本地补丁，把 API 地址指到 127.0.0.1:3011。
每 6 小时自己备份一次。
"""
import os
import pathlib
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
WEB = HERE / "web"
BACKEND = HERE / "backend"
ENV = BACKEND / "relay.env"

API = "http://127.0.0.1:3011"
WEB_PORT = 8090
BACKUP_EVERY = 6 * 3600


def load_env() -> None:
    for line in ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.split("#")[0].strip())


def patch_web() -> None:
    if os.environ.get("NO_PATCH_WEB"):
        print("[patch] 跳过本地 API 补丁")
        return
    p = WEB / "index.html"
    s = p.read_text(encoding="utf-8")
    if API in s:
        return
    before = s
    s = s.replace('const API_BASE = "/relay"', f'const API_BASE = "{API}"')
    s = s.replace('const API_BASE="/relay"', f'const API_BASE="{API}"')
    if s == before:
        print("[patch] 没找到 API_BASE，先手看一眼 index.html 开头")
        return
    p.write_text(s, encoding="utf-8")
    print("[patch] API 已指向", API)


def backup_loop() -> None:
    sys.path.insert(0, str(HERE))
    import backup_all

    while True:
        try:
            backup_all.run()
        except Exception as exc:
            print("[backup] 失败:", exc)
        time.sleep(BACKUP_EVERY)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(WEB), **kw)

    def log_message(self, *a):
        pass


def serve_web() -> None:
    ThreadingHTTPServer(("127.0.0.1", WEB_PORT), Handler).serve_forever()


def main() -> None:
    load_env()
    (BACKEND / "uploads").mkdir(exist_ok=True)
    patch_web()

    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))

    threading.Thread(target=serve_web, daemon=True).start()
    threading.Thread(target=backup_loop, daemon=True).start()
    print(f"[web] http://127.0.0.1:{WEB_PORT}/")
    print("[relay] 连接密钥 =", os.environ.get("RELAY_SECRET", "")[:6] + "…")

    import uvicorn
    from app import app

    uvicorn.run(app, host="127.0.0.1", port=3011, log_level="warning")


if __name__ == "__main__":
    main()
