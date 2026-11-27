#!/usr/bin/env python3
"""临时借用接口 · 英文版。

独立进程、独立上传目录、不读记忆库、不写历史、24 小时后失效。
页面在 web/guest.html，改样式只改那个文件。
"""
import json
import os
import time
import urllib.request
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from openai import OpenAI

ROOT = Path(__file__).resolve().parent
ENV = ROOT / "examples" / ".env"
UP = ROOT / "guest_uploads"
PAGE = (ROOT / "web" / "guest.html").read_text(encoding="utf-8")

if ENV.exists():
    for line in ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.split("#")[0].strip())

API_BASE = os.environ.get("LLM_API_BASE", "https://api.deepseek.com").rstrip("/")
API_KEY = os.environ.get("LLM_API_KEY", "")
MODEL = os.environ.get("GUEST_MODEL", "deepseek-flash")

HOST = os.environ.get("GUEST_HOST", "0.0.0.0")
PORT = int(os.environ.get("GUEST_PORT", "8099"))
HOURS = float(os.environ.get("GUEST_HOURS", "24"))
MAX_MESSAGES = int(os.environ.get("GUEST_MAX_MESSAGES", "70"))

START = time.time()
count = {"n": 0}
history = []

SYSTEM = (
    "You are a friendly, sharp assistant in a private chat on a phone. "
    "Answer in the same language the person writes in. Be brief and natural."
)

client = OpenAI(api_key=API_KEY, base_url=API_BASE)
app = FastAPI(title="guest")


def upload_file(path: Path, purpose: str) -> str:
    boundary = "----guest" + uuid.uuid4().hex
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


def purpose_for(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext in {".pdf", ".doc", ".docx", ".ppt", ".pptx"}:
        return "rich_layout_recognition"
    return "user_data"


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE


@app.post("/upload")
async def upload(req: Request, name: str = "file"):
    data = await req.body()
    if not data:
        return HTMLResponse("empty", status_code=400)
    UP.mkdir(parents=True, exist_ok=True)
    p = UP / (uuid.uuid4().hex + Path(name).suffix)
    p.write_bytes(data)
    try:
        fid = upload_file(p, purpose_for(name))
    except Exception as exc:
        return HTMLResponse(f"upload failed: {exc}", status_code=502)
    return {"file_id": fid}


@app.post("/chat")
async def chat(req: Request):
    if time.time() - START > HOURS * 3600:
        return HTMLResponse("this link has expired", status_code=403)
    if count["n"] >= MAX_MESSAGES:
        return HTMLResponse("message limit reached", status_code=429)

    body = await req.json()
    text = (body.get("message") or "").strip()
    files = body.get("files") or []
    if not text and not files:
        return HTMLResponse("empty", status_code=400)
    count["n"] += 1

    blocks = [{"type": "file", "file_id": f} for f in files]
    if text:
        blocks.append({"type": "text", "text": text})
    user_msg = {"role": "user", "content": blocks if blocks else text}

    msgs = [{"role": "system", "content": SYSTEM}] + history[-20:] + [user_msg]

    def gen():
        think_parts, started, answer = [], False, []
        stream = client.chat.completions.create(
            model=MODEL, messages=msgs, stream=True, temperature=0.8
        )
        for chunk in stream:
            delta = chunk.choices[0].delta
            try:
                raw = delta.model_dump()
            except Exception:
                raw = {}
            rc = raw.get("reasoning_content") or ""
            cc = delta.content or ""
            if rc:
                think_parts.append(rc)
            if cc:
                if not started:
                    started = True
                    yield ("".join(think_parts) + "§§") if think_parts else "§§"
                answer.append(cc)
                yield cc
        if not started and think_parts:
            yield "".join(think_parts) + "§§"

        reply = "".join(answer)
        if text:
            history.append({"role": "user", "content": text})
        if reply:
            history.append({"role": "assistant", "content": reply})

    return StreamingResponse(gen(), media_type="text/plain; charset=utf-8")


if __name__ == "__main__":
    import uvicorn

    print(f"http://{HOST}:{PORT}   valid {HOURS:g}h   model {MODEL}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
