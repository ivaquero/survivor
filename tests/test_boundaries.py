"""边界与契约门禁：修过的每一处坑各留一条反向用例。

    uv run python tests/test_boundaries.py    # 或 pnpm boundaries

`test_api.py` 走 HTTP 验证路由与错误翻译，这里直接打函数：入参类型、外部接口
形状不齐、除零这三类问题在 HTTP 层要么构造不出来（`/api/convert` 只收 GET），
要么会被包装成看不出原因的 500。每条用例都对应一种真实发生过的失效方式。
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "survivor" / "scripts"))

import api  # noqa: E402 — 校验层与容量常量都在 api 里
import compose  # noqa: E402 — 路径调整之后才能导入
import geo  # noqa: E402
import query  # noqa: E402
import rules  # noqa: E402


class WeekBudgetTest(unittest.TestCase):
    """V4：周账里的 groupG 是「克数」，负数与非数都不能进账。

    负数不会让账变负，而是**抵消**：`fish:-100` 与另一天 `fish:100` 相加为 0，
    「这周吃了几次鱼」就从 1 次变成 0 次——少报比多报更难发现。
    """

    def week(self, group_g):
        return rules.week_budget([[{"groupG": group_g, "sodiumMg": 0}]])

    def test_negative_grams_rejected(self) -> None:
        for value in (-100, -0.1):
            with self.subTest(value=value), self.assertRaises(ValueError) as cm:
                self.week({"fish": value})
            self.assertIn("fish", str(cm.exception))

    def test_non_numeric_rejected(self) -> None:
        for value in ("100", None, True, math.nan, math.inf):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.week({"fish": value})

    def test_valid_grams_still_count(self) -> None:
        week = self.week({"fish": 120})
        self.assertEqual(week["fish"]["times"], 1)
        self.assertEqual(week["meat"]["usedG"], 0)

    def test_empty_days_are_fine(self) -> None:
        # 没记的那天不该被当成「吃了 0 g 鱼」而被拒
        week = rules.week_budget([[{}], []])
        self.assertEqual(week["daysRecorded"], 2)
        self.assertEqual(week["fish"]["times"], 0)


class JudgeTest(unittest.TestCase):
    """V6：目标热量被日账吃到 0 时，「偏差百分之几」没有定义。

    以前这里直接除，`target=0` 就是 ZeroDivisionError → 500。这一餐的蛋白、
    供能比、蔬菜克数照样可判，跳过这一条就够。
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.dishes = query.load("recipes.json")["items"][:4]
        cls.totals = compose.totals(cls.dishes)

    def test_zero_target_does_not_divide(self) -> None:
        text = compose.judge(self.totals, self.dishes, 0, 0)
        self.assertNotIn("热量偏", text)

    def test_normal_target_still_reports(self) -> None:
        text = compose.judge(self.totals, self.dishes, 1, 30)
        self.assertIn("热量偏", text)


class ForecastShapeTest(unittest.TestCase):
    """V5：daily 各数组短一格，不能让整条预报 500。

    Open-Meteo 的 daily 各数组理论上等长，但外部接口的「理论上」不能当契约。
    日期是唯一必需项；数值缺项按 None 处理，`classify()` 本来就让缺项的那天
    不进温度判据。
    """

    def setUp(self) -> None:
        self._get = geo._get

    def tearDown(self) -> None:
        geo._get = self._get

    def feed(self, daily: dict) -> None:
        geo._get = lambda *a, **k: {"daily": daily, "current": {}, "timezone": "UTC"}

    def test_short_series_pad_to_none(self) -> None:
        self.feed(
            {
                "time": ["2026-01-01", "2026-01-02", "2026-01-03"],
                "weather_code": [0],
                # temperature_2m_max 整体缺失
                "temperature_2m_min": [5, 6],
                "precipitation_sum": [0, 12],
            }
        )
        fc = geo.forecast(0.0, 0.0)
        self.assertEqual(len(fc["days"]), 3)
        self.assertEqual([d["code"] for d in fc["days"]], [0, None, None])
        self.assertEqual([d["tmax"] for d in fc["days"]], [None, None, None])
        self.assertEqual([d["tmin"] for d in fc["days"]], [5, 6, None])
        # 形状不齐也要能出天气事件，而不是抛异常
        self.assertIn(geo.classify(fc)["kind"], {"rainstorm", "coldwave", "heat", "none"})

    def test_missing_daily_raises_place_error(self) -> None:
        self.feed({})
        with self.assertRaises(geo.PlaceError):
            geo.forecast(0.0, 0.0)

    def test_unusable_dates_raise_place_error(self) -> None:
        # 日期要在 `resolve()` 里切片取月份，长度不足 10 的不能进
        self.feed({"time": [None, "", "2026"], "weather_code": [0, 0, 0]})
        with self.assertRaises(geo.PlaceError):
            geo.forecast(0.0, 0.0)


