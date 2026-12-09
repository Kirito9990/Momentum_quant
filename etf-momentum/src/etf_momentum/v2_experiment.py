"""Preregistered historical comparisons on a shared, validated snapshot."""

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from .backtest_engine import BacktestResult, run_backtest
from .config import (
    BENCHMARK, FROZEN_SECTOR_CONFIG, MonthlyConfig, REVERSION_CANDIDATES, SECTOR_ETFS,
    V2_ALLOCATIONS, V2_CORRELATION_WINDOW, V2_COSTS, V2_OOS_START, V2_WALK_MIN_TRADES, V2_WALK_START,
)
from .data_loader import PriceSnapshot
from .experiment_reporting import monthly_balanced_targets
from .mean_reversion import ReversionBook, simulate_reversion
from .multi_strategy import CompositeBook, Sleeve, simulate_sleeves
from .multi_strategy_metrics import attribution, benchmark_relationship, evaluate, paired_cagr_ci
from .strategy import market_sma, prepare_monthly_indicators

A = "Momentum"
B = "Mean Reversion"
SPY = "SPY"
NO_MACRO = "Momentum no_daily_macro"
BALANCED = "SPY/SHY 50/50"
MIXES = tuple(f"{int(weight * 100)}/{100 - int(weight * 100)}" for weight in V2_ALLOCATIONS)
EPISODE_COLUMNS = ["entry_date", "exit_date", "symbol", "sessions", "net_return", "reason"]


@dataclass(frozen=True)
class HistoricalRun:
    books: dict[str, CompositeBook]
    episodes: dict[str, pd.DataFrame]
    reversion: dict[str, ReversionBook]
    momentum: BacktestResult
    no_macro: BacktestResult


def position_episodes(positions: pd.DataFrame) -> pd.DataFrame:
    """Track continuous exposure episodes, leaving still-open lots uncensored in the daily ledger."""
    rows = []
    for ticker in positions:
        held = positions[ticker].gt(0).to_numpy()
        starts = np.flatnonzero(held & ~np.r_[False, held[:-1]])
        ends = np.flatnonzero(~held & np.r_[False, held[:-1]])
        rows.extend((positions.index[a], positions.index[b], ticker, b - a, np.nan, "full_exit")
                    for a, b in zip(starts, ends))
    return pd.DataFrame(rows, columns=EPISODE_COLUMNS).sort_values(["exit_date", "symbol"])


def as_sleeve(book: BacktestResult | ReversionBook) -> Sleeve:
    return Sleeve(book.position_values if isinstance(book, BacktestResult) else book.positions, book.cash)


def common_start(snapshot: PriceSnapshot) -> pd.Timestamp:
    dates = prepare_monthly_indicators(snapshot.adjusted, snapshot.calendar, FROZEN_SECTOR_CONFIG).signal_dates
    if dates.empty:
        raise ValueError("Snapshot does not include the frozen Momentum warm-up")
    entries = snapshot.adjusted.index[snapshot.adjusted.index > dates[0]]
    if entries.empty:
        raise ValueError("Snapshot ends before the first observable execution")
    return entries[0]


def spy_benchmark(momentum: BacktestResult, tickers: pd.Index, cost: float) -> CompositeBook:
    """Preserve V1's buy-and-hold return and inception fee convention."""
    equity = momentum.equity["SPY benchmark"]
    returns = momentum.returns["SPY benchmark"]
    turnover = momentum.turnover["SPY benchmark"]
    fees = pd.Series(0.0, index=equity.index)
    fees.iloc[0] = cost
    return CompositeBook(
        pd.DataFrame({"equity": equity, "return": returns, "turnover": turnover, "fees": fees,
                      "gross_turnover": turnover, "internal_turnover": 0.0, "cash_weight": 0.0,
                      "max_ticker": 1.0, "overlap_weight": 0.0, "trade_count": turnover.gt(0).astype(int),
                      "capital_rebalance": False}),
        pd.DataFrame(0.0, index=equity.index, columns=tickers).assign(SPY=1.0),
        pd.DataFrame(),
        {SPY: pd.DataFrame({"equity": equity, "cash": 0.0, "fees": fees, "transfer": 0.0,
                            "contribution": returns})},
    )


