"""Fractional virtual sleeves with cash transfers and same-close trade netting."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import TRADING_DAYS


@dataclass(frozen=True)
class Sleeve:
    positions: pd.DataFrame
    cash: pd.Series


@dataclass(frozen=True)
class CompositeBook:
    daily: pd.DataFrame
    exposures: pd.DataFrame
    executions: pd.DataFrame
    sleeves: dict[str, pd.DataFrame]


def after_quarter_end(calendar: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Schedule from the exchange calendar, including an unobserved final quarter."""
    ends = calendar.to_period("Q")[:-1] != calendar.to_period("Q")[1:]
    return calendar[1:][ends]


def settle_net(orders: np.ndarray, cost: float) -> tuple[np.ndarray, np.ndarray]:
    """Allocate external fees to the sleeve(s) supplying the unmatched quantity."""
    external = orders.sum(axis=0)
    eligible = np.where(orders * external > 0, abs(orders), 0.0)
    total = eligible.sum(axis=0)
    share = np.divide(eligible, total, out=np.zeros_like(eligible), where=total > 0)
    return external, (share * abs(external)).sum(axis=1) * cost


def simulate_sleeves(
    sleeves: dict[str, Sleeve], allocations: tuple[float, ...], closes: pd.DataFrame,
    calendar: pd.DatetimeIndex, cost: float, *, cash_rate: float = 0.0,
) -> CompositeBook:
    """Scale frozen strategy books, capture netting savings in cash, and reset sleeve NAVs quarterly."""
    if (not np.isfinite(cash_rate) or cash_rate < 0 or not sleeves
            or len(sleeves) != len(allocations) or any(weight <= 0 for weight in allocations)
            or not np.isclose(sum(allocations), 1) or not 0 <= cost < 0.5
            or closes.empty or not closes.index.equals(calendar[(calendar >= closes.index[0])
                                                                & (calendar <= closes.index[-1])])):
        raise ValueError("Invalid sleeve allocation, cost, or trading sessions")
    fractions = np.array(allocations)
    dates, tickers = closes.index, closes.columns
    periods = set(after_quarter_end(calendar))
    refs, reference_cash = [], []
    for sleeve in sleeves.values():
        if (not sleeve.positions.index.equals(dates) or not sleeve.cash.index.equals(dates)
                or not sleeve.positions.columns.isin(tickers).all()):
            raise ValueError("All sleeve books must have the same observed sessions and known tickers")
        refs.append(sleeve.positions.reindex(columns=tickers, fill_value=0).to_numpy(dtype=float))
        reference_cash.append(sleeve.cash.to_numpy(dtype=float))
    reference = np.stack(refs, axis=1)
    reference_equity = reference.sum(axis=2) + np.stack(reference_cash, axis=1)
    factors = closes.div(closes.shift()).to_numpy()
    factors[0] = 1
    if not np.isfinite(factors).all() or (factors <= 0).any() or (reference_equity <= 0).any():
        raise ValueError("Missing or invalid marks or sleeve NAV")

    cash, units = fractions.copy(), fractions.copy()
    daily_cash_rate = np.expm1(np.log1p(cash_rate) / TRADING_DAYS)
    values = np.zeros_like(reference[0])
    last_equity = 1.0
    daily, exposures, fills = [], [], []
    sleeve_rows = {name: [] for name in sleeves}
    for index, date in enumerate(dates):
        marked = values * factors[index]
        interest = cash * daily_cash_rate if index else np.zeros_like(cash)
        cash += interest
        market_pnl = (marked - values).sum(axis=1) + interest
        before = marked.sum(axis=1) + cash
        nav = before.sum()
        transfer = np.zeros_like(units)
        rebalance = len(sleeves) > 1 and index > 0 and date in periods
        if rebalance:
            # Solve NAV after net external fees so the actual closing NAV fractions are exact.
            investable = nav
            for _ in range(30):
                units = investable * fractions / reference_equity[index]
                target = units[:, None] * reference[index]
                _, fees = settle_net(target - marked, cost)
                updated = nav - fees.sum()
                if abs(updated - investable) <= nav * 1e-13:
                    break
                investable = updated
            else:
                raise ArithmeticError("Quarterly allocation did not converge")
            transfer = (nav - fees.sum()) * fractions - (before - fees)

        values = units[:, None] * reference[index]
        orders = values - marked
        orders[np.abs(orders) < nav * 1e-13] = 0.0
        external, fees = settle_net(orders, cost)
        cash += transfer - orders.sum(axis=1) - fees
        if cash.min() < -nav * 1e-10 or abs(transfer.sum()) > nav * 1e-10:
            raise ArithmeticError("Sleeve cash or internal funding does not reconcile")
        closing = values.sum(axis=1) + cash
        equity = closing.sum()
        gross = abs(orders).sum()
        external_value = abs(external).sum()
        overlap = np.sort(values, axis=0)[-2].sum() / equity if len(sleeves) > 1 else 0.0
        daily.append((equity, equity / last_equity - 1, external_value / nav, fees.sum(),
                      gross / nav, max(0.0, (gross - external_value) / (2 * nav)), cash.sum() / equity,
                      values.sum(axis=0).max() / equity, overlap, int(np.count_nonzero(external)), rebalance))
        exposures.append(values.sum(axis=0) / equity)
        for sleeve_index, name in enumerate(sleeves):
            sleeve_rows[name].append((closing[sleeve_index], cash[sleeve_index], fees[sleeve_index],
                                      transfer[sleeve_index], (market_pnl[sleeve_index] - fees[sleeve_index]) / last_equity))
        for symbol in np.flatnonzero(np.any(orders, axis=0)):
            if len(sleeves) > 1:
                fills.append((date, tickers[symbol], external[symbol], abs(orders[:, symbol]).sum(),
                              abs(external[symbol]) * cost, *orders[:, symbol]))
        last_equity = equity

    return CompositeBook(
        pd.DataFrame(daily, index=dates, columns=["equity", "return", "turnover", "fees", "gross_turnover",
                                                "internal_turnover", "cash_weight", "max_ticker", "overlap_weight",
                                                "trade_count", "capital_rebalance"]),
        pd.DataFrame(exposures, index=dates, columns=tickers),
        pd.DataFrame(fills, columns=["date", "symbol", "external_value", "gross_value", "fee", *sleeves]),
        {name: pd.DataFrame(rows, index=dates, columns=["equity", "cash", "fees", "transfer", "contribution"])
         for name, rows in sleeve_rows.items()},
    )
