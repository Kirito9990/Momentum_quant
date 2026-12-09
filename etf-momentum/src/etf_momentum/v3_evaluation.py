"""Risk-budget calibration, paired inference and competition-window statistics."""

from itertools import accumulate

import numpy as np
import pandas as pd

from .backtest_engine import performance
from .config import FROZEN_SECTOR_CONFIG, SECTOR_ETFS
from .v3_config import BLOCKS, EQUITY, HOLDOUT, RESAMPLES, SEED


def equity_weight(weights: pd.DataFrame) -> pd.Series:
    return weights.reindex(columns=[*EQUITY, *SECTOR_ETFS], fill_value=0.).sum(axis=1)


def score(daily: pd.DataFrame, weights: pd.DataFrame, rf: float = .02) -> dict:
    from dataclasses import replace

    daily = daily.copy()
    r = daily["return"]
    base = performance(r, daily.turnover, replace(FROZEN_SECTOR_CONFIG, rf_annual=rf))
    excess = r - rf / 252
    downside = np.sqrt(np.mean(np.minimum(excess, 0) ** 2))
    monthly = (1 + r).groupby(r.index.to_period("M")).prod() - 1
    nav = (1 + r).cumprod()
    underwater = nav.lt(nav.cummax().clip(lower=1))
    duration = underwater.groupby((~underwater).cumsum()).sum().max()
    drawdown = abs(base["Max Drawdown (%)"])
    return {**base, "Sortino": excess.mean() * np.sqrt(252) / downside if downside else np.nan,
            "Calmar": base["CAGR (%)"] / drawdown if drawdown else np.nan,
            "positive_month_pct": 100 * monthly.gt(0).mean(), "underwater_sessions": duration,
            "monthly_std_pct": 100 * monthly.std(), "mean_equity_pct": 100 * equity_weight(weights).mean(),
            "capital_use_pct": 100 * (1 - daily.cash_weight.mean()), "trade_days": daily.turnover.gt(1e-12).sum(),
            "empty_sessions": (daily.cash_weight.ge(1 - 1e-10) & daily.turnover.le(1e-12)).sum(),
            "fee_pct_starting_nav": 100 * daily.fees.sum() / (daily.equity.iloc[0] / (1 + r.iloc[0])),
            "sessions": len(r)}


def metrics(book, days: pd.DatetimeIndex, rf: float = .02) -> dict:
    return score(book.daily.loc[days], book.weights.loc[days], rf)


def segments(index: pd.DatetimeIndex) -> dict:
    return {"full": index, "training": index[index < HOLDOUT], "historical_holdout": index[index >= HOLDOUT]}


def annual_beta(series: pd.Series, spy: pd.Series) -> float:
    return float(series.cov(spy) / spy.var())


def fit_scalar(fit, target: float) -> tuple[float, float, bool]:
    """Training-only bisection on a registered scale from zero to one."""
    low, high = 0., 1.
    low_metric, high_metric = fit(low), fit(high)
    best = min((abs(low_metric - target), low, low_metric), (abs(high_metric - target), high, high_metric))
    bracketed = low_metric <= target <= high_metric
    if bracketed:
        for _ in range(12):
            mid = (low + high) / 2
            observed = fit(mid)
            best = min(best, (abs(observed - target), mid, observed))
            low, high = (mid, high) if observed < target else (low, mid)
    return best[1], best[2], bracketed


def block_indices(length: int, block: int) -> np.ndarray:
    if length < block:
        raise ValueError("Paired inference requires one complete block")
    rng = np.random.default_rng(SEED)
    starts = rng.integers(0, length - block + 1, (RESAMPLES, (length + block - 1) // block))
    return (starts[:, :, None] + np.arange(block)).reshape(RESAMPLES, -1)[:, :length]


def paired_statistics(first: pd.Series, second: pd.Series) -> list[dict]:
    if not first.index.equals(second.index):
        raise ValueError("Bootstrap must compare identical sessions")
    a, b = np.log1p(first.to_numpy()), np.log1p(second.to_numpy())
    observed = (a - b).mean()
    rows = []
    for block in BLOCKS:
        indices = block_indices(len(a), block)
        mean1, mean2 = a[indices].mean(axis=1), b[indices].mean(axis=1)
        delta = 100 * (np.expm1(252 * mean1) - np.expm1(252 * mean2))
        low, high = np.quantile(delta, [.025, .975])
        probability = (1 + np.count_nonzero((mean1 - mean2 - observed) >= observed)) / (len(delta) + 1)
        rows.append({"block": block, "CAGR_gap_pp": 100 * (np.expm1(252 * a.mean()) - np.expm1(252 * b.mean())),
                     "low95_pp": low, "high95_pp": high, "one_sided_p": probability})
    return rows


def holm(pvalues: pd.Series) -> pd.Series:
    ordered = pvalues.sort_values()
    adjusted = list(accumulate(np.minimum(1, ordered.to_numpy() * np.arange(len(ordered), 0, -1)), max))
    return pd.Series(adjusted, index=ordered.index).reindex(pvalues.index)


def competition_windows(book, baseline, width: int) -> pd.DataFrame:
    daily = book.daily
    if not daily.index.equals(baseline.daily.index):
        raise ValueError("Competition windows require shared observed dates")
    view = np.lib.stride_tricks.sliding_window_view
    r = view(daily["return"].to_numpy(), width)
    trajectory = (1 + r).cumprod(axis=1)
    peak = np.maximum(1, np.maximum.accumulate(trajectory, axis=1))
    comparative = (1 + view(baseline.daily["return"].to_numpy(), width)).prod(axis=1)
    vol = r.std(axis=1, ddof=1)
    sharpe = np.divide((r.mean(axis=1) - .02 / 252) * np.sqrt(252), vol,
                       out=np.full(len(r), np.nan), where=vol > 0)
    return pd.DataFrame({
        "start": daily.index[:len(r)], "end": daily.index[width - 1:],
        "net_return": trajectory[:, -1] - 1,
        "max_drawdown": (trajectory / peak - 1).min(axis=1), "annualized_sharpe_estimate": sharpe,
        "beats_V1": trajectory[:, -1] > comparative + 1e-12,
        "capital_use": 1 - view(daily.cash_weight.to_numpy(), width).mean(axis=1),
        "empty_days": view((daily.cash_weight.ge(1 - 1e-10) & daily.turnover.le(1e-12)).to_numpy(), width).sum(axis=1),
        "trade_days": view(daily.turnover.gt(1e-12).to_numpy(), width).sum(axis=1),
        "mean_daily_turnover": view(daily.turnover.to_numpy(), width).mean(axis=1),
    })


def competition_summary(rows: pd.DataFrame, name: str, width: int, method: str) -> dict:
    result = {"strategy": name, "sessions_per_window": width, "window_type": method, "windows": len(rows),
              "loss_probability": rows.net_return.lt(0).mean(), "win_rate_vs_V1": rows.beats_V1.mean(),
              "avg_capital_use": rows.capital_use.mean(), "avg_empty_days": rows.empty_days.mean(),
              "avg_trade_days": rows.trade_days.mean(), "avg_daily_turnover": rows.mean_daily_turnover.mean()}
    for column in ("net_return", "max_drawdown", "annualized_sharpe_estimate"):
        for q in (.10, .50, .90):
            result[f"{column}_p{round(100*q)}"] = rows[column].quantile(q)
    return result