def run_historical(snapshot: PriceSnapshot, start: pd.Timestamp, cost: float) -> HistoricalRun:
    frozen = replace(FROZEN_SECTOR_CONFIG, transaction_cost=cost)
    momentum = run_backtest(snapshot, frozen, start_date=start)
    no_macro = run_backtest(snapshot, replace(frozen, daily_macro_stop=False), start_date=start)
    balanced = run_backtest(snapshot, MonthlyConfig(transaction_cost=cost),
                            targets=monthly_balanced_targets(snapshot), start_date=start)
    dates = momentum.returns.index
    closes = snapshot.adjusted.loc[dates]
    reversion = {rule.name: simulate_reversion(snapshot.adjusted, dates, rule, cost)
                 for rule in REVERSION_CANDIDATES}
    baseline = REVERSION_CANDIDATES[0].name
    sleeves = {A: as_sleeve(momentum), NO_MACRO: as_sleeve(no_macro), BALANCED: as_sleeve(balanced),
               **{(B if name == baseline else name): as_sleeve(book) for name, book in reversion.items()}}
    books = {name: simulate_sleeves({name: sleeve}, (1.0,), closes, snapshot.calendar, cost)
             for name, sleeve in sleeves.items()}
    books[SPY] = spy_benchmark(momentum, closes.columns, cost)
    np.testing.assert_allclose(books[A].daily["equity"], momentum.equity["Strategy"], atol=1e-10, rtol=0)
    np.testing.assert_allclose(books[A].daily["fees"], momentum.fees, atol=1e-10, rtol=0)
    episodes = {name: position_episodes(sleeve.positions) for name, sleeve in sleeves.items()}
    episodes[SPY] = position_episodes(books[SPY].exposures[[SPY]])
    for name, book in reversion.items():
        episodes[B if name == baseline else name] = book.episodes
    for name, weight in zip(MIXES, V2_ALLOCATIONS):
        books[name] = simulate_sleeves({A: sleeves[A], B: sleeves[B]}, (weight, 1 - weight),
                                       closes, snapshot.calendar, cost)
        episodes[name] = pd.DataFrame.from_records(
            [*episodes[A].itertuples(index=False, name=None), *episodes[B].itertuples(index=False, name=None)],
            columns=EPISODE_COLUMNS,
        ).sort_values(["exit_date", "symbol"])
    return HistoricalRun(books, episodes, reversion, momentum, no_macro)


