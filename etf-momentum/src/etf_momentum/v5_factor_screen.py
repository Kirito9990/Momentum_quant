"""Evaluate fixed V5 factors only on a verified point-in-time stock panel."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .v3_evaluation import holm

PRICE_FACTORS = ("price_momentum", "residual_momentum", "low_volatility", "short_reversal",
                 "volume_change", "liquidity")
FUNDAMENTALS = ("value", "profitability")
BLOCKS = (1, 3, 6)
RESAMPLES = 1000
SEED = 20261210


@dataclass(frozen=True)
class Evidence:
    historical_membership_verified: bool = False
    exits_and_delistings_verified: bool = False
    observable_dates_verified: bool = False
    forward_realizations_verified: bool = False
    financial_vintages_verified: bool = False

    def require_core(self):
        if not all((self.historical_membership_verified, self.exits_and_delistings_verified,
                    self.observable_dates_verified, self.forward_realizations_verified)):
            raise ValueError("V5 stock study is blocked until membership, dates and realized exits are verified")


def prepare_panel(frame, evidence):
    evidence.require_core()
    data = frame.copy()
    if data.empty or data.security_id.isna().any() or data.duplicated(["signal_date", "security_id"]).any():
        raise ValueError("A nonempty unique point-in-time security panel is required")
    time_cols = ("signal_date", "membership_known_at", "factor_known_at", "entry_close", "label_end")
    for name in time_cols:
        source = data[name].astype(str)
        if not source.str.contains(r"(?:Z|[+-]\d{2}:\d{2})$").all():
            raise ValueError("Evidence timestamps require an explicit offset")
        data[name] = pd.to_datetime(source, format="ISO8601", utc=True, errors="raise")
    if (data.duplicated(["signal_date", "security_id"]).any()
            or data.groupby("signal_date").label_end.nunique().gt(1).any()
            or data.membership_known_at.gt(data.signal_date).any() or data.factor_known_at.gt(data.signal_date).any()
            or data.entry_close.le(data.signal_date).any() or data.label_end.le(data.entry_close).any()):
        raise ValueError("A record crosses its point-in-time or execution boundary")
    if not data["verified_realization"].eq(True).all():
        raise ValueError("Unrealized, suspended and delisted outcomes must be resolved before inference")
    returns = pd.to_numeric(data.forward_return, errors="raise")
    if not np.isfinite(returns).all() or returns.lt(-1).any():
        raise ValueError("Forward returns need finite realized outcomes")
    data["forward_return"] = returns
    factors = PRICE_FACTORS + FUNDAMENTALS if evidence.financial_vintages_verified else PRICE_FACTORS
    for factor in factors:
        series = pd.to_numeric(data[factor], errors="raise")
        if np.isinf(series).any():
            raise ValueError("Invalid non-finite factor value")
        data[factor] = series
    return data, factors


def month_ic(data, factors):
    rows = []
    for date, panel in data.groupby("signal_date", sort=True):
        group_breadth = len(panel)
        for factor in factors:
            valid = panel[["security_id", factor, "forward_return"]].dropna()
            n = len(valid)
            row = {"signal_date": date, "factor": factor, "eligible": group_breadth, "scored": n,
                   "rank_ic": np.nan, "complete_quintiles": False}
            if n >= 5 and valid[factor].nunique() > 1 and valid.forward_return.nunique() > 1:
                row["rank_ic"] = valid[factor].rank().corr(valid.forward_return.rank())
                sorted_panel = valid.sort_values([factor, "security_id"])
                buckets = (np.arange(n) * 5) // n
                bins = sorted_panel.groupby(buckets).forward_return.mean()
                row.update({f"q{k+1}": value for k, value in bins.items()})
                row["complete_quintiles"] = True
            rows.append(row)
    return pd.DataFrame(rows, columns=["signal_date", "factor", "eligible", "scored", "rank_ic", "complete_quintiles",
                                      "q1", "q2", "q3", "q4", "q5"])


def block_mean_interval(values, block):
    usable = values[np.isfinite(values)]
    count = len(usable)
    if count < 2 * block:
        return np.nan, np.nan, np.nan
    rolling = np.lib.stride_tricks.sliding_window_view(values, block)
    complete = rolling[np.isfinite(rolling).all(axis=1)]
    if len(complete) < 2:
        return np.nan, np.nan, np.nan
    rng = np.random.default_rng(SEED)
    draws_index = rng.integers(0, len(complete), (RESAMPLES, (count + block - 1) // block))
    draws = complete[draws_index].reshape(RESAMPLES, -1)[:, :count].mean(axis=1)
    observed = usable.mean()
    lo, hi = np.quantile(draws, [.025, .975])
    pvalue = (1 + np.count_nonzero(abs(draws - observed) >= abs(observed))) / (1 + RESAMPLES)
    return lo, hi, pvalue


def diagnose(panel, evidence, first_signal, end_exclusive):
    """One frozen chronological slice. An outcome crossing its boundary stays out."""
    data, factors = prepare_panel(panel, evidence)
    first = pd.Timestamp(first_signal, tz="UTC")
    end = pd.Timestamp(end_exclusive, tz="UTC")
    data = data[data.signal_date.ge(first) & data.label_end.lt(end)]
    if data.empty:
        raise ValueError("The requested segment has no completed forward observations")
    monthly = month_ic(data, factors)
    stats = []
    for factor, group in monthly.groupby("factor", sort=False):
        months = group.signal_date.dt.tz_localize(None).dt.to_period("M")
        if not months.is_unique:
            raise ValueError("The primary screen expects a single signal date per month")
        calendar_ic = pd.Series(group.rank_ic.to_numpy(), index=months).reindex(
            pd.period_range(months.min(), months.max(), freq="M"))
        ic = calendar_ic.dropna()
        stdev = ic.std(ddof=1)
        quintiles = group[[f"q{k}" for k in range(1, 6)]].mean()
        row = {"factor": factor, "coverage_fraction": group.scored.sum() / group.eligible.sum(),
               "months_with_ic": len(ic), "mean_rank_ic": ic.mean(), "icir": ic.mean() / stdev if stdev > 1e-12 else np.nan,
               "positive_ic_fraction": ic.gt(0).mean(), "monotonic_mean_quintiles": bool(
                   quintiles.notna().all() and quintiles.is_monotonic_increasing), **dict(quintiles)}
        for block in BLOCKS:
            lo, hi, p = block_mean_interval(calendar_ic.to_numpy(), block)
            row.update({f"ic_lo95_{block}m": lo, f"ic_hi95_{block}m": hi, f"p_{block}m": p})
        stats.append(row)
    summary = pd.DataFrame(stats).set_index("factor")
    summary["holm_primary_p"] = holm(summary["p_3m"].dropna())
    return monthly, summary
