"""Fixed V6 daily research rules. Prices and returns are never forward-filled."""

import numpy as np
import pandas as pd

SYMBOLS = ("SPY", "QQQ", "IWM")
START, END = "2000-05-22", "2026-11-30"
COSTS = (0, 1, 2, 5, 10, 15)
WINDOWS = {
    "full": (START, END),
    "research": (START, "2018-12-31"),
    "validation": ("2019-01-01", "2022-12-31"),
    "holdout": ("2023-01-01", END),
    "financial_crisis": ("2007-10-01", "2009-03-31"),
    "covid_selloff": ("2020-02-01", "2020-04-30"),
    "2022": ("2022-01-01", "2022-12-31"),
}
REQUIRED = ("Open", "High", "Low", "Close", "Adj Close", "Volume",
            "Dividends", "Capital Gains", "Stock Splits")


def complete_common_history(history, sessions):
    """Keep the longest common complete suffix and disclose discarded dates."""
    complete = pd.Series(True, index=sessions)
    for symbol, frame in history.items():
        if not frame.index.is_unique or not frame.index.is_monotonic_increasing:
            raise ValueError(f"{symbol}: duplicate or out-of-order dates")
        if not frame.index.difference(sessions).empty:
            raise ValueError(f"{symbol}: unexpected non-session date")
        if set(REQUIRED) - set(frame):
            raise ValueError(f"{symbol}: missing OHLC or action field")
        aligned = frame.reindex(sessions).loc[:, list(REQUIRED)]
        complete &= np.isfinite(aligned).all(axis=1)
    if not complete.iloc[-1]:
        raise ValueError("Final expected session is incomplete")
    missing = sessions[~complete]
    valid = sessions if missing.empty else sessions[sessions > missing[-1]]
    if len(valid) < 2520:
        raise ValueError("Fewer than 2,520 common complete sessions")
    return valid, missing


def decompose(history):
    """Undo vendor split normalization into then-current shares before attributing."""
    fields = history.loc[:, list(REQUIRED)]
    prices = fields[["Open", "High", "Low", "Close", "Adj Close"]]
    distribution = fields["Dividends"] + fields["Capital Gains"]
    split = fields["Stock Splits"].replace(0, 1)
    invalid = (
        (prices <= 0).any(axis=1) | (fields["Volume"] <= 0) | (split <= 0)
        | (fields[["Dividends", "Capital Gains"]] < 0).any(axis=1)
        | (prices["Low"] > prices[["Open", "Close"]].min(axis=1))
        | (prices["High"] < prices[["Open", "Close"]].max(axis=1))
    )
    if not np.isfinite(fields).all().all() or invalid.any():
        raise ValueError(f"Invalid quote or action on {list(fields.index[invalid][:5])}")
    later_splits = split.iloc[::-1].cumprod().iloc[::-1] / split
    nominal_open = prices["Open"] * later_splits
    nominal_close = prices["Close"] * later_splits
    distribution = distribution * later_splits
    prior = nominal_close.shift()
    gap = nominal_open * split / prior - 1
    accrual = distribution * split / prior
    intraday_contribution = (nominal_close - nominal_open) * split / prior
    total = (nominal_close + distribution) * split / prior - 1
    tri = (1 + total.fillna(0)).cumprod()  # First close fixes the starting index level.
    trend = tri > tri.rolling(20).mean()
    eligible = trend.shift(2, fill_value=False)
    dates = prices.index.to_series()
    intraday = nominal_close / nominal_open - 1
    ordinary = distribution.eq(0) & split.eq(1)
    return pd.DataFrame({
        "nominal_open": nominal_open, "nominal_close": nominal_close,
        "split": split, "ex_distribution": distribution,
        "gap": gap, "overnight_distribution": accrual, "A": total,
        "B": gap + accrual, "C": intraday,
        "intraday_close_base": intraday_contribution,
        "yahoo_adjusted": prices["Adj Close"].pct_change(fill_method=None),
        "eligible": eligible, "signal_date": dates.shift(2), "entry_date": dates.shift(),
        "ordinary": ordinary,
    })


def overnight_net(frame, rate_bps, chosen):
    """Charge entry/exit notionals. Cash distributions are accrued, net of no fees."""
    fee = rate_bps / 10_000
    net = ((1 + frame["gap"]) * (1 - fee) + frame["overnight_distribution"]) / (1 + fee) - 1
    return net if chosen is True else net.where(chosen, 0)


