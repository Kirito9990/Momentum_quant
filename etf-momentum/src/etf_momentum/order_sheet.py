"""Build a manual whole-share target and trade-delta worksheet."""

from decimal import Decimal, ROUND_FLOOR
import re
from collections.abc import Mapping

import pandas as pd

from .config import MONTHLY_ETFS


def parse_holdings(value: str) -> dict[str, int]:
    """Parse long-only whole-share holdings without querying an account."""
    holdings: dict[str, int] = {}
    for item in value.split(","):
        symbol, separator, shares = item.strip().upper().partition(":")
        if (not separator or symbol not in MONTHLY_ETFS or symbol in holdings
                or not re.fullmatch(r"[0-9]+", shares.strip())):
            raise ValueError("Use unique ETF:shares entries, e.g. SPY:100,SHY:200")
        holdings[symbol] = int(shares)
    return holdings


def build_order_sheet(
    target: pd.Series, nominal_close: pd.Series, capital: Decimal, cash_buffer: float,
    holdings: Mapping[str, int] | None = None,
) -> pd.DataFrame:
    """Size targets from equity in USD and latest nominal closing prices."""
    if not capital.is_finite() or capital <= 0:
        raise ValueError("Capital must be a finite positive USD amount")
    budget = capital * (1 - Decimal(str(cash_buffer)))
    rows = []
    for symbol in MONTHLY_ETFS:
        price = Decimal(str(nominal_close[symbol]))
        weight = Decimal(str(target[symbol]))
        shares = int((budget * weight / price).to_integral_value(rounding=ROUND_FLOOR))
        row = {
            "ETF": symbol, "Target weight (%)": 100 * float(weight),
            "Close (USD)": float(price), "Target shares": shares,
        }
        if holdings is not None:
            current = holdings.get(symbol, 0)
            delta = shares - current
            action = f"+BUY {delta}" if delta > 0 else f"-SELL {-delta}" if delta < 0 else "HOLD"
            row.update({"Current shares": current, "Trade delta": action})
        rows.append(row)
    return pd.DataFrame(rows).set_index("ETF")
