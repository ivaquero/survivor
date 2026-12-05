# survivor —— 求生助手

一个技能加一层外壳：`meal-planner/` 是规则与数据的真源（也是可被智能体调用的技能），
`server/` + `web/` 把它包成能在手机上打开、可分享链接的网页应用。

**规则与数字只在 `meal-planner/` 里写一次**，网页只负责收条件、显示结果。

## 跑起来

```bash
uv sync                        # 建 .venv，装 scipy（仅可选的 MILP 组餐后端用）
pnpm dev                       # = uv run server/main.py；前端无依赖，不必 install
PORT=8123 uv run server/main.py
```

打开 `http://localhost:8000`。标准库 `http.server` 直接起。默认组餐走零依赖的枚举
后端，不加载 scipy；设 `SURVIVOR_SOLVER=milp` 才切到 scipy + HiGHS 的 MILP 后端
（结果等价，见下）。

## 工具链

两个包管理器各管一半，互不越界：

| 侧   | 工具             | 配置                                             | 用途                                             |
| :--- | :--------------- | :----------------------------------------------- | :----------------------------------------------- |
| 后端 | **uv**           | `pyproject.toml` / `uv.lock` / `.python-version` | 建虚拟环境、锁 Python 版本、`uv run` 启动        |
| 后端 | ruff（系统装）   | `pyproject.toml` 的 `[tool.ruff]`                | 静态检查，不进项目依赖                           |
| 前端 | **pnpm**         | `package.json` / `pnpm-lock.yaml`                | 任务入口（`dev/lint/fmt/check`），不装第三方依赖 |
| 前端 | oxlint（系统装） | `.oxlintrc.json`                                 | 静态检查，Rust 实现                              |
| 前端 | oxfmt（系统装）  | `.oxfmtrc.json` / `.oxfmtignore`                 | 格式化，Rust 实现                                |

`.python-version` 钉 3.14，与 `requires-python = ">=3.14"`、ruff 的 `target-version = "py314"`
三处一致。发布沙箱只用 `python server/main.py`、不装依赖，所以线上的实际下界比这低
（`datetime.UTC` 要 3.11，`Path.is_relative_to` 要 3.9）；本地统一在 3.14 上跑，避免出现
「本机能跑、线上不行」这种只有发布时才暴露的差异。

组餐有两个等价后端，默认走枚举，MILP 按需启用：

```bash
# 默认：compose.compose()，零依赖，~1 ms
SURVIVOR_SOLVER=milp uv run server/main.py   # scipy + HiGHS，~6~13 ms，结果相同
uv run python meal-planner/scripts/test_milp.py   # 2880 组参数验两后端等价
```

MILP 把「1 蛋白 + 2 蔬菜 + 1 主食」建成 0-1 整数模型，四档放宽与字典序判据
全部线性化，交给 HiGHS 求解。它比枚举慢 5~11 倍，但组合规模增大时变量数几乎不变
（枚举随蔬菜数平方增长），是菜库扩容时的备选。默认不加载 scipy，发布沙箱不必装。

前端脚本：

```bash
pnpm lint      # oxlint：未定义名、未用变量、重复键、不可达代码
pnpm fmt       # oxfmt 写回 web/js
pnpm check     # lint + 格式检查，提交前跑这个
pnpm test      # HTTP 层门禁：真起服务打 17 条断言
pnpm verify    # selfcheck 十二段 + ruff + pnpm check + pnpm test，发布前跑这个
```

**没有构建步骤是刻意的。** 四屏原生 ES modules 不值得为它引入 Vite：省掉产物目录、
省掉反向代理的 `allowedHosts` 问题、上传体积保持在一百多 KB。代价是失去编译期检查，
所以用 oxlint 补上——它只查正确性，不管风格，风格归 oxfmt。

检查和格式化都用 oxc 的 Rust 二进制（`scoop install oxlint oxfmt`），不进
`node_modules`，也不为它们维护版本：`node_modules` 因此是空的，`pnpm install`
可以直接跳过。8 个文件，oxlint 10 ms、oxfmt 7 ms。

两处迁移细节值得记：oxlint 默认只开 `correctness`，`no-undef` 因为面向 TypeScript
而默认关闭，纯 JS 项目必须在 `.oxlintrc.json` 里显式打开并配 `env.browser`；oxfmt 的
配置口径与 prettier 一致（100 列、双引号、分号、`trailingComma: es5`），现有代码在两者
下产出相同，换过去没有产生任何新 diff。`web/app.css` 与 `index.html` 写进
`.oxfmtignore`，紧凑的单行规则是刻意的写法。

## 结构

