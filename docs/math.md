# 组餐问题的数学建模

本篇是**实现级参考**：把 `survivor/scripts/compose.py` 的选餐逻辑写成可复核的数学定义，
并说明 `compose_milp.py` 如何把同一问题转成 0-1 整数规划（MILP）。两个后端接口与返回值
完全一致，由 `test_milp.py` 的 2880 组参数门禁守住。

只想查判据阈值、日账口径或 CLI ↔ HTTP 对照，看 [`domain-rules.md`](./domain-rules.md)；
本篇回答的是「为什么这样建模、两个后端凭什么等价」。

## 1. 问题定义

一餐由 **1 份蛋白 + 2 份蔬菜 + 1 份主食** 组成，出餐后再配 1 个酱汁。
酱汁由菜名决定，选组合时还不知道是哪一种，因此按最肥的一种预留营养（见 §3.2）。

输入参数：

| 符号       | 含义                         | 默认/来源                                       |
| ---------- | ---------------------------- | ----------------------------------------------- |
| $T$        | 目标热量（kcal）             | 701，由 `rules.meal_kcal_target()` 从日额度倒推 |
| $P_{\min}$ | 蛋白下限（g）                | 30                                              |
| $N_{\max}$ | 单餐钠上限（mg）             | 840，= 日额度 × 0.42                            |
| $M_{\max}$ | 单菜最长用时（分）           | 25                                              |
| $O_{\max}$ | 当日剩余用油（ml）           | 由日账传入，可为 `None`                         |
| $H$        | 冰箱现有食材集合             | `None` 表示不限                                 |
| $E$        | 今日已吃过的蛋白主料 id 集合 | 含早餐那枚蛋                                    |
| $s$        | 是否允许半成品进蛋白池       | `False`                                         |

## 2. 候选集与组合空间

### 2.1 候选集构造

令菜库为 $\mathcal{R}$，每道菜 $r$ 有分组 `group`、角色 `role`、配料表 `ingredients`、
营养表 `nutrition` 与用时 `minutes`。三个候选池为：

$$
\begin{aligned}
\mathcal{P} &= \{r \in \mathcal{R} : \text{group} \in \{\text{egg, poultry, red-meat, fish, soy}\},\ \text{role}=\text{main}\} \\
\mathcal{V} &= \{r \in \mathcal{R} : \text{role}=\text{side},\ \text{group}=\text{vegetable}\} \\
\mathcal{S} &= \{r \in \mathcal{R} : \text{role}=\text{staple},\ \neg \mathrm{complete}(r)\}
\end{aligned}
$$

其中 $\mathrm{complete}(r)$ 表示菜的配料里含蛋白类食材——自带蛋白的烤盘本身就是一餐，
再拼一份蛋白就是两顿饭的量，所以从主食池排除。`allow_semi=True` 时额外把 `line=semi`
的菜并入 $\mathcal{P}$。

再施加两个过滤：

- **排除已吃主料**：$r \in \mathcal{P} \Rightarrow \neg \exists\, i \in \mathrm{ing}(r) \cap E$。
  按配料判断而非菜名，连「蛋是配料」的番茄炒蛋一起排掉。
- **冰箱约束**：$\mathrm{ing}(r) \setminus \mathrm{pantry} \subseteq H$，调料类食材豁免。

### 2.2 蔬菜对是全有序对

两格蔬菜取 $(v_1, v_2)$ 满足 $\mathrm{id}(v_1) < \mathrm{id}(v_2)$，
**按 id 排序、不按菜库索引排序**：

$$
\mathcal{Q} = \{(i,j) : i,j \in \{0,\dots,|\mathcal{V}|-1\},\ \mathrm{id}(\mathcal{V}_i) < \mathrm{id}(\mathcal{V}_j)\}
$$

这是一个易错点：菜库顺序并非按 id 排列，索引 5 的 id 可能小于索引 1。
若写成索引递增对 `j = i+1..`，会漏掉 `(5,1)` 这类组合；MILP 原型曾因此产生 99 组差异。

在每一档内先试「一熟一生」，无解才放宽到同类蔬菜：

$$
\mathrm{mixed}=\text{True} \Rightarrow \mathrm{raw}(v_1) \ne \mathrm{raw}(v_2)
$$

