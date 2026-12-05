"""HTTP 入口：组装路由、输出层与防护，单端口起服务。

刻意不用 FastAPI：发布沙箱要在远端装依赖，而本项目只有十个 JSON 端点，
标准库足够；少一个安装步骤就少一类上线失败。要换框架，只改本文件，
`api.py` 一行不用动——它的每个函数都是 `(params: dict) -> dict`。

    python server/main.py               # 默认 8000
    python -m server                    # 等价入口
    PORT=3000 python server/main.py

分工：
- `routes.py`  — 路径 → 处理函数，查询串/JSON 体 → 参数
- `webio.py`   — JSON/错误响应、gzip、ETag、静态资源
- `main.py`    — 本文件，只做组装与分发
- `guard.py`   — 并发闸门 32 槽、`/api/place` 每 IP 60 次/分钟
"""

from __future__ import annotations

import os
import pathlib
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import api
import guard
import routes
import webio

MAX_BODY = routes.MAX_BODY  # 兼容 test_api 的引用
PLACE_LIMIT = 60  # 每 IP 每分钟的定位请求数
PLACE_WINDOW = 60.0


class Handler(BaseHTTPRequestHandler):
    server_version = "meal-planner/1.0"
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_OPTIONS(self) -> None:
        """跨域预检。只有 `/api/*` 有语义，静态资源不走 CORS。"""
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith("/api/"):
            return webio.send_fail(self, 404, f"没有这个接口：{path}")
        webio.handle_preflight(self)

    def _dispatch(self, method: str) -> None:
        self._t0 = time.perf_counter()
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        route = routes.ROUTES.get(path)
        if route is None:
            if path.startswith("/api/"):
                return webio.send_fail(self, 404, f"没有这个接口：{path}")
            if method != "GET":
                return webio.send_fail(self, 405, "静态资源只用 GET")
            return webio.send_static(self, path)

        fn, allow = route
        if allow != method:
            return webio.send_fail(self, 405, f"{path} 只接受 {allow}")
        # 定位要出网，是唯一「一次请求换两次外部调用」的端点，单独计数
        if path == "/api/place" and not guard.allow(
            routes.client_ip(self), PLACE_LIMIT, PLACE_WINDOW
        ):
            return webio.send_fail(self, 503, "定位请求太频繁，请一分钟后再试", retry=30)
        # 闸门要在读请求体之前：慢客户端可以长期占着 rfile.read，
        # 32 个槽管不到已经 accept、但还没进闸门的连接。
        if not guard.acquire():
            return webio.send_fail(self, 503, "服务正忙，请稍后重试", retry=5)
        try:
            try:
                params = routes.params_for(self, method, parsed.query)
            except api.ApiError as e:
                return webio.send_fail(self, e.status, e.message)
            self._run(fn, params)
        finally:
            guard.release()

    def _run(self, fn, params: dict) -> None:
        try:
            webio.send_json(self, 200, fn(params))
        except api.ApiError as e:
            webio.send_fail(self, e.status, e.message)
        except KeyError as e:
            webio.send_fail(self, 404, f"查不到对应数据：{e}")
        except (ValueError, SystemExit) as e:
            webio.send_fail(self, 400, str(getattr(e, "code", None) or e))
        except Exception as e:  # noqa: BLE001 — 兜底，避免线程里静默断连
            self.log_error("unhandled: %r", e)
            webio.send_fail(self, 500, f"服务端异常：{e}")

    def log_message(self, fmt: str, *args) -> None:
        t0 = getattr(self, "_t0", None)
        ms = (time.perf_counter() - t0) * 1000 if t0 else 0.0
        sys.stderr.write(f"{self.address_string()} {fmt % args} {ms:.0f}ms\n")


def main() -> None:
    port = int(os.environ.get("PORT") or 8000)
    # 单用户本地应用：默认只绑本机。容器里要对外服务时显式设 HOST=0.0.0.0。
    host = os.environ.get("HOST") or "127.0.0.1"
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    static = str(webio.WEB) if webio.WEB else "未启用（API-only）"
    print(f"meal-planner 已启动 http://{host}:{port}（静态目录 {static}）", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()
