# anchor-home

一个人用的聊天小家。界面、记忆、共读，都在自己的电脑上跑，不上云。

## 这是什么

- **界面**：一个安静的聊天页，米白、衬线、夜灯
- **记忆**：几个 markdown 文件，每轮对话前读进去；带 journal，按半月归档
- **共读**：接别人的共读室，能看同一本书、在页边写批注
- **读 PDF**：翻页、记住读到哪、框一块问它、整本读完存成笔记

## 从哪儿来

界面和消息中转基于 [Tidal Echo](https://github.com/anhe2021212-spec/Tidal_Echo)，AGPL-3.0。
本仓库在原作基础上做了这些改动：

- `my_brain.py`：看记忆库、发消息的回路
- `settings.py`：设置页、收藏、模型切换
- `proactive.py`：让它能自己开口
- `serve_read.py` + `web/read.html`：PDF 阅读与框选
- `web/room.html`、`web/shelf.html`、`web/memory.html`、`web/guest.html`、`web/night.css`

原作的 LICENSE 保留在仓库根目录。

## 没有放进去的东西

`.env`、记忆库、书、个人偏好、设定文件——这些都在 `.gitignore` 里，不会上传。

想自己跑，需要提供自己的 `LLM_API_KEY`，参考 `examples/.env.example`。

## 跑起来

```bash
pip install -r examples/requirements.txt
cp examples/.env.example examples/.env    # 填自己的 key
python run_local.py
```

## 许可

基于 Tidal Echo 修改，遵循 AGPL-3.0。
