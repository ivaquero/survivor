"""meal-planner 的 JSON 接口层。

规则与数字全部来自 `meal-planner/scripts`；本文件只做三件事：参数校验、异常翻译、
字段裁剪。**不要在这里加算法**——要改判据改 `scripts/`，改完跑 `selfcheck.py`。

一处刻意的重复：`compose` 的餐盘角色标注（蛋白 / 生菜 / 熟菜 / 主食）与酱汁选择
在 `scripts/compose.py` 的 `render()` 里是打印格式，这里重新拼成结构化字段，
判定仍调用 `compose.is_raw()` 与 `compose.pick_sauce()`，不另立规则。

每个端点都是 `(params: dict) -> dict`，与 HTTP 框架无关；`main.py` 只负责把查询串
或 JSON 体塞进去。没有返回体的辅助函数以下划线开头。
"""

from __future__ import annotations

import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "meal-planner" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import compose as meal
import fruit as fruit_mod
import geo
import price as price_mod
import query as query_mod
import rules
import shelf as shelf_mod

WEATHERS = ("heat", "rainstorm", "coldwave")
LOCATIONS = ("tier1", "tier2", "origin")
CHANNELS = ("hemaxian", "taoxiaopang", "xianfeng")


class ApiError(Exception):
    """参数或数据问题，翻译成 4xx 给前端。"""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


# ---------------------------------------------------------------- 入参辅助
def _int(val: Any, default=None, name="参数", lo=None, hi=None):
    if val is None or val == "":
        return default
    try:
        n = int(val)
    except (TypeError, ValueError):
        raise ApiError(f"{name} 必须是整数，收到 {val!r}")
    if lo is not None and n < lo:
        raise ApiError(f"{name} 不能小于 {lo}，收到 {n}")
    if hi is not None and n > hi:
        raise ApiError(f"{name} 不能大于 {hi}，收到 {n}")
    return n


def _num(val: Any, default=None, name="参数", lo=None, hi=None):
    if val is None or val == "":
        return default
    try:
        n = float(val)
    except (TypeError, ValueError):
        raise ApiError(f"{name} 必须是数字，收到 {val!r}")
    if lo is not None and n < lo:
        raise ApiError(f"{name} 不能小于 {lo}，收到 {n}")
    if hi is not None and n > hi:
        raise ApiError(f"{name} 不能大于 {hi}，收到 {n}")
    return n


def _tokens(raw: Any) -> list[str]:
    """把 ['鸡蛋','西兰花'] 或 '鸡蛋,西兰花' 统一成去空白的列表。"""
    if not raw:
        return []
    if isinstance(raw, str):
        raw = raw.split(",")
    return [str(x).strip() for x in raw if str(x).strip()]


def _items(raw: Any, kind: str, label: str) -> list[str]:
    """中文名或 id → id。解析不出就整批报错，不静默丢弃。

    `scripts/` 的原文提示是给命令行看的（叫你跑 `--list`），网页上没这条命令，
    所以只取前半句，后半句换成界面里的说法。
    """
    tokens = _tokens(raw)
    if not tokens:
        return []
    try:
        return query_mod.resolve(tokens, kind=kind)
    except query_mod.UsageError as e:
        head = str(e).split("。")[0]
        raise ApiError(f"{label}没对上：{head}。输入框带候选，从里面挑一个。")


def _truthy(val: Any, default: bool = False) -> bool:
    """查询串里的布尔：`?refresh=0` 必须真的是「不刷新」。

    直接用 `bool()` 会把字符串 `"0"` 读成真，语义正好反过来。
    """
    if val is None:
        return default
    return str(val).strip().lower() not in ("", "0", "false", "no", "off")


def _weather(val: Any):
    if val in (None, "", "none"):
        return None
    if val not in WEATHERS:
        raise ApiError(f"天气只能是 {' / '.join(WEATHERS)}，收到 {val!r}")
    return val


