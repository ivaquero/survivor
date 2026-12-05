"""一次跑完 data/ 与 scripts/ 的全部不变式。

    python scripts/selfcheck.py
    python scripts/selfcheck.py --json

十二段，顺序从底向上：id 闭合 → 计划不变式 → 供能比 → 日账闭合 → 周额度 → 钠折算 →
调味料账 → 食材钠账 → 价格表 → 保鲜期 → 水果表 → 重建一致。

前八段在本文件里算（供能比与日账调 `compose()` 真组几餐，调味料账从 `sodium.json` 反算
每道菜的加盐钠，食材钠账查「加盐 + 天然 = 合计」与标签钠的身份）；后四段分别调
`price.check()`、`shelf.check()`、`fruit.check()`，以及起子进程跑 `gen.py --check`
与 `build_plan.py --check`——判据写在各自脚本里，这里不复制一份，否则两处必然走样。

退出码：0 全过，1 有条目未过。改数据，不要改判据。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
from collections.abc import Callable
from typing import TypedDict

import compose
import fruit
import price
import query
import rules
import shelf

WEEK_CHECK_KEYS = ("saltWithinDensity", "weakMains", "semiAllowed")
SODIUM_TOLERANCE_MG = 1.0


class StageResult(TypedDict):
    stage: str
    ok: bool
    detail: str
    errors: list[str]


def _ingredients():
    d = query.load("ingredients.json")
    return d, {i["id"] for i in d["items"]}, {i["id"] for i in d["pantry"]}


def check_ids():
    """跨文件的 id 引用必须可解析。悬空引用是改数据后最常见的破法。"""
    _, items, pantry = _ingredients()
    names = items | pantry
    errs: list[str] = []

    recipes = query.load("recipes.json")
    plan = query.load("plan.json")
    overseas = query.load("overseas.json")
    sodium = query.load("sodium.json")
    equip = query.load("equipment.json")

    recipe_ids = {r["id"] for r in recipes["items"]}

    def need(ref, where):
        if ref not in names:
            errs.append(f"{where} 引用了不存在的食材 {ref}")

    for r in recipes["items"]:
        for g in r["ingredients"]:
            need(g["id"], f"recipes[{r['id']}].ingredients")
        for s in r["seasoning"]:
            need(s, f"recipes[{r['id']}].seasoning")

    for w in plan["weeks"]:
        for row in w.get("purchase") or []:
            need(row["item"], f"plan.weeks[{w['week']}].purchase")
        errs.extend(
            f"plan.weeks[{w['week']}] 引用了不存在的菜 {rid}"
            for rid in w.get("recipes") or []
            if rid not in recipe_ids
        )

    for o in overseas["ingredients"]:
        ref = o.get("refId")
        if ref:
            need(ref, f"overseas.ingredients[{o['id']}]")

    for s in overseas["seasonings"]:
        for ref in [s.get("refId"), *(s.get("replacedBy") or [])]:
            if ref:
                need(ref, f"overseas.seasonings[{s.get('id')}]")

    for p in overseas["semiProducts"]:
        errs.extend(
            f"overseas.semiProducts[{p.get('id')}] 引用了不存在的菜 {rid}"
            for rid in p.get("recipeIds") or []
            if rid not in recipe_ids
        )

    for s in sodium["items"]:
        if s.get("pantryId"):
            need(s["pantryId"], f"sodium[{s['id']}].pantryId")

    season_ids = {s["id"] for s in overseas["seasonings"]}
    errs.extend(
        f"sodium[{s['id']}].overseasId 指向不存在的对照 {s.get('overseasId')}"
        for s in sodium["items"]
        if s.get("overseasId") and s["overseasId"] not in season_ids
    )

    batch_ids = {b["id"] for b in equip["batches"]}
    errs.extend(
        f"plan.weeks[{w['week']}] 引用了不存在的厨具批次 {bid}"
        for w in plan["weeks"]
        for bid in w.get("equipmentBatches") or []
        if bid not in batch_ids
    )

    # 采购↔菜单闭环：weeklyBaseline 每周固定买，若没有一道菜（或早餐）用它，
    # 就是买了没处吃——豆腐曾经每周 2 块、0 道菜；猪前肉也曾如此。
    # 调料（pantry）不需检查，它们本来就常备、不占基线。
    ing, _, pantry_ids = _ingredients()
    used = {g["id"] for r in recipes["items"] for g in r["ingredients"]}
    used.update(iid for iid, _, _ in rules.BREAKFAST)
    orphan = []
    for b in (ing.get("weeklyBaseline") or {}).get("items") or []:
        iid = b["item"]
        if iid not in pantry_ids and iid not in used:
            orphan.append(iid)
            errs.append(
                f"weeklyBaseline 每周买 {b.get('note') or iid}（{iid}），"
                f"但早餐与 {len(recipe_ids)} 道菜里没有一道用它——买了没处吃"
            )

    # 薯类是主食，不是蔬菜：烤蔬菜盘 355 g 里 200 g 土豆，若全算蔬菜，
    # 「两格蔬菜达标」里近一半是淀粉，主食格还另有米——碳水两头进账。
    overlap = compose.STARCH_IDS & compose.veg_ids()
    if overlap:
        errs.append(f"薯类 {'、'.join(sorted(overlap))} 同时算在蔬菜与淀粉里——碳水会两头进账")
    tray = next((r for r in recipes["items"] if r["id"] == "roast-veg-tray"), None)
    if tray:
        veg_in = sum(g["g"] for g in tray["ingredients"] if g["id"] in compose.veg_ids())
        starch_in = sum(g["g"] for g in tray["ingredients"] if g["id"] in compose.STARCH_IDS)
        got = compose.totals([tray])
        if got["vegG"] != veg_in or got["starchG"] != starch_in:
            errs.append(
                f"烤蔬菜盘的蔬菜/淀粉拆错：账上 {got['vegG']}/{got['starchG']} g，"
                f"配料应是 {veg_in}/{starch_in} g"
            )

    # 组餐池可达性：菜库里有菜永远排不出来，界面却显示「48 道菜」，是隐性欺骗。
    # 两道豁免是有意为之，理由必须写在这里；第三道不可达就说明归类写了或加错了菜。
    #   sheet-pan-chicken：自带鸡腿的主食盘本身就是一餐（36 g 蛋白），
    #     若当主食格再拼一份蛋白就是两顿饭的量，pools() 用 not complete(r) 排除。
    #   semi-salad-protein：净菜沙拉 + 2 枚蛋（100 g），当蔬菜格会破坏「正餐不排蛋」。
    pool_exempt = {"sheet-pan-chicken", "semi-salad-protein"}
    reachable = set()
    for pool in compose.pools(allow_semi=True):
        reachable.update(r["id"] for r in pool)
    unreachable = recipe_ids - reachable - pool_exempt
    if unreachable:
        errs.append(
            f"这些菜进不了任何组餐池：{'、'.join(sorted(unreachable))}——"
            "改 group/role 让它可达，或写进 pool_exempt 并说明为什么豁免"
        )
    missing_exempt = pool_exempt - recipe_ids
    if missing_exempt:
        errs.append(f"豁免的菜已不在菜库：{'、'.join(sorted(missing_exempt))}——删掉理由或恢复菜")

    detail = (
        f"{len(items)} 项食材 + {len(pantry)} 项调料、"
        f"{len(recipe_ids)} 道菜（{len(reachable)} 道可组餐 / {len(pool_exempt)} 道有意豁免）、"
        f"{len(plan['weeks'])} 周采购，已逐条回查；"
        + (
            "周基线有 " + "、".join(orphan) + " 无消费路径"
            if orphan
            else "周基线每项都有菜或早餐消费"
        )
        + "；薯类已从蔬菜克数折出"
    )
    return errs, detail


def check_plan():
    """周计划的骨架约束：周号连续、每周达标、半成品不提前出现。"""
    plan = query.load("plan.json")
    recipes = query.load("recipes.json")
    std = plan["standards"]
    by_id = {r["id"]: r for r in recipes["items"]}
    weeks = plan["weeks"]
    errs: list[str] = []

    ing = query.load("ingredients.json")
    base_rows = (ing.get("weeklyBaseline") or {}).get("items") or []
    base_ids = [b["item"] for b in base_rows]
    item_ids = {i["id"] for i in ing["items"]}
    if not base_ids:
        # 空基线会让「每周固定周转」这条判据永远通过——等于没有这一层
        errs.append("ingredients.weeklyBaseline.items 为空：固定周转层不能空着")
    errs.extend(
        f"weeklyBaseline 引用了不存在的食材 {b['item']}"
        for b in base_rows
        if b["item"] not in item_ids
    )

    numbers = [w["week"] for w in weeks]
    if numbers != list(range(len(weeks))):
        errs.append(f"周号应连续 0..{len(weeks) - 1}，实为 {numbers}")

    if weeks and weeks[0].get("recipes"):
        errs.append("第 0 周是铺料周，不应排菜谱")

    for w in weeks:
        n = w["week"]
        chk = w.get("checks") or {}
        dishes = w.get("recipes") or []

        errs.extend(f"第 {n} 周缺 checks.{key}" for key in WEEK_CHECK_KEYS if key not in chk)
        if chk.get("saltWithinDensity") is not True:
            errs.append(
                f"第 {n} 周有菜的加盐密度超过 {std['saltDensityMaxPct']}%——"
                "档位按份量给，超了说明有一道菜的盐没跟着克数走"
            )
        if chk.get("semiAllowed") is not True:
            errs.append(f"第 {n} 周的半成品时点不合规（semiAllowed=false）")

        weak = chk.get("weakMains")
        if not isinstance(weak, int) or weak < 0 or weak > len(dishes):
            errs.append(f"第 {n} 周 checks.weakMains={weak!r} 不是 0–{len(dishes)} 的整数")

        if len(dishes) > std["maxRecipesPerWeek"]:
            errs.append(f"第 {n} 周 {len(dishes)} 道菜，超过上限 {std['maxRecipesPerWeek']}")

        stats = w.get("stats") or {}
        if stats and stats.get("dishes") != len(dishes):
            errs.append(f"第 {n} 周 stats.dishes={stats.get('dishes')} 与菜谱数 {len(dishes)} 不符")
        if stats and stats.get("weakMains") != weak:
            errs.append(f"第 {n} 周 stats.weakMains 与 checks.weakMains 不符")

        errs.extend(
            f"第 {n} 周采购 {row['item']} 的 units 不是正整数：{row.get('units')!r}"
            for row in w.get("purchase") or []
            if not isinstance(row.get("units"), int) or row["units"] < 1
        )

        purchase = w.get("purchase") or []
        if n >= 1:
            # 采购不能被当周练习集「抽到什么买什么」：基线项必须每周都在
            have = {row["item"] for row in purchase}
            lacking = [i for i in base_ids if i not in have]
            if lacking:
                errs.append(
                    f"第 {n} 周采购缺固定周转项：{'、'.join(lacking)}"
                    "（基线独立于当周菜谱，不能只由练习集推出来）"
                )
        errs.extend(
            f"第 {n} 周 {row['item']} 的 units {row['units']} 小于基线 {row['baselineUnits']}"
            for row in purchase
            if row.get("baselineUnits") and row["units"] < row["baselineUnits"]
        )

        if n < std["semiFromWeek"]:
            errs.extend(
                f"第 {n} 周早于半成品起始周 {std['semiFromWeek']}，却排了 {rid}"
                for rid in dishes
                if rid in by_id and by_id[rid]["line"] == "semi"
            )

    total = sum(len(w.get("recipes") or []) for w in weeks)
    weak = sum((w.get("checks") or {}).get("weakMains") or 0 for w in weeks)
    cap = std.get("weakMainsMax")
    if not isinstance(cap, int):
        # 没有上限的「已知项」会一直涨下去：12 道是已知，30 道也会被当成已知
        errs.append("standards 缺 weakMainsMax：主菜蛋白的门槛没有上限就不是门槛")
    elif weak > cap:
        errs.append(
            f"主菜蛋白不足的条目 {weak} 道，超过上限 {cap}：新菜要么补到 "
            f"{std['proteinMinPerDishG']:g} g 蛋白以上，要么改大 weakMainsMax 并写明理由"
        )
    detail = (
        f"{len(weeks)} 周 / {total} 道菜，单菜加盐密度全部在 "
        f"{std['saltDensityMaxPct']}% 内，每周含 {len(base_ids)} 项固定周转"
    )
    if weak:
        detail += (
            f"；{weak} 道主菜蛋白低于 {std['proteinMinPerDishG']:g} g"
            f"（上限 {cap if isinstance(cap, int) else '?'}，集中在鸡蛋与半成品主题）"
        )
    return errs, detail


def check_sodium():
    """钠的折算是线性的：1 g 盐 = 400 mg 钠。三处写同一个数，必须对得上。"""
    sodium = query.load("sodium.json")
    plan = query.load("plan.json")
    std = plan["standards"]
    conv = sodium.get("conversion") or {}
    errs: list[str] = []

    if conv.get("saltGToSodiumMg") != rules.SALT_TO_SODIUM:
        errs.append(
            f"sodium.conversion.saltGToSodiumMg={conv.get('saltGToSodiumMg')} "
            f"与 rules.SALT_TO_SODIUM={rules.SALT_TO_SODIUM} 不一致"
        )
    if conv.get("dailySodiumLimitMg") != std["sodiumMgPerDay"]:
        errs.append(
            f"sodium.conversion.dailySodiumLimitMg={conv.get('dailySodiumLimitMg')} "
            f"与 standards.sodiumMgPerDay={std['sodiumMgPerDay']} 不一致"
        )
    want_daily = rules.salt_to_sodium(std["saltGPerDay"])
    if want_daily != std["sodiumMgPerDay"]:
        errs.append(
            f"每日盐 {std['saltGPerDay']} g 折合 {want_daily} mg，"
            f"与 standards.sodiumMgPerDay={std['sodiumMgPerDay']} 不一致"
        )

    daily = std["sodiumMgPerDay"]
    for it in sodium["items"]:
        lo, hi = it["sodiumMg"]
        want = [round(lo / daily * 100), round(hi / daily * 100)]
        if want != it["percentOfDailyLimit"]:
            errs.append(
                f"sodium[{it['id']}].percentOfDailyLimit={it['percentOfDailyLimit']}，"
                f"按 {daily} mg 应为 {want}"
            )
        for mg in (lo, hi):
            back = rules.sodium_to_salt(mg) * rules.SALT_TO_SODIUM
            if abs(back - mg) > SODIUM_TOLERANCE_MG:
                errs.append(f"sodium[{it['id']}] 盐钠往返偏差：{mg} mg 折回 {back:.1f} mg")

    return (
        errs,
        f"{len(sodium['items'])} 项调料，按 1 g 盐 = {rules.SALT_TO_SODIUM} mg 钠往返核对",
    )


def check_price():
    """价格表与采购表的闭合，判据在 price.py 里。"""
    errs = price.check()
    if errs:
        return errs, "价格表未闭合，跳过统计"
    _, priced, _ = price.indexes()
    m = price.load()
    return (
        errs,
        f"{len(priced)} 项价格、{len(m['classes'])} 个品类的渠道 / 季节 / 天气系数",
    )


def check_shelf():
    """保鲜期字段的闭合，判据在 shelf.py 里。"""
    errs = shelf.check()
    if errs:
        return errs, "保鲜期字段未闭合，跳过统计"
    d = shelf.load()
    b = shelf.basis(d)
    need = sum(
        1
        for it in d["items"]
        if shelf.effective_days(it, b) < b["weeklyWindowDays"] and shelf.freezeable(it)
    )
    return (
        errs,
        f"{len(d['items'])} 项温区、{len(shelf.RISKS)} 档风险折价，{need} 项撑不到下轮采购",
    )


def check_fruit():
    """水果品种表的闭合，判据在 fruit.py 里。"""
    errs = fruit.check()
    if errs:
        return errs, "水果品种表未闭合，跳过统计"
    d = fruit.load()
    vs = d["varieties"]
    backbone = sum(1 for v in vs if v["role"] == "backbone")
    b = fruit.basis(d)
    # 采购单的 fruit 行必须跟着日账的克数走。build_plan.py 曾把每日克数写死 200，
    # 而 fruit.json 是 250：日账按 250 记热量、采购按 200 出单，一周差 25%。
    # 这里从两份产物反算，不依赖生成器的内部常量，任一侧漂移都能拦住。
    ing = query.load("ingredients.json")
    if d["dailyBasisG"] != ing["servingBasis"]["fruit_g"]:
        errs.append(
            f"fruit.dailyBasisG {d['dailyBasisG']} 与 ingredients.servingBasis.fruit_g "
            f"{ing['servingBasis']['fruit_g']} 不一致"
        )
    plan = query.load("plan.json")
    edible = 0.78  # build_plan.FRUIT_EDIBLE，fruit.check 已守住月度中位落在容差内
    for w in plan["weeks"]:
        row = next((x for x in (w.get("purchase") or []) if x["item"] == "fruit"), None)
        if not row:
            continue
        want = round(b["weekG"] / edible)
        if row["needG"] != want:
            errs.append(
                f"plan.weeks[{w['week']}].fruit.needG {row['needG']} 与日账 "
                f"{b['dailyG']} g × {b['weekDays']} 天 ÷ {edible} = {want} 不符"
            )
    detail = f"{len(vs)} 个品种，骨架 {backbone} 项，12 个月都有可行组合"
    return errs, f"{detail}，每日 {b['dailyG']} g"


def check_rebuild():
    """JSON 必须能由 `gen.py` 与 `build_plan.py` 重建。

    判据在两个生成器自己的 `--check` 里（逐字节比、不写盘），这里只起子进程并把
    结论转述出来。这一段的用处是把「手工改过 JSON」与「改了 gen.py 忘了重跑」
    从「数据看着没问题」里挑出来——前六段都发现不了它们。
    """
    here = pathlib.Path(__file__).resolve().parent
    errs: list[str] = []
    outs: list[str] = []
    for script in ("gen.py", "build_plan.py"):
        proc = subprocess.run(
            [sys.executable, str(here / script), "--check"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        lines = [ln.strip() for ln in (proc.stdout + proc.stderr).splitlines() if ln.strip()]
        if proc.returncode == 0:
            outs.append(lines[-1].removeprefix("✓ ") if lines else script)
        else:
            errs.append(f"{script} --check 未过（exit {proc.returncode}）：" + "；".join(lines))
    if errs:
        return errs, "无法由脚本重建，先确认 JSON 不是手工改的"
    return errs, "；".join(outs)


def check_energy():
    """一餐的供能比：脂肪 ≤ 30%、碳水 ≥ 40%。

    按**一餐**算，不按单道菜算。一份鸡腿排 280 kcal、碳水 0，单菜口径下脂肪恒为
    65%——那是「一道菜只占餐盘四分之一」的结果，不是菜错了；按单菜判，几乎所有菜
    没有一道能过，判据就成了摆设。

    做法是用 `compose()` 跑五个热量目标，看它真能组出什么。这比逐菜算更贴近用户：
    用户吃的是一餐，不是一道菜。任何一档落到 `relax="energy"`，说明库里凑不出
    合格的组合，那就是数据债，要改菜或加低脂蛋白，不是改判据。

    单道菜只做提示：脂肪供能 > 60% 的是「它自己就是油」（全蛋、肥肉、油炸），
    配餐时会被优先排除，列出来是为了让人知道该改哪几道。
    """
    errs: list[str] = []
    rows: list[str] = []
    # 目标覆盖真实会出现的区间：日额度倒推的 701 上下各一档，外加两端的极端
    for target in (550, 650, 701, 900, 1050):
        # 默认蛋白下限 30 g 是按日目标 701 kcal 定的；550 这种小目标若照样
        # 强塞 30 g，蛋白供能必然顶到 21%，与 20% 上限打架。按目标热量同比例
        # 缩放下限，测的才是「这个热量点库里有没有合格组合」。
        pmin = min(30.0, round(target * 30 / rules.meal_kcal_target(), 1))
        dishes, relax, _ = compose.compose(
            target,
            pmin,
            rules.meal_sodium_cap(),
            45,
        )
        if not dishes:
            errs.append(
                f"目标 {target} kcal 凑不出组合（蛋白 {pmin} g / 一餐钠 {rules.meal_sodium_cap()} mg）"
            )
            continue
        t = compose.totals(dishes, compose.pick_sauce(dishes))
        e = rules.energy_ratio(t)
        rows.append(
            f"{target}→脂 {e['fat']:.0%}/碳 {e['carb']:.0%}/蛋 {e['protein']:.0%}"
            + ("（放宽了）" if relax != "strict" else "")
        )
        if relax == "energy":
            errs.append(
                f"目标 {target} kcal 只能靠放宽供能比凑出："
                f"蛋白 {e['protein']:.0%}、脂肪 {e['fat']:.0%}、碳水 {e['carb']:.0%}，"
                "需要加低脂蛋白（鸡胸 / 虾 / 豆腐）或减主食旁的油"
            )
        if e["fat"] > rules.FAT_ENERGY_MAX + 0.01:
            errs.append(
                f"目标 {target} kcal 的一餐脂肪供能 {e['fat']:.0%}，超 "
                f"{rules.FAT_ENERGY_MAX:.0%}：{'、'.join(r['name'] for r in dishes)}"
            )
        if e["carb"] < rules.CARB_ENERGY_MIN - 0.01:
            errs.append(
                f"目标 {target} kcal 的一餐碳水供能 {e['carb']:.0%}，低于 "
                f"{rules.CARB_ENERGY_MIN:.0%}：{'、'.join(r['name'] for r in dishes)}"
            )
        # 蛋白上限：滑杆可以把它顶上去，但一餐 20% 以内是硬线，与脂肪同理
        if e["protein"] > rules.PROTEIN_ENERGY_MAX + 0.01:
            errs.append(
                f"目标 {target} kcal 的一餐蛋白供能 {e['protein']:.0%}，超 "
                f"{rules.PROTEIN_ENERGY_MAX:.0%}：{'、'.join(r['name'] for r in dishes)}"
            )
        veg_lo, veg_hi = rules.VEG_PER_MEAL_G
        if not (veg_lo <= t["vegG"] <= veg_hi):
            errs.append(
                f"目标 {target} kcal 的两格蔬菜 {t['vegG']} g，不在 "
                f"{veg_lo}~{veg_hi} g 内：{'、'.join(r['name'] for r in dishes)}"
            )

    # 蛋白组覆盖：指南要鱼每周 2 次、畜禽肉 300~500 g，还要豆制品替代。
    # 库里如果只剩蛋能组出合格的一餐，菜单就会天天是蛋——每项判据都过，
    # 结构上却失衡。逐组把其他组的主料排除，看每一组在 701 档能否组出。
    protein_pool, _, _ = compose.pools(False)
    group_of = {r["id"]: r["group"] for r in protein_pool}
    present = sorted(set(group_of.values()))
    covered = []
    for g in present:
        target_ids = {
            it["id"]
            for r in protein_pool
            if group_of[r["id"]] == g
            for it in r["ingredients"]
            if it["id"] in compose.protein_ids()
        }
        # 共享主料（鸡蛋既在 egg 组、也在 red-meat 的肉末蒸蛋里）不能被排除，
        # 否则目标组自己的菜也一起被赶出池子。
        others = {
            it["id"]
            for r in protein_pool
            if group_of[r["id"]] != g
            for it in r["ingredients"]
            if it["id"] in compose.protein_ids() and it["id"] not in target_ids
        }
        d, _, _ = compose.compose(
            rules.meal_kcal_target(),
            30.0,
            rules.meal_sodium_cap(),
            45,
            exclude_ids=others,
        )
        if d:
            covered.append(g)
        else:
            errs.append(
                f"蛋白组 {g} 在日目标 {rules.meal_kcal_target()} kcal 下凑不出一餐——轮换会缺这一格"
            )

    greasy = [
        r["name"]
        for r in query.load("recipes.json")["items"]
        if (rules.energy_ratio(r["nutrition"])["fat"] > rules.DISH_FAT_WARN)
    ]
    detail = "；".join(rows)
    detail += f"；蛋白组 {len(covered)}/{len(present)} 可组（{'、'.join(covered)}）"
    if greasy:
        detail += f"；单菜脂肪 >{rules.DISH_FAT_WARN:.0%} 的 {len(greasy)} 道（配餐时优先排除）"
    return errs, detail


SALT_TEXT = re.compile(r"盐\s*([0-9]+(?:\.[0-9]+)?)\s*g")


def check_seasoning():
    """调味料的钠账：每道菜的钠必须等于它自己列的调味料折算。

    这是「酱油的盐」这类问题的门禁。`recipe_nutrition` 只认 `seasoning` 里出现的 id，
    任何没登记的调味料都会让钠静默为 0——一道用 5 ml 生抽的菜和一道只用盐的菜会显示
    同样的钠，而实差 160 mg，且判断语会说它「达标」。

    反算的输入是 `sodium.json` 的 `dishSaltG`（调味料）与 `rules.salt_dose()`
    （盐按份量给），不 import `gen.py`：若两边都由同一份实现算，校验就成了
    「代码与自己一致」，改错了也一起错。
    """
    sodium = query.load("sodium.json")
    recipes = query.load("recipes.json")
    conv = rules.SALT_TO_SODIUM
    by_id = {s["id"]: s for s in sodium["items"]}
    neutral = set(sodium.get("noSodiumSeasonings") or [])
    errs: list[str] = []

    if not neutral:
        errs.append(
            "sodium.noSodiumSeasonings 为空：黑胡椒、柠檬这类无钠项无处安放，只能被当成漏登记"
        )

    for it in sodium["items"]:
        salt = it.get("dishSaltG")
        na = it.get("dishSodiumMg")
        if not it.get("dishDose") or salt is None or na is None:
            errs.append(
                f"sodium[{it['id']}] 缺 dishDose / dishSaltG / dishSodiumMg，菜谱记不了它的账"
            )
            continue
        if round(salt * conv) != na:
            errs.append(
                f"sodium[{it['id']}].dishSodiumMg={na}，按 {salt} g 盐应为 {round(salt * conv)}"
            )
        if salt > max(it["saltEquivalentG"]):
            errs.append(
                f"sodium[{it['id']}] 下锅折盐 {salt} g 超过一汤匙的 "
                f"{max(it['saltEquivalentG'])} g：下锅量不该比对照量还咸"
            )

    for r in recipes["items"]:
        unknown = set(r["seasoning"]) - by_id.keys() - neutral
        if unknown:
            errs.append(
                f"recipes[{r['id']}] 的调味料 {sorted(unknown)} 不在 sodium.json，"
                "也没登记为无钠——它的钠会被静默记为 0"
            )
            continue

        # 盐按份量给（`rules.salt_dose`），其余调味料按下锅量给固定值。
        # 多份的菜（拆鸡三吃）只在整锅里放一次盐，所以盐按「每份」直接取，
        # 其余调味料按整锅折再除份数——两者不能混成一个和。
        per_serving = (
            sum(by_id[s]["dishSaltG"] for s in r["seasoning"] if s in by_id and s != "salt")
            / r["nutrition"]["servings"]
        )
        if "salt" in r["seasoning"]:
            per_serving += rules.salt_dose(r["nutrition"]["servingG"])
        want_salt = per_serving
        want = round(want_salt * conv)
        got = r["nutrition"]["sodiumAddedMg"]
        if got != want:
            errs.append(
                f"recipes[{r['id']}] 加盐钠 {got} mg，按调味料应为 {want} mg"
                f"（折盐 {want_salt:.2f} g，份量 {r['nutrition']['servingG']} g）"
            )

        # 文案里写了克数就要和账对上：写 1 g 记 0.2 g，照做的人会比账多吃五倍盐
        m = SALT_TEXT.search(r.get("params") or "")
        if m and abs(float(m.group(1)) - want_salt) > 0.005:
            errs.append(
                f"recipes[{r['id']}].params 写「盐 {m.group(1)} g」，实际按 {want_salt:.2f} g 记账"
            )

    return (
        errs,
        f"{len(recipes['items'])} 道菜的加盐钠按 {len(by_id)} 项调味料逐项反算，"
        f"{len(neutral)} 项无钠调味料豁免",
    )


def check_natural():
    """食材自带的钠与半成品标签钠必须进账，且「按标签估」的身份不能丢。

    三件事分开查，因为它们是三种不同的错法：

    1. 每项食材都要有 `sodiumMgPer100g`。缺了会默认为 0，一道水煮虾和一道清水
       煮菜的钠就一样了——单看菜谱看不出来，只有日账会莫名偏低。
    2. 每道菜的 `sodiumMg` 必须等于「加盐 + 天然」。两个数分开存是为了让判据能
       分开用，但合起来才是吃下去的量；对不上说明有一条路径漏算了。
    3. `sodiumBasis` 必须跟着配料走，不能跟着菜谱的 `line` 走。`foil-fish` 是
       raw 线的菜，主料却是调味鱼排（标签钠 400 mg/100 g）——按 line 判会把它
       当生鲜菜显示 200 mg，实际 720 mg，而且不会触发任何提示。
    """
    ing = query.load("ingredients.json")
    recipes = query.load("recipes.json")
    errs: list[str] = []

    basis_of = {}
    for it in [*ing["items"], *ing["pantry"]]:
        n = it["nutrition"]
        na = n.get("sodiumMgPer100g")
        if not isinstance(na, int) or na < 0:
            errs.append(f"ingredients[{it['id']}] 缺 sodiumMgPer100g：它的钠会静默记 0")
            continue
        b = n.get("sodiumBasis")
        if b not in ("table", "label"):
            errs.append(f"ingredients[{it['id']}].sodiumBasis={b!r} 只能是 table 或 label")
            continue
        if it["id"] == "salt" and na != 0:
            errs.append("salt 的 sodiumMgPer100g 必须为 0：它的钠由下锅量单独记账")
        basis_of[it["id"]] = b

    for r in recipes["items"]:
        n = r["nutrition"]
        added, nat, tot = n["sodiumAddedMg"], n["sodiumNaturalMg"], n["sodiumMg"]
        if abs(added + nat - tot) > 1:
            errs.append(f"recipes[{r['id']}] 钠不闭合：加盐 {added} + 天然 {nat} ≠ 合计 {tot}")
        if nat <= 0:
            errs.append(f"recipes[{r['id']}] 天然钠为 0：库里没有零钠食材的菜，多半是漏了用量克数")
        want = (
            "label" if any(basis_of.get(i["id"]) == "label" for i in r["ingredients"]) else "table"
        )
        if n.get("sodiumBasis") != want:
            errs.append(
                f"recipes[{r['id']}].sodiumBasis={n.get('sodiumBasis')!r}，"
                f"按配料应为 {want!r}——用带标签钠的食材却标成生鲜，界面就不会提示误差"
            )

    labeled = sum(1 for r in recipes["items"] if r["nutrition"].get("sodiumBasis") == "label")
    return (
        errs,
        f"{len(basis_of)} 项食材的钠已登记（{labeled} 道菜用到标签钠），每道菜的合计 = 加盐 + 天然",
    )


def sample_day():
    """真组一天两餐：第二餐按剩余额度，且排除当天已吃过的主料。

    日账段与周账段共用这份样本——各组各的会出现「日账过了周账没过」却说不清
    差在哪。返回 (错误, 两餐合计)。
    """
    errs: list[str] = []
    meals: list[dict] = []
    budget = rules.day_budget([])
    for i in range(rules.MEALS_PER_DAY):
        cap = budget["sodium"]["nextMealCap"]
        lefts = max(1, budget["mealsLeft"])
        kcal = round(budget["kcal"]["left"] / lefts)
        dishes, relax, _ = compose.compose(
            kcal,
            30.0,
            cap,
            45,
            oil_cap_ml=budget["oil"]["left"] / rules.OIL_FAT_PER_ML,
            exclude_ids=budget["usedMainIds"],
        )
        if not dishes:
            errs.append(
                f"第 {i + 1} 餐凑不出组合（钠剩 {cap} mg、油剩 {budget['oil']['left']:.0f} g、"
                f"热量剩 {budget['kcal']['left']:.0f} kcal）——放宽顺序走完之后仍无解"
            )
            break
        t = compose.totals(dishes, compose.pick_sauce(dishes))
        t["relax"] = relax
        meals.append(t)
        budget = rules.day_budget(meals)
    return errs, meals


def check_day():
    """日账闭合：两餐 + 早餐 + 撒盐预留必须落在日额度之内。

    这是「每条判据都对、加起来超了」的门禁。判据是天的，账也必须是天的：
    `day_budget()` 以前只收一餐，两餐各按上限组、各自合格，一天能到 145%；
    改完只看一餐的日账也一样——两餐制的第二餐在模型里没有位置。

    三项都要过：「收得全」（账上两餐之和等于逐餐再求一遍）、「没超额度」
    （钠、油、热量）、「不重复」（同一主料一天内不出现两次，早餐那枚蛋也不在正餐）。
    只查超没超的话，少算一餐的账（原来的 bug）永远显示不超，照样放行。
    """
    errs, meals = sample_day()
    if len(meals) < rules.MEALS_PER_DAY:
        return errs, "两餐没能都组出来，闭合无从验起"

    day = rules.day_budget(meals)

    # 先查「收得全」，再查「超没超」。只查超没超是查不出少算的：日账以前只收一餐，
    # 账单永远显示不超，越算越安心。这里从产物独立再求一遍和，与账上的数对。
    na_parts = round(sum(m.get("sodiumMg", 0) for m in meals))
    if day["sodium"]["meal"]["used"] != na_parts:
        errs.append(
            f"日账里两餐合计 {day['sodium']['meal']['used']} mg 钠，"
            f"实际组出来的两餐是 {na_parts} mg——有餐没进账"
        )
    if day["mealCount"] != len(meals):
        errs.append(f"日账记了 {day['mealCount']} 餐，实际组了 {len(meals)} 餐")
    # 蛋类周额度 300~350 g（每天 1 枚），早餐那枚已经用掉七分之一。正餐再选蛋
    # 就是一天 5 枚、胆固醇 1000 mg——每项判据都合格，加起来却超了指南 3 倍。
    # 同一主料一天内不重复，且早餐的蛋不能出现在正餐。
    seen: set[str] = set()
    for i, m in enumerate(meals, 1):
        mains = set(m.get("mainIds") or ())
        if "eggs" in mains:
            errs.append(f"第 {i} 餐主料含鸡蛋——早餐已经有一枚，再吃就超蛋类周额度")
        repeat = mains & seen
        if repeat:
            errs.append(f"第 {i} 餐重复了前面吃过的主料 {'、'.join(sorted(repeat))}")
        seen.update(mains)
    kc_parts = round(sum(m.get("kcal", 0) for m in meals) + day["breakfastKcal"] + day["fruitKcal"])
    if abs(day["kcal"]["used"] - kc_parts) > 1:
        errs.append(
            f"日账热量 {day['kcal']['used']} kcal，"
            f"两餐 + 早餐 {day['breakfastKcal']} + 水果 {day['fruitKcal']} 是 {kc_parts} kcal"
        )
    # nextMealCap 是第二餐真正的闸门，接口拿它当下一餐的钠上限。算错一点，第二餐
    # 就超一点，而「超一点」在账上要等到晚饭后才看得见。按定义再求一遍。
    want_cap = round(
        min(
            max(0.0, day["sodium"]["limit"] - day["sodium"]["used"]),
            rules.meal_sodium_cap(),
        )
    )
    if day["sodium"]["nextMealCap"] != want_cap:
        errs.append(
            f"下一餐钠上限报的是 {day['sodium']['nextMealCap']} mg，"
            f"按「剩余与单餐上限取小」应是 {want_cap} mg"
        )

    for key, label, tol in (("sodium", "钠", 0), ("oil", "油", 0.4), ("kcal", "热量", 0)):
        if day[key]["used"] > day[key]["limit"] + tol:
            errs.append(
                f"两餐 + 早餐 + 预留的{label} {day[key]['used']} 超日额度 {day[key]['limit']}"
                f"（{day[key]['pct']}%）"
            )
    veg_lo, veg_hi = rules.VEG_PER_MEAL_G
    for i, m in enumerate(meals, 1):
        if not (veg_lo <= m["vegG"] <= veg_hi):
            errs.append(f"第 {i} 餐蔬菜 {m['vegG']} g，不在 {veg_lo}~{veg_hi} g 内")

    detail = (
        f"两餐 {meals[0]['kcal']}+{meals[1]['kcal']} kcal · 钠 {day['sodium']['used']}/"
        f"{day['sodium']['limit']} mg（{day['sodium']['pct']}%）· 油 {day['oil']['used']:.0f}/"
        f"{day['oil']['limit']} g · 热量 {day['kcal']['used']}/{day['kcal']['limit']} kcal"
        f"（{day['kcal']['pct']}%）· 蔬菜 {day['veg']['used']} g"
    )
    return errs, detail


def check_week():
    """周账：指南按周给的几条，不能只写在文档里。

    拿 sample_day() 组出的两餐当一周里两天的样本喂给 week_budget()。守三件事：
    蛋的周额度（早餐 7 枚正好用满，正餐不许再吃）、鱼至少两次、畜禽肉不超 500 g。
    还要从 totals 的 groupG 逐餐反算肉与鱼，防止周账算错还自我一致——那是
    前几轮踩过的坑：代码改了、账跟着改，两边对得上却都不是事实。
    """
    errs, meals = sample_day()
    if len(meals) < rules.MEALS_PER_DAY:
        return errs, "两餐没能都组出来，周账无从验起"

    days = [meals, meals]  # 同一套两餐当一周里两天：鱼两次达标，肉两餐不超上限
    week = rules.week_budget(days)

    # 用 .get 而不是 []：数据源整列缺失时该报「周账对不上」，不是抛 KeyError 让自检崩掉
    meat_direct = sum(
        (m.get("groupG") or {}).get("poultry", 0) + (m.get("groupG") or {}).get("red-meat", 0)
        for day in days
        for m in day
    )
    if week["meat"]["usedG"] != round(meat_direct):
        errs.append(f"周账肉 {week['meat']['usedG']} g，逐餐再算是 {round(meat_direct)} g")
    fish_direct = sum(
        1 for day in days if sum((m.get("groupG") or {}).get("fish", 0) for m in day) > 0
    )
    if week["fish"]["times"] != fish_direct:
        errs.append(f"周账鱼 {week['fish']['times']} 次，逐日再算是 {fish_direct} 次")

    egg = week["egg"]
    if egg["breakfastG"] != rules.BREAKFAST_EGG_G * 7:
        errs.append(
            f"周账早餐蛋 {egg['breakfastG']} g，按每天 {rules.BREAKFAST_EGG_G} g 算应是 "
            f"{rules.BREAKFAST_EGG_G * 7} g"
        )
    if egg["mealG"] != 0:
        errs.append(f"正餐里有 {egg['mealG']} g 蛋，早餐 7 枚已把周额度用满")
    if egg["usedG"] > egg["limitG"]:
        errs.append(f"一周蛋 {egg['usedG']} g 超 {egg['limitG']} g 上限")
    if not week["fish"]["met"]:
        errs.append(f"一周鱼 {week['fish']['times']} 次，不足指南的 {week['fish']['minTimes']} 次")
    if week["meat"]["usedG"] > week["meat"]["limitG"]:
        errs.append(f"一周畜禽肉 {week['meat']['usedG']} g 超 {week['meat']['limitG']} g 上限")

    detail = (
        f"蛋 {egg['approxCount']} 枚（早餐 {egg['breakfastG']} g + 正餐 {egg['mealG']} g）"
        f" · 鱼 {week['fish']['times']}/{week['fish']['minTimes']} 次"
        f" · 肉 {week['meat']['usedG']}/{week['meat']['limitG']} g"
    )
    return errs, detail


STAGES: tuple[tuple[str, Callable[[], tuple[list[str], str]]], ...] = (
    ("id 闭合", check_ids),
    ("计划不变式", check_plan),
    ("供能比", check_energy),
    ("日账闭合", check_day),
    ("周额度", check_week),
    ("钠折算", check_sodium),
    ("调味料账", check_seasoning),
    ("食材钠账", check_natural),
    ("价格表", check_price),
    ("保鲜期", check_shelf),
    ("水果表", check_fruit),
    ("重建一致", check_rebuild),
)


def main(argv=None):
    ap = argparse.ArgumentParser(description="跑完全部数据不变式")
    ap.add_argument("--json", action="store_true", help="打印 JSON")
    a = ap.parse_args(argv)

    results: list[StageResult] = []
    for name, fn in STAGES:
        errs, detail = fn()
        results.append({"stage": name, "ok": not errs, "detail": detail, "errors": errs})

    ok = all(r["ok"] for r in results)
    if a.json:
        print(json.dumps({"ok": ok, "results": results}, ensure_ascii=False, indent=1))
        return 0 if ok else 1

    label_w = max(query.width(r["stage"]) for r in results)
    for k, r in enumerate(results, 1):
        mark = "✓" if r["ok"] else "✗"
        print(f"[{k}/{len(results)}] {query.pad(r['stage'], label_w)}  {mark}  {r['detail']}")
        for e in r["errors"]:
            print(f"{' ' * (label_w + 10)}· {e}")

    print()
    if ok:
        print("全部通过。")
        return 0
    print("有未通过项：按上面的条目改数据，不要改判据。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
