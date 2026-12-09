"""Unchanged frozen ETF references for the V5 common historical comparison."""

import numpy as np
import pandas as pd

from .v3_config import CANDIDATES, COMMON, COSTS
from .v3_evaluation import annual_beta, competition_summary, competition_windows, metrics
from .v3_execution import fractional
from .v3_momentum import build_signals, prepare
from .v3_study import NO_MACRO, V1, v1_book

WINDOWS = (21, 42, 63)
UNIVERSE = ("B_dual", "SPY", "SPY_SHY")


def reference_metrics(books, days):
    returns = pd.DataFrame({k: v.daily["return"].loc[days] for k, v in books.items()})
    corr = returns.corr()
    rows = []
    for name, book in books.items():
        r = returns[name]
        active = r - returns.SPY
        te = active.std(ddof=1) * np.sqrt(252)
        rows.append({
            "strategy": name, **metrics(book, days),
            "IR_vs_SPY": active.mean() * 252 / te if te else np.nan,
            "annualized_tracking_error_pct": 100 * te,
            "annualized_return_gap_vs_SPY_pp": 100 * (np.expm1(np.log1p(r).mean() * 252) -
                                                      np.expm1(np.log1p(returns.SPY).mean() * 252)),
            "beta_to_SPY": annual_beta(r, returns.SPY),
            "daily_return_corr_to_V1": corr.at[name, V1],
            "daily_return_corr_to_V3_B": corr.at[name, "B_dual"],
        })
    return rows


def baseline_windows(book, standard, width):
    outcome = competition_windows(book, standard, width)
    view = np.lib.stride_tricks.sliding_window_view
    daily = view(book.daily["return"].to_numpy(), width)
    complete = (width // 5) * 5
    # Stability uses only complete five-session blocks inside each window.
    five_session = (1 + daily[:, :complete].reshape(len(daily), -1, 5)).prod(axis=2)
    outcome["positive_complete_5_session_blocks"] = (five_session > 1).mean(axis=1)
    return outcome


def bottom_tail_mean(values):
    take = max(1, int(np.ceil(.05 * len(values))))
    return float(values.nsmallest(take).mean())


def study(execution_v1, execution_v3):
    prepared = prepare(execution_v3.signals.adjusted, execution_v3.signals.calendar)
    targets = {model.name: build_signals(prepared, model).targets
               for model in CANDIDATES if model.name in UNIVERSE}
    cutoff, validation, holdout = pd.Timestamp(COMMON), pd.Timestamp("2020-01-01"), pd.Timestamp("2023-01-01")
    comparison, summaries, all_windows = [], [], []
    regimes = {
        "covid_shock": ("2020-02-19", "2020-04-30"),
        "stock_bond_decline": ("2022-01-01", "2022-12-31"),
        "recovery_2023_2024": ("2023-01-01", "2024-12-31"),
    }
    for fee in COSTS:
        books = {V1: v1_book(execution_v1, cutoff, fee), NO_MACRO: v1_book(execution_v1, cutoff, fee, macro=False)}
        books.update({name: fractional(prepared.prices, prepared.calendar, df, cutoff, fee)
                      for name, df in targets.items()})
        dates = books[V1].daily.index
        if any(not dates.equals(item.daily.index) for item in books.values()):
            raise ValueError("All five references must share the same observed sessions")
        segments = {"full": dates, "training_covered": dates[dates < validation],
                    "validation_covered": dates[(dates >= validation) & (dates < holdout)],
                    "historical_holdout": dates[dates >= holdout]}
        segments.update({name: dates[(dates >= start) & (dates <= end)] for name, (start,end) in regimes.items()})
        for segment, days in segments.items():
            comparison.extend({"fee_bps": round(fee * 10_000), "segment": segment,
                               "start": days[0], "end": days[-1], **row} for row in reference_metrics(books, days))
        for name, book in books.items():
            for width in WINDOWS:
                outcome = baseline_windows(book, books[V1], width)
                full_tail = bottom_tail_mean(outcome.net_return)
                stats = competition_summary(outcome, name, width, "carried_reference_path")
                summaries.append({"fee_bps": round(fee * 10_000), **stats, "bottom_5pct_mean_return": full_tail,
                                  "median_positive_5_session_fraction": outcome.positive_complete_5_session_blocks.median(),
                                  "min_observed_net_return": outcome.net_return.min()})
                outcome.insert(0, "session_width", width)
                outcome.insert(0, "strategy", name)
                outcome.insert(0, "fee_bps", round(fee * 10_000))
                all_windows.append(outcome)
    return pd.DataFrame(comparison), pd.DataFrame(summaries), pd.concat(all_windows, ignore_index=True)