def _location(val: Any) -> str:
    loc = val or "tier1"
    if loc not in LOCATIONS:
        raise ApiError(f"地点只能是 {' / '.join(LOCATIONS)}，收到 {loc!r}")
    return loc


def _channel(val: Any):
    if val in (None, "", "auto"):
        return None
    if val not in CHANNELS:
        raise ApiError(f"渠道只能是 {' / '.join(CHANNELS)}，收到 {val!r}")
    return val


def _standards() -> dict:
    return query_mod.load("plan.json")["standards"]


# ---------------------------------------------------------------- 目录
def health(_params: dict | None = None) -> dict:
    """探活：能读到数据就算健康。发布端与巡检脚本用它判断进程是否起来了。"""
    try:
        n = len(query_mod.load("recipes.json")["items"])
    except Exception:  # noqa: BLE001 — 数据坏了也要回 200，让调用方看到具体原因
        return {"ok": False, "service": "meal-planner", "recipes": 0}
    return {
        "ok": True,
        "service": "meal-planner",
        "recipes": n,
        "python": sys.version.split()[0],
    }


def catalog(_params: dict | None = None) -> dict:
    """前端一次拿齐：食材、菜谱、标准、酱汁、价格维度。

    UI 只做展示与筛选，不做推导——所有数值字段都由这里或 `/api/compose`
    之类的计算端点给出。

    不再下发周表：周表是九周练习集，产品里只留「今晚吃什么 / 采购 / 参考」三屏。
    采购要的数量由 `/api/basket` 按「固定周转 ∪ 自选菜」现算。
    """
    ing = query_mod.load("ingredients.json")
    rec = query_mod.load("recipes.json")
    plan = query_mod.load("plan.json")
    market = query_mod.load("market.json")

    return {
        "standards": plan["standards"],
        "sauces": plan["sauces"],
        "sources": ing.get("sources", []),
        "servingBasis": ing.get("servingBasis"),
        "storageBasis": ing.get("storageBasis"),
        "weeklyBaseline": ing.get("weeklyBaseline"),
        "priceBasis": market.get("priceBasis"),
        "currency": market.get("currency"),
        "channels": {
            k: {"name": v["name"], "note": v.get("note", "")} for k, v in market["channels"].items()
        },
        "locations": {
            k: {"name": v["name"], "note": v.get("note", "")}
            for k, v in market["locations"].items()
        },
        "weather": [{"id": w["id"], "name": w["name"]} for w in market["weather"]],
        "ingredients": ing["items"],
        "pantry": ing["pantry"],
        "recipes": rec["items"],
    }


# ---------------------------------------------------------------- 组一餐
def _plate_rows(dishes: list[dict]) -> list[dict]:
    rows = []
    for i, r in enumerate(dishes):
        n = r["nutrition"]
        if i == 0:
            role = "蛋白"
        elif i == 3:
            role = "主食"
        else:
            role = "生菜" if meal.is_raw(r) else "熟菜"
        rows.append(
            {
                "role": role,
                "id": r["id"],
                "name": r["name"],
                "qty": "、".join(x["qty"] for x in r["ingredients"][:2]),
                "minutes": r["minutes"],
                "kcal": n["kcal"],
                "proteinG": n["proteinG"],
                "sodiumLabel": meal.sodium_cell(r).strip(),
                "sodiumMg": n["sodiumMg"],
                "sodiumAddedMg": n["sodiumAddedMg"],
                "sodiumNaturalMg": n["sodiumNaturalMg"],
                "sodiumBasis": n.get("sodiumBasis"),
                "line": r["line"],
                "method": r["method"],
                "params": r["params"],
                "key": r["key"],
                "portability": r["portability"],
            }
        )
    return rows


