"""量化方法与换算的唯一实现。

references/ 只留判断；凡是要算出数字的东西都在这里——换算常数、餐盘模型、盐钠预算、
半成品的钠账、单位与温度。`gen.py` 与 `build_plan.py` 共用这一套公式，
避免同一个 565 或 8.84 在三个地方各写一遍。

    python scripts/rules.py

直接运行会打印全部派生数值，相当于一份「原来的表」。纯函数不读文件；
只有需要原始数据的（`sodium_rank`、`asian_dependency`）在调用时才加载 JSON。
"""

import json
import math
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
# 本文件在 scripts/ 里，JSON 在包内的 data/ 里，脚本与数据分开放
DATA = HERE.parent / "data"

# ---------------------------------------------------------------- 换算常数
# 1 g 盐 = 400 mg 钠。NaCl 中钠质量分数 39.3%，取整到 400 便于心算
SALT_TO_SODIUM = 400
# 食用油 9 kcal/ml 的常用近似值，用于按体积估算用油
OIL_KCAL_PER_ML = 8.84
OIL_FAT_PER_ML = 0.92
# 包装背面的「能量」单位是 kJ
KJ_PER_KCAL = 4.184
# 风扇烤箱靠强制对流，同设定温度下热流更高，需降 20 ℃
CONVECTION_DELTA_C = 20

# ---------------------------------------------------------------- 盐的预算
DAILY_SALT_G = 5  # WHO 上限，克/天
# 盐按「克」给，不按「道」给。同样 0.3 g，摊在 100 g 的拍黄瓜上是 0.30%，摊在
# 355 g 的烤蔬菜盘上是 0.08%——同一餐里差 3.7 倍。大盘菜淡到没味、小碟子偏咸，
# 最后都变成临场补盐，把预留吃穿。
# 0.15% 是清炒的常见下限量：700 g 食物对应 1.05 g 盐（420 mg 钠），四道菜仍在
# 840 mg 的一餐上限之内。取到 0.1 g 的整数档，厨房秤能称、勺子能分。
SALT_DENSITY = 0.0015
SALT_DOSE_MIN_G = 0.1
SALT_DOSE_MAX_G = 1.0
# 200 g 一碟的代表值，只用于「一勺分几道」这类口径与展示，不是每道菜的实际用量
DISH_SALT_G = 0.3
DISH_SALT_G_HEAVY = 0.5  # 重味那一餐的参考上限，同样只是参考
SALT_SPOON_G = 2.0  # 2 g 平勺，约分四道 200 g 的菜

# ---------------------------------------------------------------- 日的额度
# 指南按天定判据，不按餐定。这三项是一餐折算进日额度的分母。
# 烹调油 25~30 g/天，取区间中位 28 而不是下限 25。原来取 25 时，去掉鸡蛋后
# 两餐（蒜香虾 + 猪排）的油够用、热量却压不进 2000：油上限逼组餐器选更肥的菜，
# 日热量顶到 107%。取 28 后同样两餐是 100% 热量、油 92%，都能落在额度内。
DAILY_OIL_G = 28
DAILY_KCAL = 2000  # 轻体力成年人的中性值；不是个人目标，只用来算占比
# 一天两顿正餐（午餐、晚餐），早餐单独记一段。组餐器一次只组一顿，所以「下一餐
# 的目标」= 日额度里剩的 ÷ 还剩几顿。以前没有这个除法，两餐各自按「一餐的目标」
# 组，合起来必然超。
MEALS_PER_DAY = 2
# 一餐能吃掉的日钠额度上限。两餐各 42%、早餐约 7%、撒盐预留 8%，合计 99%——
# 这个分配是从日额度倒推的，不是先定 45% 再看剩下多少。
MEAL_SODIUM_SHARE = 0.42
# 临场调味（蘸料、撒盐、出锅补味）的日总量。按每餐四道菜 0.5 g 记太重（一天 4 g），
# 按一道 0.1 g（0.4 g/天）是可执行的量：一天 160 mg，占日额度的 8%。
# 这 160 mg 以前是不进账的——「重味」的差额由用户自己承担，账上看不出来。
TABLE_SALT_G_PER_DAY = 0.4
# 早餐是固定组合，不参与组餐：燕麦 + 酸奶 + 一枚蛋 + 一小把坚果。
# 它买得到（weeklyBaseline 里有），但以前只进采购、不进核算，日账因此少掉
# 470 kcal 与 150 mg 钠——「今天还剩」的数字全是虚的。
BREAKFAST = (
    ("oats", 40, "燕麦片 40 g"),
    ("yogurt", 200, "无糖酸奶 200 g"),
    ("eggs", 50, "鸡蛋 1 枚"),
    ("nuts", 20, "混合坚果 20 g"),
)
BREAKFAST_EGG_G = next(g for iid, g, _ in BREAKFAST if iid == "eggs")