class RoundingConventionTest(unittest.TestCase):
    """V5：全仓只有 `rules._r` 一种取整口径——四舍五入远离零，不是银行家舍入。

    `round(66.5)` 给 66、`round(5.25, 1)` 给 5.2，而界面上「还差 5.2 g 盐」与
    「5.3 g」是两回事：预算类的 .5 平局被系统性压低，长期就会少放盐却以为按住了。
    口径统一后这些平局点必须落在远离零的一侧，且整数入参不能被浮点化（`521` 一旦
    变成 `521.0`，`/api/reference` 的逐字段基线就会整体改写）。
    """

    def test_ties_go_away_from_zero(self) -> None:
        for value, want in ((66.5, 67), (67.5, 68), (-2.5, -3), (52.5, 53), (0.5, 1)):
            with self.subTest(value=value):
                self.assertEqual(rules._r(value), want)

    def test_ndigits_ties(self) -> None:
        self.assertEqual(rules._r(5.25, 1), 5.3)  # round() 给 5.2
        self.assertEqual(rules._r(0.15, 1), 0.2)

    def test_integral_result_stays_int(self) -> None:
        for value in (521, 521.0, 521.4, 521.6):
            with self.subTest(value=value):
                got = rules._r(value)
                self.assertIsInstance(got, int)
                self.assertIn(got, (521, 522))


class EnergyRatioNullTest(unittest.TestCase):
    """V6：键存在但值为 null 的宏量元素不能把供能比算成崩。"""

    def test_null_macros_read_as_zero(self) -> None:
        # 当前数据没有 null，所以这条不防现有 bug，防的是 gen.py 之后写空值时
        # 从「界面少一个数」升级成 500。
        e = rules.energy_ratio({"kcal": 500, "proteinG": None, "fatG": 10, "carbG": None})
        self.assertEqual(e, {"protein": 0.0, "fat": 0.18, "carb": 0.0})

    def test_zero_kcal_short_circuits(self) -> None:
        self.assertEqual(rules.energy_ratio({"kcal": 0}), {"protein": 0.0, "fat": 0.0, "carb": 0.0})
        self.assertEqual(rules.energy_ratio({}), {"protein": 0.0, "fat": 0.0, "carb": 0.0})


class PackSizeTest(unittest.TestCase):
    """V7：`pack.netG` 的规格中值按元素数取均值，不写死除以 2。

    41 项目前全是两元素区间，所以这个坑现在不响。但单规格包装天然会写成
    `[200]` 或裸 `200`，一旦如此，`/2` 会把 200 g 一盒读成 100 g——采购量直接
    翻倍，而成品里看不出任何异常。
    """

    @staticmethod
    def buy(net_g):
        recipes = {
            "items": [
                {
                    "id": "r1",
                    "nutrition": {"servings": 1},
                    "ingredients": [{"id": "i1", "g": 300}],
                }
            ]
        }
        ingredients = {
            "items": [{"id": "i1", "pack": {"netG": net_g, "unit": "盒"}}],
            "pantry": [],
        }
        return rules.purchase_of(["r1"], recipes, ingredients)[0]

    def test_two_element_range(self) -> None:
        row = self.buy([150, 250])  # 中值 200 → ceil(300/200) = 2
        self.assertEqual(row["units"], 2)

    def test_single_element_pack(self) -> None:
        self.assertEqual(self.buy([200])["units"], 2)  # 旧实现会算成 3

    def test_scalar_pack(self) -> None:
        self.assertEqual(self.buy(200)["units"], 2)

    def test_non_positive_rejected(self) -> None:
        for net in ([0], [0, 0], -200, []):
            with self.subTest(net=net), self.assertRaises(KeyError) as cm:
                self.buy(net)
            self.assertIn("netG", str(cm.exception))


class IntParamTest(unittest.TestCase):
    """V8：整数参数不接受小数，也不接受 bool / 非有限值。"""

    def test_fractional_rejected(self) -> None:
        for value in (25.9, 25.1, -0.5):
            with self.subTest(value=value), self.assertRaises(api.ApiError) as cm:
                api._int(value, name="minutes")
            self.assertIn("minutes", str(cm.exception))

    def test_integral_float_still_accepted(self) -> None:
        # 有些序列化器会把整数写成 25.0，这不是调用方的错
        self.assertEqual(api._int(25.0, name="minutes"), 25)
        self.assertEqual(api._int(25, name="minutes"), 25)

    def test_absent_uses_default(self) -> None:
        self.assertIsNone(api._int(None, name="minutes"))
        self.assertEqual(api._int(None, 30, name="minutes"), 30)
        self.assertEqual(api._int("", 30, name="minutes"), 30)

    def test_bool_and_non_finite_rejected(self) -> None:
        for value in (True, False, math.nan, math.inf):
            with self.subTest(value=value), self.assertRaises(api.ApiError):
                api._int(value, name="proteinMin")