def compose_meal(payload: dict) -> dict:
    std = _standards()
    allow_semi = bool(payload.get("allowSemi"))
    protein_min = _num(payload.get("proteinMin"), 30.0, "蛋白下限", 0, 200)
    per_dish = _int(
        payload.get("sodiumMaxPerDish"),
        std["sodiumMaxPerDishMg"],
        "单菜钠上限",
        1,
        5000,
    )
    minutes = _int(payload.get("minutes"), 30, "最长用时", 1, 240)
    # 一餐的钠上限是日额度的 42%（rules.MEAL_SODIUM_SHARE，840 mg），不是日额度本身。
    # 两餐 84% + 早餐 + 撒盐预留正好一日；把这两个数混用，就会让「这一餐吃掉 80%
    # 日额度」被判成合格。
    meal_cap = rules.meal_sodium_cap()
    kcal = _int(payload.get("kcal"), None, "目标热量", 100, 3000)
    have = _items(payload.get("have"), "item", "冰箱食材")

    target = kcal or meal.default_target(allow_semi)
    dishes, relax, _ = meal.compose(
        target, protein_min, per_dish, meal_cap, minutes, have or None, allow_semi
    )
    if not dishes:
        # diagnose() 的原文是命令行口吻，把开关名换成界面上的说法
        reason = meal.diagnose(have or None, allow_semi).replace("--sodium-max ", "单菜钠上限")
        return {"ok": False, "reason": reason, "targetKcal": target}

    note = {
        "": "",
        "strict": "",
        "time": "库里没有能按时做完的组合，已放宽用时，实际最长一道超了",
        "energy": "没有脂肪与碳水都落在判据内的组合，已放宽供能比——把最肥的那道换成鸡胸、虾或豆腐更有效",
    }.get(relax, "")

    sauce = meal.pick_sauce(dishes)
    # 酱汁由菜决定，选组合时还不知道是哪一种，所以出结果后并进合计再算日账。
    # 不并就会让日油账少掉那 5 ml、日钠账少掉 80 mg。
    totals = meal.totals(dishes, sauce)
    energy = rules.energy_ratio(totals)
    day = rules.day_budget(totals)
    return {
        "ok": True,
        "dishes": _plate_rows(dishes),
        "totals": totals,
        "relax": relax,
        "targetKcal": target,
        "note": note,
        "judge": meal.judge(totals, dishes, target, protein_min, per_dish, meal_cap),
        "sauce": sauce,
        # 「按标签估」的身份跟着配料走，不跟着菜谱的 line 走：生鲜线上也能用到调味
        # 鱼排这类半成品主料，按 line 判会把它当生鲜菜，误差提示就没了。
        "semi": [
            r["name"] for r in dishes if r["nutrition"].get("sodiumBasis") == "label"
        ],
        # 今天这一层：钠、油、热量各占日额度多少，剩下多少。判据按天定，
        # 界面必须能回答「还剩多少」，否则用户只会看到一餐的数字然后自己猜。
        # 三段都算进来了：这一餐 + 固定的早餐 + 撒盐预留。
        "day": day,
        "energy": {
            "proteinPct": round(energy["protein"] * 100),
            "fatPct": round(energy["fat"] * 100),
            "carbPct": round(energy["carb"] * 100),
            "fatMaxPct": round(rules.FAT_ENERGY_MAX * 100),
            "carbMinPct": round(rules.CARB_ENERGY_MIN * 100),
        },
        # 展示用的百分比也由后端给，前端只格式化——避免界面自己再乘一遍
        "derived": {
            "kcalDeviationPct": round((totals["kcal"] - target) / target * 100),
            "sodiumMealPct": day["sodium"]["meal"]["pct"],
            "sodiumDayPct": day["sodium"]["pct"],
            "sodiumNextMealCap": day["sodium"]["nextMealCap"],
            "proteinShortG": round(max(0.0, protein_min - totals["proteinG"]), 1),
        },
        "limits": {
            "proteinMin": protein_min,
            "sodiumMaxPerDish": per_dish,
            "minutes": minutes,
            "sodiumMealCap": meal_cap,
        },
    }