生熟靠做法判定：`method` 含「生」或「拌」算生，含「焯 / 蒸 / 烤 / 干煸」算熟。

### 2.3 组合规模

当前菜库 $|\mathcal{P}|=23,\ |\mathcal{V}|=7,\ |\mathcal{S}|=3$，蔬菜有序对 $|\mathcal{Q}|=21$，
单一档的枚举上界为：

$$
|\mathcal{P}| \times |\mathcal{Q}| \times |\mathcal{S}| = 23 \times 21 \times 3 = 1449
$$

四档 × 两轮生熟，最坏约 1.2 万次评估。`allow_semi=True` 时 $\mathcal{P}$ 增至 36，
上界升至 2268。`MILP` 的变量数只随 $|\mathcal{P}|+|\mathcal{Q}|+|\mathcal{S}|$ 线性增长，
组合数按平方增长时优势才会显现。

```mermaid
flowchart LR
    R["菜库 R"] --> P["蛋白池 P<br/>23 道"]
    R --> V["蔬菜池 V<br/>7 道"]
    R --> S["主食池 S<br/>3 道"]
    P --> Q["全有序对 Q<br/>21 对"]
    V --> Q
    Q --> C["组合空间<br/>P × Q × S = 1449"]
    S --> C
```

## 3. 营养合计

### 3.1 四道菜的合计

对组合 $d=(p, v_1, v_2, s)$，定义 $n_r$ 为 $r$ 的营养表。加法类字段直接求和：

$$
\begin{aligned}
\mathrm{kcal}(d) &= \sum_{r \in d} n_r.\mathrm{kcal} & \mathrm{prot}(d) &= \sum_{r \in d} n_r.\mathrm{proteinG} \\
\mathrm{fat}(d) &= \sum_{r \in d} n_r.\mathrm{fatG} & \mathrm{carb}(d) &= \sum_{r \in d} n_r.\mathrm{carbG} \\
\mathrm{na}(d) &= \sum_{r \in d} n_r.\mathrm{sodiumMg} & \mathrm{oil}(d) &= \sum_{r \in d} n_r.\mathrm{oilMl}
\end{aligned}
$$

两个字段不是加法：

$$
\mathrm{minutes}(d) = \max_{r \in d} r.\mathrm{minutes}
\qquad
\mathrm{veg}(d) = \sum_{r \in d}\sum_{i \in \mathrm{ing}(r)} i.g \cdot [\mathrm{id}(i) \in \mathcal{G}_{\mathrm{veg}}]
$$

用时取最大值而非求和——几道菜在灶上并行做。蔬菜克数按**配料**累加而非按菜数：
一份 355 g 的烤盘和一小碟 100 g 的抱子甘蓝都只算「一格」，但采购量差 255 g。
薯类虽在采购语义上归蔬菜，营养上是主食，统计时折出并单列 $\mathrm{starch}(d)$。

蛋白、脂肪、碳水保留 1 位小数，油保留 1 位，蔬菜取整：**加法顺序与 `totals()` 的
`sum()` 一致**，否则浮点舍入会让两个后端在边界上分道扬镳。

### 3.2 酱汁预算

酱汁 $c$ 由四道菜的名称命中决定，选组合阶段尚未确定。取所有候选酱汁各项营养的**最大值**
作为保守预留：

$$
\hat{c}_k = \max_{c \in \mathcal{C}} c.n_k, \quad k \in \{\mathrm{kcal, proteinG, fatG, carbG, sodiumMg, oilMl}\}
$$

不预留会出现「四道菜刚好压在 30% 脂肪线上、一勺油醋汁加进去变成 31%」——
组合被判合格，实际吃下去超标。判据一律用 $\hat{c}$，胜出后再换成真实酱汁算最终统计。

## 4. 约束体系

### 4.1 硬约束（所有档位都生效）

$$
\begin{aligned}
\mathrm{kcal}(d) + \hat c_{\mathrm{kcal}} &\le \max(1.05T,\ T+100) \quad \text{热量上界} \\
\mathrm{na}(d) + \hat c_{\mathrm{na}} &\le N_{\max} \quad \text{单餐钠上限（不放宽）} \\
\mathrm{prot}(d) &\ge P_{\min} \quad \text{蛋白下限（不含酱汁蛋白）}
\end{aligned}
$$

