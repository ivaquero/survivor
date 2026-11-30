"""HTTP 入口：零依赖路由 + 静态资源，单端口。

刻意不用 FastAPI：发布沙箱要在远端装依赖，而本项目只有十个 JSON 端点，
标准库足够；少一个安装步骤就少一类上线失败。要换框架，只改这个文件，
`api.py` 一行不用动——它的每个函数都是 `(params: dict) -> dict`。

    python server/main.py               # 默认 8000
    PORT=3000 python server/main.py

约束（发布沙箱要求）：监听 `PORT`、绑定 `0.0.0.0`、单端口供前端与接口。

防护分两层，都在 `guard.py`：并发闸门 32 个槽、`/api/place` 每 IP 60 次/分钟。
它们挡的是误用与轻量滥用，挡不住真正的 DDoS——那要在平台或反代上做。
"""

from __future__ import annotations

import gzip
import json
import mimetypes
import os
import pathlib
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
WEB = ROOT / "web"
sys.path.insert(0, str(HERE))

import api  # scripts/ 已入 sys.path，必须在此导入
import guard

MAX_BODY = 64 * 1024  # 请求体上限；十个端点里最大的 body 也不到 1 KB
PLACE_LIMIT = 60  # 每 IP 每分钟的定位请求数
PLACE_WINDOW = 60.0

# 路径 → (处理函数, 允许的方法)。函数统一收一个 dict：GET 取查询串，POST 取 JSON 体。
ROUTES = {
    "/api/health": (api.health, "GET"),
    "/api/catalog": (api.catalog, "GET"),
    "/api/reference": (api.reference, "GET"),
    "/api/compose": (api.compose_meal, "POST"),
    "/api/basket": (api.basket, "POST"),
    "/api/shelf-week": (api.shelf_week, "POST"),
    "/api/shelf-split": (api.shelf_split, "POST"),
    "/api/place": (api.place, "GET"),
    "/api/fruit": (api.fruit_week, "GET"),
    "/api/convert": (api.convert, "GET"),
}


def _client_ip(handler) -> str:
    """反代后真实 IP 在 XFF 首段；直连时用它自己。取不到就归到同一个桶。"""
    fwd = (handler.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return fwd or handler.client_address[0]


def _payload(handler) -> dict:
    raw = handler.headers.get("Content-Length") or "0"
    try:
        length = int(raw)
    except ValueError:
        raise api.ApiError("Content-Length 不是整数")
    if length <= 0:
        return {}
    if length > MAX_BODY:
        # 先把声明的体读掉（最多两倍上限）：留着未读字节不仅会在 keep-alive 里
        # 被当成下一个请求行，socket 在 Windows 上关闭时还会发 RST，413 送不到。
        # 真读不完才断连——那时响应已经不重要了。
        drained = handler.rfile.read(min(length, MAX_BODY * 2))
        if len(drained) < length:
            handler.close_connection = True
        raise api.ApiError(f"请求体上限 {MAX_BODY // 1024} KB", 413)
    body = handler.rfile.read(length)
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise api.ApiError("请求体必须是 UTF-8 编码的 JSON")
    if not isinstance(data, dict):
        raise api.ApiError("请求体必须是 JSON 对象")
    return data


class Handler(BaseHTTPRequestHandler):
    server_version = "meal-planner/1.0"
    protocol_version = "HTTP/1.1"

    # ---------------------------------------------------------------- 输出
    def _body(self, status: int, body: bytes, ctype: str, etag=None, extra=None) -> None:
        accepts = (self.headers.get("Accept-Encoding") or "").lower()
        gz = "gzip" in accepts and len(body) > 1024
        payload = gzip.compress(body, 6) if gz else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if etag:
            self.send_header("ETag", etag)
        if gz:
            self.send_header("Content-Encoding", "gzip")
        if ctype.startswith("application/json"):
            self.send_header("Cache-Control", "no-store")
        else:
            # 静态资源文件名不带 hash，只能协商缓存：发布后下一次请求就拿到新版，
            # 没改动时回 304 不传实体。Vary 必须有，否则 gzip 与非 gzip 共享同一个
            # 弱 ETag，中间层会缓存错编码。
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Vary", "Accept-Encoding")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status: int, payload: dict, extra=None) -> None:
        self._body(
            status,
            # 兜底：漏过来的非有限值在序列化时报错，而不是写出浏览器解析不了的 JSON。
            json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            "application/json; charset=utf-8",
            extra=extra,
        )

    def _fail(self, status: int, message: str, retry: int | None = None) -> None:
        extra = {"Retry-After": str(retry)} if retry else None
        self._json(status, {"ok": False, "error": message}, extra=extra)

    # ---------------------------------------------------------------- 路由
    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        self._t0 = time.perf_counter()
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        route = ROUTES.get(path)
        if route is None:
            if path.startswith("/api/"):
                return self._fail(404, f"没有这个接口：{path}")
            if method != "GET":
                return self._fail(405, "静态资源只用 GET")
            return self._static(path)

        fn, allow = route
        if allow != method:
            return self._fail(405, f"{path} 只接受 {allow}")
        # 定位要出网，是唯一「一次请求换两次外部调用」的端点，单独计数
        if path == "/api/place" and not guard.allow(_client_ip(self), PLACE_LIMIT, PLACE_WINDOW):
            return self._fail(503, "定位请求太频繁，请一分钟后再试", retry=30)
        # 闸门要在读请求体之前：慢客户端可以长期占着 rfile.read，
        # 32 个槽管不到已经 accept、但还没进闸门的连接。
        if not guard.acquire():
            return self._fail(503, "服务正忙，请稍后重试", retry=5)
        try:
            if method == "GET":
                params = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            else:
                try:
                    params = _payload(self)
                except api.ApiError as e:
                    return self._fail(e.status, e.message)
            self._run(fn, params)
        finally:
            guard.release()

    def _run(self, fn, params: dict) -> None:
        try:
            self._json(200, fn(params))
        except api.ApiError as e:
            self._fail(e.status, e.message)
        except KeyError as e:
            self._fail(404, f"查不到对应数据：{e}")
        except (ValueError, SystemExit) as e:
            self._fail(400, str(getattr(e, "code", None) or e))
        except Exception as e:  # noqa: BLE001 — 兜底，避免线程里静默断连
            self.log_error("unhandled: %r", e)
            self._fail(500, f"服务端异常：{e}")

    # ---------------------------------------------------------------- 静态
    def _static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        target = (WEB / path.lstrip("/")).resolve()
        if not target.is_relative_to(WEB.resolve()) or not target.is_file():
            return self._fail(404, "没有这个文件")
        st = target.stat()
        # 弱 ETag：同一份原字节在 gzip 与非 gzip 下实体不同，强 ETag 会与 Vary 打架
        etag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Vary", "Accept-Encoding")
            self.end_headers()
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in (
            "application/javascript",
            "application/json",
        ):
            ctype += "; charset=utf-8"
        self._body(200, target.read_bytes(), ctype, etag=etag)

    def log_message(self, fmt: str, *args) -> None:
        t0 = getattr(self, "_t0", None)
        ms = (time.perf_counter() - t0) * 1000 if t0 else 0.0
        sys.stderr.write(f"{self.address_string()} {fmt % args} {ms:.0f}ms\n")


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
