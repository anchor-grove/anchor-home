#!/usr/bin/env python3
"""DeepSeek 官方 Search / Fetch 的 MCP 包装。"""
import os, json, pathlib, urllib.request
from mcp.server.mcpserver import MCPServer


def load_env():
    p = pathlib.Path(__file__).resolve().parent / "examples" / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()

KEY = (os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("LLM_API_KEY")
       or os.environ.get("API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()


def post(path, payload):
    req = urllib.request.Request(
        "https://api.deepseek.com" + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


mcp = MCPServer("deepseek-web")


@mcp.tool()
def web_search(query: str, count: int = 5, ori_question: str = "", need_content: bool = False) -> str:
    """联网搜索网页，返回标题、链接、摘要。query 支持 site: lang: after: 之类语法。"""
    if not KEY:
        return "搜索不可用：服务器上没找到 DeepSeek API Key"
    body = {"query": query[:128], "count": max(1, min(50, count)), "need_content": need_content}
    if ori_question:
        body["ori_question"] = ori_question[:128]
    try:
        data = post("/v1/tools/search", body)
    except Exception as e:
        return "搜索失败：" + str(e)
    results = data.get("results") or []
    if not results:
        return "没搜到结果"
    out = []
    for i, r in enumerate(results, 1):
        out.append("%d. %s\n   %s\n   %s" % (
            i, r.get("title") or "", r.get("url") or "",
            (r.get("summary") or r.get("snippet") or "").replace("\n", " ")))
        if need_content and r.get("content"):
            out.append("   正文：" + r["content"][:1500])
    return "\n\n".join(out)


@mcp.tool()
def web_fetch(url: str) -> str:
    """抓单个网页，返回 Markdown 正文。"""
    if not KEY:
        return "抓取不可用：服务器上没找到 DeepSeek API Key"
    try:
        data = post("/v1/tools/fetch", {"url": url})
    except Exception as e:
        return "抓取失败：" + str(e)
    return (data.get("title") or url) + "\n\n" + (data.get("content") or "")[:8000]


if __name__ == "__main__":
    mcp.run()
