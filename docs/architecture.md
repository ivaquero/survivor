# 架构

业务判据见 [`domain-rules.md`](./domain-rules.md)，选餐推导见 [`math.md`](./math.md)。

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
| `HOST`            | `127.0.0.1` | 绑定地址；对外服务时显式 `0.0.0.0`                |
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
```

## 工具链

两个包管理器各管一半，互不越界：

| 侧   | 工具           | 配置                                              | 用途                                                |
| :--- | :------------- | :------------------------------------------------ | :-------------------------------------------------- |
| 后端 | **uv**         | `pyproject.toml` / `uv.lock` / `.python-version`  | 建虚拟环境、锁 Python 版本、`uv run` 启动           |
| 后端 | ruff（系统装） | `pyproject.toml` 的 `[tool.ruff]`                 | 静态检查，不进项目依赖                              |
| 前端 | **pnpm**       | `package.json` / `pnpm-lock.yaml`                 | 前端工具链与任务入口（`dev/lint/fmt/check/golden`） |
| 前端 | oxlint         | `package.json` devDependencies / `.oxlintrc.json` | 静态检查，Rust 实现，版本锁定                       |
| 前端 | oxfmt          | `package.json` devDependencies / `.oxfmtrc.json`  | 格式化，Rust 实现，版本锁定                         |

`.python-version` 钉 3.14，ruff 的 `target-version = "py314"`，本地统一在 3.14 上跑；
`pyproject.toml` 的 `requires-python = ">=3.11"` 是代码下界（`datetime.UTC` 要 3.11、
`Path.is_relative_to` 要 3.9）。发布沙箱直接用 `python server/main.py`、不读 pyproject，
所以线上实际下界更低，不会出现「本机能跑、线上不行」的差异。

**没有构建步骤是刻意的。** 三屏原生 ES modules 不值得为它引入 Vite：省掉产物目录、
省掉反向代理的 `allowedHosts` 问题、上传体积保持在一百多 KB。代价是失去编译期检查，
所以用 oxlint 补上——它只查正确性，不管风格，风格归 oxfmt。
8 个文件，oxlint 10 ms、oxfmt 7 ms。

两处迁移细节值得记：oxlint 默认只开 `correctness`，`no-undef` 因为面向 TypeScript
而默认关闭，纯 JS 项目必须在 `.oxlintrc.json` 里显式打开并配 `env.browser`；oxfmt 的
配置口径与 prettier 一致（100 列、双引号、分号、`trailingComma: es5`），现有代码在两者
下产出相同，换过去没有产生任何新 diff。`web/app.css` 与 `index.html` 写进
`.oxfmtignore`，紧凑的单行规则是刻意的写法。

## 数据流

```text
references/*.md  ──判断──┐
scripts/gen.py           ├─→ data/*.json ─→ server/api.py ─→ JSON ─→ web/
scripts/build_plan.py ───┘        ↑
                                  └─ query.load() 按 (mtime_ns, size) 缓存
```

数据是产物：改 `gen.py` / `build_plan.py` 的内联表后重建，不直接编辑 JSON。
`query.load()` 按文件指纹缓存，改完刷新即生效，不需要重启或构建。

## 外部服务：定位与天气

浏览器只提供坐标（`navigator.geolocation`，被拒就退回 `ipwho.is` 的 IP 粗定位）。
往后三件事全在 `server/geo.py` 做——它是后端唯一出网模块，前端只显示结果：

1. 坐标 → 城市：BigDataCloud 反向地理编码（`localityLanguage=zh-Hans`，用 `zh` 会返回繁体）。
2. 坐标 → 未来三天预报：Open-Meteo（`wind_speed_unit=ms`，默认 km/h 会把 8 级风读成台风）。
3. 预报 → 三种天气事件：判据抄自 `data/market.json` 的 `weather[].trigger`
   （≥35 ℃ 连三天 = 高温，≤0 ℃ 或降雪 = 寒潮，24 h ≥50 mm / 阵风 ≥10 级 / 雷暴 = 暴雨），
   优先级 暴雨 > 寒潮 > 高温，因为叶菜涨幅由暴雨主导。

月份取预报首日的当地日期，不取服务器时钟——跨时区、跨零点时季节系数才对得上。
同一格点 30 分钟内复用结果；`refresh=1` 强制重取。两个接口都无 key，失败返回 502，
页面退回「未定位 + 手动指定」，报价照算，只是少了天气溢价。坐标不落库。

代价：**服务端要能出网**。封了外网不影响算价，只影响自动定位。

## 门禁

`pnpm verify` 是发布前唯一需要记的命令：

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

单项检查：

| 命令              | 作用                                           |
| :---------------- | :--------------------------------------------- |
| `pnpm lint`       | oxlint：未定义名、未用变量、重复键、不可达代码 |
| `pnpm fmt`        | oxfmt 写回 `web/js`                            |
| `pnpm check`      | lint + 格式检查，提交前跑                      |
| `pnpm test`       | HTTP 层门禁，真起服务打 32 条断言              |
| `pnpm boundaries` | 纯函数边界：入参类型、外部接口形状、除零       |
| `pnpm golden`     | 15 个确定性响应的基线，重构期间守行为          |
| `pnpm milp`       | 2880 组参数验两后端等价                        |

## 发布

发布目录取仓库根，启动命令 `python server/main.py` 或 `python -m server`
（沙箱不一定有 uv，但一定有 Python；默认枚举后端不加载 scipy，所以不必先装任何东西）。
默认绑定 `127.0.0.1`，需要对外服务时显式 `HOST=0.0.0.0`——单端口同时供页面与接口。
沙箱没有数据库，本项目也不需要——所有偏好存在浏览器 `localStorage`。

静态资源走弱 ETag + `Cache-Control: no-cache`：发布后下一次请求就拿到新版，
未改动时回 304、不传实体。文件名不带 hash 也不用改构建。

进程内有两层防护：并发闸门 32 个槽（拿不到槽 1 秒后回 503），`/api/place`
每 IP 每分钟 60 次（超出回 503 + `Retry-After`）。它们挡的是误用与轻量滥用；
连接级限速与真正的 DDoS 不归它管——线程在 accept 之后就已经创建了，
那类防护只能放在平台或反向代理上。

## 变更守则

- **改判据/数字**：改 `scripts/rules.py` 或 `gen.py` 的内联表，重建后跑 `selfcheck.py`；
  若影响组餐结果，跑 `test_milp.py`。
- **加端点**：`api.py` 写纯函数，`routes.py` 加一行，`test_api.py` 补契约；
  新响应若确定，再加进 `tests/golden.py` 的 `CASES` 并 `--update`。
- **改响应结构**：先 `python tests/golden.py --update`，在 commit 里说明为什么基线变了。
- **不在 `api.py` 加算法**，不在 `web/` 算业务数字；两边都只消费 `scripts/`。
- **新增模块名不得与 `survivor/scripts/` 重名**——两个目录同时在 `sys.path` 上；
  也不要叫 `http.py`，会遮蔽标准库 `http`。

## 刻意不引入

FastAPI（十个端点不值一个依赖树）、数据库（数据是产物且单人使用）、
前端构建（原生 ES modules 已够，省掉产物与代理配置）、登录（单机自用）。
