#!/bin/sh
# 启动诺基亚助手（默认 8000 端口，可用 PORT 环境变量覆盖）
# 依赖由 uv 管理：没有 .venv 或 requirements.txt 较新时自动同步
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ] || [ requirements.txt -nt .venv/pyvenv.cfg ]; then
    uv venv .venv >/dev/null 2>&1 || python3 -m venv .venv
    uv pip install --python .venv/bin/python -r requirements.txt \
        >/dev/null 2>&1 \
        || .venv/bin/pip install -r requirements.txt
fi
exec .venv/bin/python app.py
