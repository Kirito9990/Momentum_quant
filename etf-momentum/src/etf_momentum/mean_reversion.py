"""Long-only daily reversion, with signal and execution on separate closes."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import BENCHMARK, SECTOR_ETFS, ReversionConfig
from .strategy import market_sma


@dataclass(frozen=True)
class ReversionBook:
    positions: pd.DataFrame
    cash: pd.Series
    fees: pd.Series
    orders: pd.DataFrame
    episodes: pd.DataFrame


def entry_scores(closes: pd.DataFrame, rule: ReversionConfig) -> pd.DataFrame:
    """Compute only backward-looking scores, including the signal close."""
    if rule.use_rsi:
        change = closes.diff()
        gain = change.clip(lower=0).rolling(rule.rsi_window).mean()
        loss = -change.clip(upper=0).rolling(rule.rsi_window).mean()
        return 100 * gain / (gain + loss).replace(0, np.nan)
    window = closes.rolling(rule.window)
    return (closes - window.mean()) / window.std(ddof=0).replace(0, np.nan)


def simulate_reversion(
    history: pd.DataFrame, sessions: pd.DatetimeIndex, rule: ReversionConfig, cost: float,
) -> ReversionBook:
    """Replay frozen signal batches and model fractional close-auction fills."""
    if (sessions.empty or not sessions.is_monotonic_increasing or not sessions.is_unique
            or not history.loc[sessions[0]:sessions[-1]].index.equals(sessions)):
        raise ValueError("Reversion needs consecutive, observed sessions")
    prices = history.loc[:sessions[-1], list(SECTOR_ETFS)]
    prices_at_close = prices.loc[sessions].to_numpy()
    scores = entry_scores(prices, rule).loc[sessions].to_numpy()
    market = history.loc[:sessions[-1], BENCHMARK]
    trend = (market > market_sma(history.loc[:sessions[-1]])).loc[sessions].to_numpy()
    close_threshold = rule.rsi_exit if rule.use_rsi else 0.0

    positions = np.zeros(len(SECTOR_ETFS))
    cash = 1.0
    entries = {}
    peaks = {}
    pending_buys = []
    pending_sells = {}
    orders, episodes, position_rows, cash_rows, fee_rows = [], [], [], [], []
    for day, close in enumerate(prices_at_close):
        if day:
            positions *= close / prices_at_close[day - 1]
        nav = cash + positions.sum()
        fees = 0.0
        for symbol, reason in pending_sells.items():
            value = positions[symbol]
            fee = value * cost
            cash += value - fee
            fees += fee
            positions[symbol] = 0.0
            opened, entry_cost = entries.pop(symbol)
            episodes.append((sessions[opened], sessions[day], SECTOR_ETFS[symbol], day - opened,
                             (value - fee) / entry_cost - 1, reason))
            del peaks[symbol]
            orders.append((sessions[day - 1], sessions[day], SECTOR_ETFS[symbol], "sell", reason, value, fee))
        if pending_buys:
            reserve = nav * rule.cash_buffer
            per_slot = nav * (1 - rule.cash_buffer) / rule.max_positions
            value = min(per_slot, max(0.0, cash - reserve) / ((1 + cost) * len(pending_buys)))
            fee = value * cost
            for symbol in pending_buys:
                if value > 0:
                    positions[symbol] = value
                    cash -= value + fee
                    fees += fee
                    entries[symbol] = (day, value + fee)
                    peaks[symbol] = close[symbol]
                orders.append((sessions[day - 1], sessions[day], SECTOR_ETFS[symbol],
                               "buy", "entry", value, fee))
        position_rows.append(positions.copy())
        cash_rows.append(cash)
        fee_rows.append(fees)

        pending_sells = {}
        for symbol, (opened, _) in entries.items():
            peaks[symbol] = max(peaks[symbol], close[symbol])
            if close[symbol] / peaks[symbol] <= 1 - rule.trailing_stop:
                pending_sells[symbol] = "trailing_stop"
            elif scores[day, symbol] >= close_threshold:
                pending_sells[symbol] = "recovered"
            elif day - opened + 1 >= rule.holding_limit:
                pending_sells[symbol] = "time_limit"
        pending_buys = []
        if not rule.trend_filter or trend[day]:
            slots = rule.max_positions - len(entries) + len(pending_sells)
            choices = [symbol for symbol, score in enumerate(scores[day])
                       if symbol not in entries and score < rule.entry]
            pending_buys = sorted(choices, key=lambda symbol: (scores[day, symbol], SECTOR_ETFS[symbol]))[:slots]

    # Last-close intents remain explicit and never create a same-session fill.
    orders.extend((sessions[-1], pd.NaT, SECTOR_ETFS[symbol], "sell", reason, 0.0, 0.0)
                  for symbol, reason in pending_sells.items())
    orders.extend((sessions[-1], pd.NaT, SECTOR_ETFS[symbol], "buy", "entry", 0.0, 0.0)
                  for symbol in pending_buys)
    return ReversionBook(
        pd.DataFrame(position_rows, index=sessions, columns=list(SECTOR_ETFS)),
        pd.Series(cash_rows, index=sessions),
        pd.Series(fee_rows, index=sessions),
        pd.DataFrame(orders, columns=["signal_date", "execution_date", "symbol", "side", "reason", "value", "fee"])
        .astype({"signal_date": "datetime64[ns]", "execution_date": "datetime64[ns]", "value": float, "fee": float}),
        pd.DataFrame(episodes, columns=["entry_date", "exit_date", "symbol", "sessions", "net_return", "reason"]),
    )
