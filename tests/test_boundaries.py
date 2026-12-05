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
sys.path.insert(0, str(ROOT / "meal-planner" / "scripts"))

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
        text = compose.judge(self.totals, self.dishes, 0, 0, 840)
        self.assertNotIn("热量偏", text)

    def test_normal_target_still_reports(self) -> None:
        text = compose.judge(self.totals, self.dishes, 1, 30, 840)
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
