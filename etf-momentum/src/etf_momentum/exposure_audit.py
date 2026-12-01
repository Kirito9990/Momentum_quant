"""Local end-of-session exposure indicators for the simulated portfolios."""

from collections.abc import Iterable
from decimal import Decimal


def exposure_health(rows: Iterable[tuple[Decimal, Decimal]]) -> dict:
    ratios = []
    empty = 0
    for value, nav in rows:
        if nav <= 0:
            raise ValueError("Exposure audit requires positive NAV")
        ratios.append(value / nav)
        empty += value == 0
    average = sum(ratios) / len(ratios) if ratios else Decimal(0)
    warnings = []
    if empty:
        warnings.append(f"本地收盘空仓累计 {empty} 日，距 10 日门槛余 {max(0, 10 - empty)} 日。")
    if empty > 10:
        warnings.append("本地收盘空仓累计已超过 10 日。")
    if ratios and average < Decimal(".5"):
        warnings.append("本地日均持仓率低于 50%。")
    return {"sessions": len(ratios), "average_invested_pct": float(100 * average),
            "empty_sessions": empty, "warnings": warnings}
