"""survivor 的 JSON 接口层。

规则与数字全部来自 `survivor/scripts`；本文件只做三件事：参数校验、异常翻译、
字段裁剪。**不要在这里加算法**——要改判据改 `scripts/`，改完跑 `selfcheck.py`。

一处刻意的重复：`compose` 的餐盘角色标注（蛋白 / 生菜 / 熟菜 / 主食）与酱汁选择
在 `scripts/compose.py` 的 `render()` 里是打印格式，这里重新拼成结构化字段。
角色从菜自身的 `role` 取，不靠它在结果数组里的下标；生/熟判定仍调用
`compose.is_raw()`，酱汁仍调用 `compose.pick_sauce()`，不另立规则。

每个端点都是 `(params: dict) -> dict`，与 HTTP 框架无关；`main.py` 只负责把查询串
或 JSON 体塞进去。没有返回体的辅助函数以下划线开头。
"""

from __future__ import annotations

import math
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "survivor" / "scripts"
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

# 日账与周账由客户端提供，每一项都要重算一餐的合计（`meal.totals` + `pick_sauce`），
# 不设上限就等于让调用方决定一次请求要枚举多少道菜。下面三个数不拍脑袋，全部对齐
# 前端与规则里已有的事实：
#   · 一天几餐——`rules.MEALS_PER_DAY`，且 `store.js` 写入时本就 `.slice(0, 2)`，
#     第三餐在前端就已经不存在了，收到 >2 只可能是伪造或越界的调用。
#   · 一餐几道——`compose()` 恒为 4 道（`[蛋白, 蔬菜, 蔬菜, 主食]`，实测 50 组参数
#     的菜品数集合是 {4}）。这里取 8 是给手工记账和 CLI 留一倍余量，不是放给任意长度。
#   · 周账几天——`store.js` 的 `lastSevenDays()` 只保 7 天，第 8 天的键不会存在。
MAX_MEALS_PER_DAY = rules.MEALS_PER_DAY
MAX_DISHES_PER_MEAL = 8
MAX_WEEK_DAYS = 7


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
    # bool 是 int 的子类：`proteinMin: true` 会被 int() 读成 1，判据就从
    # 「至少 30 g 蛋白」静默变成「至少 1 g」。JSON 的 true/false 是类型错误，
    # 不是 1/0，所以单独拦一道。
    if isinstance(val, bool):
        raise ApiError(f"{name} 必须是整数，收到 {val!r}")
    # JSON 允许 NaN / Infinity 字面量（Python 的 json.loads 会收），而
    # int(float("inf")) 抛的是 OverflowError——不拦就漏成 500。
    if isinstance(val, float) and not math.isfinite(val):
        raise ApiError(f"{name} 必须是有限整数，收到 {val!r}")
    # 小数一律拒收而不是悄悄截断：`minutes: 25.9` 读成 25，调用方以为自己设了
    # 25.9 分钟，实际约束已经变了——差的那 0.9 分钟在结果里看不出来源。
    if isinstance(val, float) and not val.is_integer():
        raise ApiError(f"{name} 必须是整数，收到 {val!r}")
    try:
        n = int(val)
    except (TypeError, ValueError, OverflowError):
        raise ApiError(f"{name} 必须是整数，收到 {val!r}")
    if lo is not None and n < lo:
        raise ApiError(f"{name} 不能小于 {lo}，收到 {n}")
    if hi is not None and n > hi:
        raise ApiError(f"{name} 不能大于 {hi}，收到 {n}")
    return n


def _num(val: Any, default=None, name="参数", lo=None, hi=None):
    if val is None or val == "":
        return default
    # 同 `_int`：`float(True)` 是 1.0，布尔值不能当数字收。
    if isinstance(val, bool):
        raise ApiError(f"{name} 必须是数字，收到 {val!r}")
    try:
        n = float(val)
    except (TypeError, ValueError):
        raise ApiError(f"{name} 必须是数字，收到 {val!r}")
    # NaN 与任何数比较都为 False，lo/hi 夹不住它：蛋白下限一旦是 nan，
    # 判据被静默绕过，json.dumps 还会写出浏览器不认的 NaN token。
    if not math.isfinite(n):
        raise ApiError(f"{name} 必须是有限数字，收到 {val!r}")
    if lo is not None and n < lo:
        raise ApiError(f"{name} 不能小于 {lo}，收到 {n}")
    if hi is not None and n > hi:
        raise ApiError(f"{name} 不能大于 {hi}，收到 {n}")
    return n


