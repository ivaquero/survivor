"""响应基线：对确定性端点抓 golden，重构期间守住行为不变。

    uv run python tests/golden.py --update   # 重新录制（仅在有意改行为时）
    uv run python tests/golden.py            # 校验，pnpm golden

为什么需要它：重构会拆 `main.py`、改路由表、加 CORS 与 API_BASE。`test_api.py`
验证的是「契约与错误路径」，抓不到成功响应的字段级漂移；golden 补这一层，
逐字节比对 15 个代表性响应。

`/api/place` 不纳入：它依赖外部地理与天气服务，响应不确定。月份一律显式传，
否则 `basket` / `fruit` 默认取当前月，跨月就会误报。
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import main  # noqa: E402 — 必须在 sys.path 调整之后

GOLDEN = Path(__file__).resolve().parent / "golden"

# (名字, 方法, 路径, 请求体)。月份显式固定，避免跨月漂移。
CASES = (
    ("health", "GET", "/api/health", None),
    ("catalog", "GET", "/api/catalog", None),
    ("reference", "GET", "/api/reference", None),
    ("compose_default", "POST", "/api/compose", {"proteinMin": 30}),
    ("compose_heavy_protein", "POST", "/api/compose", {"proteinMin": 40}),
    ("compose_semi", "POST", "/api/compose", {"proteinMin": 30, "allowSemi": True}),
    ("basket_summer", "POST", "/api/basket", {"month": 7}),
    ("basket_winter", "POST", "/api/basket", {"month": 1}),
    ("shelf_week", "POST", "/api/shelf-week", {}),
    ("shelf_split", "POST", "/api/shelf-split", {}),
    ("fruit_july", "GET", "/api/fruit?month=7&days=7", None),
    ("fruit_january", "GET", "/api/fruit?month=1&days=5", None),
    ("convert_salt", "GET", "/api/convert?saltG=5", None),
    ("convert_oven", "GET", "/api/convert?celsius=200&fan=0", None),
    ("convert_mixed", "GET", "/api/convert?oilMl=10&kj=1000", None),
)


def normalize(name: str, data):
    """剔除不属于行为的字段。解释器版本只影响部署环境，不影响响应语义。"""
    if name == "health" and isinstance(data, dict):
        data = {k: v for k, v in data.items() if k != "python"}
    return data


class Server:
    def __init__(self) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._log = main.Handler.log_message

    def __enter__(self):
        main.Handler.log_message = lambda *a, **k: None
        self.thread.start()
        return self

    def __exit__(self, *exc):
        main.Handler.log_message = self._log
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def call(self, method: str, path: str, body):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())


def capture() -> int:
    GOLDEN.mkdir(parents=True, exist_ok=True)
    with Server() as srv:
        for name, method, path, body in CASES:
            status, data = srv.call(method, path, body)
            if status != 200:
                print(f"录制失败：{name} 返回 {status}")
                return 1
            payload = normalize(name, data)
            (GOLDEN / f"{name}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            print(f"  recorded {name}")
    print(f"golden 已更新：{len(CASES)} 个响应 → {GOLDEN}")
    return 0


def verify() -> int:
    missing = [n for n, *_ in CASES if not (GOLDEN / f"{n}.json").exists()]
    if missing:
        print(f"缺少 golden 文件：{', '.join(missing)}；先跑 --update")
        return 1
    bad = []
    with Server() as srv:
        for name, method, path, body in CASES:
            status, data = srv.call(method, path, body)
            want = json.loads((GOLDEN / f"{name}.json").read_text(encoding="utf-8"))
            got = normalize(name, data) if status == 200 else {"status": status, **data}
            if got != want:
                bad.append((name, want, got))
    if bad:
        print(f"golden 不一致：{len(CASES)} 个响应中 {len(bad)} 个漂移")
        for name, want, got in bad:
            print(f"  {name}: 期望 {json.dumps(want, ensure_ascii=False)[:220]}")
            print(f"  {' ' * len(name)}  实际 {json.dumps(got, ensure_ascii=False)[:220]}")
        return 1
    print(f"golden OK：{len(CASES)} 个响应与基线逐字段一致")
    return 0


if __name__ == "__main__":
    sys.exit(capture() if "--update" in sys.argv else verify())
