# syntax=docker/dockerfile:1

FROM python:3.14-slim

# uv 只负责按 uv.lock 建环境；运行时仍是标准库 http.server。
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 先装依赖，利用层缓存：依赖声明不变时不重复解析
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev

COPY meal-planner ./meal-planner
COPY server ./server
COPY web ./web

# 本地默认 127.0.0.1；容器内要对外服务，显式绑 0.0.0.0
ENV HOST=0.0.0.0 PORT=8000
EXPOSE 8000

CMD ["uv", "run", "--no-sync", "python", "-m", "server"]