def _tokens(raw: Any, label: str = "参数") -> list[str]:
    """把 ['鸡蛋','西兰花'] 或 '鸡蛋,西兰花' 统一成去空白的列表。

    形状不对就报错：字典会被当成键列表（静默选错菜），整数会抛 TypeError → 500。
    """
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list):
        raise ApiError(f"{label} 必须是文本或数组，收到 {raw!r}")
    out: list[str] = []
    for x in raw:
        if isinstance(x, (dict, list)):
            raise ApiError(f"{label} 的每一项必须是文本，收到 {x!r}")
        text = str(x).strip()
        if text:
            out.append(text)
    return out


def _items(raw: Any, kind: str, label: str) -> list[str]:
    """中文名或 id → id。解析不出就整批报错，不静默丢弃。

    `scripts/` 的原文提示是给命令行看的（叫你跑 `--list`），网页上没这条命令，
    所以只取前半句，后半句换成界面里的说法。
    """
    tokens = _tokens(raw, label)
    if not tokens:
        return []
    try:
        return query_mod.resolve(tokens, kind=kind)
    except query_mod.UsageError as e:
        head = str(e).split("。")[0]
        raise ApiError(f"{label}没对上：{head}。输入框带候选，从里面挑一个。")


def _truthy(val: Any, default: bool = False) -> bool:
    """请求里的布尔：`?refresh=0` 必须真的是「不刷新」，JSON 的 `"false"` 也一样。

    直接用 `bool()` 会把字符串 `"0"` 与 `"false"` 读成真，语义正好反过来。
    所有开关都走这里，不接受第二套口径。
    """
    if val is None:
        return default
    # 布尔与数字按自己的语义判，不转成字符串：`str(0.0)` 是 "0.0"，
    # 落到下面的字符串表里就成了「真」，语义正好反过来。
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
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


