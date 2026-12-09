"""Performance, exposure and paired uncertainty diagnostics for the V2 experiment."""

from dataclasses import replace

import numpy as np
import pandas as pd

from .backtest_engine import performance
from .config import FROZEN_SECTOR_CONFIG, TRADING_DAYS, V2_BOOTSTRAP


def evaluate(daily: pd.DataFrame, episodes: pd.DataFrame, *, annual_rf: float = FROZEN_SECTOR_CONFIG.rf_annual) -> dict:
    """Use the V1 daily excess-return convention and rebase every contiguous segment."""
    cfg = replace(FROZEN_SECTOR_CONFIG, rf_annual=annual_rf)
    returns = daily["return"]
    report = performance(returns, daily["turnover"], cfg)
    excess = returns - cfg.rf_annual / TRADING_DAYS
    downside = np.sqrt(np.mean(np.minimum(excess, 0.0) ** 2))
    monthly = (1 + returns).groupby(returns.index.to_period("M")).prod() - 1
    drawdown = abs(report["Max Drawdown (%)"])
    selected = episodes.loc[episodes["exit_date"].isin(daily.index)]
    losses = selected["net_return"].lt(0).to_numpy()
    streak, longest = 0, 0
    for loss in losses:
        streak = streak + 1 if loss else 0
        longest = max(longest, streak)
    prior = (daily["equity"] / (1 + returns)).iloc[0]
    return {
        **report,
        "Sortino Ratio": excess.mean() * np.sqrt(TRADING_DAYS) / downside if downside else np.nan,
        "Calmar Ratio": report["CAGR (%)"] / drawdown if drawdown else np.nan,
        "Positive months (%)": 100 * monthly.gt(0).mean(),
        "Monthly return std (%)": 100 * monthly.std(ddof=1),
        "External trade legs": int(daily["trade_count"].sum()),
        "Fees (% opening NAV)": 100 * daily["fees"].sum() / prior,
        "Fee units": daily["fees"].sum(),
        "Mean holding sessions": selected["sessions"].mean(),
        "Closed episodes": len(selected),
        "Closed episode win rate (%)": 100 * selected["net_return"].dropna().gt(0).mean(),
        "Longest loss streak": longest if selected["net_return"].notna().any() else np.nan,
        "Mean capital use (%)": 100 * (1 - daily["cash_weight"]).mean(),
        "Peak ETF weight (%)": 100 * daily["max_ticker"].max(),
        "Mean overlapping exposure (%)": 100 * daily["overlap_weight"].mean(),
        "Internal one-way turnover (% annualized)": 100 * daily["internal_turnover"].mean() * TRADING_DAYS,
        "Sessions": len(daily),
    }


def attribution(contributions: pd.DataFrame, returns: pd.Series) -> pd.DataFrame:
    """Allocate total return through daily NAV linking and variance through daily covariance."""
    growth = (1 + returns).cumprod().shift(fill_value=1)
    variance = returns.var()
    return pd.DataFrame({
        "Return contribution (percentage points)": 100 * contributions.mul(growth, axis=0).sum(),
        "Risk contribution (% of variance)": 100 * contributions.apply(returns.cov) / variance if variance else np.nan,
    })


def benchmark_relationship(strategy: pd.Series, spy: pd.Series) -> dict:
    """Return Pearson correlations and a descriptive daily single-factor regression."""
    excess = FROZEN_SECTOR_CONFIG.rf_annual / TRADING_DAYS
    market = spy - excess
    beta = strategy.cov(market) / market.var()
    return {
        "SPY beta": beta,
        "SPY annualized intercept (%)": 100 * TRADING_DAYS * ((strategy - excess).mean() - beta * market.mean()),
        "SPY correlation": strategy.corr(spy),
    }


def paired_cagr_ci(candidate: pd.Series, benchmark: pd.Series) -> tuple[float, float]:
    """Paired moving-block interval for annualized-return differences in percentage points."""
    block, repetitions, seed = V2_BOOTSTRAP
    if len(candidate) < block or not candidate.index.equals(benchmark.index):
        raise ValueError("Bootstrap requires aligned history of at least one block")
    rng = np.random.default_rng(seed)
    size = len(candidate)
    starts = rng.integers(0, size - block + 1, size=(repetitions, (size + block - 1) // block))
    indices = (starts[:, :, None] + np.arange(block)).reshape(repetitions, -1)[:, :size]
    annual = [np.expm1(np.log1p(x.to_numpy()[indices]).mean(axis=1) * TRADING_DAYS)
              for x in (candidate, benchmark)]
    lower, upper = np.quantile(100 * (annual[0] - annual[1]), [.025, .975])
    return float(lower), float(upper)
