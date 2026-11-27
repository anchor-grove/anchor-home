"""提交并推。"""
import subprocess

ROOT = r"C:\py\Tidal_Echo-main"
MSG = """提示词页、删会话、本机免密

- web/prompts.html：提示词与世界书分两页，能新建、改、删，带夜灯
- serve_read：/api/prompts 的读写
- my_brain：常驻条目拼进 system，按优先级排
- relay：删消息、清空会话、删会话三个口
- relay：RELAY_NO_AUTH=1 时本机不校验密钥
- 设置页里那块「人格设定」换成「提示词」入口
- 夜间用 cookie 同步，跨端口也能读
"""


def run(*args):
    r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    print("$", " ".join(args[:3]))
    if out:
        print(out)
    print()


run("git", "add", "git_stage.py")
run("git", "commit", "-m", MSG)
run("git", "push")
