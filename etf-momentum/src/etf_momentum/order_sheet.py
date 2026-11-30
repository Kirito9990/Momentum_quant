"""Build a manual whole-share target and trade-delta worksheet."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
import re
from collections.abc import Mapping

import numpy as np
import pandas as pd

from .config import MONTHLY_ETFS, TRANSACTION_COST
from .portfolio import plan_rebalance


@dataclass(frozen=True)
class OrderWorksheet:
    table: pd.DataFrame
    current_cash: Decimal
    cash_reserve: Decimal
    modeled_fees: Decimal
    estimated_cash: Decimal
    turnover: Decimal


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
    rebalance_buffer: float = 0.0,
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

    prices = np.array([Decimal(str(nominal_close[symbol])) for symbol in tickers])
    if any(not price.is_finite() or price <= 0 for price in prices):
        raise ValueError("Closing prices must be finite and positive")
    weights = np.array([Decimal(str(target[symbol])) for symbol in tickers])
    if any(not weight.is_finite() or weight < 0 for weight in weights):
        raise ValueError("Target weights must be finite and nonnegative")
    total_weight = weights.sum()
    if abs(total_weight - 1) > Decimal("1e-12"):
        raise ValueError("Target weights must sum to one")
    weights = weights / total_weight

    current_shares = [holdings.get(symbol, 0) for symbol in tickers]
    current_values = prices * current_shares
    current_cash = capital - current_values.sum()
    if current_cash < 0:
        raise ValueError("Listed ETF market values exceed equity. Check USD equity, shares and closes")
    reserve = capital * Decimal(str(cash_buffer))
    current_weights = current_values / capital
    rate = Decimal(str(transaction_cost))
    weight_gaps = weights - current_weights
    inside_buffer = np.abs(weight_gaps) <= Decimal(str(rebalance_buffer)) + Decimal("1e-12")
    if rebalance_buffer:
        targets = (capital - reserve) * weights
        shares_after = _buffered_whole_shares(
            prices, targets, current_shares, weight_gaps, inside_buffer, current_cash, reserve, rate,
        )
        traded = sum(abs(shares - current) * price for shares, current, price in zip(shares_after, current_shares, prices))
        turnover, fees = traded / capital, traded * rate
    else:
        targets, turnover, fees = plan_rebalance(current_weights, weights, capital, rate, reserve)
        shares_after = [int((value / price).to_integral_value(rounding=ROUND_FLOOR)) for value, price in zip(targets, prices)]

    rows = []
    invested = Decimal(0)
    for index, symbol in enumerate(tickers):
        price = prices[index]
        target_value = targets[index]
        shares = shares_after[index]
        invested += shares * price
        row = {
            "ETF": symbol, "Target weight (%)": 100 * float(weights[index]),
            "Close (USD)": float(price), "Target shares": shares,
            "Target value (USD)": float(target_value),
        }
        if holdings_supplied:
            current = current_shares[index]
            delta = shares - current
            action = f"+BUY {delta}" if delta > 0 else f"-SELL {-delta}" if delta < 0 else "HOLD"
            row.update({
                "Current shares": current,
                "Current value (USD)": float(current_values[index]),
                "Current weight (%)": 100 * float(current_weights[index]),
                "Target delta (USD)": float(target_value - current_values[index]),
                "Trade delta": action,
                "Trade shares": delta,
                "Trade value (USD)": float(delta * price),
            })
            if rebalance_buffer:
                row["Inside buffer"] = bool(inside_buffer[index])
        rows.append(row)
    return OrderWorksheet(
        pd.DataFrame(rows).set_index("ETF"), current_cash, reserve, fees, capital - invested - fees, turnover,
    )


def _buffered_whole_shares(
    prices: np.ndarray, targets: np.ndarray, current_shares: list[int], weight_gaps: np.ndarray,
    inside_buffer: np.ndarray, cash: Decimal, reserve: Decimal, rate: Decimal,
) -> list[int]:
    """Fund eligible whole-share buys from cash and net sale proceeds."""
    changes = []
    for price, value, current, gap, skip in zip(prices, targets, current_shares, weight_gaps, inside_buffer):
        target_shares = int((value / price).to_integral_value(rounding=ROUND_FLOOR))
        if skip:
            changes.append(0)
        elif gap < 0:
            changes.append(min(0, target_shares - current))
        else:
            changes.append(max(0, target_shares - current))

    proceeds = sum(-change * price for change, price in zip(changes, prices) if change < 0)
    buy_cost = sum(change * price for change, price in zip(changes, prices) if change > 0) * (1 + rate)
    available = max(Decimal(0), cash + proceeds * (1 - rate) - reserve)
    scale = min(Decimal(1), available / buy_cost) if buy_cost else Decimal(1)
    return [current + (int(change * scale) if change > 0 else change)
            for current, change in zip(current_shares, changes)]
