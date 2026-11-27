"""把该挡的挡住，然后提交推送。"""
import pathlib
import subprocess

ROOT = pathlib.Path(r"C:\py\Tidal_Echo-main")


def run(*args):
    r = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    print("$", " ".join(args))
    if out:
        print(out)
    print()
    return out


gi = ROOT / ".gitignore"
text = gi.read_text(encoding="utf-8") if gi.exists() else ""

ADD = [
    "extracted/",
    "prompt_items.json",
    "peek_*.py",
    "patch_*.py",
    "check_*.py",
    "extract_docx.py",
    "trim_docx.py",
    "build_prompts.py",
    "git_check.py",
    "tidy_memory.py",
    "check_mem.py",
]

lines = text.splitlines()
missing = [a for a in ADD if a not in lines]
if missing:
    with gi.open("a", encoding="utf-8") as f:
        if text and not text.endswith("\n"):
            f.write("\n")
        f.write("\n# 她自己的东西、一次性脚本\n")
        for m in missing:
            f.write(m + "\n")
    print("· .gitignore 加了", len(missing), "条")
else:
    print("· .gitignore 已经齐了")

run("git", "add", "-u")
run("git", "add", "web/prompts.html")
run("git", "add", ".gitignore")
run("git", "status", "--short")
