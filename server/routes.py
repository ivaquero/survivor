"""路由表与请求解析：路径 → (处理函数, 方法)，查询串或 JSON 体 → 参数字典。

路由是纯数据，新增端点只改 `ROUTES` 与 `api.py`，`main.py` 不感知具体接口。
请求体上限与 JSON 解析也在这里，因为它们是「把请求变成参数」的一部分。
"""

from __future__ import annotations

import json
import urllib.parse

import api

MAX_BODY = 64 * 1024  # 请求体上限；十个端点里最大的 body 也不到 1 KB

# 路径 → (处理函数, 允许的方法)。函数统一收一个 dict：GET 取查询串，POST 取 JSON 体。
ROUTES = {
    "/api/health": (api.health, "GET"),
    "/api/catalog": (api.catalog, "GET"),
    "/api/query": (api.query_recipes, "GET"),
    "/api/reference": (api.reference, "GET"),
    "/api/compose": (api.compose_meal, "POST"),
    "/api/basket": (api.basket, "POST"),
    "/api/shelf-week": (api.shelf_week, "POST"),
    "/api/shelf-split": (api.shelf_split, "POST"),
    "/api/place": (api.place, "GET"),
    "/api/fruit": (api.fruit_week, "GET"),
    "/api/convert": (api.convert, "GET"),
}


def client_ip(handler) -> str:
    """反代后真实 IP 在 XFF 首段；直连时用它自己。取不到就归到同一个桶。"""
    fwd = (handler.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return fwd or handler.client_address[0]


def read_payload(handler) -> dict:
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


def params_for(handler, method: str, query: str) -> dict:
    """GET 取查询串（同名取最后一个），POST 读 JSON 体。"""
    if method == "GET":
        return {k: v[-1] for k, v in urllib.parse.parse_qs(query).items()}
    return read_payload(handler)