热量上界给 5% 或 100 kcal 的余量（取大者）：小目标下「260 g 蔬菜 + 30 g 蛋白」
本身就接近下限，只按百分比会把 550 kcal 判成无解。

单餐钠上限**不放宽**——它是这一餐的额度，放宽等于把「一顿吃掉半天份额」变成默认值。

### 4.2 供能比约束

令 $K = \mathrm{kcal}(d)+\hat c_{\mathrm{kcal}}$，则

$$
e_f = \frac{(\mathrm{fat}(d)+\hat c_f)\cdot 9}{K},\quad
e_c = \frac{(\mathrm{carb}(d)+\hat c_c)\cdot 4}{K},\quad
e_p = \frac{(\mathrm{prot}(d)+\hat c_p)\cdot 4}{K}
$$

判据为

$$
e_f \le 0.30,\qquad e_c \ge 0.40,\qquad e_p \le 0.20
$$

$K \le 0$ 时三项按 0 处理（防御性分支，当前数据下不可达）。

### 4.3 分档约束

四档按「用时 → 供能比 → 蔬菜克数」的顺序依次放宽，优先保健康判据：

| 档位          | 用时 $\le M_{\max}$ | 供能比 | 蔬菜 $\in [260,450]$ g | 油 $\le O_{\max}+0.5$ |
| ------------- | ------------------- | ------ | ---------------------- | --------------------- |
| `strict`      | ✅                   | ✅      | ✅                      | ✅                     |
| `time`        | —                   | ✅      | ✅                      | ✅                     |
| `energy`      | —                   | —      | ✅                      | ✅                     |
| `veg`（兜底） | —                   | —      | —                      | —                     |

油与钠同属日额度硬约束，**不随手关掉**——只有最后一档纯兜底才放行。
曾在 `energy` 档关油导致两餐用油 27.6 g 超日额度，界面却显示放宽的是供能比。

```mermaid
flowchart TD
    A["strict<br/>全约束"] -->|无解| B["time<br/>放开用时"]
    B -->|无解| C["energy<br/>再放开供能比"]
    C -->|无解| D["veg<br/>再放开蔬菜与油"]
    A -->|有解| E["返回该档最优"]
    B -->|有解| E
    C -->|有解| E
    D -->|有解| E
    D -->|无解| F["impossible"]
```

每档内部先试 $\mathrm{mixed}=\text{True}$，该子档有解即返回，不比较下一子档。
这意味着**档位优先级高于目标接近度**：早一档的次优解胜过晚一档的最优解。

## 5. 目标函数：字典序最小化

在第一个有解的 (档位, 生熟) 子档内，对所有可行组合按如下 key 取最小值：

$$
\mathrm{key}(d) = \Big(
\underbrace{[\mathrm{kcal}(d)+\hat c_{\mathrm{kcal}}>T]}_{\text{① 先分超没超}},
\underbrace{|\mathrm{kcal}(d)+\hat c_{\mathrm{kcal}}-T|}_{\text{② 再比接近度}},
\underbrace{\mathrm{na}(d)}_{\text{③ 钠}},
\underbrace{\mathrm{id}(p)}_{\text{④ 蛋白}},
\underbrace{\mathrm{id}(v_1)}_{\text{⑤ 蔬菜小}},
\underbrace{\mathrm{id}(v_2)}_{\text{⑥ 蔬菜大}}
\Big)
$$

这是**严格字典序**，不是加权和：第 ① 项的一档改进（从超标变成不超标）
压倒后面所有项的任何改进。目标热量是日额度的剩余，不是可随意越过的中位值；
酱汁热量计入后再比较，否则「700 ≤ 目标 701」的组合加一勺油醋汁变成 744，
日热量悄悄多 44 kcal。

第 ③ 项用的是**菜品钠**（不含酱汁）。第 ④–⑥ 项用 id 字典序而非菜库顺序，
保证菜库排序变化时结果稳定。主食 id 不进 key：同 key 时按菜库顺序取第一个。

## 6. MILP 建模

### 6.1 决策变量

对固定的 (档位, 生熟) 子档，定义二元变量：

