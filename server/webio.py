"""HTTP 输出层：JSON 与错误响应、gzip、弱 ETag、静态资源与 304。

只依赖标准库，不碰路由表与业务规则。`main.Handler` 调这里的函数写响应；
`test_api.py` 对静态缓存、越界与错误形状有断言，改这里必须跑 `pnpm test`。

刻意不叫 `http.py`：`server/` 在 `sys.path` 首位，同名模块会遮蔽标准库 `http`，
`from http.server import ...` 就会导入自己。
"""

from __future__ import annotations

import gzip
import json
import mimetypes
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def send_body(handler, status: int, body: bytes, ctype: str, etag=None, extra=None) -> None:
    accepts = (handler.headers.get("Accept-Encoding") or "").lower()
    gz = "gzip" in accepts and len(body) > 1024
    payload = gzip.compress(body, 6) if gz else body
    handler.send_response(status)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(payload)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    if etag:
        handler.send_header("ETag", etag)
    if gz:
        handler.send_header("Content-Encoding", "gzip")
    if ctype.startswith("application/json"):
        handler.send_header("Cache-Control", "no-store")
    else:
        # 静态资源文件名不带 hash，只能协商缓存：发布后下一次请求就拿到新版，
        # 没改动时回 304 不传实体。Vary 必须有，否则 gzip 与非 gzip 共享同一个
        # 弱 ETag，中间层会缓存错编码。
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Vary", "Accept-Encoding")
    for k, v in (extra or {}).items():
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(payload)


def send_json(handler, status: int, payload: dict, extra=None) -> None:
    send_body(
        handler,
        status,
        # 兜底：漏过来的非有限值在序列化时报错，而不是写出浏览器解析不了的 JSON。
        json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
        "application/json; charset=utf-8",
        extra=extra,
    )


def send_fail(handler, status: int, message: str, retry: int | None = None) -> None:
    extra = {"Retry-After": str(retry)} if retry else None
    send_json(handler, status, {"ok": False, "error": message}, extra=extra)


def send_static(handler, path: str) -> None:
    if path in ("", "/"):
        path = "/index.html"
    target = (WEB / path.lstrip("/")).resolve()
    if not target.is_relative_to(WEB.resolve()) or not target.is_file():
        return send_fail(handler, 404, "没有这个文件")
    st = target.stat()
    # 弱 ETag：同一份原字节在 gzip 与非 gzip 下实体不同，强 ETag 会与 Vary 打架
    etag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}"'
    if handler.headers.get("If-None-Match") == etag:
        handler.send_response(304)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Vary", "Accept-Encoding")
        handler.end_headers()
        return
    ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
        ctype += "; charset=utf-8"
    send_body(handler, 200, target.read_bytes(), ctype, etag=etag)
