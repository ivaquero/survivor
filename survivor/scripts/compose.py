"""按餐盘公式组一餐，并把热量、蛋白、钠算到克。

    python scripts/compose.py --protein 40 --sodium-max 800 --minutes 25
    python scripts/compose.py --kcal 565 --protein 40
    python scripts/compose.py --have 鸡蛋,西兰花,洋葱,大米 --allow-semi

组合规则来自 references/menu.md：1 份蛋白 + 2 份蔬菜（一熟一生）+ 1 份主食 + 1 个酱汁。
主料里已经带蛋白的 staple（如烤盘鸡腿蔬菜）不参与拼餐——它本身就是一餐，
再拼一份蛋白就是两顿饭的量。判定靠 ingredients 的 category，不靠菜名。

`--kcal` 不给时由 `default_target()` 按日额度倒推：2000 − 早餐 − 水果，再按两餐
均分，约 701 kcal。不给死 565：那是餐盘模型的锚点，库里每份菜的份量比它大，
拿它当目标等于每次都判超标。菜库中位组合只用来说明份量偏差，不参与判据。
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys

import query
import rules

# soy 与蛋/禽/红肉/鱼同为蛋白池：豆腐是唯一能压住钠、又不用开火的低脂蛋白，
# 没有它，钠升序会把每一餐都选成水煮蛋（一天 5 枚，胆固醇 1000 mg）。
PROTEIN_GROUPS = {"egg", "poultry", "red-meat", "fish", "soy"}

# 蔬菜那两格到底有多少克，只能从配料反查——按「几道菜」数是数不出克数的。
# 一天 520~1000 g 与一天 1260 g 在盘子上看不出区别，在采购单上差一整袋。
# 薯类（土豆）在 ingredients 里归 vegetable 是采购与保鲜的语义，但营养上它是主食：
# 77 kcal/100 g、碳水 17.5 g/100 g。烤蔬菜盘 355 g 里有 200 g 土豆，若全算蔬菜，
# 「两格蔬菜 420 g 达标」里有近一半是淀粉，主食格又另有一份米——碳水两头进账。
# 统计蔬菜克数时把薯类折出去，单列 starchG 让人看得见。
STARCH_IDS = frozenset({"potato"})

# 分类集合不再在导入时算一次就锁死：改了 ingredients.json 的分类，刷新页面就该生效。
# 按文件指纹缓存，命中时只有一次 stat；selfcheck 也走这两个函数，与运行时同口径。
_IDS_CACHE: dict[str, tuple[tuple[int, int], frozenset[str]]] = {}


def _ids(kind):
    stamp = rules.data_stamp("ingredients.json")
    hit = _IDS_CACHE.get(kind)
    if hit and hit[0] == stamp:
        return hit[1]
    items = query.load("ingredients.json")["items"]
    if kind == "veg":
        ids = frozenset(
            i["id"] for i in items if i["category"] == "vegetable" and i["id"] not in STARCH_IDS
        )
    elif kind == "protein":
        # 只约束蛋白主料重复：两格蔬菜、主食本来就天天吃，不算「重复」。
        ids = frozenset(i["id"] for i in items if i["category"] == "protein")
    else:
        raise KeyError(kind)
    _IDS_CACHE[kind] = (stamp, ids)
    return ids


def veg_ids():
    """蔬菜类食材 id（薯类折出去，单列 starchG）。"""
    return _ids("veg")


def protein_ids():
    """蛋白类食材 id，用于「同一主料一天不重复」。"""
    return _ids("protein")


def pools(allow_semi=False):
    """三个候选池：蛋白、蔬菜、主食。半成品只在 --allow-semi 时进蛋白池。

    有两道菜刻意不在任何池里（selfcheck.check_ids 的 pool_exempt 守着这个清单）：
      - sheet-pan-chicken：自带 150 g 鸡腿的烤盘本身就是一餐，当主食格再拼蛋白
        就是两顿饭的量，所以主食池用 not complete(r) 排除；
      - semi-salad-protein：净菜沙拉 + 2 枚蛋，当蔬菜格会破坏「正餐不排蛋」的周账。
    它们留在菜库里供练习周与采购基线用，不参与当天组餐。新增菜若不进任何池，
    selfcheck 会点名要求归类或写明豁免理由——不允许再有第三道静默死菜。
    """
    items = query.load("recipes.json")["items"]
    cat = {i["id"]: i["category"] for i in query.load("ingredients.json")["items"]}

    def complete(r):
        return any(cat.get(i["id"]) == "protein" for i in r["ingredients"])

    protein = [r for r in items if r["group"] in PROTEIN_GROUPS and r["role"] == "main"]
    if allow_semi:
        protein += [r for r in items if r["line"] == "semi" and r["role"] == "main"]
    veg = [r for r in items if r["role"] == "side" and r["group"] == "vegetable"]
    staple = [r for r in items if r["role"] == "staple" and not complete(r)]
    return protein, veg, staple


def default_target():
    """一顿正餐的目标热量：从日额度倒推（`rules.meal_kcal_target()`）。

    以前这里是「蛋白中位 + 2 × 蔬菜中位 + 主食中位」= 776，回答的是「从库里随便
    抓四道菜是多少」，不是「这一顿该吃多少」。两个数各自成立却对不上账：
    776×2 + 早餐 470 + 水果 128 = 2150，照目标吃一天是 108%，而没有任何一条判据
    守日热量。保留 `library_median()` 只为说明「库里的份量比目标略大」。

    不收 `allow_semi`：目标热量来自日额度，与允不允许半成品无关。以前挂着这个形参
    却完全不读，调用方传了还以为有效果。
    """
    return rules.meal_kcal_target()


def library_median(allow_semi=False):
    """菜库中位组合的热量。只用于说明份量偏差，不参与判据。"""
    protein, veg, staple = pools(allow_semi)
    med = statistics.median
    return round(
        med(r["nutrition"]["kcal"] for r in protein)
        + 2 * med(r["nutrition"]["kcal"] for r in veg)
        + med(r["nutrition"]["kcal"] for r in staple)
    )


def is_raw(r):
    """生菜还是熟菜：靠做法判，不靠菜名。拌与生食算生，焯 / 蒸 / 烤 / 干煸算熟。"""
    return "生" in r["method"] or "拌" in r["method"]


def totals(dishes, sauce=None, veg_set=None, protein_set=None):
    """一餐的合计。用时取最长那道，不求和——灶上是一起做的。

    `sauce` 给了就把酱汁的营养加进去。酱汁也是这一餐吃下去的一部分：一勺油醋汁
    是 5 ml 油、44 kcal，漏掉它，日油账会偏低四成。

    钠分两栏：`sodiumAddedMg` 是能调的那部分（调味料），`sodiumMg` 是加上食材
    自带钠之后的总量。判据看前者，日账看后者。

    `veg_set` / `protein_set` 是调用方已经取好的分类集合，给出来就不必每次重取。
    `compose()` 要枚举上万种组合、每种算两遍合计，而取集合每次都 stat 一次
    `ingredients.json`——实测单次请求就这样 stat 了 16 万次，430 ms 里八成耗在这里。
    不给这两个参数时行为与从前完全一致，命令行与自检的调用点不用改。
    """
    if veg_set is None:
        veg_set = veg_ids()
    if protein_set is None:
        protein_set = protein_ids()
    oil_ml = sum(r["nutrition"]["oilMl"] for r in dishes)
    kcal = sum(r["nutrition"]["kcal"] for r in dishes)
    protein = sum(r["nutrition"]["proteinG"] for r in dishes)
    fat = sum(r["nutrition"]["fatG"] for r in dishes)
    carb = sum(r["nutrition"]["carbG"] for r in dishes)
    sodium = sum(r["nutrition"]["sodiumMg"] for r in dishes)
    added = sum(r["nutrition"]["sodiumAddedMg"] for r in dishes)
    # 蔬菜只数配料里的蔬菜类食材，不按「几道菜」算：一份 355 g 的烤盘和一碟
    # 100 g 的抱子甘蓝都只算「一格」，但差 255 g。
    veg = sum(it["g"] for r in dishes for it in r["ingredients"] if it["id"] in veg_set)
    starch = sum(it["g"] for r in dishes for it in r["ingredients"] if it["id"] in STARCH_IDS)
    label = any(r["nutrition"].get("sodiumBasis") == "label" for r in dishes)
    # 蛋白主料 id 进合计，日账才能知道「今天已经吃过哪些蛋白」——早餐那枚蛋
    # 已经用掉了蛋类周额度的七分之一，正餐再选蛋就是一天 5 枚、胆固醇 1000 mg。
    # 只记蛋白类：两格蔬菜与主食天天用，不算「重复」。
    main_ids = sorted(
        {it["id"] for r in dishes for it in r["ingredients"] if it["id"] in protein_set}
    )
    # 同类主料的克数进合计，周账才知道「这周鱼吃了几次、肉吃了多少克」。
    # 按菜的 group 归类：一道菜可能含两种蛋白（如肉末蒸蛋），以它登记的主组为准。
    group_g: dict[str, int] = {}
    for r in dishes:
        if r["group"] not in PROTEIN_GROUPS:
            continue
        grams = sum(it["g"] for it in r["ingredients"] if it["id"] in protein_set)
        group_g[r["group"]] = group_g.get(r["group"], 0) + grams
    group_g = {k: round(v) for k, v in group_g.items()}
    if sauce and sauce.get("nutrition"):
        n = sauce["nutrition"]
        kcal += n["kcal"]
        protein += n["proteinG"]
        fat += n["fatG"]
        carb += n["carbG"]
        sodium += n["sodiumMg"]
        added += n["sodiumMg"]
        oil_ml += n["oilMl"]
    return {
        "kcal": kcal,
        "proteinG": round(protein, 1),
        "fatG": round(fat, 1),
        "carbG": round(carb, 1),
        "sodiumMg": sodium,
        "sodiumAddedMg": added,
        "sodiumNaturalMg": sodium - added,
        "sodiumBasis": "label" if label else "table",
        "servingG": sum(r["nutrition"]["servingG"] for r in dishes),
        "vegG": round(veg),
        "starchG": round(starch),
        "oilMl": round(oil_ml, 1),
        "oilG": round(oil_ml * rules.OIL_FAT_PER_ML, 1),
        "minutes": max(r["minutes"] for r in dishes),
        "mainIds": main_ids,
        "groupG": group_g,
        "maxDishAddedSodium": max(r["nutrition"]["sodiumAddedMg"] for r in dishes),
        "maxDishSodium": max(r["nutrition"]["sodiumMg"] for r in dishes),
    }


def stock_ok(r, stock):
    """冰箱限制：菜里除调料外的每味都要有。stock 为 None 表示不限。"""
    if stock is None:
        return True
    skip = query.pantry_ids()
    return {i["id"] for i in r["ingredients"]} - skip <= stock


def _dish_stats(r, veg_set):
    """一道菜参与筛选所需的八个标量，按 totals() 的加法顺序预聚合。

    compose() 要对约 2900 种组合逐一过判据。原实现每种组合都调一次 totals()，
    而 totals() 每次重建一个 20 字段的字典、跑 8 个 sum 生成器、算 mainIds 集合
    与 groupG——profile 显示这部分占单次请求 92% 的时间，其中九成字段在筛选阶段
    根本没人读。这里把每道菜压成 (kcal, protein, fat, carb, sodium, oil, minutes,
    vegG)，组合时只做定长加法；胜出的那一份再交给 totals() 生成完整结果。
    """
    n = r["nutrition"]
    return (
        n["kcal"],
        n["proteinG"],
        n["fatG"],
        n["carbG"],
        n["sodiumMg"],
        n["oilMl"],
        r["minutes"],
        sum(it["g"] for it in r["ingredients"] if it["id"] in veg_set),
    )


def compose(
    target_kcal,
    protein_min,
    sodium_meal_cap,
    max_minutes,
    have=None,
    allow_semi=False,
    oil_cap_ml=None,
    exclude_ids=None,
):
    """返回 (最佳组合, 用了哪一档放宽, 统计)。

    优先级：不超时 → 单餐钠与油不超 → 蛋白达标 → 蔬菜克数在区间内 → 供能比合格
    → 热量最接近目标。放宽顺序是「用时 → 供能比 → 蔬菜克数」，不是反过来：
    能不能按时做完是便利问题，脂肪供能超没超是健康问题，便利先让路。

    单餐钠上限（`sodium_meal_cap`）不放宽——它是这一餐的总额度，放宽它就等于
    把「这一餐吃掉半天份额」变成默认值。油的上限来自日账（今天还剩多少），
    卡太死时后两档会让路，因为「今天油已经够了」通常意味着这一餐该改做法，
    而不是凑不出一餐。

    单菜加盐上限这一条已经删掉：每道菜按 0.15% 的密度给药，加盐落在 80~320 mg，
    一个固定的 300 mg 上限既拦不住大盘菜（0.8 g 盐 = 320 mg，密度只有 0.16%），
    又会冤枉小碟子。判据换成密度，写在 selfcheck 里。

    `exclude_ids` 是今天已经吃过的蛋白主料（含早餐那枚蛋）。同一主料一天内不重复：
    否则钠升序会把每一餐都挑成水煮蛋——每项判据都合格，一天却吃了 5 枚蛋。
    """
    protein, veg, staple = pools(allow_semi)
    stock = {i.lower() for i in have} if have else None
    # 当天已经吃过的蛋白主料不再重复。早餐那枚蛋也在里面——指南蛋类
    # 300~350 g/周（每天 1 枚），正餐再选蛋，一天就是 5 枚、胆固醇 1000 mg。
    # 按配料含 excluded id 判断，连番茄炒蛋这类「蛋是配料」的菜也一起排掉。
    excluded = set(exclude_ids or ())
    if excluded:
        protein = [r for r in protein if not any(it["id"] in excluded for it in r["ingredients"])]
    protein = [r for r in protein if stock_ok(r, stock)]
    veg = [r for r in veg if stock_ok(r, stock)]
    staple = [r for r in staple if stock_ok(r, stock)]
    sauce = sauce_budget()
    veg_lo, veg_hi = rules.VEG_PER_MEAL_G

    # (档名, 用时上限, 是否要求供能比合格, 是否要求蔬菜克数, 是否受当日剩油约束)
    # 油与钠一样是日额度的硬约束，不能被「供能比放宽」顺手关掉。以前 energy 档
    # oil_ok=False，去掉鸡蛋后组餐落到这一档，两餐用油 27.6 g 超日额度，
    # 界面却显示放宽的是供能比——超油藏在放宽说明背后。现在只有最后一档 veg
    # （纯兜底、本来就不保证任何营养判据）才关油。
    stages = (
        ("strict", max_minutes, True, True, True),
        ("time", None, True, True, True),
        ("energy", None, False, True, True),
        ("veg", None, False, False, False),
    )
    best = None
    # 分类集合在这里取一次就够：文件改了仍然即时生效——这次请求已经重新取过，
    # 下一次请求再取。每道菜的八个判据标量也只算一次，枚举时只剩定长加法。
    veg_set, protein_set = veg_ids(), protein_ids()
    pstats = [_dish_stats(r, veg_set) for r in protein]
    vstats = [_dish_stats(r, veg_set) for r in veg]
    sstats = [_dish_stats(r, veg_set) for r in staple]
    vraw = [is_raw(r) for r in veg]
    # 与 itertools.product(protein, veg, veg, staple) 同序：v1 外层、v2 内层，
    # 只留 id 递增的一对。预先拍平，避免每层重建 product 迭代器。
    vpairs = [
        (i, j) for i in range(len(veg)) for j in range(len(veg)) if veg[i]["id"] < veg[j]["id"]
    ]
    sk = sauce["kcal"]
    sna = sauce["sodiumMg"]
    soil = sauce["oilMl"]
    sp = sauce["proteinG"]
    sf = sauce["fatG"]
    sc = sauce["carbG"]
    kcal_ceiling = max(target_kcal * 1.05, target_kcal + 100)
    fat_max, carb_min, protein_max = (
        rules.FAT_ENERGY_MAX,
        rules.CARB_ENERGY_MIN,
        rules.PROTEIN_ENERGY_MAX,
    )

    for relax, minutes_cap, energy_ok, veg_ok, oil_ok in stages:
        # 一熟一生是公式的一部分，先按它筛；实在凑不出才允许两道同类蔬菜
        for mixed in (True, False):
            for p, pa in zip(protein, pstats):
                for i, j in vpairs:
                    if mixed and vraw[i] == vraw[j]:
                        continue
                    va, vb = vstats[i], vstats[j]
                    for s, sa in zip(staple, sstats):
                        # 加法顺序与 totals() 的 sum() 一致，浮点舍入才逐位相同。
                        kcal = pa[0] + va[0] + vb[0] + sa[0]
                        if kcal + sk > kcal_ceiling:
                            continue
                        mins = max(pa[6], va[6])
                        mins = max(mins, vb[6])
                        mins = max(mins, sa[6])
                        if minutes_cap is not None and mins > minutes_cap:
                            continue
                        na = pa[4] + va[4] + vb[4] + sa[4]
                        if na + sna > sodium_meal_cap:
                            continue
                        oil = round(pa[5] + va[5] + vb[5] + sa[5], 1)
                        if oil_ok and oil_cap_ml is not None and oil + soil > oil_cap_ml + 0.5:
                            continue
                        veg_g = round(pa[7] + va[7] + vb[7] + sa[7])
                        if veg_ok and not (veg_lo <= veg_g <= veg_hi):
                            continue
                        prot = round(pa[1] + va[1] + vb[1] + sa[1], 1)
                        if prot < protein_min:
                            continue
                        if energy_ok:
                            k = kcal + sk
                            if k <= 0:
                                e_fat = e_carb = e_prot = 0.0
                            else:
                                e_prot = (prot + sp) * 4 / k
                                e_fat = (round(pa[2] + va[2] + vb[2] + sa[2], 1) + sf) * 9 / k
                                e_carb = (round(pa[3] + va[3] + vb[3] + sa[3], 1) + sc) * 4 / k
                            if e_fat > fat_max or e_carb < carb_min or e_prot > protein_max:
                                continue
                        # 先分「不超目标 / 超目标」，再比接近程度。目标热量是日额度
                        # 的剩余，不是可以随意超过的中位值；酱汁热量算进去再比。
                        kcal_with_sauce = kcal + sk
                        key = (
                            kcal_with_sauce > target_kcal,
                            abs(kcal_with_sauce - target_kcal),
                            na,
                            p["id"],
                            veg[i]["id"],
                            veg[j]["id"],
                        )
                        if best is None or key < best[0]:
                            best = (key, [p, veg[i], veg[j], s], relax)
            if best is not None:
                break
        if best is not None:
            break
    if best is None:
        return None, "impossible", {}
    # 胜出的这一份才生成完整 totals()——其余组合的 20 字段字典从没被读过。
    return best[1], best[2], totals(best[1], veg_set=veg_set, protein_set=protein_set)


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
    """统一求解入口：默认走本文件的枚举（零依赖），设 SURVIVOR_SOLVER=milp 走 MILP。

     两个后端接口与返回值完全一致（`test_milp.py` 用 2880 组参数守着）。
     MILP 慢 5~11 倍但组合数增长时不敏感；枚举是当前默认。导入 compose_milp
    只在启用时发生，默认路径不加载 scipy。

    后四个参数**按关键字转发**，不按位置：两个后端的可选项挨在一起且都有默认值，
    按位置传时把 `have` 与 `allow_semi` 的次序写错不会报错，只会静默换义——
    「有存货」变成「允许半成品」，出来的菜单看着完全正常。
    """
    import os

    opts = {
        "have": have,
        "allow_semi": allow_semi,
        "oil_cap_ml": oil_cap_ml,
        "exclude_ids": exclude_ids,
    }
    if os.environ.get("SURVIVOR_SOLVER", "").strip().lower() != "milp":
        return compose(target_kcal, protein_min, sodium_meal_cap, max_minutes, **opts)
    from compose_milp import compose_milp

    return compose_milp(target_kcal, protein_min, sodium_meal_cap, max_minutes, **opts)


def pick_sauce(dishes):
    """从 plan.json 的 sauces 里挑配这一餐的，按 pair 里的词命中菜名的个数。"""
    sauces = query.load("plan.json")["sauces"]
    best, hits = sauces[0], -1
    for sauce in sauces:
        words = [w.strip() for w in re.split(r"[、，,]", sauce["pair"]) if w.strip()]
        score = sum(1 for d in dishes for w in words if w in d["name"])
        if score > hits:
            best, hits = sauce, score
    return best


def sauce_budget():
    """一份酱汁的最坏营养，用于选组合时预留。

    酱汁由菜决定（`pick_sauce()`），选组合时还不知道是哪一种，所以按四条里最肥的
    那一条预留。不预留就会出现「四道菜刚好压在 30% 线上、酱汁一加就 31%」——
    这一餐会被判合格，而实际吃下去是超的。
    """
    sauces = query.load("plan.json")["sauces"]
    ns = [s["nutrition"] for s in sauces if s.get("nutrition")]
    if not ns:
        return {"kcal": 0, "proteinG": 0, "fatG": 0, "carbG": 0, "sodiumMg": 0, "oilMl": 0}
    return {
        "kcal": max(n["kcal"] for n in ns),
        "proteinG": max(n["proteinG"] for n in ns),
        "fatG": max(n["fatG"] for n in ns),
        "carbG": max(n["carbG"] for n in ns),
        "sodiumMg": max(n["sodiumMg"] for n in ns),
        # 一勺油醋汁就是 5 ml 油。选组合时按最肥的一条预留，否则会出现
        # 「四道菜刚好压在当日剩油线上、酱汁一加就超」。
        "oilMl": max(n.get("oilMl", 0) for n in ns),
    }


def sodium_cell(r):
    """钠的显示。按标签估的写在前面加「≈」并注明，免得被当成读秤得来的数。

    半成品的钠以前一律记 0（「未计，读标签」），于是冷冻意面在日账里显示「钠 0%」。
    现在按包装标示估进来，误差可达 2 倍——所以显示成约数，而不是确数。
    """
    n = r["nutrition"]
    if n.get("sodiumBasis") == "label":
        return f"≈{n['sodiumMg']:>4} 标签"
    return f"{n['sodiumMg']:>4} mg"


def render(dishes, t, target_kcal, protein_min, sodium_meal_cap, note, sauce=None, day=None):
    """一餐的表格 + 日账 + 供能比 + 一句判断。"""
    rows = [
        ("蛋白", dishes[0]),
        ("生菜" if is_raw(dishes[1]) else "熟菜", dishes[1]),
        ("生菜" if is_raw(dishes[2]) else "熟菜", dishes[2]),
        ("主食", dishes[3]),
    ]
    w_name = max(query.width(r["name"]) for _, r in rows)
    lines = []
    for label, r in rows:
        n = r["nutrition"]
        qty = "、".join(i["qty"] for i in r["ingredients"][:2])
        lines.append(
            f"  {label}  {query.pad(r['name'], w_name)}  {query.pad(qty, 16)}"
            f"  {r['minutes']:>2} 分  {n['kcal']:>4} kcal"
            f"  蛋白 {n['proteinG']:>4.1f} g  钠 {sodium_cell(r)}"
        )
    sauce = sauce or pick_sauce(dishes)
    lines.append(f"  酱汁  {sauce['name']}：{sauce['ratio']}")
    lines.append("")
    lines.append(
        f"  合计 {t['servingG']} g（蔬菜 {t['vegG']} g）· {t['kcal']} kcal"
        f" · 蛋白 {t['proteinG']} g · 钠 {t['sodiumMg']} mg（单餐上限 {sodium_meal_cap} mg）"
        f" · 最长一道 {t['minutes']} 分钟"
    )
    day = day or rules.day_budget([t])
    served = "、".join(str(x) for x in day["sodium"]["meals"])
    lines.append(
        f"  今天（已吃 {day['mealCount']} 餐 + 早餐）："
        f"钠 {day['sodium']['used']:.0f}/{day['sodium']['limit']} mg（{day['sodium']['pct']}%）"
        f" · 油 {day['oil']['used']:.0f}/{day['oil']['limit']} g（{day['oil']['pct']}%）"
        f" · 热量 {day['kcal']['used']:.0f}/{day['kcal']['limit']} kcal（{day['kcal']['pct']}%）"
        f" · 蔬菜 {day['veg']['used']:.0f} g（两餐区间 {day['veg']['range'][0]}~{day['veg']['range'][1]}）"
    )
    lines.append(
        f"  这一餐 {day['sodium']['meals'][-1] if served else 0} mg 钠"
        f"（食材自带 {t['sodiumNaturalMg']} mg）· 还剩 {day['mealsLeft']} 餐，"
        f"下一餐最多 {day['sodium']['nextMealCap']} mg"
    )
    e = rules.energy_ratio(t)
    lines.append(
        f"  供能比：蛋白 {e['protein']:.0%} · 脂肪 {e['fat']:.0%} · 碳水 {e['carb']:.0%}"
        f"（判据 蛋白 ≤{rules.PROTEIN_ENERGY_MAX:.0%}、脂肪 ≤{rules.FAT_ENERGY_MAX:.0%}、"
        f"碳水 ≥{rules.CARB_ENERGY_MIN:.0%}）"
    )
    label = [r["name"] for r in dishes if r["nutrition"].get("sodiumBasis") == "label"]
    if label:
        lines.append(
            f"  注意：{'、'.join(label)} 的钠与热量按包装标示估，品牌间可达 2 倍；"
            "以实物标签为准，半份上桌就折半"
        )
    lines.append(f"  {judge(t, dishes, target_kcal, protein_min, day)}")
    if note:
        lines.append(f"  注意：{note}")
    return "\n".join(lines)


def judge(t, dishes, target_kcal, protein_min, day=None):
    """按 menu.md 的判据给一句处理方式，不写通用建议。

    判据分两层：这一餐自身（热量、蛋白供能、脂肪与碳水供能、蔬菜克数）与它在
    一天里的位置（钠、油、热量各占日额度多少）。

    `day` 由调用方传——组第二餐时要带上已经吃下的那一餐，否则「今天」永远只有
    一顿。判据是「天」的，账本只有「餐」，这是前几轮反复出问题的地方。
    """
    parts = []
    label = [r["name"] for r in dishes if r["nutrition"].get("sodiumBasis") == "label"]
    e = rules.energy_ratio(t)
    day = day or rules.day_budget([t])
    veg_lo, veg_hi = rules.VEG_PER_MEAL_G

    # 目标热量可能被日账吃到 0（或负）：这一餐本身仍可判蛋白与供能比，
    # 但「偏差百分之几」没有定义，跳过这条判据，不让除法把整餐打成 500。
    dev = round((t["kcal"] - target_kcal) / target_kcal * 100) if target_kcal else None
    if dev is not None and abs(dev) > 15:
        top = max(dishes, key=lambda r: r["nutrition"]["kcal"])
        n = top["nutrition"]
        why = f"其中油 {n['oilMl']:g} ml" if n["oilMl"] >= 10 else "问题在主料不在油"
        parts.append(
            f"热量偏{dev:+d}%（{t['kcal']} vs 目标 {target_kcal}），最大一项是"
            f"{top['name']} {n['kcal']} kcal，{why}",
        )
    if t["proteinG"] < protein_min:
        parts.append(f"蛋白差 {protein_min - t['proteinG']:.1f} g，补一枚蛋而不是补饭")
    if e["protein"] > rules.PROTEIN_ENERGY_MAX:
        # 蛋白下限是个下限，不是目标：40 g 蛋白配 700 kcal 就是 23%，而蛋白食物
        # 同时也是钠与钱的大头。超了就说明「下限」被当成了「配额」。
        parts.append(
            f"蛋白供能 {e['protein']:.0%} 超 {rules.PROTEIN_ENERGY_MAX:.0%}"
            f"（{t['proteinG']} g / {t['kcal']} kcal）——把蛋白下限往下调 5 g，"
            "比加一份菜有效"
        )
    if e["fat"] > rules.FAT_ENERGY_MAX:
        # 脂肪贡献最大的那道，按「脂肪 kcal / 该菜 kcal」算，不按绝对克数——
        # 一份 300 kcal 的炒蛋比一份 400 kcal 的三文鱼更容易把比例拉上去
        worst = max(
            dishes,
            key=lambda r: r["nutrition"]["fatG"] * 9 / max(r["nutrition"]["kcal"], 1),
        )
        parts.append(
            f"脂肪供能 {e['fat']:.0%} 超 {rules.FAT_ENERGY_MAX:.0%}，"
            f"拉高它的是 {worst['name']}——换一份低脂蛋白（鸡胸、虾、豆腐）比减油有效"
        )
    if e["carb"] < rules.CARB_ENERGY_MIN:
        parts.append(f"碳水供能 {e['carb']:.0%} 低于 {rules.CARB_ENERGY_MIN:.0%}，主食那一格偏小")
    if not (veg_lo <= t["vegG"] <= veg_hi):
        side = "偏多" if t["vegG"] > veg_hi else "偏少"
        parts.append(
            f"两格蔬菜 {t['vegG']} g，比 {veg_lo}~{veg_hi} g 的区间{side}——买菜与备菜的量都跟着变"
        )
    if not parts:
        if label:
            parts.append(
                f"热量与蛋白达标，但 {'、'.join(label)} 的钠是按包装标示估的，"
                "误差可达 2 倍，以实物标签为准再判一次"
            )
        else:
            parts.append(
                "热量在目标 15% 内、蛋白与供能比合格、蔬菜克数在区间内"
                f"（钠 {t['sodiumMg']} mg 含食材自带 {t['sodiumNaturalMg']} mg）"
            )
    elif label:
        parts.append(f"另：{'、'.join(label)} 的钠按标签估，误差可达 2 倍")

    # 日账：不问「这一餐占多少」，问「下一餐还剩多少」。三项都要问——
    # 只有钠有回灌通道时，「下一餐改蒸煮」是工具自己都做不到的建议。
    cap = rules.meal_sodium_cap()
    if day["sodium"]["nextMealCap"] < cap * 0.8:
        parts.append(
            f"今天已吃掉 {day['sodium']['pct']}% 的钠额度（含早餐与撒盐预留），"
            f"下一餐最多 {day['sodium']['nextMealCap']} mg，不到一餐上限 {cap} mg 的八成"
        )
    if day["oil"]["left"] < 8:
        parts.append(
            f"油只剩 {day['oil']['left']:.0f} g——下一餐改蒸、煮、凉拌，或者把两格蔬菜都做凉拌"
        )
    if day["kcal"]["pct"] > 100:
        parts.append(
            f"今天热量已到 {day['kcal']['pct']}%（含早餐与水果），"
            f"再吃一餐就超；下一餐按 {day['kcal']['left']:.0f} kcal 以内组"
        )
    return "判断：" + "；".join(parts)


# 放宽说明的单一真源：命令行与接口都从这里取。以前两边各写一份，CLI 漏说
# 「蛋白供能比」也被放宽，还把蔬菜区间写死成 260~500 g，而判据一直是 (260, 450)。
# 《判据》与《说明》必须同源，否则用户照着修也修不对。
RELAX_NOTE = {
    "strict": "",
    "time": "库里没有能按时做完的组合，已放宽用时，实际最长一道超了",
    "energy": "没有蛋白、脂肪、碳水都落在判据内的组合，已放宽供能比——把最肥的那道换成鸡胸、虾或豆腐更有效",
    "veg": "两格蔬菜的克数凑不到区间内，已放宽——买菜与备菜的量会偏多或偏少",
}


def diagnose(have, allow_semi):
    """凑不出一餐时指出是哪个池空了，比一句「放宽条件」有用。"""
    protein, veg, staple = pools(allow_semi)
    stock = {i.lower() for i in have} if have else None
    empty = [
        name
        for name, pool in (("蛋白", protein), ("蔬菜", veg), ("主食", staple))
        if not any(stock_ok(r, stock) for r in pool)
    ]
    if empty:
        # 一格空说「这一格」，两格以上说「这几格」——「主食这几格」是明显的语病
        which = "这一格" if len(empty) == 1 else "这几格"
        return f"{'、'.join(empty)}{which}凑不出来——冰箱里的食材不够，先换一格或去采购"
    veg_lo, veg_hi = rules.VEG_PER_MEAL_G
    return (
        "三格都有菜，但组合过不了判据：先放宽用时，再看两格蔬菜的克数"
        f"（{veg_lo}~{veg_hi} g）有没有解；仍不行就是钠或蛋白卡住了——"
        "一餐钠上限 840 mg，库里最咸的一道单独就接近它"
    )


def main(argv=None):
    p = argparse.ArgumentParser(description="组一餐并核算")
    p.add_argument("--kcal", type=int, help="目标热量；不给则按日额度倒推（约 701）")
    p.add_argument("--protein", type=float, default=30, help="蛋白下限（g），默认 30")
    p.add_argument("--minutes", type=int, default=25, help="最长单菜用时，默认 25（与网页一致）")
    p.add_argument("--have", help="冰箱里有的食材：id 或中文名，逗号分隔")
    p.add_argument("--allow-semi", action="store_true", help="允许半成品当蛋白项")
    p.add_argument("--json", action="store_true", help="打印 JSON")
    a = p.parse_args(argv)

    # 一餐的钠上限是日额度的 42%（rules.MEAL_SODIUM_SHARE，840 mg），不是日额度本身。
    # 两餐 84% + 早餐 + 撒盐预留正好一日；把这两个数混成一个，「这一餐吃掉 80% 日额度」
    # 就会被判成合格。
    meal_cap = rules.meal_sodium_cap()
    try:
        have = query.resolve(a.have.split(",")) if a.have else None
    except query.UsageError as e:
        print(e)
        return 2

    # `is None` 而不是 `or`：`--kcal 0` 走 or 会被静默换成倒推值，用户以为设了 0。
    target = a.kcal if a.kcal is not None else default_target()
    dishes, relax, t = compose(target, a.protein, meal_cap, a.minutes, have, a.allow_semi)
    if not dishes:
        print(f"凑不出一餐：{diagnose(have, a.allow_semi)}")
        return 1
    # 选组合时不计酱汁（酱汁由菜定，定完才有），出结果后并进合计，
    # 否则日油账会少掉那 5 ml。
    sauce = pick_sauce(dishes)
    t = totals(dishes, sauce)
    note = RELAX_NOTE[relax]
    if a.json:
        print(
            json.dumps(
                {
                    "dishes": dishes,
                    "totals": t,
                    "sauce": sauce,
                    "day": rules.day_budget(t),
                    "energy": rules.energy_ratio(t),
                    "relax": relax,
                    "targetKcal": target,
                },
                ensure_ascii=False,
                indent=1,
            )
        )
    else:
        print(render(dishes, t, target, a.protein, meal_cap, note, sauce))
    return 0


if __name__ == "__main__":
    sys.exit(main())