```text
survivor/
├── pyproject.toml         # uv：Python 版本、scipy 依赖（MILP 后端）、ruff 配置
├── uv.lock
├── package.json           # pnpm：任务入口，无第三方依赖
├── pnpm-lock.yaml
├── .oxlintrc.json         # 规则：correctness + no-undef / no-var
├── .oxfmtrc.json          # 格式化口径（与 prettier 一致）
├── .oxfmtignore           # 排除 css / html / md
├── meal-planner/          # 规则 + 数据 + 命令行脚本（唯一真源）
│   ├── SKILL.md
│   ├── data/              # 7 份 JSON，全部由 scripts/gen.py 生成
│   ├── scripts/           # 排餐、报价、保鲜、自检
│   └── references/        # 技能文档
├── server/                # 后端：四件事各一个文件
│   ├── main.py            # 入口：路由表 + 静态资源（ETag / gzip）+ 单端口
│   ├── api.py             # 端点：参数校验、异常翻译、字段裁剪
│   ├── geo.py             # 坐标 → 城市 / 月份 / 天气事件 / 价格档（外部两个免费接口）
│   ├── guard.py           # 并发闸门与按 IP 计数：防误用，不是安全边界
│   └── test_api.py        # HTTP 层门禁：真起服务，17 条断言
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
的路由表。`server/` 下的模块名刻意不与 `meal-planner/scripts/` 重名：两个目录同时在
`sys.path` 上，同名会让 import 静默指向另一边，所以地理折算叫 `geo.py`——`place.py`
这个名字留着，等哪天 `scripts/` 下也出现同名模块，就成了「改了不生效」的坑。

## 三条硬约束

1. **前端零计算。** 热量、蛋白、钠、金额、包装单元数、条形宽度、百分比全部由
   `api.py` 从 `scripts/` 取来后直接返回，前端只做格式化。破这条就会出现
   「网页一份数、脚本一份数」，等于把 `selfcheck.py` 白做。
2. **数据不复制。** `server/` 与 `web/` 不持有任何 JSON 副本，运行时读
   `meal-planner/data/`；整仓上传，天然单源。
3. **发布前跑自检。** `python scripts/selfcheck.py` 十二段全绿才发布。

## 营养判据：按天算，不按餐算

指南的每个数字都是日额度，所以一餐必须能折回「今天还剩多少」。这个坑踩过三次：

第一次是把钠的日额度当单餐上限，四道菜各 1 g 盐就吃掉 80%，然后让用户「其余两餐不放盐」。
第二次是只把「加进去的盐」算进账——食材自带的钠、早餐、撒盐预留都不在账上，于是每一条
判据单独看都合格，加起来是日额度的 145%。第三次是日账只收得下一餐：两餐制里第二餐
没有位置，组第二餐时第一餐被覆盖，晚餐后仍显示午餐时的数；而「一餐目标 770」与
「日额度 2000」各算各的，照目标吃一天是 2138（107%）。

现在是四层，加上一份按餐列表结的日账：

| 层         | 数字                                                     | 出处                       |
| :--------- | :------------------------------------------------------- | :------------------------- |
| 每道菜加盐 | 菜量的 0.15%，取到 0.1 g（100 g → 0.2 g，355 g → 0.5 g） | `rules.salt_dose()`        |
| 一餐合计   | 840 mg = 日额度的 42%（含食材自带钠）                    | `rules.meal_sodium_cap()`  |
| 一餐目标   | 701 kcal = (2000 − 早餐 − 水果) / 2                      | `rules.meal_kcal_target()` |
| 一天       | 钠 2000 mg、油 28 g、热量 2000 kcal                      | `rules.DAILY_*`            |

| 日账四段                        |                                钠 |
| :------------------------------ | --------------------------------: |
| 第一餐                          |                          ≤ 840 mg |
| 第二餐                          | ≤ 剩余额度（不是再按 840 组一次） |
| 早餐（燕麦 + 酸奶 + 蛋 + 坚果） |                          ≈ 150 mg |
| 撒盐预留 0.4 g                  |                            160 mg |
| 两餐合计                        |               84% + 7% + 8% ≈ 99% |

**盐按「克」给，不按「道」给。** 固定 0.3 g/道 时，100 g 的拍黄瓜是 0.30%、355 g 的
烤盘是 0.08%，同一餐里差 3.7 倍；淡的那盘会被人再补一撮，那一撮不在账上。所以
「每道不超过 300 mg」这条判据删掉了——库里最高 320 mg，它一次也触发不了，
真正该查的是密度（`selfcheck` 第 2 段，上限 0.22%）。

**钠不是「有没有盐」一个开关。** 每道菜的钠分两栏：`sodiumAddedMg` 是 `seasoning[]`
里每一项的累加（盐按份量、生抽 5 ml 360、蚝油 5 g 220、豆瓣酱 5 g 240、味噌 5 g 240、
鸡精 1 g 200、帕玛森 5 g 60），`sodiumMg` 再加上食材自带（`ingredients.json` 的
`sodiumMgPer100g`）。下锅量存在 `sodium.json` 的 `dishDose` / `dishSaltG`，与「一汤匙」
的对照量（`refAmount`）分开——后者只用于比较钠密度，不是菜谱的账。菜谱引用一个两边都
没登记的调味料，`gen.py` 直接报错，不允许静默记 0。

半成品的钠按包装标示估，`sodiumBasis: "label"` 标着它、界面显示成 `≈`。以前记 0
（「未计，读标签」），冷冻意面在日账里显示「钠 0%」——那不是保守，是把最咸的一餐
报成最淡的一餐。这个标记跟着**配料**走，不跟着菜谱的 `line` 走：生鲜线上也能用到
调味鱼排这类半成品主料，按 line 判会漏掉提示（720 mg 显示成 200 mg）。

`/api/compose` 除了这一餐的绝对值，还返回 `day`：**已吃的每一餐（`dayMeals`）+ 这一餐 +
早餐 + 撒盐预留**，三项各占日额度多少、还剩多少，以及 `nextMealCap`（下一餐最多还能吃
多少）。第二餐的热量目标直接是「剩余 ÷ 剩余餐数」，油也走 `oil_cap_ml` 回灌——只有钠
有通道时，「下一餐改蒸、煮或凉拌」是工具自己都做不到的建议。前端只画宽度，不乘任何系数。

**供能比按一餐判，不按单道菜判。** 一份鸡腿排 280 kcal、碳水 0，单菜口径下脂肪恒为
65%——那是「一道菜只占餐盘四分之一」的正常结果，按单菜判，几乎没有一道菜能过。
`compose()` 在选组合时就要求蛋白 ≤20%、脂肪 ≤30%、碳水 ≥40%，选不出才放宽（返回值里
`relax="energy"`），并说明该换哪一道。`selfcheck` 第 3 段跑五个热量目标验证这件事。

**蛋白只有下限就会变成「越多越好」。** 界面滑杆给到 40 g，在 701 kcal 的一餐里是 23%
供能、一天 127 g（60 kg 的人 2.1 g/kg），而蛋白食物同时是钠与钱的大头。上限 20% 是判据，
不是提示；滑杆封在 45 g，顶到头只会得到一句「把下限往下调 5 g」而不是一份「合格」的餐。

**蔬菜按克数记账。** 两蔬菜格的公式落在 520~900 g/天（参考值 700、实测中位约 720），
只数「几道菜」数不出克数：一份 355 g 的烤盘和一碟 100 g 的抱子甘蓝都只算一格。

奶、豆、坚果原先不在采购基线里，钙大约只有 400 mg/天。现在基线是 15 项，含酸奶 4 盒、
豆腐 2 块、坚果 1 袋，日钙约 700 mg（差 100 mg ≈ 100 g 酸奶），膳食纤维约 26 g。
半成品的包装钠已经计入（`sodiumBasis: label`），但 14 道里 6 道单独就超过一餐的
840 mg——那不是组合问题，是那些品项放不进 5 g 盐/天。

## 定位与天气：为什么在服务端

浏览器只提供坐标（`navigator.geolocation`，被拒就退回 `ipwho.is` 的 IP 粗定位）。
往后三件事全在 `server/geo.py` 做，前端只显示结果：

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
uv run python scripts/selfcheck.py        # 十二段全绿
```

