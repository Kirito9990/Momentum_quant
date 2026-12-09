"""Fixed ETF shadow books for stock-market-neutral feasibility triage."""

import numpy as np
import pandas as pd

from .config import SECTOR_ETFS
from .v3_evaluation import holm
from .v3_momentum import period_ends
from .v3_config import COMMON, HOLDOUT, COSTS

GROUPS = {"defensive": ("XLP", "XLV", "XLU", "XLRE"), "cyclical": ("XLE", "XLF", "XLI", "XLB"),
          "growth": ("XLK", "XLY", "XLC")}
FAMILY = ("A_relative", "B_residual_momentum", "C_residual_reversal")
PAIR = "D_consumer_pair"
BORROW = (0., .01, .03, .10)


def holdout_blocks(series: pd.Series, width: int) -> dict:
    r = series.dropna().to_numpy()
    size = len(r)
    if size < width:
        raise ValueError("Rank IC interval requires at least one full block")
    rng = np.random.default_rng(20261209)
    starts = rng.integers(0, size - width + 1, (1000, (size + width - 1) // width))
    indices = (starts[:, :, None] + np.arange(width)).reshape(1000, -1)[:, :size]
    averages = r[indices].mean(axis=1)
    low, high = np.quantile(averages, [.025, .975])
    p = (1 + np.count_nonzero(abs(averages - r.mean()) >= abs(r.mean()))) / (len(averages) + 1)
    return {"block_weeks": width, "mean_ic": r.mean(), "low95": low, "high95": high, "p_two_sided": p}


def residual_signal(returns: pd.DataFrame, position: int, formed: int) -> pd.Series:
    # In particular the fit stops before the first observation of the formation leg.
    start = position - formed + 1
    fit = returns.iloc[start - 126:start]
    formation = returns.iloc[start:position + 1]
    if len(fit) != 126 or len(formation) != formed or fit.isna().any().any():
        raise ValueError("Residual signal lacks complete disjoint estimation and formation data")
    estimates = {}
    for members in GROUPS.values():
        for symbol in members:
            peers = [name for name in members if name != symbol]
            x = np.column_stack((np.ones(len(fit)), fit.SPY, fit[peers].mean(axis=1)))
            coef, _, rank, _ = np.linalg.lstsq(x, fit[symbol].to_numpy(), rcond=None)
            if rank < x.shape[1]:
                raise ValueError("Singular ETF proxy regression")
            future_x = np.column_stack((np.ones(len(formation)), formation.SPY, formation[peers].mean(axis=1)))
            estimates[symbol] = float((formation[symbol] - future_x @ coef).sum())
    return pd.Series(estimates).reindex(SECTOR_ETFS)


def spread_target(scores: pd.Series) -> np.ndarray:
    risk = np.zeros(len(SECTOR_ETFS))
    ordered = sorted(range(len(SECTOR_ETFS)), key=lambda index: (scores.iloc[index], SECTOR_ETFS[index]))
    risk[ordered[:3]], risk[ordered[-3:]] = -1 / 6, 1 / 6
    return risk


def make_experiment(prices: pd.DataFrame, calendar: pd.DatetimeIndex):
    columns = ["SPY", *SECTOR_ETFS]
    prices = prices.loc[:, columns]
    raw = prices.pct_change()
    schedules = prices.index.intersection(period_ends(calendar, "W"))
    pairs = np.log(prices.XLP) - np.log(prices.XLY)
    z = (pairs - pairs.rolling(63).mean()) / pairs.rolling(63).std(ddof=0).replace(0, np.nan)
    entries = {name: {} for name in (*FAMILY, PAIR)}
    signals, information = [], []
    for i, day in enumerate(schedules):
        if day < pd.Timestamp(COMMON):
            continue
        loc = prices.index.get_loc(day)
        trade = calendar[calendar.get_loc(day) + 1]
        if trade not in prices.index:
            continue
        next_trade = calendar[calendar.get_loc(schedules[i + 1]) + 1] if i + 1 < len(schedules) else None
        candidates = {
            FAMILY[0]: (prices.iloc[loc].div(prices.iloc[loc - 63]) - 1).loc[list(SECTOR_ETFS)],
            FAMILY[1]: residual_signal(raw, loc, 63),
            FAMILY[2]: -residual_signal(raw, loc, 5),
        }
        for name, scores in candidates.items():
            entries[name][trade] = spread_target(scores)
            signals.extend((day, trade, name, symbol, scores[symbol], weight)
                           for symbol, weight in zip(SECTOR_ETFS, entries[name][trade]))
            if next_trade is not None and next_trade in prices.index:
                realized = (prices.loc[next_trade] / prices.loc[trade] - 1).loc[list(SECTOR_ETFS)]
                ic = scores.rank().corr(realized.rank())
                ordered = sorted(SECTOR_ETFS, key=lambda symbol: (scores[symbol], symbol))
                tertiles = np.array_split(ordered, 3)
                information.append((day, trade, next_trade, name, ic, *(realized.loc[group].mean() for group in tertiles)))
        pair = np.zeros(len(SECTOR_ETFS))
        if abs(z.at[day]) > 1:
            pair[SECTOR_ETFS.index("XLP")] = -.5 * np.sign(z.at[day])
            pair[SECTOR_ETFS.index("XLY")] = -pair[SECTOR_ETFS.index("XLP")]
        entries[PAIR][trade] = pair
        signals.extend((day, trade, PAIR, symbol, z.at[day] if symbol in ("XLP", "XLY") else np.nan, weight)
                       for symbol, weight in zip(SECTOR_ETFS, pair))
    signal_rows = pd.DataFrame(signals, columns=["signal_date", "first_execution", "model", "symbol", "score", "weight"])
    labels = pd.DataFrame(information, columns=["signal_date", "entry_close", "exit_close", "model", "rank_ic",
                                               "low", "middle", "high"])
    return entries, signal_rows, labels


def shadow_book(returns: pd.DataFrame, entries: dict, fee: float, borrow: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    nav, positions = 1., np.zeros(returns.shape[1])
    rows, weight_history = [], []
    for date, gains in zip(returns.index, returns.to_numpy()):
        pnl = positions * gains
        long_pnl = pnl[positions > 0].sum()
        short_pnl = pnl[positions < 0].sum()
        borrow_cost = -positions.clip(max=0).sum() * borrow / 252
        prior = nav
        available = nav + long_pnl + short_pnl - borrow_cost
        positions = positions + pnl
        target = entries.get(date)
        gross = np.abs(positions).sum()
        # The conceptual book caps gross after marks, including when not a scheduled rebalance.
        if target is None and gross > available:
            target = (positions / gross) * .995
        if target is not None:
            if np.abs(target).sum() > 1. + 1e-12:
                raise ValueError("Shadow gross exceeds registered capital budget")
            end = available
            for _ in range(20):
                notional = np.abs(target * end - positions).sum()
                updated = available - fee * notional
                if abs(updated - end) <= 1e-13:
                    break
                end = updated
            else:
                raise ValueError("Shadow cost equation did not converge")
            costs = fee * notional
            positions = target * updated
            nav = updated
        else:
            costs = notional = 0.
            nav = available
        if nav <= 0 or np.abs(positions).sum() > nav * (1 + 1e-11):
            raise ValueError("Shadow book violated its gross notional cap")
        rows.append((nav, nav / prior - 1, long_pnl / prior, short_pnl / prior, costs / prior, borrow_cost / prior,
                     positions.sum() / nav, abs(positions).sum() / nav, notional / prior))
        weight_history.append(positions / nav)
    return (pd.DataFrame(rows, index=returns.index, columns=["nav", "return", "long_pnl", "short_pnl", "execution_fee",
                                                            "borrow_fee", "net_exposure", "gross_exposure", "turnover"]),
            pd.DataFrame(weight_history, index=returns.index, columns=returns.columns))


def outcome_metrics(book, weights, other):
    r = book["return"]
    wealth = (1 + r).cumprod()
    daily_std = r.std()
    if len(r) != len(other):
        raise ValueError("Return comparisons must be aligned")
    gross = book.gross_exposure
    prior = wealth.shift(fill_value=1)
    return {"net_CAGR_pct": 100 * (wealth.iloc[-1] ** (252 / len(r)) - 1),
            "cumulative_pct": 100 * (wealth.iloc[-1] - 1),
            "annualized_sharpe_zero_cash": r.mean() * np.sqrt(252) / daily_std if daily_std > 0 else np.nan,
            "max_drawdown_pct": 100 * (wealth / wealth.cummax().clip(lower=1) - 1).min(),
            "worst_day_pct": 100 * r.min(), "lower5_mean_daily_pct": 100 * r[r <= r.quantile(.05)].mean(),
            "annual_turnover_pct": 100 * 252 * book.turnover.mean(),
            "mean_abs_net_pct": 100 * book.net_exposure.abs().mean(),
            "max_abs_net_pct": 100 * book.net_exposure.abs().max(),
            "mean_gross_pct": 100 * gross.mean(), "max_gross_pct": 100 * gross.max(),
            "beta_SPY": r.cov(other.SPY) / other.SPY.var(), "corr_V1": r.corr(other.V1),
            "corr_V3_B": r.corr(other.V3_B),
            **{f"avg_abs_net_{group}_pct": 100 * weights.loc[:, names].sum(axis=1).abs().mean()
               for group, names in GROUPS.items()},
            **{f"{leg}_linked_pp": 100 * (book[leg] * prior).sum() for leg in ("long_pnl", "short_pnl", "execution_fee", "borrow_fee")}}


def evaluate_neutral(prices, calendar, benchmarks, output):
    entries, signals, information = make_experiment(prices, calendar)
    signals.to_csv(output / "etf_signals.csv", index=False)
    information.to_csv(output / "rank_ic_weekly.csv", index=False)
    ranks, stats = [], []
    for model, group in information.groupby("model"):
        for label, selected in (("full", group), ("training", group[group.exit_close < HOLDOUT]),
                                ("historical_holdout", group[group.entry_close >= HOLDOUT])):
            ic = selected.rank_ic
            means = selected[["low", "middle", "high"]].mean()
            ranks.append({"model": model, "segment": label, "weekly_labels": len(ic), "mean_ic": ic.mean(),
                          "positive_ic": ic.gt(0).mean(), "ic_std": ic.std(),
                          "low_avg_pct": 100 * means.low, "mid_avg_pct": 100 * means.middle,
                          "high_avg_pct": 100 * means.high,
                          "monotonic": bool(means.low < means.middle < means.high)})
            if label == "historical_holdout":
                stats.extend({"model": model, **holdout_blocks(ic, width)} for width in (4, 13))
    rank_summary = pd.DataFrame(ranks)
    ci = pd.DataFrame(stats)
    main = ci.block_weeks.eq(4)
    ci.loc[main, "holm_primary"] = holm(ci.loc[main, "p_two_sided"])
    rank_summary.to_csv(output / "rank_ic_summary.csv", index=False)
    ci.to_csv(output / "rank_ic_blocks.csv", index=False)
    yearly = information.assign(year=information.entry_close.dt.year).groupby(["model", "year"]).rank_ic.agg(["mean", "std", "count"])
    yearly.to_csv(output / "rank_ic_yearly.csv")
    data = prices.loc[:, list(SECTOR_ETFS)].pct_change().loc[COMMON:]
    if not benchmarks.index.equals(data.index) or not np.isfinite(data.to_numpy()).all():
        raise ValueError("V1, B and ETF shadow require identical valid sessions")
    rows = []
    for model, plan in entries.items():
        for fee in COSTS:
            for borrow in BORROW:
                daily, weights = shadow_book(data, plan, fee, borrow)
                pnl = daily.long_pnl + daily.short_pnl - daily.execution_fee - daily.borrow_fee
                np.testing.assert_allclose(pnl, daily["return"], atol=5e-12, rtol=0)
                for label, frame in (("full", daily), ("training", daily.loc[: "2022-12-31"]),
                                     ("historical_holdout", daily.loc[HOLDOUT:])):
                    rows.append({"model": model, "segment": label, "fee_bps": round(fee * 10000),
                                 "borrow_bps": round(borrow * 10000),
                                 **outcome_metrics(frame, weights.loc[frame.index], benchmarks.loc[frame.index])})
                if fee == COSTS[0] and borrow == .01:
                    daily.join(weights.add_prefix("w_")).to_csv(output / f"{model}-daily.csv", index_label="date")
    pd.DataFrame(rows).to_csv(output / "etf_shadow_metrics.csv", index=False)
