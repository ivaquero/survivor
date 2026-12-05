"""MILP 后端与枚举后端的等价性门禁：同一批参数，两边结果必须逐项一致。

    uv run python scripts/test_milp.py

只在装了 scipy 的环境跑（uv sync 后就有）；发布沙箱不跑这个，
默认路径 `compose.compose()` 不依赖 scipy。覆盖热量 / 蛋白 / 钠 / 用时 /
半成品 / 油 / 排除菜 / 冰箱食材八个维度，共 2880 组。
"""

from __future__ import annotations

import itertools
import sys

import compose
import compose_milp


def signature(result):
    """只取参与判据与用户可见的字段，忽略无关的对象身份差异。"""
    dishes, relax, totals = result
    if not dishes:
        return (None, relax, {})
    return (
        [r["id"] for r in dishes],
        relax,
        {k: totals[k] for k in ("kcal", "proteinG", "sodiumMg", "vegG", "oilMl", "minutes")},
    )


def main():
    grid = itertools.product(
        [300, 565, 701, 900, 1500],  # 目标热量
        [0, 30, 40],  # 蛋白下限
        [300, 500, 840, 1200],  # 单餐钠上限
        [10, 25, 60],  # 最长用时
        [False, True],  # 半成品
        [None, 8],  # 当日剩油
        [None, ["eggs"]],  # 排除主料
        [None, ["chicken-breast", "broccoli", "rice"]],  # 冰箱食材
    )
    bad = []
    total = 0
    for kcal, prot, na, mins, semi, oil, exc, have in grid:
        args = (kcal, prot, na, mins, have, semi, oil, exc)
        total += 1
        want = signature(compose.compose(*args))
        got = signature(compose_milp.compose_milp(*args))
        if got != want:
            bad.append((args, want, got))
    if bad:
        print(f"MILP 等价性失败：{total} 组中 {len(bad)} 组不一致")
        for args, want, got in bad[:5]:
            print(f"  args={args}\n    ref ={want}\n    milp={got}")
        return 1
    print(f"MILP 等价性 OK：{total} 组参数，两后端结果完全一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