# ---------------------------------------------------------------- 周的额度
# 日账守得住「今天不超」，守不住「这周天天都这么吃」。指南里这几条是按周给的，
# 以前只写在文档里，组餐器不看。现在前端记 7 天菜 id，后端重算后对周额度。
WEEK_EGG_MAX_G = 350  # 蛋类 300~350 g/周，约每天一枚；早餐已占满
WEEK_FISH_MIN_TIMES = 2  # 每周至少 2 次鱼（指南准则四）
WEEK_MEAT_MAX_G = 500  # 畜禽肉 300~500 g/周，取上限

# ---------------------------------------------------------------- 供能比
# 中国居民膳食指南：脂肪 20%~30%，碳水 50%~65%。判据按**一餐**算，不按单道菜算：
# 一份鸡腿排 280 kcal、碳水 0，单菜口径下脂肪恒为 65%——那不是菜做得不对，
# 是「一道菜只占餐盘四分之一」这个事实。把单菜当判据，几乎没有一道菜能过。
#
# 碳水下限对单餐取 40% 而不是全日的 50%：一餐的碳水几乎全来自主食那一格，
# 主食占一餐热量四成时，单人一餐的碳水占比就在 40% 上下。全日口径仍是 50%~65%，
# 由另外两餐（早餐燕麦、午餐主食）补齐。
FAT_ENERGY_MAX = 0.30
CARB_ENERGY_MIN = 0.40
# 蛋白只有下限就变成了「越多越好」：界面滑杆给到 40 g，在 701 kcal 的一餐里是
# 23% 供能（指南 10~15%，AMDR 上限 20%），一天 127 g，60 kg 的人是 2.1 g/kg。
# 蛋白不是越多越好的营养素：多出来的部分要脱氨排出，且蛋白食物是钠与钱的大头。
PROTEIN_ENERGY_MAX = 0.20
# 一餐两格蔬菜的克数区间。指南是 300~500 g/天，两蔬菜格的公式天然落在 520~900，
# 本计划取 700 g/天（高于指南，不是上限）。区间是来防两头的：下限防「两碟 100 g
# 的小菜」，上限防「355 g 烤盘 + 275 g 拌菜」把一天推到 1.2 kg——买菜与备菜都跟不上。
VEG_PER_MEAL_G = (260, 450)
VEG_DAILY_G = 700
# 单道菜的脂肪供能超过这个数，说明它自己就是油（全蛋、肥肉、油炸），
# 配餐时会明显拉高一餐的脂肪。只作提示，不作判据。
DISH_FAT_WARN = 0.60

# ---------------------------------------------------------------- 餐盘模型
# 一餐的标准配置：蛋白 125 g、蔬菜 200 g、生米 70 g、油 5 ml。
# 油与 gen.py 的 OIL_ML（每道菜默认用油）同口径：四道菜合计 15~20 ml，
# 一天两餐正餐就接近 25 g 的日额度，剩下留给早餐与酱汁。
PLATE = (
    ("chicken-breast", 125, "蛋白"),
    ("broccoli", 200, "蔬菜"),
    ("rice", 70, "主食（生米）"),
)
PLATE_OIL_ML = 5

# 一道菜算「主菜」的蛋白下限：100 g 生蛋白约含 20 g 蛋白
MAIN_DISH_PROTEIN_G = 20.0


def _r(x, nd=0):
    """四舍五入（远离零）。Python 的 round() 是银行家舍入，66.5 会变成 66。

    取整口径必须只有一个：本文件既有 `_r` 又有 `round`，同一个 .5 在两条路径上
    会差 1——实测 `pizza_account()` 默认参数算出 5.25，`round(…, 1)` 给 5.2，
    而按这里的语义应是 5.3。展示层的取整一律走本函数。
    """
    m = 10**nd
    v = math.floor(abs(x) * m + 0.5) / m
    v = v if x >= 0 else -v
    return int(v) if nd == 0 else v


def salt_to_sodium(salt_g):
    """食盐克数 → 钠毫克数。"""
    return salt_g * SALT_TO_SODIUM