# ---------------------------------------------------------------- 目录
def health(_params: dict | None = None) -> dict:
    """探活：能读到数据就算健康。发布端与巡检脚本用它判断进程是否起来了。"""
    try:
        n = len(query_mod.load("recipes.json")["items"])
    except Exception:  # noqa: BLE001 — 数据坏了也要回 200，让调用方看到具体原因
        return {"ok": False, "service": "survivor", "recipes": 0}
    return {
        "ok": True,
        "service": "survivor",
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


# ---------------------------------------------------------------- 筛菜
def query_recipes(params: dict) -> dict:
    """按约束筛菜：`scripts/query.py --json` 的 HTTP 等价入口。

    只筛选、不重算营养——返回的每行就是 `catalog.recipes` 里的原始菜谱对象。
    前端可以拿它做「冰箱里有什么」的规则筛选，不必自己复制一遍 `select()`。
    """
    minutes = _int(params.get("minutes"), None, "用时", 0, 600)
    portability = _int(params.get("portability"), None, "可移植度", 1, 3)
    kcal_min = _int(params.get("kcalMin"), None, "热量下限", 0, 5000)
    kcal_max = _int(params.get("kcalMax"), None, "热量上限", 0, 5000)
    protein_min = _num(params.get("proteinMin"), None, "蛋白下限", 0, 300)
    sodium_max = _int(params.get("sodiumMax"), None, "钠上限", 0, 40000)
    groups = _tokens(params.get("group"), "group") or None
    line = params.get("line") or None
    if line not in (None, "raw", "semi"):
        raise ApiError("line 只能是 raw 或 semi")
    role = params.get("role") or None
    if role not in (None, "main", "side", "staple"):
        raise ApiError("role 只能是 main、side 或 staple")
    have = _items(params.get("have"), "item", "冰箱食材") or None
    text = str(params.get("q") or "").strip() or None
    limit = _int(params.get("limit"), None, "返回条数", 1, 200)

    rows = query_mod.select(
        minutes=minutes,
        portability=portability,
        kcal_min=kcal_min,
        kcal_max=kcal_max,
        protein_min=protein_min,
        sodium_max=sodium_max,
        groups=groups,
        line=line,
        role=role,
        have=have,
        text=text,
    )
    if limit is not None:
        rows = rows[:limit]
    return {"ok": True, "count": len(rows), "items": rows}


# ---------------------------------------------------------------- 组一餐
def _plate_role(r):
    """餐盘角色从菜自身的 role 取——数组多一格、换一格都不会静默错标。"""
    if r["role"] == "main":
        return "蛋白"
    if r["role"] == "staple":
        return "主食"
    return "生菜" if meal.is_raw(r) else "熟菜"


def _plate_rows(dishes: list[dict]) -> list[dict]:
    rows = []
    for r in dishes:
        n = r["nutrition"]
        rows.append(
            {
                "role": _plate_role(r),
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


def _meals_from_ids(raw, label: str, rec=None) -> list[dict]:
    """把 [[菜 id, ...], ...] 还原成营养合计。

    前端只传菜 id，营养由后端重算——账不能信客户端传来的数字，否则
    「今天还剩多少」「这周吃了几次鱼」都成了可以自己填的报表。
    日账与周账共用这一条还原路径，不各写一套。

    `rec` 是已加载的菜谱索引。一次组餐要还原「今天」与「最近七天」两处，
    不给就会各自 load 一遍 recipes.json——同一请求里重复解析同一份文件。
    """
    if not isinstance(raw, list):
        raise ApiError(f"{label} 必须是数组，每项是一餐的菜 id 列表")
    if len(raw) > MAX_MEALS_PER_DAY:
        raise ApiError(
            f"{label} 最多 {MAX_MEALS_PER_DAY} 餐（一天只算 {MAX_MEALS_PER_DAY} 餐的额度），"
            f"收到 {len(raw)} 项：把多余的餐并掉或只提交当天真正记下的餐"
        )
    if rec is None:
        rec = {r["id"]: r for r in query_mod.load("recipes.json")["items"]}
    out: list[dict] = []
    for i, ids in enumerate(raw, 1):
        # 空数组是「这一餐没记」，可以跳过；形状不对（null、对象、字符串）
        # 是解析不出，整批报错——静默跳过会让「今天还剩多少」凭空多出一餐。
        if not isinstance(ids, list):
            raise ApiError(f"{label} 第 {i} 餐必须是菜 id 数组，收到 {ids!r}")
        if len(ids) > MAX_DISHES_PER_MEAL:
            raise ApiError(f"{label} 第 {i} 餐最多 {MAX_DISHES_PER_MEAL} 道菜，收到 {len(ids)}")
        if not ids:
            continue
        # 菜 id 必须可哈希：列表 / 对象做字典键会抛 TypeError → 500。
        # 形状不对和「查不到」是两种错，分开报，别让解析错误漏成服务端异常。
        bad = [x for x in ids if not isinstance(x, str)]
        if bad:
            raise ApiError(f"{label} 第 {i} 餐的菜 id 必须是文本，收到 {bad[0]!r}")
        missing = [x for x in ids if x not in rec]
        if missing:
            raise ApiError(f"{label} 第 {i} 餐有查不到的菜：{'、'.join(map(str, missing))}")
        dishes = [rec[x] for x in ids]
        out.append(meal.totals(dishes, meal.pick_sauce(dishes)))
    return out


def _day_meals(payload: dict, rec=None) -> list[dict]:
    """今天已记的那几餐。

    前端最多记两餐；这里**全部收下**，不再裁切。以前裁到 `MEALS_PER_DAY - 1`
    是为了「给这次要组的那顿留位」，但组餐本来就是把这一顿算成一个新组合去
    和已吃的比，把已吃的丢掉会让「今天还剩多少」凭空多出一餐的量。前端点
    「记下这一餐」时，需要的是「已吃的 + 这一餐」都进账；要替换其中一餐，
    它会先清掉再记。
    """
    # 只有「键不存在」才算没提供。以前写 `payload.get("dayMeals") or []`，
    # 于是 `""`、`0`、`false` 也被当成空日账静默收下——类型错的请求不该
    # 变成「今天还没吃」，该报错。
    raw = payload.get("dayMeals")
    if raw is None:
        raw = []
    return _meals_from_ids(raw, "dayMeals", rec)


def _week_meals(payload: dict, rec=None) -> list[list[dict]]:
    """最近七天的餐，按日期分组。日期只作键，不起算——顺序由前端给。"""
    # 同 `_day_meals`：`[]` 是不是「没提供」以前由 `or {}` 决定，现在是
    # 「键不在」才算没提供，给了就必须是对的形状。
    raw = payload.get("weekMeals")
    if raw is None:
        return []
    if not isinstance(raw, dict):
        raise ApiError("weekMeals 必须是对象：日期 → 当天各餐的菜 id 列表")
    if len(raw) > MAX_WEEK_DAYS:
        raise ApiError(
            f"weekMeals 只保留最近 {MAX_WEEK_DAYS} 天（与前端 lastSevenDays 一致），收到 {len(raw)} 天："
            "先按日期裁掉更早的记录再提交"
        )
    return [_meals_from_ids(v, f"weekMeals[{k}]", rec) for k, v in raw.items()]


def _semi_blocked(rec=None) -> list[dict]:
    """钠单独就超过一餐上限的半成品。

    `--allow-semi` 开了却一个都没选上时，用户会以为开关坏了。真相是这些品项
    本来就放不进 5 g 盐/天的计划：冷冻意面一份 1200 mg，是日额度的 60%。
    与其让它静默落选，不如把这道算术摆出来。

    `rec` 是调用方已经加载好的菜谱索引；不给时自己读一次。
    """
    cap = rules.meal_sodium_cap()
    items = query_mod.load("recipes.json")["items"] if rec is None else rec.values()
    return [r for r in items if r["line"] == "semi" and r["nutrition"]["sodiumMg"] > cap]


def _semi_blocked_note(dishes: list[dict], allow_semi: bool, rec=None) -> dict | None:
    """开了半成品却没选上时，给出可直接印的理由（含钠区间与前三道）。

    区间与摘要在这里算：界面原来自己 `Math.min/Math.max` 那串钠值，
    属于对业务数字的比较而不是格式化——放在后端，口径只有一处。

    没东西要说时返回 `None`，不是空列表：调用方判断「有没有这句说明」用
    `if note` 就够，不必区分空列表与空对象两种假值。
    """
    if not allow_semi or any(r["line"] == "semi" for r in dishes):
        return None
    rows = _semi_blocked(rec)
    if not rows:
        return None
    mgs = [r["nutrition"]["sodiumMg"] for r in rows]
    return {
        "count": len(rows),
        "minMg": min(mgs),
        "maxMg": max(mgs),
        "names": [r["name"] for r in rows[:3]],
    }


def compose_meal(payload: dict) -> dict:
    allow_semi = _truthy(payload.get("allowSemi"), False)
    protein_min = _num(payload.get("proteinMin"), 30.0, "蛋白下限", 0, 200)
    minutes = _int(payload.get("minutes"), 25, "最长用时", 1, 240)
    kcal = _int(payload.get("kcal"), None, "目标热量", 100, 3000)
    have = _items(payload.get("have"), "item", "冰箱食材")

    # 日账先算：已吃的那几餐决定这一餐的目标热量、钠与油的上限。
    # 一餐的钠上限是日额度的 42%（840 mg），两餐 84% + 早餐 + 撒盐预留正好一日；
    # 但它只是「上限」，真正能给多少要看今天还剩多少。
    # 菜谱索引在这里取一次，日账与周账共用——两处各 load 一遍是白解析同一份文件。
    rec = {r["id"]: r for r in query_mod.load("recipes.json")["items"]}
    prior = _day_meals(payload, rec)
    budget = rules.day_budget(prior)
    # 周账只读不写：它记最近七天已经吃下的餐，不参与这一餐的筛选（见下面的说明）。
    week = rules.week_budget(_week_meals(payload, rec))
    lefts = max(1, budget["mealsLeft"])
    meal_cap = budget["sodium"]["nextMealCap"]
    oil_cap_ml = budget["oil"]["left"] / rules.OIL_FAT_PER_ML
    target = max(0, kcal if kcal is not None else rules._r(budget["kcal"]["left"] / lefts))

    if meal_cap < 300:
        return {
            "ok": False,
            "reason": (
                f"今天的钠只剩 {meal_cap} mg（日额度 2000，已吃 {budget['sodium']['used']}），"
                "凑不出一餐。把已记的那餐删掉，或者接受今天超一点、明天减回来"
            ),
            "targetKcal": target,
        }
    # 两餐都记满时「今天」没有空位了。仍组一餐的话，返回的 nextMealCap 会被读成
    # 「下一餐还能吃多少」，而它其实已经是余额、不是额度——前端靠 mealsLeft 挡住了，
    # 但命令行与将来的调用方拿到的是一份语义已经越界的餐。
    if budget["mealsLeft"] <= 0:
        return {
            "ok": False,
            "reason": (
                "今天两餐都记满了，再组就是第三顿。要换菜就把已记的那餐删掉，"
                "明天的额度从 2000 mg 重新开始"
            ),
            "targetKcal": target,
        }

    dishes, relax, _ = meal.solve(
        target,
        protein_min,
        meal_cap,
        minutes,
        have or None,
        allow_semi,
        oil_cap_ml=oil_cap_ml,
        # 早餐那枚蛋 + 今天已记各餐的主料都不再重复：指南蛋类 300~350 g/周，
        # 早餐一天一枚已经用掉七分之一，正餐再选蛋就是一天 5 枚。
        exclude_ids=budget["usedMainIds"],
    )
    if not dishes:
        # diagnose() 的原文是命令行口吻，把开关名换成界面上的说法
        reason = meal.diagnose(have or None, allow_semi).replace("--sodium-max ", "单菜钠上限")
        return {"ok": False, "reason": reason, "targetKcal": target}

    note = meal.RELAX_NOTE.get(relax, "")

    sauce = meal.pick_sauce(dishes)
    # 酱汁由菜决定，选组合时还不知道是哪一种，所以出结果后并进合计再算日账。
    # 不并就会让日油账少掉那 5 ml、日钠账少掉 80 mg。
    totals = meal.totals(dishes, sauce)
    energy = rules.energy_ratio(totals)
    today = rules.day_budget([*prior, totals])
    # 条形宽度在这里算好：钠/油/热量三行都是「占日额度多少」，超过 100 时截到满格
    # 另记 `over`。界面原来自己 Math.min(100, pct) 并比较 pct>100，那是对业务数字
    # 的处理，不是格式化——宽度算法放在后端，前端只把 width 填进 style。
    for key in ("sodium", "oil", "kcal"):
        part = today[key]
        part["barPct"] = min(100, part["pct"])
        part["over"] = part["pct"] > 100
    # 周账里的「还差几次鱼」也在这里算：界面原来做 f.minTimes - f.times，
    # 那个差额是额度语义的一部分，不应该由展示层决定。
    week["fish"]["shortTimes"] = max(0, week["fish"]["minTimes"] - week["fish"]["times"])
    return {
        "ok": True,
        "dishes": _plate_rows(dishes),
        "totals": totals,
        "relax": relax,
        "targetKcal": target,
        "note": note,
        "judge": meal.judge(totals, dishes, target, protein_min, today),
        "sauce": sauce,
        # 「按标签估」的身份跟着配料走，不跟着菜谱的 line 走：生鲜线上也能用到调味
        # 鱼排这类半成品主料，按 line 判会把它当生鲜菜，误差提示就没了。
        "semi": [r["name"] for r in dishes if r["nutrition"].get("sodiumBasis") == "label"],
        # 今天这一层：已吃的每一餐 + 这一餐 + 早餐 + 撒盐预留，对着日额度算。
        # 只算「这一餐」时，两餐制的第二餐在模型里没有位置，晚餐后仍显示午餐的数。
        "day": today,
        "energy": {
            "proteinPct": rules._r(energy["protein"] * 100),
            "fatPct": rules._r(energy["fat"] * 100),
            "carbPct": rules._r(energy["carb"] * 100),
        },
        # 展示用的百分比也由后端给，前端只格式化——避免界面自己再乘一遍。
        # 只留前端真读的三个：其余算出来没人看，却各是一次除法与取整，
        # 而且没人读就没人发现它算错。要加回来先加读取方。
        "derived": {
            # 目标热量的剩余可能被已吃的餐吃到 0（或负），此时「偏差百分之几」
            # 没有定义。回 0 而不是除法崩成 500——前端只拿它染色条。
            "kcalDeviationPct": rules._r((totals["kcal"] - target) / target * 100) if target else 0,
            "sodiumDayPct": today["sodium"]["pct"],
            "sodiumNextMealCap": today["sodium"]["nextMealCap"],
        },
        "limits": {
            "proteinMin": protein_min,
            # 这一餐实际可用的钠上限：取「今天剩的」与「一餐上限」的较小值
            "sodiumMealCap": meal_cap,
            "sodiumMealCapFull": rules.meal_sodium_cap(),
            "saltDensityPct": rules._r(rules.SALT_DENSITY * 100, 2),
            "vegRange": list(rules.VEG_PER_MEAL_G),
        },
        # 开了半成品却没选上时，把「为什么」一起带回去——否则开关看起来是坏的。
        # 钠的区间与这句摘要都在这里算好：前端只负责印字，不自己求 min/max——
        # 那是对业务数字的比较，不是格式化，界面上再算一遍就成了第二处口径。
        "semiBlocked": _semi_blocked_note(dishes, allow_semi, rec),
        # 这一周的动物性食物账：蛋/鱼/肉按指南的周额度对。只展示与提示，
        # 不回灌筛选——周内「还差几次鱼」是趋势，不能硬塞进今天这一餐。
        "week": week,
    }


# ---------------------------------------------------------------- 采购与保鲜
def _basket_args(payload: dict):
    """采购与保鲜共用的参数面。

    `baseline` 默认开：采购永远是「每周固定周转 ∪ 当次要做的菜」。练习集取消后
    没有周表可读，固定周转是唯一不随选菜变动的底价。
    """
    dishes = _items(payload.get("dishes"), "recipe", "菜名")
    week = _int(payload.get("week"), None, "周次", 1, None)
    # 显式给 week 就是「读第 N 周的表」，除非同时显式说 baseline=true。
    # 不给 week 时保持原默认（baseline 开），现有调用方的行为不变。
    if week is not None and "baseline" not in payload:
        baseline = False
    else:
        baseline = _truthy(payload.get("baseline"), True)
    return {
        "dishes": dishes or None,
        "baseline": baseline,
        "week": week,
        "month": _int(payload.get("month"), None, "月份", 1, 12),
        "channel": _channel(payload.get("channel")),
        "location": _location(payload.get("location")),
        "weather": _weather(payload.get("weather")),
    }


def basket(payload: dict) -> dict:
    args = _basket_args(payload)
    # 关掉固定周转又不给周次与菜，三者一个都没有，表就无从算起。
    # 以前 `baseline: "false"` 被 `bool()` 读成真，这条路径走不到；现在语义
    # 对了，就得给一句能照着改的提示，而不是让它落到「第 None 周」。
    if args["week"] is None and not args["baseline"] and not args["dishes"]:
        raise ApiError("关掉固定周转时，要么给 week 读某一周的表，要么给 dishes 按菜现算")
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
        w = shelf_mod.week(n=args["week"] or 1, dishes=args["dishes"], baseline=args["baseline"])
    except KeyError as e:
        raise ApiError(str(e))
    return {"ok": True, **w}


def shelf_split(payload: dict) -> dict:
    args = _basket_args(payload)
    try:
        s = shelf_mod.split(n=args["week"] or 1, dishes=args["dishes"], baseline=args["baseline"])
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
                "barPct": min(100, rules._r(x["sodiumMgPer100g"][1] / top * 100)),
            }
            for x in rank
        ],
        "asian": [
            {**row, "sharePct": rules._r(row["asianStore"] / row["total"] * 100)} for row in asian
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
        out["sodiumMg"] = rules._r(rules.salt_to_sodium(salt))
    sodium = _num(params.get("sodiumMg"), None, "钠（mg）", 0, 40000)
    if sodium is not None:
        out["sodiumMgFromMg"] = rules._r(sodium)
        out["saltGFromMg"] = rules._r(rules.sodium_to_salt(sodium), 2)
    oil = _num(params.get("oilMl"), None, "油（ml）", 0, 500)
    if oil is not None:
        out["oilMl"] = oil
        out["oilKcal"] = rules._r(rules.oil_kcal(oil))
        out["oilFatG"] = rules._r(oil * rules.OIL_FAT_PER_ML, 1)
    kj = _num(params.get("kj"), None, "能量（kJ）", 0, 20000)
    if kj is not None:
        out["kj"] = kj
        out["kcal"] = rules._r(rules.kj_to_kcal(kj))
    c = _num(params.get("celsius"), None, "温度（℃）", 0, 400)
    if c is not None:
        fan = _truthy(params.get("fan"), True)
        out["celsius"] = c
        out["fan"] = fan
        # 两个数都要跟着 fan 走：原来这里写死 fan=True，上下火烤箱 200 ℃
        # 会被报成风扇设定 180 ℃，只有华氏那一项跟着变——同一行里两套口径。
        out["fanC"] = rules.oven_setting(c, fan=fan)
        out["fahrenheit"] = rules._r(rules.oven_setting(c, fan=fan) * 9 / 5 + 32)
    return out
