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
import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_WEB = ROOT / "web"


def _web_root_from_env():
    """未设 `WEB_ROOT`：用默认 web/；设为空串：API-only；设为路径：用该目录。"""
    raw = os.environ.get("WEB_ROOT")
    if raw is None:
        return DEFAULT_WEB
    raw = raw.strip()
    return pathlib.Path(raw).resolve() if raw else None


WEB = _web_root_from_env()


def set_web_root(value) -> None:
    """改静态根，供测试与嵌入式启动用；None 表示 API-only。"""
    global WEB
    WEB = pathlib.Path(value).resolve() if value else None


def allowed_origins() -> set[str]:
    """`ALLOW_ORIGINS` 逗号白名单。为空表示不跨域，不发任何 CORS 头。"""
    raw = os.environ.get("ALLOW_ORIGINS") or ""
    return {o.strip().rstrip("/") for o in raw.split(",") if o.strip()}


def cors_headers(handler) -> dict[str, str]:
    """命中白名单才回声；不用 `*`，避免以后加凭证时被迫改成 `*` + credentials。"""
    origin = (handler.headers.get("Origin") or "").strip().rstrip("/")
    if not origin or origin not in allowed_origins():
        return {}
    return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}


def handle_preflight(handler) -> None:
    """OPTIONS：命中白名单才发 CORS 头；未命中回 204 且不发头，由浏览器拦。"""
    cors = cors_headers(handler)
    handler.send_response(204)
    for k, v in cors.items():
        handler.send_header(k, v)
    if cors:
        handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        handler.send_header("Access-Control-Allow-Headers", "Content-Type")
        handler.send_header("Access-Control-Max-Age", "600")
    handler.send_header("Content-Length", "0")
    handler.end_headers()


def send_body(handler, status: int, body: bytes, ctype: str, etag=None, extra=None) -> None:
    hdrs = dict(extra or {})
    hdrs.update(cors_headers(handler))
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
    for k, v in hdrs.items():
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
    if WEB is None:
        return send_fail(handler, 404, "静态资源未启用（API-only 模式）")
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