def sodium_to_salt(mg):
    """钠毫克数 → 食盐克数。"""
    return mg / SALT_TO_SODIUM


def salt_dose(serving_g):
    """一道菜该放多少盐：按 0.15% 折，取到 0.1 g，并夹在 0.1~1.0 g 之间。

    按份量给是这一条的全部意义：固定 0.3 g/道 时，100 g 的拍黄瓜是 0.30%、
    355 g 的烤蔬菜盘是 0.08%，同一餐里差 3.7 倍。盐少的那盘没味道，人多半会
    再补一撮——那一撮不在账上。

    取到 0.1 g 是量具决定的：2 g 平勺只能分到 0.1 g 的精度，更细的档位写进菜谱
    也没人照做。上下限防的是极端份量：20 g 的蘸碟不该放 0.1 g，800 g 的烤盘
    也不该放到 1.2 g。
    """
    g = min(SALT_DOSE_MAX_G, max(SALT_DOSE_MIN_G, serving_g * SALT_DENSITY))
    return _r(g * 10) / 10


def kj_to_kcal(kj):
    """包装标示的 kJ → kcal。"""
    return kj / KJ_PER_KCAL


def kcal_of(grams, per_100g):
    """按克重与每 100 g 热量算单份热量。"""
    return grams * per_100g / 100


def oil_kcal(ml):
    """用油体积 → 热量。5 ml 约 44 kcal，这是最容易估漏的一项。"""
    return ml * OIL_KCAL_PER_ML


def estimate(items, kcal_by_id, oil_ml=0):
    """把若干样东西加成一餐。items 是 [(食材 id, 克数), ...]，油另计。

    rules.meal_anchor() 用它算总量，逐项拆分只是为了说明「热量从哪来」。
    """
    total = sum(kcal_of(g, kcal_by_id[i]) for i, g in items)
    return _r(total + oil_kcal(oil_ml))


def meal_anchor(kcal_by_id):
    """餐盘模型配出的一餐热量。

    kcal_by_id: {食材 id: 每 100 g 热量}，由调用方提供——gen.py 用内存里的表，
    build_plan.py 用 ingredients.json，两边算的是同一个数。
    """
    parts = []
    total = 0.0
    for iid, grams, role in PLATE:
        k = kcal_of(grams, kcal_by_id[iid])
        total += k
        parts.append({"id": iid, "role": role, "grams": grams, "kcal": _r(k)})
    oil = oil_kcal(PLATE_OIL_ML)
    total += oil
    return {
        "kcal": _r(total),
        "parts": parts,
        "oilMl": PLATE_OIL_ML,
        "oilKcal": _r(oil),
    }


def knobs(kcal_by_id):
    """三个调量旋钮：改什么、动多少 kcal。

    结论是「优先减油、加主食」——油的能量密度是米饭的 2.5 倍，
    同样砍 100 kcal，减油对饱腹感的影响远小于减饭。
    """
    rice_10g = kcal_of(10, kcal_by_id["rice"])
    chicken_50g = kcal_of(50, kcal_by_id["chicken-breast"])
    return [
        {"action": "主食 +10 g 生米", "deltaKcal": _r(rice_10g)},
        {"action": "油 −5 ml", "deltaKcal": -_r(oil_kcal(5))},
        {"action": "蛋白 150 g → 100 g（鸡胸）", "deltaKcal": -_r(chicken_50g)},
    ]


def baseline_items(ingredients):
    """每周固定周转（采购的第一层），从 `ingredients.weeklyBaseline` 取。

    日常菜单是当天现组的，撑不起一周采购量，所以采购永远是「固定周转 ∪ 当次要做的菜」。
    缺表就报错：静默当空表会让采购单少掉半页，而少掉的部分在成品里看不出来。
    """
    b = ingredients.get("weeklyBaseline")
    if not isinstance(b, dict) or not isinstance(b.get("items"), list):
        raise KeyError("ingredients.json 缺 weeklyBaseline.items")
    return b["items"]


