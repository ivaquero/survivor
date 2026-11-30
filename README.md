# survivor —— 一人食排餐

一个技能加一层外壳：`meal-planner/` 是规则与数据的真源（也是可被智能体调用的技能），
`server/` + `web/` 把它包成能在手机上打开、可分享链接的网页应用。

**规则与数字只在 `meal-planner/` 里写一次**，网页只负责收条件、显示结果。

## 跑起来

```bash
uv sync                        # 建 .venv（运行时零依赖，只是把解释器钉到 3.12）
pnpm install                   # 只装 eslint；格式化器用系统的 oxfmt
pnpm dev                       # = uv run server/main.py
PORT=8123 uv run server/main.py
```

打开 `http://localhost:8000`。标准库 `http.server` 直接起，没有安装依赖这一步；
`requirements.txt` 由 `uv export` 生成，目前是空表。

## 工具链

两个包管理器各管一半，互不越界：

| 侧 | 工具 | 配置 | 用途 |
| :--- | :--- | :--- | :--- |
| 后端 | **uv** | `pyproject.toml` / `uv.lock` / `.python-version` | 建虚拟环境、锁 Python 版本、`uv run` 启动 |
| 后端 | ruff（系统装） | `pyproject.toml` 的 `[tool.ruff]` | 静态检查，不进项目依赖 |
| 前端 | **pnpm** | `package.json` / `pnpm-lock.yaml` | 只装 eslint，前端仍无构建 |
| 前端 | oxfmt（系统装） | `.oxfmtrc.json` / `.oxfmtignore` | 格式化，Rust 实现，不进 node_modules |

`.python-version` 钉 3.12 而不是本机的 3.14：代码下界是 3.11（`is_relative_to`、`X | None`），
钉在 3.12 能让本地与常见托管镜像的差异小一点，同时不必为了跑起来去下一个新解释器。

前端脚本：

```bash
pnpm lint      # eslint：未定义名、未用变量、重复键、不可达代码
pnpm fmt       # oxfmt 写回 web/js
pnpm check     # lint + 格式检查，提交前跑这个
```

**没有构建步骤是刻意的。** 四屏原生 ES modules 不值得为它引入 Vite：省掉产物目录、
省掉反向代理的 `allowedHosts` 问题、上传体积保持在一百多 KB。代价是失去编译期检查，
所以用 eslint 补上——它只查正确性，不管风格，风格归 oxfmt。

格式化器用系统的 `oxfmt`（`scoop install oxfmt`）而不是 prettier：一个 Rust 二进制
跑 8 个文件 8 ms，既不必进 `node_modules`，也不必为它维护版本。配置口径与 prettier
一致（100 列、双引号、分号、`trailingComma: es5`），现有代码在两者下产出相同——
换过去没有产生任何新 diff。`web/app.css` 与 `index.html` 写进 `.oxfmtignore`，
紧凑的单行规则是刻意的写法。

## 结构

```text
survivor/
├── pyproject.toml         # uv：Python 版本、零依赖声明、ruff 配置
├── uv.lock
├── package.json           # pnpm：只装 eslint，无构建
├── pnpm-lock.yaml
├── eslint.config.js       # 扁平配置，只查正确性
├── .oxfmtrc.json          # 格式化口径（与 prettier 一致）
├── .oxfmtignore           # 排除 css / html / md
├── meal-planner/          # 规则 + 数据 + 命令行脚本（唯一真源）
│   ├── SKILL.md
│   ├── data/              # 7 份 JSON，全部由 scripts/gen.py 生成
│   ├── scripts/           # 排餐、报价、保鲜、自检
│   └── references/        # 技能文档
├── server/                # 后端：三件事各一个文件
│   ├── main.py            # 入口：路由表 + 静态资源，单端口
│   ├── api.py             # 端点：参数校验、异常翻译、字段裁剪
│   └── place.py           # 坐标 → 城市 / 月份 / 天气事件 / 价格档（外部两个免费接口）
└── web/                   # 前端：原生 ES modules，无构建
    ├── index.html
    ├── app.css
    └── js/
        ├── main.js        # 路由、事件委托、数据加载
        ├── api.js         # fetch 封装，只列界面真会调用的端点
        ├── coords.js      # 只负责拿坐标：浏览器定位 → IP 定位 → 放弃
        ├── store.js       # localStorage：只存条件，不存算出来的数字
        ├── ui.js          # 格式化与骨架屏
        └── views/         # 今晚吃什么 / 采购 / 参考
```