$$
\begin{aligned}
x_p &\in \{0,1\}, & p \in \mathcal{P}' & \text{选哪道蛋白} \\
y_{ij} &\in \{0,1\}, & (i,j) \in \mathcal{Q}' & \text{选哪对蔬菜} \\
x_s &\in \{0,1\}, & s \in \mathcal{S}' & \text{选哪道主食} \\
o &\in \{0,1\}, & & \text{是否超目标} \\
z^+, z^- &\ge 0, & & \text{热量偏差的正/负部}
\end{aligned}
$$

其中 $\mathcal{P}',\mathcal{Q}',\mathcal{S}'$ 是经用时收缩与生熟过滤后的候选。约束
「各选一个」写为：

$$
\sum_{p} x_p = \sum_{(i,j)} y_{ij} = \sum_{s} x_s = 1
$$

用蔬菜**对**而非两个独立蔬菜变量，是为了把 $\mathrm{id}(v_1)<\mathrm{id}(v_2)$ 和一熟一生
编码进候选集，不必引入额外的序约束与异或约束。

### 6.2 整数化

菜库营养值都是 0.1 的整数倍。把蛋白、脂肪、碳水、油乘 10 转整数
（`prot10, fat10, carb10, oil10`），避免浮点判据在边界漂移；热量、钠、蔬菜克数本就是整数，无需缩放。

### 6.3 约束的线性化

热量、钠、蛋白、油、蔬菜克数天然线性，直接代入 §4 的公式即可（酱汁项是常数）。

**供能比是分式**，需交叉相乘转为线性。以脂肪为例：

$$
\frac{(\mathrm{fat}_{10}/10 + \hat c_{f10}/10)\cdot 9}{\mathrm{kcal}+\hat c_{\mathrm{kcal}}} \le 0.30
\;\Longleftrightarrow\;
9\,\mathrm{fat}_{10} - 3\,\mathrm{kcal} \le -9\hat c_{f10} + 3\hat c_{\mathrm{kcal}}
$$

碳水、蛋白同理：

$$
4\,\mathrm{carb}_{10} - 4\,\mathrm{kcal} \ge -4\hat c_{c10} + 4\hat c_{\mathrm{kcal}},
\qquad
4\,\mathrm{prot}_{10} - 2\,\mathrm{kcal} \le -4\hat c_{p10} + 2\hat c_{\mathrm{kcal}}
$$

**偏差绝对值**用正负部拆开。等式约束

$$
\mathrm{kcal} - z^+ + z^- = T - \hat c_{\mathrm{kcal}}
$$

保证 $z^+ - z^- = \mathrm{kcal}+\hat c_{\mathrm{kcal}}-T$，且非负域使二者之一必为 0，
于是 $|偏差| = z^+ + z^-$。

**是否超标**用大 M 约束：

$$
M\,o - z^+ \ge 0,\qquad M = \max(\lfloor\text{ceiling}\rfloor - T,\,1) + 1
$$

当 $z^+ > 0$ 时迫使 $o=1$；$z^+=0$ 时 $o$ 可取 0，因目标中 $o$ 的权重为正，最优必取 0。

### 6.4 字典序目标的权重编码

把 §5 的六项 key 压成单个线性目标 $c^\top x$，每层权重按「下一层取值域上界 + 1」放大：