def purchase_of(recipe_ids, recipes, ingredients, baseline=None):
    """把几道菜的配料聚合成采购行：需求克数 → 包装单元数。

    采购按「盒 / 把 / 颗」计数，不按克；克只用于下锅对量。份数取每道菜的
    `nutrition.servings`——一道做三份的菜就按三份买料。调料算常备，不进采购。

    同一味料先求和再取整，不逐菜取整：两份菜各要 120 g 鸡胸、各按 250 g 一盒算，
    逐菜取整会买成两盒，合起来其实一盒够。这是「先算总需求，再算几包」的理由。

    `baseline` 是每周固定周转（`ingredients.weeklyBaseline.items`）。日常菜单当天
    随机生成，逐周菜谱只是练习集，撑不起一周的采购——所以采购分两层，基线不随
    抽到哪些菜变动。合并规则是**取较大值而非相加**：基线说叶菜 2 把、本周菜谱要
    4 把，买 4 把就够，4 + 2 = 6 把只会烂在冰箱里。只在基线里的项 `needG` 记
    `null` 而不是 0——0 会被读成「这周不需要」。

    `recipe_ids` 里有不存在的菜就抛 KeyError，不静默跳过——静默跳过会让采购单
    少一行，而少一行在成品里看不出来。
    """
    rec = {r["id"]: r for r in recipes["items"]}
    item = {i["id"]: i for i in ingredients["items"]}
    pantry = {p["id"] for p in ingredients["pantry"]}

    missing = [rid for rid in recipe_ids if rid not in rec]
    if missing:
        raise KeyError(f"菜谱库里没有 {'、'.join(missing)}")

    base = {}
    for b in baseline or []:
        iid = b["item"]
        if iid not in item:
            raise KeyError(f"每周基线里的 {iid} 不在 ingredients.items 里")
        if not isinstance(b["units"], int) or b["units"] < 1:
            raise KeyError(f"每周基线 {iid} 的 units 必须是正整数，现在是 {b['units']!r}")
        base[iid] = b

    need: dict[str, float] = {}
    for rid in recipe_ids:
        r = rec[rid]
        servings = r["nutrition"]["servings"]
        for it in r["ingredients"]:
            if it["id"] in pantry or it["id"] not in item:
                continue
            need[it["id"]] = need.get(it["id"], 0) + it["g"] * servings

    rows = []
    for iid, grams in sorted(need.items(), key=lambda kv: (-kv[1], kv[0])):
        pack = item[iid]["pack"]
        # netG 通常是 [下界, 上界]，但固定规格包装会写成单值或 [x]。按元素个数取均值，
        # 不写死 / 2：否则 200 g 一盒会被读成 100 g，采购量直接翻倍，而且毫不报错。
        sizes = pack["netG"] if isinstance(pack["netG"], list) else [pack["netG"]]
        mid = sum(sizes) / len(sizes) if sizes else 0
        if not mid > 0:
            raise KeyError(f"{iid} 的 pack.netG 必须是正数区间，现在是 {pack['netG']!r}")
        row = {
            "item": iid,
            "needG": _r(grams),
            "units": max(1, math.ceil(grams / mid)),
            "packUnit": pack["unit"],
            "packNetG": pack["netG"],
        }
        if iid in base:
            row["units"] = max(row["units"], base[iid]["units"])
            row["baselineUnits"] = base[iid]["units"]
        rows.append(row)

    for iid, b in base.items():
        if iid in need:
            continue
        pack = item[iid]["pack"]
        rows.append(
            {
                "item": iid,
                "needG": None,
                "units": b["units"],
                "packUnit": pack["unit"],
                "packNetG": pack["netG"],
                "baselineUnits": b["units"],
                "note": b.get("note") or "每周固定周转",
            }
        )
    return rows


def salt_budget():
    """一天的盐如何分摊到餐与菜。

    盐没有「每道一个固定数」——那是按道给，不按克给，同一餐里咸淡能差 3.7 倍。
    实际下锅量由 `salt_dose(份量克数)` 定，这里把几档列出来供对照。
    """
    day_mg = salt_to_sodium(DAILY_SALT_G)
    return {
        "dailyG": DAILY_SALT_G,
        "dailyMg": _r(day_mg),
        "dishG": DISH_SALT_G,
        "dishMg": _r(salt_to_sodium(DISH_SALT_G)),
        "heavyDishG": DISH_SALT_G_HEAVY,
        "heavyDishMg": _r(salt_to_sodium(DISH_SALT_G_HEAVY)),
        "spoonG": SALT_SPOON_G,
        "spoonNote": (
            "盐按菜量给：2 g 平勺大约分四道 200 g 的菜；"
            "生抽 5 ml 折 0.9 g 盐，用它就少放盐——两者同计，别叠着放"
        ),
        "densityPct": _r(SALT_DENSITY * 100, 2),
        "densityNote": (
            f"每 100 g 菜约 {SALT_DENSITY * 100:.2f} g 盐，取到 0.1 g："
            "100 g 的拍黄瓜 0.2 g、220 g 的炒青菜 0.3 g、355 g 的烤盘 0.5 g。"
            "同样一勺盐摊在大盘菜上会淡——淡了可以补，咸了补不回来"
        ),
        "doseTable": [
            {
                "servingG": g,
                "saltG": salt_dose(g),
                "saltMg": _r(salt_to_sodium(salt_dose(g))),
            }
            for g in (100, 150, 200, 300, 400)
        ],
        "mealCapMg": meal_sodium_cap(),
        "mealCapNote": (
            f"一餐合计不超过日额度的 {MEAL_SODIUM_SHARE:.0%}"
            f"（{meal_sodium_cap()} mg）；两餐 {MEAL_SODIUM_SHARE * 2:.0%}"
            f" + 早餐 + 撒盐预留 {TABLE_SALT_G_PER_DAY} g 正好一日"
        ),
        "tableSaltMg": _r(salt_to_sodium(TABLE_SALT_G_PER_DAY)),
    }