# ---------------------------------------------------------------- 采购与保鲜
def _basket_args(payload: dict):
    """采购与保鲜共用的参数面。

    `baseline` 默认开：采购永远是「每周固定周转 ∪ 当次要做的菜」。练习集取消后
    没有周表可读，固定周转是唯一不随选菜变动的底价。
    """
    dishes = _items(payload.get("dishes"), "recipe", "菜名")
    return {
        "dishes": dishes or None,
        "baseline": bool(payload.get("baseline", True)),
        "month": _int(payload.get("month"), None, "月份", 1, 12),
        "channel": _channel(payload.get("channel")),
        "location": _location(payload.get("location")),
        "weather": _weather(payload.get("weather")),
    }


def basket(payload: dict) -> dict:
    args = _basket_args(payload)
    try:
        b = price_mod.basket(**args)
    except SystemExit as e:
        raise ApiError(str(e.code) if e.code else "周表不存在")
    except KeyError as e:
        raise ApiError(f"查不到对应品项：{e}")
    return {"ok": True, **b}


def shelf_week(payload: dict) -> dict:
    args = _basket_args(payload)
    try:
        w = shelf_mod.week(dishes=args["dishes"], baseline=args["baseline"])
    except KeyError as e:
        raise ApiError(str(e))
    return {"ok": True, **w}


def shelf_split(payload: dict) -> dict:
    args = _basket_args(payload)
    try:
        s = shelf_mod.split(dishes=args["dishes"], baseline=args["baseline"])
    except KeyError as e:
        raise ApiError(str(e))
    return {"ok": True, **s}


# ---------------------------------------------------------------- 定位与天气
def place(params: dict) -> dict:
    """坐标 → 城市 + 当季月份 + 天气事件 + 价格档。

    坐标由浏览器给（定位授权或 IP 定位），服务端只做反查与折算，不落库。
    档位名称、天气名称都从 `data/market.json` 补，前端不再自己拼词。
    """
    lat = _num(params.get("lat"), None, "纬度", -90, 90)
    lon = _num(params.get("lon"), None, "经度", -180, 180)
    if lat is None or lon is None:
        raise ApiError("需要 lat 与 lon 两个坐标")
    try:
        r = geo.resolve(lat, lon, refresh=_truthy(params.get("refresh")))
    except geo.PlaceError as e:
        raise ApiError(f"定位或天气服务不可用：{e}", 502)

    m = query_mod.load("market.json")
    loc = m["locations"][r["location"]]
    r["locationName"] = loc["name"]
    r["locationNote"] = loc["note"]
    r["weatherName"] = next((w["name"] for w in m["weather"] if w["id"] == r["kind"]), "未见异常")
    return r


# ---------------------------------------------------------------- 水果
def fruit_week(params: dict) -> dict:
    month = _int(params.get("month"), price_mod.current_month(), "月份", 1, 12)
    days = _int(params.get("days"), None, "天数", 1, 31)
    try:
        w = fruit_mod.compose(month, days)
    except ValueError as e:
        raise ApiError(str(e))
    return {"ok": True, **w}


