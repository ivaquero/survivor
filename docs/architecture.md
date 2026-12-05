# 架构

## 定位

本地单机 Web 应用：单人使用，无登录、无数据库、无前端构建。
前后端在代码与部署上分离——前端只通过 HTTP API 取数，后端不假设自己要托管前端；
默认同源单进程，也可以把 `web/` 独立托管、后端只开 API。

## 目录与职责

| 路径                                | 职责                                      | 约束                              |
| ----------------------------------- | ----------------------------------------- | --------------------------------- |
| `survivor/`                         | 领域库：规则、数据、生成脚本、维护者 CLI  | 唯一真源；`api.py` 不在这里加算法 |
| `survivor/data/`                    | 8 份 JSON，全部是产物                     | 不手改，改完会被 `gen.py` 覆盖    |
| `survivor/references/`              | 领域判断与口径（10 篇）                   | 只写「为什么」，数字在 `data/`    |
| `survivor/scripts/`                 | 纯函数库 + argparse CLI                   | 后端与自检共用同一套函数          |
| `server/main.py`                    | 组装与分发                                | 不写业务规则                      |
| `server/routes.py`                  | 路由表、请求体/查询串解析                 | 新增端点只改这里与 `api.py`       |
| `server/webio.py`                   | JSON/错误响应、gzip、ETag、静态资源、CORS | 不感知业务                        |
| `server/api.py`                     | 端点函数，统一 `(params) -> dict`         | 只做校验、异常翻译、字段裁剪      |
| `server/geo.py`                     | 坐标 → 城市/天气/价格档                   | 唯一出网模块                      |
| `server/guard.py`                   | 并发闸门与按 IP 计数                      | 防误用，不是 DDoS 防护            |
| `server/test_api.py`                | HTTP 层门禁，32 项                        | 真起服务打真请求                  |
| `tests/test_boundaries.py`          | 纯函数边界门禁，9 项                      | 入参类型、外部接口形状、除零      |
| `server/__main__.py`                | `python -m server` 入口                   | 与 `server/main.py` 等价          |
| `web/`                              | 原生 ES modules，无构建                   | 不做任何业务计算                  |
| `web/config.js`                     | `window.__API_BASE__`                     | 空串 = 同源；运维可直接改         |
| `tests/golden.py` + `tests/golden/` | 15 个确定性响应的基线                     | 改行为时才 `--update`             |
| `Dockerfile`                        | 按 `uv.lock` 建环境                       | 容器内 `HOST=0.0.0.0`             |

## 请求链路

1. `Handler._dispatch()` 解析路径，`routes.ROUTES` 查表，方法不匹配回 405。
2. `/api/place` 先过每 IP 60 次/分钟的计数；所有 API 再过 32 槽并发闸门。
3. `routes.params_for()`：GET 取查询串（同名取最后一个），POST 读 JSON 体（上限 64 KB）。
4. `api.py` 的端点函数返回 dict；`ApiError` / `KeyError` / `ValueError` 翻译成 4xx。
5. `webio.send_json()` 或 `send_fail()` 写响应；命中 `ALLOW_ORIGINS` 时附加 CORS 头。
6. 非 `/api/*` 且 `WEB_ROOT` 已启用时，`webio.send_static()` 供静态资源与 304。

## 两种托管模式

| 模式         | 命令                                                           | 前端                              | 后端                    |
| ------------ | -------------------------------------------------------------- | --------------------------------- | ----------------------- |
| 同源（默认） | `pnpm dev`                                                     | 由后端在 `/` 托管                 | 同进程，`/api/*`        |
| 仅 API       | `WEB_ROOT="" ALLOW_ORIGINS=https://app.example.com pnpm start` | 独立托管 `web/`                   | 只回 `/api/*`，其余 404 |
| 独立静态     | nginx 托管 `web/`，`config.js` 填后端地址                      | `web/config.js` 的 `__API_BASE__` | 只开 API + CORS 白名单  |

环境变量：

| 变量              | 默认        | 作用                                              |
| ----------------- | ----------- | ------------------------------------------------- |
| `PORT`            | `8000`      | 监听端口                                          |
| `HOST`            | `127.0.0.1` | 绑定地址；容器内显式 `0.0.0.0`                    |
| `WEB_ROOT`        | `web/`      | 未设用默认；空串 = API-only；也可指向别的静态目录 |
| `ALLOW_ORIGINS`   | 空          | 逗号分隔的跨域白名单；空 = 不发 CORS 头           |
| `SURVIVOR_SOLVER` | 空          | `milp` 时切 scipy + HiGHS 后端                    |

## 启动

```bash
uv sync
pnpm install
pnpm dev                    # = uv run server/main.py
pnpm start                  # = uv run python -m server
PORT=8123 pnpm start
python server/main.py       # 发布沙箱：不装依赖也能跑默认枚举后端
docker build -t survivor . && docker run -p 8000:8000 survivor
```

容器镜像按 `uv.lock` 建环境（包含可选的 scipy），默认仍走枚举后端；
要启用 MILP，加 `-e SURVIVOR_SOLVER=milp`。

## 数据流

```text
references/*.md  ──判断──┐
scripts/gen.py           ├─→ data/*.json ─→ server/api.py ─→ JSON ─→ web/
scripts/build_plan.py ───┘        ↑
                                  └─ query.load() 按 (mtime_ns, size) 缓存
```

数据是产物：改 `gen.py` / `build_plan.py` 的内联表后重建，不直接编辑 JSON。
`query.load()` 按文件指纹缓存，改完刷新即生效，不需要重启或构建。

## 门禁

```bash
pnpm verify
# = selfcheck 十二段
# + ruff format/check（scripts、server、tests）
# + oxlint/oxfmt（web/js）
# + test_api 32 项
# + test_boundaries 9 项
# + golden 15 个响应逐字段比对
# + test_milp 2880 组两后端等价
```

## 变更守则

- **改判据/数字**：改 `scripts/rules.py` 或 `gen.py` 的内联表，重建后跑 `selfcheck.py`；
  若影响组餐结果，跑 `test_milp.py`。
- **加端点**：`api.py` 写纯函数，`routes.py` 加一行，`test_api.py` 补契约；
  新响应若确定，再加进 `tests/golden.py` 的 `CASES` 并 `--update`。
- **改响应结构**：先 survivors/golden.py --update`，在 commit 里说明为什么基线变了。
- **不在 `api.py` 加算法**，不在 `web/` 算业务数字；两边都只消费 `scripts/`。
- **新增模块名不得与 `meal-planner/scripts/` 重名**——两个目录同时在 `sys.path` 上；
  也不要叫 `http.py`，会遮蔽标准库 `http`。

## 刻意不引入

FastAPI（十个端点不值一个依赖树）、数据库（数据是产物且单人使用）、
前端构建（原生 ES modules 已够，省掉产物与代理配置）、登录（单机自用）。
