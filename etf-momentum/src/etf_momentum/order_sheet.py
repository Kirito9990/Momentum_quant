"""Build a manual whole-share target and trade-delta worksheet."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from collections.abc import Mapping

import pandas as pd

from .config import MONTHLY_ETFS, TRANSACTION_COST
from .whole_share_orders import Order, plan_whole_share_orders


@dataclass(frozen=True)
class OrderWorksheet:
    table: pd.DataFrame
    current_cash: Decimal
    cash_reserve: Decimal
    modeled_fees: Decimal
    estimated_cash: Decimal
    turnover: Decimal
    orders: tuple[Order, ...]


def parse_holdings(value: str, tickers: tuple[str, ...] = MONTHLY_ETFS) -> dict[str, int]:
    """Parse long-only whole-share holdings without querying an account."""
    holdings: dict[str, int] = {}
    if not value.strip():
        return holdings
    for item in value.split(","):
        symbol, separator, shares = item.strip().upper().partition(":")
        if (not separator or symbol not in tickers or symbol in holdings
                or not re.fullmatch(r"[0-9]+", shares.strip())):
            raise ValueError("Use unique ETF:shares entries, e.g. SPY:100,SHY:200")
        holdings[symbol] = int(shares)
    return holdings


def parse_close_prices(value: str, tickers: tuple[str, ...] = MONTHLY_ETFS) -> pd.Series:
    """Parse a complete set of manually supplied USD closing prices."""
    prices: dict[str, Decimal] = {}
    for item in value.split(","):
        symbol, separator, quote = item.strip().upper().partition(":")
        if not separator or symbol not in tickers or symbol in prices:
            raise ValueError("Use unique ETF:price entries for the worksheet ETFs")
        try:
            price = Decimal(quote.strip())
        except InvalidOperation as error:
            raise ValueError(f"Invalid close for {symbol}") from error
        if not price.is_finite() or price <= 0:
            raise ValueError(f"Close for {symbol} must be finite and positive")
        prices[symbol] = price
    if set(prices) != set(tickers):
        missing = ", ".join(symbol for symbol in tickers if symbol not in prices)
        raise ValueError(f"Missing closing prices for {missing}")
    return pd.Series(prices)


def build_order_sheet(
    target: pd.Series, nominal_close: pd.Series, capital: Decimal, cash_buffer: float,
    holdings: Mapping[str, int] | None = None, *, transaction_cost: float = TRANSACTION_COST,
    rebalance_buffer: float = 0.0, gap_cushion: float = 0.0,
) -> OrderWorksheet:
    """Estimate a long-only rebalance in whole shares using USD closing prices."""
    if not capital.is_finite() or capital <= 0:
        raise ValueError("Capital must be a finite positive USD amount")
    if not 0 <= cash_buffer < 1 or not 0 <= transaction_cost < .5 or not 0 <= rebalance_buffer < 1:
        raise ValueError("Invalid cash buffer, rebalance buffer or transaction cost")
    holdings_supplied = holdings is not None
    holdings = holdings or {}
    tickers = tuple(target.index)
    if not target.index.is_unique or not nominal_close.index.is_unique or not target.index.isin(nominal_close.index).all():
        raise ValueError("Each target ETF requires one closing price")
    if any(symbol not in tickers or type(shares) is not int or shares < 0
           for symbol, shares in holdings.items()):
        raise ValueError("Holdings must be nonnegative whole shares of the configured ETFs")

    prices = {symbol: Decimal(str(nominal_close[symbol])) for symbol in tickers}
    if any(not price.is_finite() or price <= 0 for price in prices.values()):
        raise ValueError("Closing prices must be finite and positive")
    current_values = {t: prices[t] * holdings.get(t, 0) for t in tickers}
    current_cash = capital - sum(current_values.values())
    if current_cash < 0:
        raise ValueError("Listed ETF market values exceed equity. Check USD equity, shares and closes")
    rate = Decimal(str(transaction_cost))
    plan = plan_whole_share_orders(
        holdings, current_cash, prices, target.to_dict(), fee=rate,
        cash_buffer=Decimal(str(cash_buffer)), rebalance_buffer=Decimal(str(rebalance_buffer)),
        gap_cushion=Decimal(str(gap_cushion)),
    )
    changes = {order.ticker: order.delta_shares for order in plan.orders}
    traded = sum(abs(n) * prices[t] for t, n in changes.items())
    turnover, fees = traded / capital, traded * rate

    rows = []
    invested = Decimal(0)
    for symbol in tickers:
        price = prices[symbol]
        target_value = plan.target_values[symbol]
        shares = holdings.get(symbol, 0) + changes.get(symbol, 0)
        invested += shares * price
        row = {
            "ETF": symbol, "Target weight (%)": 100 * float(target[symbol]),
            "Close (USD)": float(price), "Target shares": shares,
            "Target value (USD)": float(target_value),
        }
        if holdings_supplied:
            current = holdings.get(symbol, 0)
            delta = shares - current
            action = f"+BUY {delta}" if delta > 0 else f"-SELL {-delta}" if delta < 0 else "HOLD"
            row.update({
                "Current shares": current,
                "Current value (USD)": float(current_values[symbol]),
                "Current weight (%)": 100 * float(current_values[symbol] / capital),
                "Target delta (USD)": float(target_value - current_values[symbol]),
                "Trade delta": action,
                "Trade shares": delta,
                "Trade value (USD)": float(delta * price),
            })
            if rebalance_buffer:
                row["Inside buffer"] = plan.inside_buffer[symbol]
        rows.append(row)
    return OrderWorksheet(
        pd.DataFrame(rows).set_index("ETF"), current_cash, plan.reserve, fees, capital - invested - fees, turnover, plan.orders,
    )