def meal_sodium_cap():
    """一餐四道菜的钠合计上限。这是「餐」的额度，不是「天」的额度。"""
    return _r(salt_to_sodium(DAILY_SALT_G) * MEAL_SODIUM_SHARE)


def energy_ratio(nutrition):
    """一份营养的供能占比。脂肪 9 kcal/g，蛋白与碳水各 4 kcal/g。

    返回小数而非百分数：判据用小数比，展示时才乘 100。
    """
    k = nutrition.get("kcal") or 0
    if k <= 0:
        return {"protein": 0.0, "fat": 0.0, "carb": 0.0}
    return {
        # 用 `or 0` 而不是 `.get(k, 0)`：键存在但值为 null 时后者会原样返回 None，
        # 然后在乘法处炸掉。上面那行 kcal 已经是 `or 0`，三个宏量元素跟着同一口径。
        "protein": (nutrition.get("proteinG") or 0) * 4 / k,
        "fat": (nutrition.get("fatG") or 0) * 9 / k,
        "carb": (nutrition.get("carbG") or 0) * 4 / k,
    }


def fruit_daily_kcal():
    """每天水果的估算热量：品种表均值 × 每日克数。

    水果不参与菜谱营养核算（`fruit.json` 的 `_notes` 明写），但它是当天真吃下去的。
    日账里不记这一项，等于每天少算约 130 kcal——对一个管体重的工具，这是漏账。
    """
    global _FRUIT_KCAL, _FRUIT_STAMP
    stamp = data_stamp("fruit.json")
    if _FRUIT_KCAL is None or stamp != _FRUIT_STAMP:
        d = _load("fruit.json")
        grams = sum(d["dailyBasisG"]) / 2
        vals = [v["kcalPer100g"] for v in d["varieties"] if v.get("kcalPer100g")]
        _FRUIT_KCAL = _r(grams * (sum(vals) / len(vals)) / 100) if vals else 0
        _FRUIT_STAMP = stamp
    return _FRUIT_KCAL


_FRUIT_KCAL: int | None = None
_FRUIT_STAMP: tuple[int, int] | None = None

_BREAKFAST: dict | None = None
_BREAKFAST_STAMP: tuple[int, int] | None = None


def breakfast():
    """早餐的固定账：燕麦 40 g + 酸奶 200 g + 一枚蛋 + 一小把坚果。

    从 `ingredients.json` 现算，不在这里写死数字——包装规格一改，两处必然走样。
    这一餐买得到（`weeklyBaseline` 里有），以前却只进采购、不进核算：日账因此
    少掉约 470 kcal 与 150 mg 钠，「今天还剩」从第一餐起就是虚的。
    """
    global _BREAKFAST, _BREAKFAST_STAMP
    stamp = data_stamp("ingredients.json")
    if _BREAKFAST is None or stamp != _BREAKFAST_STAMP:
        nut = {i["id"]: i["nutrition"] for i in _load("ingredients.json")["items"]}
        rows: list[dict] = []
        k = p = f = c = na = 0.0
        for iid, grams, text in BREAKFAST:
            n = nut[iid]
            part = grams / 100
            k += n["kcalPer100g"] * part
            p += n["proteinG"] * part
            f += n["fatG"] * part
            c += n["carbG"] * part
            na += n.get("sodiumMgPer100g", 0) * part
            rows.append(
                {
                    "id": iid,
                    "text": text,
                    "grams": grams,
                    "kcal": _r(n["kcalPer100g"] * part),
                }
            )
        _BREAKFAST = {
            "rows": rows,
            "kcal": _r(k),
            "proteinG": _r(p, 1),
            "fatG": _r(f, 1),
            "carbG": _r(c, 1),
            "sodiumMg": _r(na),
        }
        _BREAKFAST_STAMP = stamp
    return _BREAKFAST


