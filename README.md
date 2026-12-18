# survivor

单人食谱决策工具：**今晚吃什么、这周买什么、剩下的怎么存**。浏览器打开即用；
规则与数据只在 `survivor/` 维护，网页负责显示。

## 快速开始

```bash
uv sync          # 建虚拟环境（默认组餐零依赖）
pnpm install     # 装前端工具
pnpm dev         # 启动服务
```

打开 `http://localhost:8000`。三屏：**今晚吃什么**（按约束组一餐）、**采购**（按周算买多少与花费）、
**参考**（调味 / 保鲜 / 海外对照）。

## 它能替你决定什么

| 你问的               | 工具怎么答                                                                       |
| :------------------- | :------------------------------------------------------------------------------- |
| 今晚吃什么           | 1 蛋白 + 2 蔬菜 + 1 主食 + 酱汁，过热量 / 钠 / 供能比 / 用时 / 蔬菜克数判据；选不出逐档放宽 |
| 这一餐超标吗         | 按**天**结账：早餐、已吃餐次、这一餐、撒盐预留一起算，给出下一餐上限             |
| 这周买多少、花多少   | 固定周转 ∪ 当周自选菜，按包装单元取整，金额给区间并摊入损耗                     |
| 买回来的先动哪样     | 按温区与风险折出处理时限，列出必须分装、分几袋                                   |
| 出国后还能不能用     | 食材 / 调料对照，按可移植度筛菜；火力依赖强的菜不进核心菜单                     |

判据见 [领域规则](docs/domain-rules.md)，算法见 [数学](docs/math.md)。

## 文档地图

**工程与规则**

| 文档                       | 回答什么                                                 |
| :------------------------- | :------------------------------------------------------- |
| [架构](docs/architecture.md)       | 进程、配置、两种托管模式、加端点、发布                   |
| [领域规则](docs/domain-rules.md)   | 铁律、餐盘公式、判据、日账、采购口径、CLI ↔ HTTP 对照     |
| [数学](docs/math.md)               | 组餐建模、四档放宽、字典序目标、MILP 推导                |

**领域判断**（`survivor/references/`，只写判断，数字在 `data/`）

| 文档                                             | 回答什么                                   |
| :----------------------------------------------- | :----------------------------------------- |
| [约束](survivor/references/constraints.md)       | 五条设计约束、渠道分工、周额度、钙与膳食纤维 |
| [调味](survivor/references/seasoning.md)         | 钠对照、四件套、控糖、味觉适应期           |
| [器具](survivor/references/equipment.md)         | 锅具电器、三件小工具、分三批买             |
| [半成品](survivor/references/semi.md)            | 三类半成品、拆包分装、披萨钠账             |
| [菜单](survivor/references/menu.md)              | 可移植度、组合公式、热量估算               |
| [海外](survivor/references/overseas.md)          | 食材 / 调料 / 单位 / 灶具中外对照          |
| [价格](survivor/references/market.md)            | 地点 / 季节 / 天气、损耗摊销               |
| [保鲜](survivor/references/storage.md)           | 温区时限、风险折算、分装判据               |
| [水果](survivor/references/fruit.md)             | 可食部、食用顺序、一周怎么配               |
| [数据与脚本](survivor/references/data-model.md)  | JSON 字段、脚本分工、改数据顺序            |

## 维护须知

两条底线：**前端不算业务数字**（全由 `api.py` 从 `scripts/` 取），**数据不复制**
（`server/` 与 `web/` 不持 JSON 副本）。

改数字改 `scripts/gen.py` 的内联表，不手改 JSON：

```bash
cd survivor
uv run python scripts/gen.py
uv run python scripts/build_plan.py
uv run python scripts/selfcheck.py   # 十二段自检，全绿才算改完
```

刷新页面即生效，无需重启或构建。发布前跑 `pnpm verify`（全量门禁）。
组餐默认走零依赖枚举；`SURVIVOR_SOLVER=milp` 切到 MILP，结果等价，
见 [数学 §7](docs/math.md#7-两个后端的等价性与性能)。

## 边界

- 不做登录；条件存浏览器 `localStorage`。
- 不接实时菜价；按「系数 × 季节 × 天气」推算。
- 天气需服务端出网；失败时报价照算，只少天气溢价，坐标不落库。
- 不编造菜谱；库里 48 道，没有就说没有。
- 九周课程是教学材料，不是产品功能。