$$
\begin{aligned}
w_s &= 1 \\
w_{v_2} &= (|\mathcal{S}'|+1)\,w_s \\
w_{v_1} &= (|\mathcal{Q}'|+1)\,w_{v_2} \\
w_p &= (|\mathcal{Q}'|+1)\,w_{v_1} \\
w_{na} &= (|\mathcal{P}'|+1)\,w_p \\
w_{abs} &= (N_{\max}+1)\,w_{na} \\
w_{over} &= (T+2)\,w_{abs} + 1
\end{aligned}
$$

这样任意上一层的一档改进都严格大于下层所有改进之和，单目标最优解即字典序最优解。
注意 $w_p$ 用的是 $|\mathcal{Q}'|$ 而非 $|\mathcal{P}'|$——它的下一位是 $v_1$。

目标函数为：

$$
\min\; c^\top x =
\underbrace{w_{over}\,o}_{\text{①}} + \underbrace{w_{abs}(z^+ + z^-)}_{\text{②}}
+ \underbrace{w_{na}\,\mathrm{na}(d)}_{\text{③}}
+ \underbrace{w_p\,\rho_p + w_{v_1}\rho_{v_1} + w_{v_2}\rho_{v_2} + w_s\,\rho_s}_{\text{④–⑥ + 主食 tie-break}}
$$

其中 $\rho$ 是 id 的排序秩。主食秩是极小权重的 tie-break，复现枚举「同 key 取第一个」的行为。

### 6.5 求解器设置

调用 `scipy.optimize.milp`，后端 HiGHS，必须设 `mip_rel_gap = 0`：

> HiGHS 默认相对间隙 $10^{-4}$。目标在 $10^{10}$ 量级时对应 $10^6$ 的绝对误差，
> 足以跨过字典序层级选出次优解。原型阶段曾因此产生 135 组差异。

scipy/numpy 在函数内导入，`SURVIVOR_SOLVER=milp` 时才加载；默认路径不依赖它们。

## 7. 两个后端的等价性与性能

`test_milp.py` 对八个维度（热量、蛋白、钠、用时、半成品、油、排除菜、冰箱食材）
取 2880 组参数，逐项比对菜品 id、放宽档名与六个统计字段：

```bash
uv run python survivor/scripts/test_milp.py
# MILP 等价性 OK：2880 组参数，两后端结果完全一致
```

warmup 后实测单次耗时（ms）：

| 场景       | 枚举（默认） |   MILP | 倍数 |
| ---------- | -----------: | -----: | ---: |
| 默认 701   |        1.320 | 11.280 | 8.5× |
| 第二餐 650 |        1.728 | 10.750 | 6.2× |
| 高蛋白 40  |        1.658 | 12.084 | 7.3× |
| 宽松 1500  |        0.696 |  5.846 | 8.4× |

MILP 慢 6–9 倍但**对组合数增长不敏感**：枚举随蔬菜数平方增长，MILP 仍是几十个二元变量。
因此默认保留枚举，MILP 作为可选后端：

```bash
SURVIVOR_SOLVER=milp uv run server/main.py
```

## 8. 实现陷阱清单

建模过程中踩过的六个坑，每个都对应源码的一条业务规则，**改动后必须重跑等价性测试**：

| #   | 陷阱                                               | 后果                                    |
| --- | -------------------------------------------------- | --------------------------------------- |
| 1   | 蔬菜对必须是按 id 去重的全有序对，含索引递减对     | 漏解，99 组差异                         |
| 2   | `mip_rel_gap` 默认 $10^{-4}$ 未归零                | $10^6$ 绝对误差，选出次优解，135 组差异 |
| 3   | 蛋白判据不含酱汁蛋白                               | 多解或无解                              |
| 4   | 用时上限只在 `strict` 档收缩候选集                 | 后档漏解                                |
| 5   | `veg` 档不做蔬菜克数约束；`oil` 只在非兜底档生效   | 兜底档无解或误放行                      |
| 6   | 分层权重按「下一位取值域上界 + 1」放大，不能按自身 | 上级改进被下级淹没                      |

另有两个跨后端一致性要求：

- **数据指纹缓存**：`query.load()` 按 `(mtime_ns, size)` 缓存 JSON，改 `data/` 后立即生效。
  所有调用方只读消费，不做原地修改。
- **加法顺序**：枚举后端 `_dish_stats()` 的八个标量按 `totals()` 的 `sum()` 顺序相加，
  舍入才逐位相同。

## 9. 代码索引

| 内容                                 | 文件                               |
| ------------------------------------ | ---------------------------------- |
| 候选池、生熟判定、营养合计、枚举后端 | `survivor/scripts/compose.py`      |
| 规则常量、日账、供能比               | `survivor/scripts/rules.py`        |
| MILP 后端                            | `survivor/scripts/compose_milp.py` |
| 等价性门禁                           | `survivor/scripts/test_milp.py`    |
| 数据指纹缓存                         | `survivor/scripts/query.py`        |
| API 求解入口（`meal.solve`）         | `server/api.py`                    |

常量：`FAT_ENERGY_MAX=0.30`、`CARB_ENERGY_MIN=0.40`、`PROTEIN_ENERGY_MAX=0.20`、
`VEG_PER_MEAL_G=(260,450)`、`MEAL_SODIUM_SHARE=0.42`、`OIL_FAT_PER_ML=0.92`。
