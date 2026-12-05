"""组餐问题的 MILP 后端：用 scipy 自带的 HiGHS 求 0-1 整数最优解。

与 `compose.compose()` 的接口和返回值完全一致（2880 组参数逐个比对零差异），
但走的是另一条路：把「1 蛋白 + 2 蔬菜 + 1 主食」建成 0-1 选择模型，
四道菜的营养、钠、油、蔬菜克数、供能比都是线性约束，
原实现的字典序判据（超目标 → 偏差 → 钠 → 蛋白 id → 蔬菜 id）
压成一个分层整数权重的目标函数，交给 HiGHS 一次性求最优。

为什么不设为默认：实测 MILP 比优化后的枚举慢 5~11 倍（枚举 1 ms 级，
MILP 6~13 ms），而结果完全等价。它存在的意义是——当菜库规模大到枚举
吃不消时（组合数随蔬菜数平方增长），MILP 的解法不变、仍是几十个二元变量。
默认路径保持零依赖，本模块用 `SURVIVOR_SOLVER=milp` 启用，
scipy / numpy 只在真正调用时才导入。

建模要点（每一条都对应原实现的一条业务规则，改了就必须重跑等价性测试）：

- `pools()` / `stock_ok()` / `exclude_ids` / `sauce_budget()` 直接复用 `compose`，
  不在本模块另写一套，否则数据一改两边就漂。
- 蔬菜对是**全有序对** `(i, j)`（`veg[i].id < veg[j].id`），不是索引递增对：
  菜库顺序不按 id 排，索引 5 的 id 可能小于索引 1 的，漏掉就选不出某些组合。
- 四档放宽（strict / time / energy / veg）按原顺序逐档求解，某档的
  用时 / 蔬菜克数 / 油 / 供能比开关与原实现逐项对齐；一档内先试
  「一熟一生」再试同类，找到可行解就返回。
- 数据全是 0.1 的倍数，营养值 ×10 转整数，避免浮点判据在边界上漂移。
- HiGHS 默认的 `mip_rel_gap=1e-4` 必须归零：目标在 1e10 量级，
  默认间隙对应 1e6 的绝对误差，足以跨过字典序层级选出次优解。
- 字典序目标按「低位权重乘以上一层取值域上界 + 1」逐层放大，
  保证任意上一层的一档改进都压过下层所有改进之和。
"""

from __future__ import annotations

import os

import compose
import rules

# 目标权重相对层级：over > 偏差 > 钠 > 蛋白 id > 蔬菜 id(小) > 蔬菜 id(大) > 主食顺序。
# 主食不进原 key，但同 key 时原实现按 pools 顺序取第一个，这里用极小权重复现。
_SOLVER_ENV = "SURVIVOR_SOLVER"


def enabled() -> bool:
    """是否把 MILP 设为默认求解器（环境变量 `SURVIVOR_SOLVER=milp`）。"""
    return os.environ.get(_SOLVER_ENV, "").strip().lower() == "milp"


def _dish_stats(r, veg_set):
    """一道菜参与筛选所需的整数标量，按 `compose.totals()` 的口径预聚合。"""
    n = r["nutrition"]
    return {
        "kcal": n["kcal"],
        "prot10": round(n["proteinG"] * 10),
        "fat10": round(n["fatG"] * 10),
        "carb10": round(n["carbG"] * 10),
        "na": n["sodiumMg"],
        "oil10": round(n["oilMl"] * 10),
        "veg": sum(it["g"] for it in r["ingredients"] if it["id"] in veg_set),
        "minutes": r["minutes"],
        "raw": compose.is_raw(r),
        "id": r["id"],
    }