def meal_kcal_target():
    """一顿正餐的目标热量：日额度扣掉早餐与水果，再按两餐均分。

    `compose.default_target()` 以前取菜库中位组合（770），那回答的是「随便抓四道菜
    是多少」，不是「这一顿该吃多少」。两个数各自成立却对不上账：770×2 + 470 + 128
    = 2138，照目标吃一天是 107%，而没有任何一条判据守日热量。
    现在只剩一个来源：日额度。
    """
    return _r((DAILY_KCAL - breakfast()["kcal"] - fruit_daily_kcal()) / MEALS_PER_DAY)


def day_budget(meals, fruit_kcal=None, morning=None):
    """一天的账：已吃的每一餐 + 早餐 + 临场调味预留，对着日额度算。

    `meals` 是**列表**——一天两顿正餐。以前只收一餐，于是「今天」既不是「到现在
    为止」也不是「一整天」：它是「一餐 + 早餐 + 水果」，闭式 42%×2 里的第二餐在
    数据模型里没有位置。组第二餐时第一餐被覆盖，晚餐后仍显示午餐时的数。

    传一个 dict 也认（当成只有一餐），给命令行与旧调用方留路。

    `left` 是「今天真还能吃多少」；`nextMealCap` 是下一餐的可用上限，取剩余与单餐
    上限的较小值——只报剩余会让人以为下一餐可以放开吃。
    """
    if isinstance(meals, dict):
        meals = [meals]
    meals = list(meals or [])
    if fruit_kcal is None:
        fruit_kcal = fruit_daily_kcal()
    bf = morning if morning is not None else breakfast()
    reserve = _r(salt_to_sodium(TABLE_SALT_G_PER_DAY))
    na_limit = _r(salt_to_sodium(DAILY_SALT_G))

    na_meal = sum(m.get("sodiumMg", 0) for m in meals)
    na_used = na_meal + bf["sodiumMg"] + reserve
    oil_g = sum(m.get("oilG", 0.0) for m in meals)
    kcal = sum(m.get("kcal", 0) for m in meals) + bf["kcal"] + fruit_kcal
    protein = sum(m.get("proteinG", 0) for m in meals) + bf["proteinG"]
    veg = sum(m.get("vegG", 0) for m in meals)
    # 早餐固定一枚蛋（BREAKFAST 里的 eggs），它已经占掉蛋类周额度 300~350 g
    # 的七分之一。把它算进「今天已用的主料」，正餐再按钠升序挑时就不会又是蛋。
    # 只记蛋：酸奶、坚果、燕麦是另外的额度，不受「同一主料一天不重复」约束。
    # 已吃各餐的蛋白主料由 compose.totals() 写进 mainIds。
    used_main = {"eggs"}
    for m in meals:
        used_main.update(m.get("mainIds") or [])

    def part(used, limit):
        return {
            "used": _r(used, 1),
            "limit": limit,
            "pct": _r(used / limit * 100) if limit else 0,
            "left": _r(max(0.0, limit - used), 1),
        }

    sodium = part(na_used, na_limit)
    sodium |= {
        "meal": {"used": _r(na_meal), "pct": _r(na_meal / na_limit * 100)},
        "meals": [_r(m.get("sodiumMg", 0)) for m in meals],
        "breakfast": bf["sodiumMg"],
        "reserve": reserve,
        "nextMealCap": _r(min(max(0.0, na_limit - na_used), meal_sodium_cap())),
    }
    # 蔬菜不是一个「额度」，给区间而不是给上限：指南 300~500 g 是下限性质，
    # 两蔬菜格的公式把一天推到 520~900。写成百分比会让人以为 840 g 是「超标」。
    veg_part = {
        "used": _r(veg),
        "reference": VEG_DAILY_G,
        "range": [VEG_PER_MEAL_G[0] * MEALS_PER_DAY, VEG_PER_MEAL_G[1] * MEALS_PER_DAY],
    }
    return {
        "sodium": sodium,
        "oil": part(oil_g, DAILY_OIL_G),
        "kcal": part(kcal, DAILY_KCAL),
        "veg": veg_part,
        # 蛋白只有下限就变成「越多越好」：40 g 的下限在 701 kcal 里就是 23% 供能。
        # 这里给的是日口径的供能占比，与一餐的判据分开看。
        "protein": {
            "used": _r(protein, 1),
            "energyPct": _r(protein * 4 / kcal * 100) if kcal else 0,
            "limitEnergyPct": _r(PROTEIN_ENERGY_MAX * 100),
        },
        "mealCount": len(meals),
        "mealsLeft": max(0, MEALS_PER_DAY - len(meals)),
        "usedMainIds": sorted(used_main),
        "fruitKcal": _r(fruit_kcal),
        "breakfastKcal": bf["kcal"],
        "breakfast": bf,
        "reserveMg": reserve,
    }


