"""Vectorized target-weight return model and common performance statistics."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import BACKTEST_START_DATE, BENCHMARK, OOS_START_DATE, TRADING_DAYS, MonthlyConfig
from .data_loader import PriceSnapshot
from .strategy import compute_signals


@dataclass(frozen=True)
class BacktestResult:
    returns: pd.DataFrame
    equity: pd.DataFrame
    turnover: pd.DataFrame
    weights: pd.DataFrame
    targets: pd.DataFrame


def run_backtest(snapshot: PriceSnapshot, config: MonthlyConfig) -> BacktestResult:
    """Apply yesterday's weights to today's returns, then slice at 2010-01-01."""
    prices = snapshot.adjusted
    signals = compute_signals(prices, snapshot.calendar, config)
    scheduled_weights = signals.targets.reindex(prices.index).ffill().shift(1)
    expected_dates = snapshot.calendar[
        (snapshot.calendar >= pd.Timestamp(BACKTEST_START_DATE)) &
        (snapshot.calendar <= prices.index[-1])
    ]
    weights = scheduled_weights.loc[BACKTEST_START_DATE:]
    if weights.empty or not weights.index.equals(expected_dates) or weights.isna().any().any():
        raise ValueError("Incomplete pre-warm or backtest coverage at the common start date")
    asset_returns = prices.pct_change(fill_method=None).loc[weights.index]
    turnover = weights.diff().abs().sum(axis=1)
    # All variants fund their opening allocation from cash at the same boundary.
    turnover.iloc[0] = weights.iloc[0].abs().sum()
    benchmark_turnover = pd.Series(0.0, index=weights.index)
    benchmark_turnover.iloc[0] = 1.0
    returns = pd.DataFrame({
        "Strategy": (weights * asset_returns).sum(axis=1, skipna=False) - turnover * config.transaction_cost,
        "SPY benchmark": asset_returns[BENCHMARK] - benchmark_turnover * config.transaction_cost,
    })
    if not np.isfinite(returns.to_numpy()).all() or (returns <= -1).any().any():
        raise ValueError("Invalid modeled returns")
    turnover_frame = pd.DataFrame({"Strategy": turnover, "SPY benchmark": benchmark_turnover})
    return BacktestResult(returns, (1 + returns).cumprod(), turnover_frame, weights, signals.targets)


def drawdowns(equity: pd.DataFrame) -> pd.DataFrame:
    """Include the initial 1.0 capital in the running peak."""
    return equity / equity.cummax().clip(lower=1.0) - 1


def performance(returns: pd.Series, turnover: pd.Series, config: MonthlyConfig) -> dict[str, float]:
    """Compute daily-return metrics on a full or rebased segment."""
    if returns.empty:
        raise ValueError("Performance window has no trading sessions")
    growth = (1 + returns).cumprod()
    std = returns.std(ddof=1)
    return {
        "Cumulative Return (%)": 100 * (growth.iloc[-1] - 1),
        "CAGR (%)": 100 * (growth.iloc[-1] ** (TRADING_DAYS / len(returns)) - 1),
        "Annualized Volatility (%)": 100 * std * np.sqrt(TRADING_DAYS),
        "Sharpe Ratio": (
            (returns - config.rf_annual / TRADING_DAYS).mean() / std * np.sqrt(TRADING_DAYS)
            if std > 0 else np.nan
        ),
        "Max Drawdown (%)": 100 * (growth / growth.cummax().clip(lower=1.0) - 1).min(),
        "Annualized Turnover (%)": 100 * turnover.mean() * TRADING_DAYS,
    }


def comparison(result: BacktestResult, config: MonthlyConfig) -> pd.DataFrame:
    """Compare strategy and benchmark on the exact same sessions."""
    return pd.DataFrame({
        name: performance(result.returns[name], result.turnover[name], config)
        for name in result.returns
    }).T


def sensitivity(
    snapshot: PriceSnapshot, config: MonthlyConfig, lookbacks: tuple[int, ...],
    top_ks: tuple[int, ...],
) -> pd.DataFrame:
    """Report all fixed-grid IS/OOS results without selecting an optimum."""
    from dataclasses import replace

    rows = []
    for lookback in lookbacks:
        for top_k in top_ks:
            variant = replace(config, lookback_days=lookback, top_k=top_k)
            result = run_backtest(snapshot, variant)
            row = {"Lookback": lookback, "Top K": top_k,
                   "First session": result.returns.index[0].date().isoformat()}
            for label, mask in [
                ("IS", result.returns.index < pd.Timestamp(OOS_START_DATE)),
                ("OOS", result.returns.index >= pd.Timestamp(OOS_START_DATE)),
            ]:
                metrics = performance(
                    result.returns.loc[mask, "Strategy"],
                    result.turnover.loc[mask, "Strategy"], variant,
                )
                for key in ("Sharpe Ratio", "CAGR (%)", "Max Drawdown (%)"):
                    row[f"{label} {key}"] = metrics[key]
            rows.append(row)
    return pd.DataFrame(rows)