def metrics(returns, traded=None):
    values = returns.to_numpy(dtype=float)
    if len(values) == 0 or not np.isfinite(values).all() or (values <= -1).any():
        raise ValueError("Invalid return sequence")
    logs = np.log1p(values)
    equity = np.exp(np.r_[0, logs.cumsum()])
    sigma = values.std(ddof=1)
    drawdown = equity / np.maximum.accumulate(equity) - 1
    row = {
        "sessions": len(values), "total_return": np.expm1(logs.sum()),
        "annual_return": np.expm1(logs.mean() * 252),
        "annual_volatility": sigma * np.sqrt(252),
        "sharpe_zero_rf": values.mean() / sigma * np.sqrt(252) if sigma > 0 else np.nan,
        "max_drawdown": drawdown.min(), "annual_mean": values.mean() * 252,
    }
    if traded is not None:
        trades = values[traded]
        positive = trades[trades > 0]
        negative = trades[trades < 0]
        row.update({
            "trade_count": len(trades), "active_fraction": len(trades) / len(values),
            "annualized_two_sided_turnover": 2 * len(trades) / len(values) * 252,
            "mean_trade": trades.mean() if len(trades) else np.nan,
            "win_rate": len(positive) / len(trades) if len(trades) else np.nan,
            "mean_win": positive.mean() if len(positive) else np.nan,
            "mean_loss": negative.mean() if len(negative) else np.nan,
        })
    return row


def break_even_bps(frame, chosen):
    """Compute the nonnegative fee that makes terminal wealth equal starting wealth."""
    def growth(bps):
        return np.log1p(overnight_net(frame, bps, chosen)).sum()

    if not np.any(chosen) or growth(0) <= 0 or growth(100) > 0:
        return np.nan
    low, high = 0.0, 100.0
    for _ in range(40):
        mid = (low + high) / 2
        if growth(mid) > 0:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def prediction_panel(frame):
    same = frame["C"].where(frame["ordinary"])
    # Shift after slicing each evaluated time window so the last row never uses a later window.
    following = same.shift(-1)
    return pd.DataFrame({
        "gap": frame["gap"].where(frame["ordinary"]),
        "same_day": same,
        "next_day": following,
    })


def gap_summary(panel, response):
    data = panel[["gap", response]].dropna()
    large = data["gap"] < -0.005
    returns = data[response]
    return {
        "sessions": len(large), "events": int(large.sum()),
        "unconditional_mean": returns.mean(),
        "signal_mean": returns[large].mean(),
        "difference": returns[large].mean() - returns.mean(),
        "spearman": (-data["gap"]).rank().corr(returns.rank()),
        "event_win_rate": (returns[large] > 0).mean(),
    }


def block_indices(size, block, draws=1000):
    if not 1 <= block <= size:
        raise ValueError("Block length outside panel")
    rng = np.random.default_rng(20261210)
    starts = rng.integers(0, size - block + 1, size=(draws, (size + block - 1) // block))
    return (starts[:, :, None] + np.arange(block)).reshape(draws, -1)[:, :size]


def paired_inference(frame, block, comparison):
    idx = block_indices(len(frame), block)
    if comparison == "D_vs_B":
        d = np.log1p(overnight_net(frame, 2, frame["eligible"]).to_numpy())
        b = np.log1p(overnight_net(frame, 2, True).to_numpy())
        observed = np.expm1(252 * d.mean()) - np.expm1(252 * b.mean())
        draws = np.expm1(252 * d[idx].mean(axis=1)) - np.expm1(252 * b[idx].mean(axis=1))
    elif comparison == "E_same_day":
        valid = frame["ordinary"].to_numpy()
        event = valid & frame["gap"].lt(-0.005).to_numpy()
        response = frame["C"].to_numpy()

        def difference(sample):
            eligible = valid[sample]
            selected = event[sample]
            values = response[sample]
            with np.errstate(invalid="ignore", divide="ignore"):
                return (
                    (selected * values).sum(axis=-1) / selected.sum(axis=-1)
                    - (eligible * values).sum(axis=-1) / eligible.sum(axis=-1)
                )

        observed = difference(np.arange(len(frame)))
        draws = difference(idx)
    else:
        raise ValueError(f"Unknown comparison: {comparison}")
    draws = draws[np.isfinite(draws)]
    centered = draws - observed
    return {
        "estimate": observed,
        "ci_low": np.quantile(draws, 0.025) if len(draws) else np.nan,
        "ci_high": np.quantile(draws, 0.975) if len(draws) else np.nan,
        "p_raw": (1 + (np.abs(centered) >= abs(observed)).sum()) / (len(draws) + 1)
        if len(draws) and np.isfinite(observed) else np.nan,
        "draws": len(draws),
    }


def holm(p_values):
    """Adjust one pre-registered family, counting unavailable tests conservatively."""
    ordered = p_values.fillna(1).sort_values()
    adjusted = (ordered * np.arange(len(ordered), 0, -1)).cummax().clip(upper=1)
    return adjusted.reindex(p_values.index).where(p_values.notna())