# ---------------------------------------------------------------- 参考与换算
def reference(_params: dict | None = None) -> dict:
    ing = query_mod.load("ingredients.json")
    kcal = {i["id"]: i["nutrition"]["kcalPer100g"] for i in ing["items"]}
    kcal |= {p["id"]: p["nutrition"]["kcalPer100g"] for p in ing["pantry"] if p["edible"]}
    ov = query_mod.load("overseas.json")
    rank = rules.sodium_rank()
    # 食盐（40000 mg/100 g）是基准而非「调味料」，拿它做刻度会让其余条全部贴地
    others = [x["sodiumMgPer100g"][1] for x in rank if x["sodiumMgPer100g"][1] < 40000]
    top = max(others, default=1) or 1
    asian = rules.asian_dependency()
    return {
        "ok": True,
        "saltBudget": rules.salt_budget(),
        "anchor": rules.meal_anchor(kcal),
        "knobs": rules.knobs(kcal),
        "pizza": rules.pizza_account(),
        "oven": rules.oven_table(),
        "sodiumRank": [
            {
                "id": x.get("pantryId") or x.get("id"),
                "name": x["name"],
                "per100g": x["sodiumMgPer100g"],
                "refDose": {"value": x["refAmount"]["value"], "unit": x["refAmount"]["unit"]},
                "dishDose": x.get("dishDose"),
                "dishSaltG": x.get("dishSaltG"),
                "dishSodiumMg": x.get("dishSodiumMg"),
                "note": x.get("note", ""),
                # 条形宽度也在后端算好，前端只画不算；食盐按满格截断
                "barPct": min(100, round(x["sodiumMgPer100g"][1] / top * 100)),
            }
            for x in rank
        ],
        "asian": [
            {**row, "sharePct": round(row["asianStore"] / row["total"] * 100)} for row in asian
        ],
        "overseas": {
            "sourcingPrinciple": ov.get("sourcingPrinciple", ""),
            "ingredients": [
                {
                    "id": x["id"],
                    "name": x.get("zh") or x["id"],
                    "overseas": x.get("overseas", ""),
                    "asianStore": x.get("asianStore"),
                    "refId": x.get("refId"),
                    "note": x.get("note", ""),
                }
                for x in ov["ingredients"]
            ],
            "seasonings": [
                {
                    "id": x["id"],
                    "name": x.get("zh") or x["id"],
                    "overseas": x.get("overseas", ""),
                    "conversion": x.get("conversion", ""),
                    "role": x.get("role"),
                    "asianStore": x.get("asianStore"),
                    "replacedBy": x.get("replacedBy", []),
                    "note": x.get("note", ""),
                }
                for x in ov["seasonings"]
            ],
            "semiProducts": [
                {
                    "id": x["id"],
                    "name": x.get("zh") or x["id"],
                    "overseas": x.get("overseas", ""),
                    "mealsPerPack": x.get("mealsPerPack"),
                    "note": x.get("note", ""),
                }
                for x in ov.get("semiProducts", [])
            ],
            "constraints": ov.get("constraints", []),
            "checklist": ov.get("checklist", []),
        },
    }


def convert(params: dict) -> dict:
    """四把换算器。输入哪几项就算哪几项，不给就跳过。"""
    out: dict[str, Any] = {"ok": True}
    salt = _num(params.get("saltG"), None, "盐（g）", 0, 100)
    if salt is not None:
        out["saltG"] = salt
        out["sodiumMg"] = round(rules.salt_to_sodium(salt))
    sodium = _num(params.get("sodiumMg"), None, "钠（mg）", 0, 40000)
    if sodium is not None:
        out["sodiumMgFromMg"] = round(sodium)
        out["saltGFromMg"] = round(rules.sodium_to_salt(sodium), 2)
    oil = _num(params.get("oilMl"), None, "油（ml）", 0, 500)
    if oil is not None:
        out["oilMl"] = oil
        out["oilKcal"] = round(rules.oil_kcal(oil))
        out["oilFatG"] = round(oil * rules.OIL_FAT_PER_ML, 1)
    kj = _num(params.get("kj"), None, "能量（kJ）", 0, 20000)
    if kj is not None:
        out["kj"] = kj
        out["kcal"] = round(rules.kj_to_kcal(kj))
    c = _num(params.get("celsius"), None, "温度（℃）", 0, 400)
    if c is not None:
        fan = _truthy(params.get("fan"), True)
        out["celsius"] = c
        out["fan"] = fan
        out["fanC"] = rules.oven_setting(c, fan=True)
        out["fahrenheit"] = (
            round(c * 9 / 5 + 32) if not fan else round(rules.oven_setting(c, True) * 9 / 5 + 32)
        )
    return out