def walk_forward(snapshot: PriceSnapshot, reference: HistoricalRun) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rank rules on expanding past windows and restart independent books at each real year boundary."""
    cost = V2_COSTS[0]
    dates = reference.momentum.returns.index
    eligibility, folds = [], []
    for year in range(V2_WALK_START, dates[-1].year + 1):
        prior, test = dates[dates.year < year], dates[dates.year == year]
        if prior.empty or test.empty:
            continue
        scores = {}
        for candidate in REVERSION_CANDIDATES:
            label = B if candidate is REVERSION_CANDIDATES[0] else candidate.name
            metrics = evaluate(reference.books[label].daily.loc[prior], reference.episodes[label])
            eligible = metrics["Closed episodes"] >= V2_WALK_MIN_TRADES and np.isfinite(metrics["Sharpe Ratio"])
            eligibility.append({"year": year, "rule": candidate.name, "eligible": eligible, **metrics})
            if eligible:
                scores[candidate.name] = metrics["Sharpe Ratio"]
        selected = max(scores, key=scores.get) if scores else REVERSION_CANDIDATES[0].name
        rule = next(candidate for candidate in REVERSION_CANDIDATES if candidate.name == selected)
        window = replace(snapshot, adjusted=snapshot.adjusted.loc[:test[-1]])
        momentum = run_backtest(window, FROZEN_SECTOR_CONFIG, start_date=test[0])
        reversion = simulate_reversion(window.adjusted, test, rule, cost)
        first, second = as_sleeve(momentum), as_sleeve(reversion)
        for name, sleeves, weights, episodes in (
            (A, {A: first}, (1.0,), position_episodes(first.positions)),
            (B, {B: second}, (1.0,), reversion.episodes),
            ("70/30", {A: first, B: second}, (0.7, 0.3), reversion.episodes),
        ):
            book = simulate_sleeves(sleeves, weights, window.adjusted.loc[test], window.calendar, cost)
            folds.append({"year": year, "strategy": name, "selected_rule": selected,
                          "train_end": prior[-1], "test_start": test[0], "test_end": test[-1],
                          **evaluate(book.daily, episodes)})
    return pd.DataFrame(folds), pd.DataFrame(eligibility)


def summarize(runs: dict[float, HistoricalRun], snapshot: PriceSnapshot) -> dict[str, pd.DataFrame]:
    metrics = []
    for cost, run in runs.items():
        for name, book in run.books.items():
            for segment, daily in (("full", book.daily), ("IS", book.daily.loc[: "2022-12-31"]),
                                   ("historical_OOS", book.daily.loc[V2_OOS_START:])):
                metrics.append({"cost_bps": round(cost * 10000), "strategy": name, "segment": segment,
                                **evaluate(daily, run.episodes[name])})
    base = runs[V2_COSTS[0]]
    returns = pd.DataFrame({name: book.daily["return"] for name, book in base.books.items()})
    spy = snapshot.adjusted[BENCHMARK]
    sma = market_sma(snapshot.adjusted)
    uptrend = spy.shift(1).gt(sma.shift(1)).reindex(returns.index)
    environments = []
    for regime, series in (("SPY above SMA200", uptrend), ("SPY at/below SMA200", ~uptrend),
                           ("SPY down day", returns[SPY] < 0), ("SPY bottom 5% daily", returns[SPY].le(returns[SPY].quantile(.05))),
                           ("COVID Feb-Apr 2020", returns.index.to_series().between("2020-02-01", "2020-04-30")),
                           ("2022", returns.index.to_series().dt.year.eq(2022)),
                           ("2023-2024", returns.index.to_series().dt.year.between(2023, 2024))):
        selected = returns.loc[series]
        for name in [A, B, *MIXES, NO_MACRO, SPY, BALANCED]:
            environments.append({"environment": regime, "strategy": name, "sessions": len(selected),
                                 "mean daily (%)": 100 * selected[name].mean(),
                                 "group compounded (%)": 100 * ((1 + selected[name]).prod() - 1),
                                 "worst day (%)": 100 * selected[name].min(),
                                 "Momentum-MR correlation": selected[A].corr(selected[B])})
    correlation = []
    contributions = []
    for label, sample in (("full", returns), ("historical_OOS", returns.loc[V2_OOS_START:])):
        correlation.append({"segment": label, "all days": sample[A].corr(sample[B]),
                            "SPY down days": sample.loc[sample[SPY] < 0, A].corr(sample.loc[sample[SPY] < 0, B]),
                            **benchmark_relationship(sample[B], sample[SPY])})
        for name in MIXES:
            parts = pd.DataFrame({sleeve: history["contribution"] for sleeve, history in base.books[name].sleeves.items()})
            rows = attribution(parts.loc[sample.index], sample[name]).rename_axis("sleeve").reset_index()
            contributions.append(rows.assign(segment=label, strategy=name))
    trigger = base.reversion[REVERSION_CANDIDATES[0].name].orders
    trigger = trigger[trigger["reason"].eq("trailing_stop")]
    momentum_risk = pd.DatetimeIndex(base.momentum.risk_events["signal_date"].unique())
    reversion_risk = pd.DatetimeIndex(trigger["signal_date"].unique())
    signals = pd.DataFrame(index=returns.index)
    signals[A] = signals.index.isin(momentum_risk)
    signals[B] = signals.index.isin(reversion_risk)
    signals["joint"] = signals[A] & signals[B]
    exposure = []
    for name in [A, B, *MIXES]:
        sector = base.books[name].exposures.reindex(columns=SECTOR_ETFS)
        for symbol in sector:
            exposure.append({"strategy": name, "ticker": symbol, "mean (%)": 100 * sector[symbol].mean(),
                             "peak (%)": 100 * sector[symbol].max()})
    metric_frame = pd.DataFrame(metrics)
    oos_metrics = metric_frame[metric_frame["segment"].eq("historical_OOS")].set_index(["cost_bps", "strategy"])
    gate_columns = ["CAGR (%)", "Sharpe Ratio", "Max Drawdown (%)"]
    historical = returns.loc[V2_OOS_START:]
    gate = []
    for name in MIXES:
        low, high = paired_cagr_ci(historical[name], historical[A])
        delta = oos_metrics.loc[(5, name), gate_columns] - oos_metrics.loc[(5, A), gate_columns]
        stressed = oos_metrics.loc[(15, name), "Sharpe Ratio"] - oos_metrics.loc[(15, A), "Sharpe Ratio"]
        gate.append({"strategy": name, "CAGR delta (pp)": delta["CAGR (%)"],
                     "Sharpe delta": delta["Sharpe Ratio"], "Max drawdown delta (pp)": delta["Max Drawdown (%)"],
                     "15 bps Sharpe delta": stressed, "CI95 lower (pp)": low, "CI95 upper (pp)": high,
                     "passes": min(delta["CAGR (%)"], delta["Sharpe Ratio"], delta["Max Drawdown (%)"], stressed) >= 0})
    walk, ranking = walk_forward(snapshot, base)
    return {
        "metrics": metric_frame, "environments": pd.DataFrame(environments),
        "attribution": pd.concat(contributions, ignore_index=True), "correlations": pd.DataFrame(correlation),
        "sector_exposure": pd.DataFrame(exposure), "risk_signals": signals,
        "rolling_correlation": returns[A].rolling(V2_CORRELATION_WINDOW).corr(returns[B]).to_frame("Momentum vs MR"),
        "fusion_gate": pd.DataFrame(gate), "walk_forward": walk, "walk_forward_training": ranking, "returns": returns,
    }
