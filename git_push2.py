"""提交一键到顶/到底。"""
import subprocess

ROOT = r"C:\py\Tidal_Echo-main"
MSG = """聊天页加一键到顶/到底

滚动时在右边中间浮出两个小圆钮，停手一秒多自己淡掉。
到顶时 ↑ 变淡点不动，到底时 ↓ 变淡。
"""


def run(*args):
    r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    print("$", " ".join(args[:2]))
    if out:
        print(out)
    print()


run("git", "add", "web/index.html")
run("git", "commit", "-m", MSG)
run("git", "push")
