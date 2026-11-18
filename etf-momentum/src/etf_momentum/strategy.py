"""Compute causal momentum, realized volatility and month-end allocations."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import DEFENSIVE_ETF, MONTHLY_ETFS, RISK_ETFS, TRADING_DAYS, MonthlyConfig


@dataclass(frozen=True)
class Signals:
    momentum: pd.DataFrame
    volatility: pd.DataFrame
    targets: pd.DataFrame


def capped_inverse_volatility(volatility: pd.Series, cap: float) -> pd.Series:
    """Allocate to lower-volatility assets and redistribute excess above the cap."""
    allocated = pd.Series(0.0, index=volatility.index)
    remaining = list(volatility.index)
    # Exact zero volatility is treated as near-zero for finite inverse weights.
    inverse = 1 / volatility.clip(lower=1e-12)
    budget = 1.0
    while remaining and budget > 0:
        weights = inverse.loc[remaining]
        proposed = budget * weights / weights.sum()
        capped = list(proposed[proposed > cap].index)
        if not capped:
            allocated.loc[remaining] = proposed
            break
        allocated.loc[capped] = cap
        budget -= cap * len(capped)
        remaining = [symbol for symbol in remaining if symbol not in capped]
    return allocated


def compute_signals(
    prices: pd.DataFrame, calendar: pd.DatetimeIndex, config: MonthlyConfig,
) -> Signals:
    """Use information up to each completed month-end close, including warm-up."""
    prices = prices.loc[:, list(MONTHLY_ETFS)]
    momentum = prices / prices.shift(config.lookback_days) - 1
    daily_returns = prices.pct_change(fill_method=None)
    volatility = daily_returns.rolling(config.vol_window).std(ddof=1) * np.sqrt(TRADING_DAYS)
    month_ends = prices.groupby(prices.index.to_period("M")).tail(1).index
    # At the right edge a partial month has a last observed day but no signal.
    scheduled_ends = calendar[~calendar.to_period("M").duplicated(keep="last")]
    month_ends = month_ends.intersection(scheduled_ends)
    targets = pd.DataFrame(np.nan, index=month_ends, columns=list(MONTHLY_ETFS))
    for date in month_ends:
        returns = momentum.loc[date]
        vols = volatility.loc[date]
        if not np.isfinite(returns).all() or not np.isfinite(vols).all():
            continue
        hurdle = 0.0 if config.abs_mom_mode == "ZERO" else returns[DEFENSIVE_ETF]
        ranked = returns.loc[list(RISK_ETFS)].sort_values(ascending=False, kind="stable")
        selected = ranked[ranked > hurdle].index[:config.top_k]
        risk_weights = capped_inverse_volatility(vols.loc[selected], config.max_weight)
        targets.loc[date] = 0.0
        targets.loc[date, selected] = risk_weights
        targets.loc[date, DEFENSIVE_ETF] = max(0.0, 1.0 - risk_weights.sum())
    return Signals(momentum, volatility, targets.dropna(how="all"))