def compose_milp(
    target_kcal,
    protein_min,
    sodium_meal_cap,
    max_minutes,
    have=None,
    allow_semi=False,
    oil_cap_ml=None,
    exclude_ids=None,
):
    """与 `compose.compose()` 同签名、同返回值：(菜品四元组, 放宽档名, 统计)。

    scipy / numpy 在函数内导入：默认路径不启用 MILP 时完全不加载这两个包。
    """
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp

    protein, veg, staple = compose.pools(allow_semi)
    stock = {i.lower() for i in have} if have else None
    excluded = set(exclude_ids or ())
    if excluded:
        protein = [r for r in protein if not any(it["id"] in excluded for it in r["ingredients"])]
    protein = [r for r in protein if compose.stock_ok(r, stock)]
    veg = [r for r in veg if compose.stock_ok(r, stock)]
    staple = [r for r in staple if compose.stock_ok(r, stock)]
    sauce = compose.sauce_budget()
    veg_lo, veg_hi = rules.VEG_PER_MEAL_G

    veg_set = compose.veg_ids()
    pv = [_dish_stats(r, veg_set) for r in protein]
    vv = [_dish_stats(r, veg_set) for r in veg]
    sv = [_dish_stats(r, veg_set) for r in staple]

    sk, sna = sauce["kcal"], sauce["sodiumMg"]
    sp10 = round(sauce["proteinG"] * 10)
    sf10 = round(sauce["fatG"] * 10)
    sc10 = round(sauce["carbG"] * 10)
    soil10 = round(sauce["oilMl"] * 10)

    # id 字典序用排序后的秩编码；主食不进原 key，按菜库顺序取秩做 tie-break。
    p_rank = {r["id"]: i for i, r in enumerate(sorted(protein, key=lambda r: r["id"]))}
    v_rank = {r["id"]: i for i, r in enumerate(sorted(veg, key=lambda r: r["id"]))}
    s_rank = {r["id"]: i for i, r in enumerate(staple)}

    # (档名, 用时上限, 供能比生效, 蔬菜克数生效, 油生效) —— 与 compose 逐项一致
    stages = (
        ("strict", max_minutes, True, True, True),
        ("time", None, True, True, True),
        ("energy", None, False, True, True),
        ("veg", None, False, False, False),
    )
    ceiling = max(target_kcal * 1.05, target_kcal + 100)

    for relax, minutes_cap, energy_ok, veg_ok, oil_ok in stages:
        # 用时上限只在 strict 档生效，直接收缩候选集
        p_ok = [i for i, v in enumerate(pv) if minutes_cap is None or v["minutes"] <= minutes_cap]
        v_ok = [i for i, v in enumerate(vv) if minutes_cap is None or v["minutes"] <= minutes_cap]
        s_ok = [i for i, v in enumerate(sv) if minutes_cap is None or v["minutes"] <= minutes_cap]

        for mixed in (True, False):
            # 全有序对：菜库顺序不按 id 排，索引递增的对会漏解
            pairs = [
                (i, j)
                for i in v_ok
                for j in v_ok
                if veg[i]["id"] < veg[j]["id"] and (not mixed or vv[i]["raw"] != vv[j]["raw"])
            ]
            pairs.sort(key=lambda ij: (veg[ij[0]]["id"], veg[ij[1]]["id"]))
            if not p_ok or not pairs or not s_ok:
                continue

            np_, nv_, ns_ = len(p_ok), len(pairs), len(s_ok)
            # 变量布局: [x_p(np), y_pair(nv), x_s(ns), over, zp, zn]
            nover, nzp, nzn = np_ + nv_ + ns_, np_ + nv_ + ns_ + 1, np_ + nv_ + ns_ + 2
            nvar = np_ + nv_ + ns_ + 3

            # 分层权重：每层乘以上一层取值域上界 + 1，保证上层一档改进压过下层所有改进
            w_s = 1
            w_v2 = (ns_ + 1) * w_s
            w_v1 = (nv_ + 1) * w_v2
            w_p = (nv_ + 1) * w_v1
            w_na = (np_ + 1) * w_p
            w_abs = (sodium_meal_cap + 1) * w_na
            w_over = (target_kcal + 2) * w_abs + 1

            c = np.zeros(nvar)
            for k, i in enumerate(p_ok):
                c[k] = w_p * p_rank[protein[i]["id"]] + w_na * pv[i]["na"]
            for k, (i, j) in enumerate(pairs):
                c[np_ + k] = (
                    w_v1 * v_rank[veg[i]["id"]]
                    + w_v2 * v_rank[veg[j]["id"]]
                    + w_na * (vv[i]["na"] + vv[j]["na"])
                )
            for k, i in enumerate(s_ok):
                c[np_ + nv_ + k] = w_s * s_rank[staple[i]["id"]] + w_na * sv[i]["na"]
            c[nover], c[nzp], c[nzn] = w_over, w_abs, w_abs

            rows, lbs, ubs = [], [], []

            def add(coef, lb, ub):
                rows.append(coef)
                lbs.append(lb)
                ubs.append(ub)

            for base, n in ((0, np_), (np_, nv_), (np_ + nv_, ns_)):
                coef = np.zeros(nvar)
                coef[base : base + n] = 1
                add(coef, 1, 1)

            def nut_coef(key, scale=1):
                coef = np.zeros(nvar)
                for k, i in enumerate(p_ok):
                    coef[k] = pv[i][key] * scale
                for k, (i, j) in enumerate(pairs):
                    coef[np_ + k] = (vv[i][key] + vv[j][key]) * scale
                for k, i in enumerate(s_ok):
                    coef[np_ + nv_ + k] = sv[i][key] * scale
                return coef

            add(nut_coef("kcal"), -np.inf, np.floor(ceiling) - sk)
            add(nut_coef("na"), -np.inf, sodium_meal_cap - sna)
            if oil_ok and oil_cap_ml is not None:
                add(nut_coef("oil10"), -np.inf, round((oil_cap_ml + 0.5) * 10) - soil10)
            if veg_ok:
                add(nut_coef("veg"), veg_lo, veg_hi)
            # 蛋白判据是四道菜的蛋白，不含酱汁
            add(nut_coef("prot10"), protein_min * 10, np.inf)
            if energy_ok:
                kc = nut_coef("kcal")
                add(nut_coef("fat10") * 9 - kc * 3, -np.inf, -sf10 * 9 + 3 * sk)
                add(nut_coef("carb10") * 4 - kc * 4, -4 * sc10 + 4 * sk, np.inf)
                add(nut_coef("prot10") * 4 - kc * 2, -np.inf, -sp10 * 4 + 2 * sk)

            # z = 含酱汁热量 − 目标 = zp − zn；over=1 当且仅当超目标
            coef = nut_coef("kcal")
            coef[nzp], coef[nzn] = -1, 1
            add(coef, target_kcal - sk, target_kcal - sk)
            M = max(np.floor(ceiling) - target_kcal, 1) + 1
            coef = np.zeros(nvar)
            coef[nover], coef[nzp] = M, -1
            add(coef, 0, np.inf)

            lb = np.zeros(nvar)
            ub = np.full(nvar, np.inf)
            ub[: np_ + nv_ + ns_] = 1
            ub[nover] = 1
            integ = np.zeros(nvar)
            integ[: np_ + nv_ + ns_] = 1
            integ[nover] = 1

            res = milp(
                c=c,
                integrality=integ,
                bounds=Bounds(lb, ub),
                constraints=LinearConstraint(np.array(rows), lbs, ubs),
                # 默认 1e-4 相对间隙在 1e10 量级目标上 = 1e6 绝对误差，会选出次优解
                options={"mip_rel_gap": 0.0},
            )
            if not res.success:
                continue
            x = res.x
            pi = next(i for i, k in enumerate(p_ok) if x[k] > 0.5)
            vi, vj = next((i, j) for k, (i, j) in enumerate(pairs) if x[np_ + k] > 0.5)
            si = next(i for i, k in enumerate(s_ok) if x[np_ + nv_ + k] > 0.5)
            dishes = [protein[pi], veg[vi], veg[vj], staple[si]]
            return dishes, relax, compose.totals(dishes, veg_set=veg_set)
    return None, "impossible", {}


def solve(
    target_kcal,
    protein_min,
    sodium_meal_cap,
    max_minutes,
    have=None,
    allow_semi=False,
    oil_cap_ml=None,
    exclude_ids=None,
):
    """统一入口：默认走枚举，设 `SURVIVOR_SOLVER=milp` 走 MILP。两者结果等价。"""
    if not enabled():
        return compose.compose(
            target_kcal,
            protein_min,
            sodium_meal_cap,
            max_minutes,
            have,
            allow_semi,
            oil_cap_ml,
            exclude_ids,
        )
    return compose_milp(
        target_kcal,
        protein_min,
        sodium_meal_cap,
        max_minutes,
        have,
        allow_semi,
        oil_cap_ml,
        exclude_ids,
    )
