"""Next-close fractional and fixed-quantity execution of the same V3 signal stream."""

from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import pandas as pd

from .execution_data import ExecutionSnapshot
from .portfolio import execute_buffered_rebalance
from .state_engine import STRICT, PortfolioState, SimulatedBroker, record_outcomes
from .v3_config import BUFFER, SHY_RESERVE, TICKERS
from .whole_share_orders import Order


@dataclass(frozen=True)
class Book:
    daily: pd.DataFrame
    weights: pd.DataFrame
    trades: pd.DataFrame


def approved(target: np.ndarray, marked: np.ndarray, nav: float) -> np.ndarray:
    gap = target - marked / nav
    return np.where(abs(gap) > BUFFER + 1e-12, np.sign(gap), 0)


def seed_target(targets: pd.DataFrame, start: pd.Timestamp, calendar: pd.DatetimeIndex) -> tuple[pd.Timestamp, np.ndarray]:
    values = targets.loc[targets.index < start]
    prior = calendar[calendar < start][-1]
    if values.empty:
        return prior, np.zeros(len(TICKERS))
    return prior, values.iloc[-1].to_numpy(dtype=float)


def fractional(prices: pd.DataFrame, calendar: pd.DatetimeIndex, targets: pd.DataFrame, start: pd.Timestamp,
               cost: float, cash_rate: float = 0.) -> Book:
    prices = prices.loc[start:, list(TICKERS)]
    dates = prices.index
    if dates.empty or dates[0] != start or not dates.equals(calendar[(calendar >= start) & (calendar <= dates[-1])]):
        raise ValueError("Invalid common execution sessions")
    factors = prices.div(prices.shift()).to_numpy()
    factors[0] = 1.
    signals = {day: row for day, row in zip(targets.index, targets.to_numpy())}
    source, target = seed_target(targets, start, calendar)
    positions = np.zeros(len(TICKERS))
    directions = np.sign(target)
    cash = 1.
    accrued = np.expm1(np.log1p(cash_rate) / 252)
    daily, weight_rows, trades = [], [], []
    for i, day in enumerate(dates):
        equity_prior = cash + positions.sum()
        if i:
            cash += accrued * cash
        positions *= factors[i]
        turnover = fee = 0.
        if target is not None:
            before = positions.copy()
            positions, cash, turnover, fee = execute_buffered_rebalance(positions, cash, target, directions, cost)
            delta = positions - before
            trades.extend((source, day, TICKERS[j], delta[j], abs(delta[j]) * cost)
                          for j in np.flatnonzero(abs(delta) > 1e-13))
        equity = cash + positions.sum()
        weight_rows.append(positions / equity)
        daily.append((equity, equity / equity_prior - 1, cash / equity, turnover, fee))
        target = signals.get(day)
        if target is not None:
            directions = approved(target, positions, equity)
            source = day
    trade_frame = pd.DataFrame(trades, columns=["signal_date", "execution_date", "ticker", "notional", "fee"])
    return as_book(dates, daily, weight_rows, trade_frame)


def as_book(index, daily, weights, trades) -> Book:
    return Book(pd.DataFrame(daily, index=index, columns=["equity", "return", "cash_weight", "turnover", "fees"]),
                pd.DataFrame(weights, index=index, columns=TICKERS), trades)


def whole_orders(state: PortfolioState, close: dict, target: np.ndarray, fee: Decimal,
                 cushion: Decimal, *, initial: bool = False) -> tuple[Order, ...]:
    value = np.array([float(close[ticker] * state.shares.get(ticker, 0)) for ticker in TICKERS])
    nav = state.nav(close)
    directions = np.sign(target) if initial else approved(target, value, float(nav))
    plan = {
        t: int(nav * Decimal(str(target[i])) // close[t]) - state.shares.get(t, 0)
        for i, t in enumerate(TICKERS) if directions[i] != 0
    }
    plan = {t: shares for t, shares in plan.items() if shares * directions[TICKERS.index(t)] > 0}
    sale = sum((-shares * close[t] for t, shares in plan.items() if shares < 0), Decimal(0))
    buy = sum((shares * close[t] for t, shares in plan.items() if shares > 0), Decimal(0))
    cash_budget = max(Decimal(0), state.cash + sale * (1 - cushion) * (1 - fee) - nav * Decimal(str(SHY_RESERVE)))
    need = buy * (1 + cushion) * (1 + fee)
    scale = min(Decimal(1), cash_budget / need) if need else Decimal(1)
    adjusted = {t: shares if shares < 0 else int(shares * scale) for t, shares in plan.items()}
    return tuple(Order(t, shares) for t, shares in adjusted.items() if shares)


def whole(execution: ExecutionSnapshot, targets: pd.DataFrame, start: pd.Timestamp, capital: int,
          cost: float, cushion: Decimal) -> Book:
    broker = SimulatedBroker(execution.signals.calendar, transaction_cost=cost, mode=STRICT)
    signal_date, target = seed_target(targets, start, execution.signals.calendar)
    state = PortfolioState(signal_date, Decimal(capital), {})
    prices = {ticker: Decimal(str(value)) for ticker, value in execution.closes.loc[signal_date].items()}
    queue = whole_orders(state, prices, target, broker.rate, cushion, initial=True)
    ledger, weights, lifecycle = [], [], []
    last_nav = Decimal(capital)
    for day, marks in execution.closes.loc[start:].iterrows():
        prices = {t: Decimal(str(value)) for t, value in marks.items()}
        splits = {t: Decimal(str(execution.splits.at[day, t])) for t in TICKERS}
        holdings, cash = {}, state.cash
        for ticker, quantity in state.shares.items():
            after = quantity * splits[ticker]
            shares = int(after)
            cash += (after - shares) * prices[ticker] + after * Decimal(str(execution.distributions.at[day, ticker]))
            if shares:
                holdings[ticker] = shares
        executable = []
        for order in queue:
            shares = int(order.delta_shares * splits[order.ticker])
            if shares:
                executable.append(Order(order.ticker, shares))
        prior = PortfolioState(state.date, cash, holdings)
        marked = prior.nav(prices)
        state, fills, outcomes = broker.execute_audited(prior, prior.date, day, prices, tuple(executable))
        lifecycle.extend(record_outcomes(prior.date, day, queue, outcomes))
        fee = sum((fill.fee for fill in fills), Decimal(0))
        trading = sum((fill.price * abs(fill.delta_shares) for fill in fills), Decimal(0))
        nav = state.nav(prices)
        ledger.append((float(nav / capital), float(nav / last_nav - 1), float(state.cash / nav),
                       float(trading / marked), float(fee / capital)))
        weights.append([float(prices[t] * state.shares.get(t, 0) / nav) for t in TICKERS])
        last_nav = nav
        queue = whole_orders(state, prices, targets.loc[day].to_numpy(dtype=float), broker.rate, cushion) if day in targets.index else ()
    from .state_engine import LIFECYCLE_COLUMNS

    return as_book(execution.closes.loc[start:].index, ledger, weights, pd.DataFrame(lifecycle, columns=LIFECYCLE_COLUMNS))