网页刷新即生效——`api.py` 每次请求都重新读 `data/`，早餐、水果热量与食材分类这几处派生缓存
按文件 mtime 自动失效（改完不用重启），也不需要构建。

## 发布

发布目录取仓库根，启动命令 `python server/main.py`（沙箱不一定有 uv，但一定有
Python；默认枚举后端不加载 scipy，所以不必先装任何东西）。服务监听 `PORT`、绑定 `0.0.0.0`，
单端口同时供页面与接口。沙箱没有数据库，本项目也不需要——所有偏好存在浏览器
`localStorage`。

发布前跑 `pnpm verify`（自检十二段 + ruff + 前端 lint/格式 + HTTP 门禁）。

静态资源走弱 ETag + `Cache-Control: no-cache`：发布后下一次请求就拿到新版，
未改动时回 304、不传实体。文件名不带 hash 也不用改构建。

进程内有两层防护：并发闸门 32 个槽（拿不到槽 1 秒后回 503），`/api/place`
每 IP 每分钟 60 次（超出回 503 + `Retry-After`）。它们挡的是误用与轻量滥用；
连接级限速与真正的 DDoS 不归它管——线程在 accept 之后就已经创建了，
那类防护只能放在平台或反向代理上。

## 边界

- 不做登录：团队共用一条链接，各人各存自己的条件。
- 不接实时菜价：价格按「系数 × 季节 × 天气」推，菜价靠 `market.json` 回填。
- 天气只取「事件类型」，不取逐时数据：采购要的是「这几天叶菜贵不贵」。
- 坐标不落库：只用来查天气，服务端内存缓存 30 分钟后自然过期。
- 不做 DDoS 防护：只有进程内的并发闸门与计数，挡不住连接层的洪泛。
- 不生成菜谱：库里有 48 道菜，没有就说没有，不按印象编。
- 没有周计划/练习集：九周课程是技能里的教学内容，不是产品功能；采购只按
  「每周固定周转 ∪ 自选菜」算。