def week_budget(days):
    """一周的动物性食物账。`days` 是几天、每天几餐：[[totals, ...], ...]。

    每餐的 `groupG` 由 `compose.totals()` 按菜的主组给出主料克数。前端只存菜 id，
    这里拿到的是后端重算过的合计——周账不能由客户端填。

    早餐按「七天、每天一枚」记：它是固定组合，不进组餐器，但 7 × 50 g = 350 g
    正好把指南蛋类周上限用完。这是正餐不排蛋的账面依据，不是说蛋不健康。
    鱼按「天」计次：一天里两餐都吃鱼只算一次，以免把频次刷上去。
    """
    days = list(days or [])
    egg_meal_g = 0
    fish_times = 0
    meat_g = 0
    soy_times = 0
    for meals in days:
        per_day: dict[str, int] = {}
        for m in meals or []:
            for k, v in (m.get("groupG") or {}).items():
                # groupG 由 compose.totals() 按菜谱克数加出来，不可能为负。
                # 负数会直接把周账抵掉（fish:-100 让一天吃鱼变成 0 次），
                # 所以这里是契约检查：与其让错数进账，不如当场报出来。
                numeric = isinstance(v, (int, float)) and not isinstance(v, bool)
                if not numeric or v < 0 or not math.isfinite(v):
                    raise ValueError(f"groupG[{k}] 必须是非负有限数，收到 {v!r}")
                per_day[k] = per_day.get(k, 0) + v
        egg_meal_g += per_day.get("egg", 0)
        meat_g += per_day.get("poultry", 0) + per_day.get("red-meat", 0)
        if per_day.get("fish", 0) > 0:
            fish_times += 1
        if per_day.get("soy", 0) > 0:
            soy_times += 1

    egg_bf_g = BREAKFAST_EGG_G * 7
    egg_used_g = egg_bf_g + egg_meal_g
    return {
        "daysRecorded": len(days),
        "egg": {
            "usedG": egg_used_g,
            "breakfastG": egg_bf_g,
            "mealG": egg_meal_g,
            "limitG": WEEK_EGG_MAX_G,
            "pct": _r(egg_used_g / WEEK_EGG_MAX_G * 100),
            "approxCount": _r(egg_used_g / BREAKFAST_EGG_G),
        },
        "fish": {
            "times": fish_times,
            "minTimes": WEEK_FISH_MIN_TIMES,
            "met": fish_times >= WEEK_FISH_MIN_TIMES,
        },
        "meat": {
            "usedG": _r(meat_g),
            "limitG": WEEK_MEAT_MAX_G,
            "pct": _r(meat_g / WEEK_MEAT_MAX_G * 100),
            "leftG": _r(max(0, WEEK_MEAT_MAX_G - meat_g)),
        },
        "soy": {"times": soy_times},
    }


def pizza_account(grams=300, na_per_100g=(500, 700)):
    """一张冷冻披萨的钠账，以及切半之后落在哪。

    8 寸整张约 300 g，钠 500–700 mg/100 g —— 整张就是一天的全部额度。
    """
    lo, hi = na_per_100g
    total = (grams * lo / 100, grams * hi / 100)
    return {
        "grams": grams,
        "sodiumMg": [_r(total[0]), _r(total[1])],
        "saltG": [
            _r(sodium_to_salt(total[0]), 1),
            _r(sodium_to_salt(total[1]), 1),
        ],
        "halfSodiumMg": [_r(total[0] / 2), _r(total[1] / 2)],
        "shareOfDailyLimit": [
            _r(total[0] / salt_to_sodium(DAILY_SALT_G) * 100),
            _r(total[1] / salt_to_sodium(DAILY_SALT_G) * 100),
        ],
    }


def oven_setting(celsius, fan=True):
    """风扇烤箱的设定温度。英国与欧洲大陆的租房烤箱默认 fan，北美多为上下火。"""
    return celsius - CONVECTION_DELTA_C if fan else celsius