class TokenShapeTest(unittest.TestCase):
    """列表型入参形状不对时必须是 400，不能漏成 500 或静默改变语义。

    `_tokens` 直接 `for x in raw`：整数不可迭代 → TypeError → 500；字典可迭代，
    会被当成键列表悄悄收下——`have={"eggs": 1}` 变成「冰箱里有鸡蛋」，结果看着
    正常，判据已经被改了。
    """

    def test_scalar_rejected(self) -> None:
        for value in (5, 1.5, True):
            with self.subTest(value=value), self.assertRaises(api.ApiError):
                api._tokens(value, "have")

    def test_mapping_rejected(self) -> None:
        with self.assertRaises(api.ApiError) as cm:
            api._tokens({"eggs": 1}, "have")
        self.assertIn("have", str(cm.exception))

    def test_nested_item_rejected(self) -> None:
        with self.assertRaises(api.ApiError):
            api._tokens(["鸡蛋", ["西兰花"]], "have")

    def test_plain_list_still_works(self) -> None:
        self.assertEqual(api._tokens([" 鸡蛋 ", "", "西兰花"]), ["鸡蛋", "西兰花"])

    def test_csv_string_still_works(self) -> None:
        self.assertEqual(api._tokens("鸡蛋,西兰花"), ["鸡蛋", "西兰花"])


class MealIdShapeTest(unittest.TestCase):
    """dayMeals 里的菜 id 必须是文本：列表 / 对象做字典键会抛 TypeError → 500。"""

    def test_unhashable_id_rejected(self) -> None:
        for bad in ([["x"]], [{"x": 1}]):
            with self.subTest(bad=bad), self.assertRaises(api.ApiError) as cm:
                api._meals_from_ids([[bad]], "dayMeals")
            self.assertIn("必须是文本", str(cm.exception))

    def test_string_id_still_reachable(self) -> None:
        rid = query.load("recipes.json")["items"][0]["id"]
        out = api._meals_from_ids([[rid]], "dayMeals")
        self.assertEqual(len(out), 1)


class ForecastDateTest(unittest.TestCase):
    """外部预报的日期要能切成月份：长度够但不是 ISO 日期会 500。"""

    def setUp(self) -> None:
        self._get = geo._get

    def tearDown(self) -> None:
        geo._get = self._get

    def test_non_iso_date_raises_place_error(self) -> None:
        geo._get = lambda *a, **k: {
            "daily": {"time": ["abcdefghij"], "weather_code": [0]},
            "current": {},
            "timezone": "UTC",
        }
        with self.assertRaises(geo.PlaceError):
            geo.forecast(0.0, 0.0)

    def test_iso_date_still_parses(self) -> None:
        geo._get = lambda *a, **k: {
            "daily": {"time": ["2026-12-16"], "weather_code": [0]},
            "current": {},
            "timezone": "UTC",
        }
        fc = geo.forecast(0.0, 0.0)
        self.assertEqual(fc["days"][0]["date"], "2026-12-16")


class InputVolumeCapTest(unittest.TestCase):
    """V9：日账与周账的容量上限，取值对齐前端已有事实而非新发明。

    `store.js` 写入时本就 `.slice(0, 2)`、`lastSevenDays()` 只保 7 天，所以超过
    这个规模的账，前端自己就产不出来——它只可能来自伪造请求，而每一项都要重算
    一餐合计。上限是「前端能表达的最大账」，不是性能参数，因此正常数据不会被裁。
    """

    def setUp(self) -> None:
        self.ids = [r["id"] for r in query.load("recipes.json")["items"][:4]]

    def test_day_meal_cap_matches_rules(self) -> None:
        self.assertEqual(api.MAX_MEALS_PER_DAY, rules.MEALS_PER_DAY)

    def test_extra_meal_rejected(self) -> None:
        meals = [self.ids] * (api.MAX_MEALS_PER_DAY + 1)
        with self.assertRaises(api.ApiError) as cm:
            api._meals_from_ids(meals, "dayMeals")
        self.assertIn("dayMeals", str(cm.exception))

    def test_dish_cap_rejected(self) -> None:
        too_many = self.ids * (api.MAX_DISHES_PER_MEAL // 4 + 1)
        self.assertGreater(len(too_many), api.MAX_DISHES_PER_MEAL)
        with self.assertRaises(api.ApiError) as cm:
            api._meals_from_ids([too_many], "dayMeals")
        self.assertIn("道菜", str(cm.exception))

    def test_week_day_cap_rejected(self) -> None:
        raw = {f"2026-12-{d:02d}": [] for d in range(1, api.MAX_WEEK_DAYS + 2)}
        with self.assertRaises(api.ApiError) as cm:
            api._week_meals({"weekMeals": raw})
        self.assertIn(str(api.MAX_WEEK_DAYS), str(cm.exception))

    def test_realistic_week_accepted(self) -> None:
        # 满打满算：7 天 × 2 餐 × 4 道，必须原样收下，不裁不报错
        raw = {f"2026-12-{d:02d}": [self.ids, self.ids] for d in range(1, 8)}
        out = api._week_meals({"weekMeals": raw})
        self.assertEqual(len(out), 7)
        self.assertEqual([len(day) for day in out], [2] * 7)

    def test_absent_week_meals_is_empty(self) -> None:
        # 「没提供」与「提供了空账」都合法，但形状必须齐：给了 null 才算没提供
        self.assertEqual(api._week_meals({}), [])
        with self.assertRaises(api.ApiError):
            api._week_meals({"weekMeals": []})


if __name__ == "__main__":
    unittest.main(verbosity=2)
