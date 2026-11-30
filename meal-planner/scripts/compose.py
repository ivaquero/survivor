"""按餐盘公式组一餐，并把热量、蛋白、钠算到克。

    python scripts/compose.py --protein 40 --sodium-max 800 --minutes 25
    python scripts/compose.py --kcal 565 --protein 40
    python scripts/compose.py --have 鸡蛋,西兰花,洋葱,大米 --allow-semi

组合规则来自 references/menu.md：1 份蛋白 + 2 份蔬菜（一熟一生）+ 1 份主食 + 1 个酱汁。
主料里已经带蛋白的 staple（如烤盘鸡腿蔬菜）不参与拼餐——它本身就是一餐，
再拼一份蛋白就是两顿饭的量。判定靠 ingredients 的 category，不靠菜名。

`--kcal` 不给时按菜库的中位组合定目标（`default_target()`），不给死 565：
565 是餐盘模型的锚点，库里每份菜的份量比它大，拿它当目标等于每次都判超标。
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import statistics
import sys

import query
import rules

PROTEIN_GROUPS = {"egg", "poultry", "red-meat", "fish"}


def pools(allow_semi=False):
    """三个候选池：蛋白、蔬菜、主食。半成品只在 --allow-semi 时进蛋白池。"""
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


def default_target(allow_semi=False):
    """默认目标热量：蛋白中位 + 2 × 蔬菜中位 + 主食中位。

    这才是「从库里随便抓四道菜」的真实热量，也是 `judge()` 该比的基准。
    菜库变了它跟着变，不需要谁去手改一个常数。
    """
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


def totals(dishes, sauce=None):
    """一餐的合计。用时取最长那道，不求和——灶上是一起做的。

    `sauce` 给了就把酱汁的营养加进去。酱汁也是这一餐吃下去的一部分：一勺油醋汁
    是 5 ml 油、44 kcal，漏掉它，日油账会偏低四成。

    钠分两栏：`sodiumAddedMg` 是能调的那部分（调味料），`sodiumMg` 是加上食材
    自带钠之后的总量。判据看前者，日账看后者。
    """
    oil_ml = sum(r["nutrition"]["oilMl"] for r in dishes)
    kcal = sum(r["nutrition"]["kcal"] for r in dishes)
    protein = sum(r["nutrition"]["proteinG"] for r in dishes)
    fat = sum(r["nutrition"]["fatG"] for r in dishes)
    carb = sum(r["nutrition"]["carbG"] for r in dishes)
    sodium = sum(r["nutrition"]["sodiumMg"] for r in dishes)
    added = sum(r["nutrition"]["sodiumAddedMg"] for r in dishes)
    label = any(r["nutrition"].get("sodiumBasis") == "label" for r in dishes)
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
        "oilMl": round(oil_ml, 1),
        "oilG": round(oil_ml * rules.OIL_FAT_PER_ML, 1),
        "minutes": max(r["minutes"] for r in dishes),
        "maxDishAddedSodium": max(r["nutrition"]["sodiumAddedMg"] for r in dishes),
        "maxDishSodium": max(r["nutrition"]["sodiumMg"] for r in dishes),
    }


def stock_ok(r, stock):
    """冰箱限制：菜里除调料外的每味都要有。stock 为 None 表示不限。"""
    if stock is None:
        return True
    skip = query.pantry_ids()
    return {i["id"] for i in r["ingredients"]} - skip <= stock


def compose(
    target_kcal,
    protein_min,
    sodium_per_dish,
    sodium_meal_cap,
    max_minutes,
    have=None,
    allow_semi=False,
):
    """返回 (最佳组合, 用了哪一档放宽, 统计)。

    优先级：不超时 → 单菜钠不超 → 蛋白达标 → 供能比合格 → 热量最接近目标。
    放宽顺序是「用时 → 供能比」，不是反过来：能不能按时做完是便利问题，
    脂肪供能超没超是健康问题，便利先让路。两档都放完仍无解才返回 None。

    单餐钠上限（`sodium_meal_cap`）不放宽——它是这一餐的总额度，
    放宽它就等于把「这一餐吃掉半天份额」变成默认值。
    """
    protein, veg, staple = pools(allow_semi)
    stock = {i.lower() for i in have} if have else None
    protein = [r for r in protein if stock_ok(r, stock)]
    veg = [r for r in veg if stock_ok(r, stock)]
    staple = [r for r in staple if stock_ok(r, stock)]
    sauce = sauce_budget()

    # (档名, 用时上限, 是否要求供能比合格)
    stages = (
        ("strict", max_minutes, True),
        ("time", None, True),
        ("energy", None, False),
    )
    best = None
    for relax, minutes_cap, energy_ok in stages:
        # 一熟一生是公式的一部分，先按它筛；实在凑不出才允许两道同类蔬菜
        for mixed in (True, False):
            for p, v1, v2, s in itertools.product(protein, veg, veg, staple):
                if v1["id"] >= v2["id"]:
                    continue
                if mixed and is_raw(v1) == is_raw(v2):
                    continue
                t = totals([p, v1, v2, s])
                if minutes_cap is not None and t["minutes"] > minutes_cap:
                    continue
                if (
                    t["maxDishAddedSodium"] > sodium_per_dish
                    or t["sodiumMg"] + sauce["sodiumMg"] > sodium_meal_cap
                ):
                    continue
                if t["proteinG"] < protein_min:
                    continue
                if energy_ok:
                    e = rules.energy_ratio(
                        {
                            "kcal": t["kcal"] + sauce["kcal"],
                            "proteinG": t["proteinG"] + sauce["proteinG"],
                            "fatG": t["fatG"] + sauce["fatG"],
                            "carbG": t["carbG"] + sauce["carbG"],
                        }
                    )
                    if e["fat"] > rules.FAT_ENERGY_MAX or e["carb"] < rules.CARB_ENERGY_MIN:
                        continue
                key = (
                    abs(t["kcal"] - target_kcal),
                    t["sodiumMg"],
                    p["id"],
                    v1["id"],
                    v2["id"],
                )
                if best is None or key < best[0]:
                    best = (key, [p, v1, v2, s], t, relax)
            if best is not None:
                break
        if best is not None:
            break
    if best is None:
        return None, "impossible", {}
    return best[1], best[3], best[2]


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
        return {"kcal": 0, "proteinG": 0, "fatG": 0, "carbG": 0, "sodiumMg": 0}
    return {
        "kcal": max(n["kcal"] for n in ns),
        "proteinG": max(n["proteinG"] for n in ns),
        "fatG": max(n["fatG"] for n in ns),
        "carbG": max(n["carbG"] for n in ns),
        "sodiumMg": max(n["sodiumMg"] for n in ns),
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


def render(dishes, t, target_kcal, protein_min, sodium_per_dish, sodium_meal_cap, note, sauce=None):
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
        f"  合计 {t['servingG']} g · {t['kcal']} kcal · 蛋白 {t['proteinG']} g"
        f" · 钠 {t['sodiumMg']} mg（单餐上限 {sodium_meal_cap} mg）"
        f" · 最长一道 {t['minutes']} 分钟"
    )
    day = rules.day_budget(t)
    lines.append(
        f"  今天：钠 {day['sodium']['used']:.0f}/{day['sodium']['limit']} mg"
        f"（{day['sodium']['pct']}%，含早餐 {day['breakfast']['sodiumMg']} mg"
        f" 与撒盐预留 {day['reserveMg']} mg）"
        f" · 油 {day['oil']['used']:.0f}/{day['oil']['limit']} g（{day['oil']['pct']}%）"
        f" · 热量 {day['kcal']['used']:.0f}/{day['kcal']['limit']} kcal"
        f"（{day['kcal']['pct']}%，含早餐 {day['breakfastKcal']} 与水果 {day['fruitKcal']} kcal）"
    )
    lines.append(
        f"  另一餐最多 {day['sodium']['nextMealCap']} mg 钠"
        f"（这一餐 {day['sodium']['meal']['used']} mg，其中食材自带 {t['sodiumNaturalMg']} mg）"
    )
    e = rules.energy_ratio(t)
    lines.append(
        f"  供能比：蛋白 {e['protein']:.0%} · 脂肪 {e['fat']:.0%} · 碳水 {e['carb']:.0%}"
        f"（判据 脂肪 ≤{rules.FAT_ENERGY_MAX:.0%}、碳水 ≥{rules.CARB_ENERGY_MIN:.0%}）"
    )
    label = [r["name"] for r in dishes if r["nutrition"].get("sodiumBasis") == "label"]
    if label:
        lines.append(
            f"  注意：{'、'.join(label)} 的钠与热量按包装标示估，品牌间可达 2 倍；"
            "以实物标签为准，半份上桌就折半"
        )
    lines.append(
        f"  {judge(t, dishes, target_kcal, protein_min, sodium_per_dish, sodium_meal_cap)}"
    )
    if note:
        lines.append(f"  注意：{note}")
    return "\n".join(lines)


def judge(t, dishes, target_kcal, protein_min, sodium_per_dish, sodium_meal_cap):
    """按 menu.md 的判据给一句处理方式，不写通用建议。

    判据分两层：这一餐自身（热量、蛋白、单菜加盐、供能比）与它在一天里的位置
    （钠、油、热量各占日额度多少）。第二层现在算的是**整天**——含早餐与撒盐预留。
    以前只算「这一餐 + 水果」，于是「还剩 1100 mg」比真实剩余多出整整一餐的钠。
    """
    parts = []
    label = [r["name"] for r in dishes if r["nutrition"].get("sodiumBasis") == "label"]
    e = rules.energy_ratio(t)
    day = rules.day_budget(t)

    dev = round((t["kcal"] - target_kcal) / target_kcal * 100)
    if abs(dev) > 15:
        top = max(dishes, key=lambda r: r["nutrition"]["kcal"])
        n = top["nutrition"]
        why = f"其中油 {n['oilMl']:g} ml" if n["oilMl"] >= 10 else "问题在主料不在油"
        parts.append(
            f"热量偏{dev:+d}%（{t['kcal']} vs 目标 {target_kcal}），最大一项是"
            f"{top['name']} {n['kcal']} kcal，{why}",
        )
    if t["proteinG"] < protein_min:
        parts.append(f"蛋白差 {protein_min - t['proteinG']:.1f} g，补一枚蛋而不是补饭")
    if t["maxDishAddedSodium"] > sodium_per_dish:
        parts.append(
            f"单菜加盐 {t['maxDishAddedSodium']} mg 超上限，"
            "按减油 → 换主食 → 减芝士调"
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
    if not parts:
        if label:
            parts.append(
                f"热量与蛋白达标，但 {'、'.join(label)} 的钠是按包装标示估的，"
                "误差可达 2 倍，以实物标签为准再判一次"
            )
        else:
            parts.append(
                f"热量在目标 15% 内、蛋白达标、单菜加盐未超、供能比合格"
                f"（钠 {t['sodiumMg']} mg 含食材自带 {t['sodiumNaturalMg']} mg）"
            )
    elif label:
        parts.append(f"另：{'、'.join(label)} 的钠按标签估，误差可达 2 倍")

    # 日账：不再问「这一餐占多少」，而是问「下一餐还剩多少」
    cap = rules.meal_sodium_cap()
    if day["sodium"]["nextMealCap"] < cap * 0.8:
        parts.append(
            f"今天已吃掉 {day['sodium']['pct']}% 的钠额度（含早餐与撒盐预留），"
            f"下一餐最多 {day['sodium']['nextMealCap']} mg，不到一餐上限 {cap} mg 的八成"
        )
    if day["oil"]["pct"] > 50:
        parts.append(f"油已用掉日额度的 {day['oil']['pct']}%，下一餐改蒸、煮或凉拌")
    return "判断：" + "；".join(parts)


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
    return (
        "三格都有菜，但组合过不了判据：先放宽用时；仍不行就是钠或蛋白卡住了——"
        "库里每道菜加盐 0.3 g（120 mg），再叠上食材自带的 30~170 mg，"
        "单菜上限低于 200 mg 必然无解；蛋白下限也要看最强的单道菜够不够"
    )


def main(argv=None):
    p = argparse.ArgumentParser(description="组一餐并核算")
    p.add_argument("--kcal", type=int, help="目标热量；不给则按菜库中位组合推导")
    p.add_argument("--protein", type=float, default=30, help="蛋白下限（g），默认 30")
    p.add_argument(
        "--sodium-max",
        type=int,
        help="单菜「加盐」上限（mg），不含食材自带钠；默认取 standards",
    )
    p.add_argument("--minutes", type=int, default=30, help="最长单菜用时，默认 30")
    p.add_argument("--have", help="冰箱里有的食材：id 或中文名，逗号分隔")
    p.add_argument("--allow-semi", action="store_true", help="允许半成品当蛋白项")
    p.add_argument("--json", action="store_true", help="打印 JSON")
    a = p.parse_args(argv)

    standards = query.load("plan.json")["standards"]
    per_dish = a.sodium_max or standards["sodiumMaxPerDishMg"]
    # 一餐的钠上限是日额度的 42%（rules.MEAL_SODIUM_SHARE，840 mg），不是日额度本身。
    # 两餐 84% + 早餐 + 撒盐预留正好一日；把这两个数混成一个，「这一餐吃掉 80% 日额度」
    # 就会被判成合格。
    meal_cap = rules.meal_sodium_cap()
    try:
        have = query.resolve(a.have.split(",")) if a.have else None
    except query.UsageError as e:
        print(e)
        return 2

    target = a.kcal or default_target(a.allow_semi)
    dishes, relax, t = compose(target, a.protein, per_dish, meal_cap, a.minutes, have, a.allow_semi)
    if not dishes:
        print(f"凑不出一餐：{diagnose(have, a.allow_semi)}")
        return 1
    # 选组合时不计酱汁（酱汁由菜定，定完才有），出结果后并进合计，
    # 否则日油账会少掉那 5 ml。
    sauce = pick_sauce(dishes)
    t = totals(dishes, sauce)
    note = {
        "strict": "",
        "time": "库里没有能按时做完的组合，已放宽用时，实际最长一道超了",
        "energy": (
            "没有脂肪与碳水都落在判据内的组合，已放宽供能比——"
            "把最肥的那道换成鸡胸、虾或豆腐，比继续减油有效"
        ),
    }[relax]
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
        print(render(dishes, t, target, a.protein, per_dish, meal_cap, note, sauce))
    return 0


if __name__ == "__main__":
    sys.exit(main())