def oven_table():
    """上下火 / 风扇 / 华氏刻度盘三者对照，直接读 overseas.json。

    华氏取刻度盘整数档（325 / 375 / 400 / 425），与 ℃ 的精确换算差 ±4 ℉，按档位设即可。
    """
    return _load("overseas.json")["oven"]["temperatures"]


# ---------------------------------------------------------------- 需要原始数据的统计
def _load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def data_stamp(name):
    """数据文件的轻量指纹（mtime_ns + size），给派生缓存判失效用。

    README 承诺「改 data/ 后刷新即生效」。进程内缓存不能比文件还长寿——
    早餐、水果热量与食材分类都按这个指纹重算，不动文件就还是一次 stat。
    """
    st = (DATA / name).stat()
    return (st.st_mtime_ns, st.st_size)


def sodium_rank():
    """按钠密度（mg/100 g）排序。与「单次下锅量」口径的结论不同：
    鸡精密度是生抽的三倍多，但一次只放 1 g（200 mg），生抽一次 5 ml（360 mg）。
    """
    items = _load("sodium.json")["items"]
    return sorted(items, key=lambda x: -x["sodiumMgPer100g"][1])


def asian_dependency():
    """三类对照里各自有多少项必须去亚超、有多少项要弃用。"""
    ov = _load("overseas.json")
    out = []
    for key, label, drop in (
        ("ingredients", "食材", 0),
        ("seasonings", "调料", sum(1 for s in ov["seasonings"] if s["role"] == "drop")),
        ("semiProducts", "半成品", 0),
    ):
        rows = ov[key]
        out.append(
            {
                "layer": label,
                "total": len(rows),
                "asianStore": sum(1 for r in rows if r["asianStore"]),
                "dropped": drop,
            }
        )
    return out


# ---------------------------------------------------------------- 报告
def report():
    ing = _load("ingredients.json")
    kcal = {i["id"]: i["nutrition"]["kcalPer100g"] for i in ing["items"]}
    kcal |= {p["id"]: p["nutrition"]["kcalPer100g"] for p in ing["pantry"] if p["edible"]}

    a = meal_anchor(kcal)
    print(
        f"一餐基准 {a['kcal']} kcal —— "
        + " + ".join(f"{p['role']} {p['grams']} g（{p['kcal']}）" for p in a["parts"])
        + f" + 油 {a['oilMl']} ml（{a['oilKcal']}）"
    )
    print("三个旋钮：" + "，".join(f"{k['action']} {k['deltaKcal']:+d}" for k in knobs(kcal)))

    b = salt_budget()
    print(
        f"盐预算：每天 {b['dailyG']} g（{b['dailyMg']} mg），每道菜 {b['dishG']} g"
        f"（{b['dishMg']} mg），一餐合计上限 {b['mealCapMg']} mg，重味 {b['heavyDishG']} g"
    )
    print(
        f"日额度：油 {DAILY_OIL_G} g、热量 {DAILY_KCAL} kcal；"
        f"供能比脂肪 ≤ {FAT_ENERGY_MAX:.0%}、碳水 ≥ {CARB_ENERGY_MIN:.0%}"
    )

    p = pizza_account()
    print(
        f"披萨钠账：{p['grams']} g 整张 {p['sodiumMg'][0]}–{p['sodiumMg'][1]} mg 钠"
        f"（{p['saltG'][0]}–{p['saltG'][1]} g 盐，日上限的 {p['shareOfDailyLimit'][0]}–{p['shareOfDailyLimit'][1]}%），"
        f"切半后 {p['halfSodiumMg'][0]}–{p['halfSodiumMg'][1]} mg"
    )

    for row in asian_dependency():
        print(
            f"亚超依赖 · {row['layer']}：{row['asianStore']}/{row['total']}"
            + (f"，弃用 {row['dropped']} 项" if row["dropped"] else "，不弃用任何一项")
        )

    top = sodium_rank()
    print(
        "钠密度（mg/100 g）："
        + " > ".join(f"{x['name']} {x['sodiumMgPer100g'][1]}" for x in top[:4])
    )

    print(
        f"温度：200 ℃ 上下火在风扇烤箱上设 {oven_setting(200)} ℃；对照 "
        + "；".join(
            f"{r['use']} {r['conventionalC']}/{r['fanC']} ℃（{r['fahrenheit']} ℉）"
            for r in oven_table()
        )
    )


if __name__ == "__main__":
    report()
