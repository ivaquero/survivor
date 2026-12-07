# survivor —— 求生助手

单人食的本地决策工具：**今晚吃什么、这周买什么、剩下的怎么存**。
`survivor/` 存规则与数据（唯一真源），`server/` 出 JSON API，`web/` 是零构建的显示层。
默认同源单进程，也可把前后端分开托管。

**一条约定贯穿全仓**：热量、钠、金额、包装单元数只在 `survivor/scripts/` 算一次，
网页负责收条件、显示结果。改数字只改一处，整仓生效。

## 快速开始

```bash
uv sync          # 建 .venv；默认组餐零依赖，不装 scipy 也能跑
pnpm install     # 前端工具链（oxlint / oxfmt / 任务入口）
pnpm dev         # = uv run server/main.py
```

打开 `http://localhost:8000`。三屏分别是 **今晚吃什么**（按约束组一餐）、
**采购**（按周算包装单元与金额）、**参考**（调味 / 保鲜 / 海外对照）。

发布沙箱没有 uv 时直接 `python server/main.py`，默认绑定 `127.0.0.1`；
对外服务需显式 `HOST=0.0.0.0`。其他启动方式与托管模式见
[架构文档](docs/architecture.md#两种托管模式)。

## 它能替你决定什么

| 你问的                   | 工具怎么答                                                                                                     |
| :----------------------- | :------------------------------------------------------------------------------------------------------------- |
| 今晚吃什么               | 1 蛋白 + 2 蔬菜 + 1 主食 + 1 酱汁，过热量 / 钠 / 供能比 / 用时 / 蔬菜克数判据；选不出按「用时 → 供能比 → 蔬菜 → 兜底」依次放宽 |
| 这一餐在一天里站得住吗   | 按**天**结账：早餐、已吃餐次、这一餐、撒盐预留一起算，返回下一餐最多还能吃多少（`nextMealCap`）                  |
| 这周买多少、花多少钱     | 固定周转 15 项 ∪ 当周自选菜的增量，按包装单元取整，金额给区间并摊入损耗                                        |
| 买回来的东西先动哪样     | 按温区与风险折出处理时限，给出必须分装、分几袋的清单                                                           |
| 出国后这套还能不能用     | 食材 / 调料 / 半成品对照，按可移植度筛菜；火力依赖强的菜不进核心菜单                                           |

判据细节见 [领域规则](docs/domain-rules.md)，选餐的数学模型见 [math.md](docs/math.md)。

## 两条不能破的约束

1. **前端零计算。** 热量、蛋白、钠、金额、包装单元数、条形宽度、百分比全由 `api.py` 从
   `scripts/` 取来直接返回，前端只做格式化。破这条就会出现「网页一份数、脚本一份数」。
2. **数据是产物。** `server/` 与 `web/` 不持有任何 JSON 副本，运行时读 `survivor/data/`；
   8 份 JSON 全部由 `gen.py` / `build_plan.py` 生成，不手改。

## 改数据与验证

改 `scripts/gen.py` 的内联表（不要直接改 JSON），然后重建：

```bash
cd survivor
uv run python scripts/gen.py         # 重建 data/*.json（不含 plan.json）
uv run python scripts/build_plan.py  # 重建 data/plan.json
uv run python scripts/selfcheck.py   # 十二段自检，全绿才算改完
```

网页刷新即生效：`query.load()` 按 `(mtime_ns, size)` 缓存，文件一改指纹就变，下一次请求重读；
派生值（早餐 / 水果热量、食材分类）随之失效。不用重启，也没有构建步骤。

常用检查（在仓库根）：

| 命令           | 作用                                                                 |
| :------------- | :------------------------------------------------------------------- |
| `pnpm check`   | 前端 lint + 格式检查，提交前跑                                       |
| `pnpm test`    | HTTP 层门禁：真起服务打 32 条断言                                    |
| `pnpm verify`  | 发布前全量：自检 + ruff + 前端 + HTTP 32 + 边界 9 + golden 15 + MILP 2880 |

组餐有枚举与 MILP 两个**等价**后端：默认走零依赖枚举（~1 ms），
`SURVIVOR_SOLVER=milp` 切到 scipy + HiGHS（~6–12 ms），结果相同。
MILP 变量数随菜库线性增长，是菜库扩容时的备选；默认不加载 scipy。
推导与 2880 组等价性验证见 [math.md §7](docs/math.md#7-两个后端的等价性与性能)。

## 文档地图

**工程与规则**

| 文档                                           | 回答什么                                                                 |
| :--------------------------------------------- | :----------------------------------------------------------------------- |
| [docs/architecture.md](docs/architecture.md)   | 进程模型、目录职责、环境变量、两种托管模式、加端点守则、工具链、发布细节 |
| [docs/domain-rules.md](docs/domain-rules.md)   | 八条铁律、餐盘公式、组餐判据、日账、采购口径、CLI ↔ HTTP 对照            |
| [docs/math.md](docs/math.md)                   | 组餐的数学定义、四档放宽、字典序目标、MILP 推导、两后端等价性            |

**领域判断**（`survivor/references/`，只写「为什么与怎么判」，数字在 `data/`）

| 文档                                                   | 回答什么                                     |
| :----------------------------------------------------- | :------------------------------------------- |
| [constraints.md](survivor/references/constraints.md)   | 五条设计约束、渠道分工、周额度、钙与膳食纤维 |
| [seasoning.md](survivor/references/seasoning.md)       | 钠对照、四件套、控糖边界、味觉适应期         |
| [equipment.md](survivor/references/equipment.md)       | 锅具与电器、三件小工具、分三批买             |
| [semi.md](survivor/references/semi.md)                 | 半成品三类、拆包分装、披萨钠账、海外对照     |
| [menu.md](survivor/references/menu.md)                 | 可移植度评分、一餐组合公式、热量估算         |
| [overseas.md](survivor/references/overseas.md)         | 食材 / 调料 / 单位 / 灶具的中外对照          |
| [market.md](survivor/references/market.md)             | 地点 / 季节 / 天气三维度、损耗摊销、四个命令 |
| [storage.md](survivor/references/storage.md)           | 温区保鲜期、风险折算、必须分装的判据         |
| [fruit.md](survivor/references/fruit.md)               | 可食部、食用顺序、一周三种怎么定             |
| [data-model.md](survivor/references/data-model.md)     | JSON 字段、脚本分工、改数据顺序、CLI 用法    |

## 结构速览

```text
survivor/
├── data/          8 份 JSON，全部是产物
├── scripts/       规则函数 + 维护者 CLI
└── references/    10 篇领域判断文档
server/            api.py / routes.py / webio.py / geo.py / guard.py
tests/             golden 基线 + 边界门禁
web/               原生 ES modules，三屏，无构建
docs/              架构 / 领域规则 / 数学模型
```

`server/` 模块名刻意不与 `survivor/scripts/` 重名：两个目录同时在 `sys.path` 上，
同名会让 import 静默指向另一边。细节见
[架构文档](docs/architecture.md#变更守则)。

## 边界

- **不做登录**：团队共用一条链接，各人各存条件到浏览器 `localStorage`。
- **不接实时菜价**：价格按「系数 × 季节 × 天气」推，菜价靠 `market.json` 回填。
- **天气只取事件类型**（高温 / 寒潮 / 暴雨）：服务端向 BigDataCloud 与 Open-Meteo 查坐标和预报，
  前端只显示结果。服务端需能出网；失败时报价照算，只是少了天气溢价，坐标不落库，缓存 30 分钟。
- **不做 DDoS 防护**：只有进程内并发闸门（32 槽）与按 IP 计数（60 次/分），挡误用不挡连接层洪泛。
- **不生成菜谱**：库里有 48 道菜，没有就说没有，不按印象编。
- **没有周计划产品功能**：九周课程是 `references/` 里的教学材料；采购只按
  「每周固定周转 ∪ 自选菜」算。
