"""HTTP 入口：零依赖路由 + 静态资源。

刻意不用 FastAPI：发布沙箱要在远端装依赖，而本项目只有十来个 JSON 端点，
标准库足够；少一个安装步骤就少一类上线失败。要换 FastAPI 只需把这里的
`ROUTES` 换成装饰器，`api.py` 一行不用改。

    python app/server/app.py            # 默认 8000
    PORT=3000 python app/server/app.py

约束（发布沙箱要求）：监听 `PORT`、绑定 `0.0.0.0`、单端口供前端与接口。
"""

from __future__ import annotations

import gzip
import json
import mimetypes
import os
import pathlib
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WEB = ROOT / "app" / "web"
sys.path.insert(0, str(HERE))

import api  # noqa: E402


def _payload(handler) -> dict:
    length = int(handler.headers.get("Content-Length") or 0)
    if not length:
        return {}
    raw = handler.rfile.read(length)
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise api.ApiError("请求体必须是 UTF-8 编码的 JSON")
    if not isinstance(body, dict):
        raise api.ApiError("请求体必须是 JSON 对象")
    return body


# 路径 → (处理函数, 参数来源)。参数来源取 "query"（GET 查询串）或 "body"（POST JSON）。
ROUTES = {
    "/api/catalog": (lambda p: api.catalog(), "query"),
    "/api/reference": (lambda p: api.reference(), "query"),
    "/api/compose": (api.compose_meal, "body"),
    "/api/query": (api.query_recipes, "body"),
    "/api/basket": (api.basket, "body"),
    "/api/shelf-week": (api.shelf_week, "body"),
    "/api/shelf-split": (api.shelf_split, "body"),
    "/api/local": (api.local_at, "query"),
    "/api/fruit": (api.fruit_week, "query"),
    "/api/fruit-pick": (api.fruit_pick, "query"),
    "/api/price-quote": (api.price_quote, "query"),
    "/api/price-rank": (api.price_rank, "query"),
    "/api/convert": (api.convert, "query"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "meal-planner/1.0"
    protocol_version = "HTTP/1.1"

    # ---------------------------------------------------------------- 输出
    def _body(self, status: int, body: bytes, ctype: str) -> None:
        accepts = (self.headers.get("Accept-Encoding") or "").lower()
        if "gzip" in accepts and len(body) > 1024:
            body = gzip.compress(body, 6)
            gz = True
        else:
            gz = False
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        if ctype.startswith("text/html"):
            self.send_header("Cache-Control", "no-cache")
        elif not ctype.startswith("application/json"):
            self.send_header("Cache-Control", "public, max-age=3600")
        else:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._body(status, body, "application/json; charset=utf-8")

    def _fail(self, status: int, message: str) -> None:
        self._json(status, {"ok": False, "error": message})

    # ---------------------------------------------------------------- 路由
    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            return self._health()
        route = ROUTES.get(path)
        if route:
            fn, source = route
            if source != "query":
                return self._fail(405, f"{path} 只接受 POST")
            params = {
                k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query).items()
            }
            return self._run(fn, params)
        if path.startswith("/api/"):
            return self._fail(404, f"没有这个接口：{path}")
        return self._static(path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        route = ROUTES.get(path)
        if not route:
            if path.startswith("/api/"):
                return self._fail(404, f"没有这个接口：{path}")
            return self._fail(405, "静态资源只用 GET")
        fn, source = route
        if source != "body":
            return self._fail(405, f"{path} 只接受 GET")
        try:
            params = _payload(self)
        except api.ApiError as e:
            return self._fail(e.status, e.message)
        return self._run(fn, params)

    def _run(self, fn, params: dict) -> None:
        try:
            self._json(200, fn(params))
        except api.ApiError as e:
            self._fail(e.status, e.message)
        except KeyError as e:
            self._fail(404, f"查不到对应数据：{e}")
        except (ValueError, SystemExit) as e:
            code = getattr(e, "code", None)
            self._fail(400, str(code or e))
        except Exception as e:  # noqa: BLE001 — 兜底，避免线程里静默断连
            self.log_error("unhandled: %r", e)
            self._fail(500, f"服务端异常：{e}")

    def _health(self) -> None:
        catalog_ok = True
        try:
            n = len(api.query_mod.load("recipes.json")["items"])
        except Exception:  # noqa: BLE001
            catalog_ok, n = False, 0
        self._json(
            200,
            {
                "ok": catalog_ok,
                "service": "meal-planner",
                "recipes": n,
                "python": sys.version.split()[0],
            },
        )

    # ---------------------------------------------------------------- 静态
    def _static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        target = (WEB / path.lstrip("/")).resolve()
        if not str(target).startswith(str(WEB.resolve())) or not target.is_file():
            return self._fail(404, "没有这个文件")
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in (
            "application/javascript",
            "application/json",
        ):
            ctype += "; charset=utf-8"
        self._body(200, target.read_bytes(), ctype)

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))


def main() -> None:
    port = int(os.environ.get("PORT") or 8000)
    host = os.environ.get("HOST") or "0.0.0.0"
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    print(f"meal-planner 已启动 http://{host}:{port}（静态目录 {WEB}）", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()