每个端点都是 `(params: dict) -> dict`，与 HTTP 框架无关；换 FastAPI 只改 `main.py`
的路由表。`server/` 与 `web/` 的模块名不重复：一个叫 `place.py`（反查地点），
一个叫 `coords.js`（取坐标），避免同名不同义。

## 三条硬约束

1. **前端零计算。** 热量、蛋白、钠、金额、包装单元数、条形宽度、百分比全部由
   `api.py` 从 `scripts/` 取来后直接返回，前端只做格式化。破这条就会出现
   「网页一份数、脚本一份数」，等于把 `selfcheck.py` 白做。
2. **数据不复制。** `server/` 与 `web/` 不持有任何 JSON 副本，运行时读
   `meal-planner/data/`；整仓上传，天然单源。
3. **发布前跑自检。** `python scripts/selfcheck.py` 七段全绿才发布。

## 定位与天气：为什么在服务端

浏览器只提供坐标（`navigator.geolocation`，被拒就退回 `ipwho.is` 的 IP 粗定位）。
往后三件事全在 `server/place.py` 做，前端只显示结果：

1. 坐标 → 城市：BigDataCloud 反向地理编码（`localityLanguage=zh-Hans`，用 `zh` 会返回繁体）。
2. 坐标 → 未来三天预报：Open-Meteo（`wind_speed_unit=ms`，默认 km/h 会把 8 级风读成台风）。
3. 预报 → 三种天气事件：判据抄自 `data/market.json` 的 `weather[].trigger`
   （≥35 ℃ 连三天 = 高温，≤0 ℃ 或降雪 = 寒潮，24 h ≥50 mm / 阵风 ≥10 级 / 雷暴 = 暴雨），
   优先级 暴雨 > 寒潮 > 高温，因为叶菜涨幅由暴雨主导。

月份取预报首日的当地日期，不取服务器时钟——跨时区、跨零点时季节系数才对得上。
同一格点 30 分钟内复用结果；`refresh=1` 强制重取。两个接口都无 key，失败返回 502，
页面退回「未定位 + 手动指定」，报价照算，只是少了天气溢价。

代价：**服务端要能出网**。封了外网不影响算价，只影响自动定位。

## 改数据

数据是产物，不是源。改 `scripts/gen.py` 里的内联表，然后：

```bash
cd meal-planner
uv run python scripts/gen.py
uv run python scripts/build_plan.py
uv run python scripts/selfcheck.py        # 七段全绿
```

网页刷新即生效——`api.py` 每次请求都重新读 `data/`，没有中间缓存，也不需要构建。

## 发布

发布目录取仓库根，启动命令 `python server/main.py`（沙箱不一定有 uv，但一定有
Python；零依赖所以不必先装任何东西）。服务监听 `PORT`、绑定 `0.0.0.0`，
单端口同时供页面与接口。沙箱没有数据库，本项目也不需要——所有偏好存在浏览器
`localStorage`。

## 边界

- 不做登录：团队共用一条链接，各人各存自己的条件。
- 不接实时菜价：价格按「系数 × 季节 × 天气」推，菜价靠 `market.json` 回填。
- 天气只取「事件类型」，不取逐时数据：采购要的是「这几天叶菜贵不贵」。
- 坐标不落库：只用来查天气，服务端内存缓存 30 分钟后自然过期。
- 不生成菜谱：库里有 45 道菜，没有就说没有，不按印象编。
- 没有周计划/练习集：九周课程是技能里的教学内容，不是产品功能；采购只按
  「每周固定周转 ∪ 自选菜」算。
