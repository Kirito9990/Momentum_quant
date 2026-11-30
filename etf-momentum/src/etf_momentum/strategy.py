"""Compute causal momentum, realized volatility and month-end allocations."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import (
    BEAR_RISK_CAP, BENCHMARK, DEFENSIVE_CANDIDATES, DEFENSIVE_ETF, ENSEMBLE_LOOKBACKS,
    REGIME_CONFIRMATION_WINDOW, REGIME_SMA_WINDOW, SECTOR_INCUMBENT_BONUS, TRADING_DAYS, MonthlyConfig,
)


@dataclass(frozen=True)
class Signals:
    momentum: pd.DataFrame
    volatility: pd.DataFrame
    targets: pd.DataFrame


@dataclass(frozen=True)
class MonthlyIndicators:
    momentum: pd.DataFrame
    volatility: pd.DataFrame
    signal_dates: pd.DatetimeIndex
    bear_dates: pd.DatetimeIndex
    blocked_dates: pd.DatetimeIndex
    defensive_above_sma: pd.DataFrame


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


def completed_month_ends(prices: pd.DataFrame, calendar: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Return observed closes that match the last exchange session of each month."""
    observed = prices.groupby(prices.index.to_period("M")).tail(1).index
    scheduled = calendar[~calendar.to_period("M").duplicated(keep="last")]
    return observed.intersection(scheduled)


def market_sma(prices: pd.DataFrame) -> pd.Series:
    """Compute the trailing SPY mean including the current close."""
    return prices[BENCHMARK].rolling(REGIME_SMA_WINDOW).mean()


def market_below_sma(prices: pd.DataFrame) -> pd.Series:
    return prices[BENCHMARK].lt(market_sma(prices))


def prepare_monthly_indicators(
    prices: pd.DataFrame, calendar: pd.DatetimeIndex, config: MonthlyConfig,
) -> MonthlyIndicators:
    """Prepare causal signals and valid month-ends independently of holdings."""
    tradable_prices = prices.loc[:, list(config.tickers)]
    lookbacks = ENSEMBLE_LOOKBACKS if config.ensemble_momentum else (config.lookback_days,)
    momentum = sum(tradable_prices / tradable_prices.shift(window) - 1 for window in lookbacks) / len(lookbacks)
    daily_returns = tradable_prices.pct_change(fill_method=None)
    volatility = daily_returns.rolling(config.vol_window).std(ddof=1) * np.sqrt(TRADING_DAYS)
    month_ends = completed_month_ends(prices, calendar)
    bear_dates = pd.DatetimeIndex([])
    blocked_dates = pd.DatetimeIndex([])
    above_sma = pd.DataFrame()
    if config.regime_filter or config.monthly_regime_block:
        if config.defensive_trend_filter:
            trend_symbols = [BENCHMARK, *DEFENSIVE_CANDIDATES]
            trend_prices = prices.loc[:, trend_symbols]
            trend_sma = trend_prices.rolling(REGIME_SMA_WINDOW).mean().reindex(month_ends)
            above_sma = trend_prices.reindex(month_ends).gt(trend_sma)
            moving_average = trend_sma[BENCHMARK].dropna()
        else:
            moving_average = market_sma(prices).reindex(month_ends).dropna()
        month_ends = moving_average.index
        market_close = prices.loc[month_ends, BENCHMARK]
        if config.monthly_regime_block:
            can_enter = market_close > moving_average
            if config.dual_sma_confirmation:
                short_sma = prices[BENCHMARK].rolling(REGIME_CONFIRMATION_WINDOW).mean().reindex(month_ends)
                can_enter &= short_sma > moving_average
            blocked_dates = month_ends[~can_enter]
        else:
            bear_dates = month_ends[market_close < moving_average]
    complete = np.isfinite(momentum.loc[month_ends]).all(axis=1) & np.isfinite(volatility.loc[month_ends]).all(axis=1)
    return MonthlyIndicators(momentum, volatility, month_ends[complete], bear_dates, blocked_dates, above_sma)


def monthly_target(
    indicators: MonthlyIndicators, date: pd.Timestamp, config: MonthlyConfig,
    *, held_tickers: tuple[str, ...] = (),
) -> pd.Series:
    """Allocate one completed month-end using the supplied closing holdings."""
    returns = indicators.momentum.loc[date]
    vols = indicators.volatility.loc[date]
    blocked = date in indicators.blocked_dates
    if blocked:
        risk_weights = pd.Series(dtype=float)
    else:
        scores = returns.loc[list(config.offensive_tickers)]
        if config.sector_rank_hysteresis:
            scores = scores.where(~scores.index.isin(held_tickers), scores * (1 + SECTOR_INCUMBENT_BONUS))
        ranked = scores.sort_values(ascending=False, kind="stable")
        if config.ensemble_momentum:
            candidates = ranked.index[:config.top_k]
            if config.sector_rotation and not config.sector_inverse_volatility:
                allotted = pd.Series(1 / config.top_k, index=candidates)
            else:
                allotted = capped_inverse_volatility(vols.loc[candidates], config.max_weight)
            risk_weights = allotted.loc[returns.loc[candidates] > 0.0]
        else:
            hurdle = 0.0 if config.abs_mom_mode == "ZERO" else returns[DEFENSIVE_ETF]
            selected = ranked[ranked > hurdle].index[:config.top_k]
            risk_weights = capped_inverse_volatility(vols.loc[selected], config.max_weight)
    risk_total = risk_weights.sum()
    if date in indicators.bear_dates and risk_total > BEAR_RISK_CAP:
        risk_weights *= BEAR_RISK_CAP / risk_total
        risk_total = BEAR_RISK_CAP
    target = pd.Series(0.0, index=returns.index)
    target.loc[risk_weights.index] = risk_weights
    defensive_asset = DEFENSIVE_ETF
    defensive_weight = max(0.0, 1.0 - risk_total)
    if config.defensive_rotation and defensive_weight > 0:
        defensive_scores = returns.loc[list(DEFENSIVE_CANDIDATES)]
        eligible = defensive_scores > 0
        if config.defensive_trend_filter and blocked:
            eligible &= indicators.defensive_above_sma.loc[date, list(DEFENSIVE_CANDIDATES)]
        if eligible.any():
            defensive_asset = defensive_scores[eligible].idxmax()
    target.loc[defensive_asset] = defensive_weight
    return target


def compute_signals(
    prices: pd.DataFrame, calendar: pd.DatetimeIndex, config: MonthlyConfig,
) -> Signals:
    """Compute monthly targets without incumbent holdings, for signals or warm-up."""
    indicators = prepare_monthly_indicators(prices, calendar, config)
    dates = indicators.signal_dates
    targets = pd.DataFrame(
        [monthly_target(indicators, date, config).to_numpy() for date in dates],
        index=dates, columns=indicators.momentum.columns, dtype=float,
    )
    return Signals(indicators.momentum, indicators.volatility, targets)
