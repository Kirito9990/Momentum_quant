"""Frozen B attribution, comparative inference and historical transition scenarios."""

from dataclasses import replace

import numpy as np
import pandas as pd

from .backtest_engine import run_backtest
from .config import FROZEN_SECTOR_CONFIG
from .portfolio import execute_buffered_rebalance
from .v3_config import B, BUCKETS, CANDIDATES, COMMON, COSTS, TICKERS
from .v3_evaluation import block_indices, metrics, segments
from .v3_execution import Book, approved, fractional
from .v3_momentum import build_signals, prepare
from .v3_study import NO_MACRO, V1, v1_book


NAMES = (B.name, V1, NO_MACRO, "SPY", "SPY_SHY")
HORIZONS = (21, 42, 63)
# A normalized scenario resembling the formerly shared symbols. It contains no account record.
LEGACY_PROXY = {"SPY": .02, "XLE": .26, "XLP": .35, "XLV": .33}


def common_books(data, sector, plans, cost):
    result = {name: fractional(data.prices, data.calendar, frame, pd.Timestamp(COMMON), cost)
              for name, frame in plans.items()}
    result[V1] = v1_book(sector, pd.Timestamp(COMMON), cost)
    result[NO_MACRO] = v1_book(sector, pd.Timestamp(COMMON), cost, macro=False)
    return result


def b_contributions(book: Book, prices: pd.DataFrame) -> pd.DataFrame:
    """Net daily attribution using prior positions and the external fee for each fill."""
    if not book.weights.index.equals(book.daily.index):
        raise ValueError("Attribution requires aligned daily exposures")
    days = book.daily.index
    moves = prices.loc[days, book.weights.columns].pct_change().fillna(0.)
    gross = book.weights.shift(fill_value=0) * moves
    before = book.daily.equity.div(1 + book.daily["return"])
    fees = book.trades.pivot_table(index="execution_date", columns="ticker", values="fee", aggfunc="sum")
    costs = fees.reindex(index=days, columns=gross.columns).fillna(0.).div(before, axis=0)
    linked = (gross - costs).mul(before, axis=0)
    np.testing.assert_allclose(linked.sum(axis=1), book.daily.equity.diff().fillna(book.daily.equity.iloc[0] - 1),
                               atol=1e-11, rtol=0)
    return linked


def concentration(book: Book, prices: pd.DataFrame, sample: str):
    contribution = b_contributions(book, prices)
    year = contribution.groupby(contribution.index.year).sum()
    years = pd.DataFrame({"net_pnl_initial_nav_units": year.sum(axis=1),
                          "year_net_return": (1 + book.daily["return"]).groupby(contribution.index.year).prod() - 1})
    total_positive = years.net_pnl_initial_nav_units.clip(lower=0).sum()
    years["fraction_of_positive_year_pnl"] = years.net_pnl_initial_nav_units.clip(lower=0) / total_positive
    years["sample"] = sample
    leave_year = []
    for omitted in years.index:
        kept = book.daily["return"][book.daily.index.year != omitted]
        leave_year.append({"sample": sample, "omitted_year": omitted,
                           "linked_return_other_days": (1 + kept).prod() - 1,
                           "CAGR_other_days": np.expm1(np.log1p(kept).mean() * 252)})
    assets = []
    for segment, days in segments(contribution.index).items():
        pnl = contribution.loc[days].sum()
        positive = pnl.clip(lower=0).sum()
        for name, value in pnl.items():
            assets.append({"sample": sample, "segment": segment, "level": "ETF", "asset": name,
                           "contribution_initial_nav_units": value, "share_positive_at_level": max(value, 0) / positive,
                           "mean_closing_weight": book.weights.loc[days, name].mean()})
        groups = {**BUCKETS, "defense": ("SHY",)}
        group_pnl = {name: pnl.loc[list(symbols)].sum() for name, symbols in groups.items()}
        positive = sum(max(value, 0) for value in group_pnl.values())
        for name, symbols in groups.items():
            assets.append({"sample": sample, "segment": segment, "level": "class", "asset": name,
                           "contribution_initial_nav_units": group_pnl[name],
                           "share_positive_at_level": max(group_pnl[name], 0) / positive,
                           "mean_closing_weight": book.weights.loc[days, list(symbols)].sum(axis=1).mean()})
    return years.rename_axis("year").reset_index(), pd.DataFrame(assets), pd.DataFrame(leave_year), contribution


def exclude_asset(data, base: pd.DataFrame, first: pd.Timestamp) -> pd.DataFrame:
    rows = []
    for ticker in TICKERS:
        candidate = (replace(B, defense="cash") if ticker == "SHY" else
                     replace(B, universe=tuple(name for name in B.universe if name != ticker)))
        target = build_signals(data, candidate).targets
        for sample, start in (("common", pd.Timestamp(COMMON)), ("long", first)):
            for cost in COSTS:
                book = fractional(data.prices, data.calendar, target, start, cost)
                bps = round(cost * 10000)
                for segment, dates in segments(book.daily.index).items():
                    row = metrics(book, dates)
                    original = base.loc[(sample, segment, bps, B.name)]
                    rows.append({"excluded_ETF": ticker, "sample": sample, "segment": segment, "cost_bps": bps,
                                 "CAGR_delta_pp": row["CAGR (%)"] - original["CAGR (%)"],
                                 "Sharpe_delta": row["Sharpe Ratio"] - original["Sharpe Ratio"],
                                 "max_drawdown_delta_pp": row["Max Drawdown (%)"] - original["Max Drawdown (%)"], **row})
    return pd.DataFrame(rows)


def path_stats(returns: np.ndarray) -> np.ndarray:
    """Each row starts at NAV one and uses V3's 2% Sharpe reference."""
    nav = np.cumprod(1 + returns, axis=1)
    drawdown = (nav / np.maximum.accumulate(np.maximum(nav, 1.), axis=1) - 1).min(axis=1)
    annual = np.expm1(np.log1p(returns).mean(axis=1) * 252)
    volatility = returns.std(axis=1, ddof=1)
    sharpe = np.divide((returns.mean(axis=1) - .02 / 252) * np.sqrt(252), volatility,
                       out=np.full(len(returns), np.nan), where=volatility > 0)
    return np.column_stack((100 * annual, sharpe, 100 * drawdown))


def bootstrap_vs_no_macro(books: dict) -> pd.DataFrame:
    rows = []
    for cost, strategies in books.items():
        a, b = strategies[B.name].daily["return"], strategies[NO_MACRO].daily["return"]
        if not a.index.equals(b.index):
            raise ValueError("Paired B/no_macro data must cover identical dates")
        for segment, days in segments(a.index).items():
            x, y = a.loc[days].to_numpy(), b.loc[days].to_numpy()
            estimate = (path_stats(x[None, :]) - path_stats(y[None, :]))[0]
            for length in (10, 20, 60):
                indices = block_indices(len(days), length)
                delta = path_stats(x[indices]) - path_stats(y[indices])
                low, high = np.nanquantile(delta, [.025, .975], axis=0)
                for i, name in enumerate(("CAGR_pp", "Sharpe_ratio", "max_drawdown_improvement_pp")):
                    rows.append({"cost_bps": round(cost * 10000), "segment": segment, "block": length, "metric": name,
                                 "B_minus_no_macro": estimate[i], "low95": low[i], "high95": high[i],
                                 "positive_bootstrap_fraction": np.mean(delta[:, i] > 0)})
    return pd.DataFrame(rows)


def outcome(a, b):
    gap = np.asarray(a) - np.asarray(b)
    return np.select([gap > 1e-12, gap < -1e-12], ["win", "loss"], default="tie")


def rolled_arrays(returns: pd.Series, width: int) -> np.ndarray:
    return np.lib.stride_tricks.sliding_window_view(returns.to_numpy(), width)


def window_rows(variants: dict, width: int, mode: str, starts, ends, cost: float, total_fees, initial_fees=None) -> pd.DataFrame:
    navs = {name: (1 + values).prod(axis=1) - 1 for name, values in variants.items()}
    result = []
    for name, values in variants.items():
        scores = path_stats(values)
        windows = pd.DataFrame({"strategy": name, "window": width, "mode": mode,
                                "cost_bps": round(cost * 10000), "start": starts, "end": ends,
                                "net_return": navs[name], "max_drawdown_pct": scores[:, 2],
                                "annualized_sharpe": scores[:, 1],
                                "vs_v1": outcome(navs[name], navs[V1]),
                                "vs_no_macro": outcome(navs[name], navs[NO_MACRO]),
                                "fee_fraction_of_window_start_NAV": total_fees[name]})
        if initial_fees is not None:
            windows["first_investment_fee_fraction"] = initial_fees[name]
        result.append(windows)
    return pd.concat(result, ignore_index=True)


def fresh_v1(snapshot, targets, first, cost, *, macro):
    return run_backtest(snapshot, replace(FROZEN_SECTOR_CONFIG, transaction_cost=cost, daily_macro_stop=macro),
                        start_date=first, targets=targets.loc[:snapshot.adjusted.index[-1]])


def competition_audit(data, sector, plans, books, frozen_targets):
    detail = []
    for cost, strategies in books.items():
        dates = strategies[V1].daily.index
        if any(not book.daily.index.equals(dates) for book in strategies.values()):
            raise ValueError("Contest relative win rates require exactly aligned US sessions")
        for width in HORIZONS:
            variants = {name: rolled_arrays(book.daily["return"], width) for name, book in strategies.items()}
            starts, ends = dates[:len(dates)-width+1], dates[width-1:]
            totals = {name: rolled_arrays(book.daily.fees, width).sum(axis=1)
                      / book.daily.equity.div(1 + book.daily["return"]).loc[starts].to_numpy()
                      for name, book in strategies.items()}
            detail.append(window_rows(variants, width, "carried_all", starts, ends, cost, totals))
            anchors = np.arange(0, len(starts), width)
            detail.append(window_rows({name: values[anchors] for name, values in variants.items()}, width,
                                      "carried_same_anchors", starts[anchors], ends[anchors], cost,
                                      {name: values[anchors] for name, values in totals.items()}))
            fresh, fees = {name: [] for name in NAMES}, {name: [] for name in NAMES}
            total_fresh = {name: [] for name in NAMES}
            for offset in anchors:
                period = dates[offset:offset + width]
                first, end = period[1], period[-1]
                if data.calendar[data.calendar.get_loc(period[0]) + 1] != first:
                    raise ValueError("Fresh first fill must be next session after cohort opening")
                snapshot = replace(sector.signals, adjusted=sector.signals.adjusted.loc[:end])
                for name in (V1, NO_MACRO):
                    run = fresh_v1(snapshot, frozen_targets, first, cost, macro=name == V1)
                    if not run.returns.index.equals(period[1:]):
                        raise ValueError("Out-of-window V1 replay")
                    fresh[name].append(np.r_[0., run.returns["Strategy"].to_numpy()])
                    fees[name].append(run.fees.iloc[0])
                    total_fresh[name].append(run.fees.sum())
                for name, target in plans.items():
                    run = fractional(data.prices.loc[:end], data.calendar, target.loc[:end], first, cost)
                    if not run.daily.index.equals(period[1:]):
                        raise ValueError("Out-of-window V3 replay")
                    fresh[name].append(np.r_[0., run.daily["return"].to_numpy()])
                    fees[name].append(run.daily.fees.iloc[0])
                    total_fresh[name].append(run.daily.fees.sum())
            detail.append(window_rows({key: np.array(value) for key, value in fresh.items()}, width,
                                      "fresh_same_anchors", starts[anchors], ends[anchors], cost, total_fresh, fees))
    windows = pd.concat(detail, ignore_index=True)
    summary = windows.groupby(["strategy", "mode", "window", "cost_bps"], sort=False).agg(
        windows=("start", "size"), net_return_median=("net_return", "median"),
        net_return_p10=("net_return", lambda x: x.quantile(.1)), net_return_p90=("net_return", lambda x: x.quantile(.9)),
        drawdown_median_pct=("max_drawdown_pct", "median"), sharpe_median=("annualized_sharpe", "median"),
        losing_window_share=("net_return", lambda x: x.lt(0).mean()),
        win_vs_v1=("vs_v1", lambda x: x.eq("win").mean()), tie_vs_v1=("vs_v1", lambda x: x.eq("tie").mean()),
        win_vs_no_macro=("vs_no_macro", lambda x: x.eq("win").mean()),
        tie_vs_no_macro=("vs_no_macro", lambda x: x.eq("tie").mean()),
        median_total_fee_fraction=("fee_fraction_of_window_start_NAV", "median"),
        first_investment_fee_fraction=("first_investment_fee_fraction", "median"),
    ).reset_index()
    assert windows.loc[windows.strategy.eq(V1), "vs_v1"].eq("tie").all()
    assert windows.loc[windows.strategy.eq(NO_MACRO), "vs_no_macro"].eq("tie").all()
    return windows, summary


def switch_friction(prices: pd.DataFrame, calendar, targets, proxy=LEGACY_PROXY) -> pd.DataFrame:
    """Replay one transition from a fixed normalized legacy exposure, emitting aggregates only."""
    if min(proxy.values()) < 0 or sum(proxy.values()) > 1:
        raise ValueError("Legacy proxy must be long-only with a nonnegative cash residual")
    symbols = list(dict.fromkeys((*TICKERS, *proxy)))
    marked_in = np.array([proxy.get(name, 0.) for name in symbols])
    cash = 1 - marked_in.sum()
    rows = []
    for day, target in targets.loc[COMMON:].iterrows():
        execution = calendar[calendar.get_loc(day) + 1]
        if execution not in prices.index:
            continue
        marked = marked_in * prices.loc[execution, symbols].div(prices.loc[day, symbols]).to_numpy()
        nav = cash + marked.sum()
        weights = target.reindex(symbols, fill_value=0.).to_numpy()
        direction = approved(weights, marked_in, 1.)
        direction[(weights == 0) & (marked_in > 0)] = -1
        for cost in COSTS:
            positions, _, turnover, fee = execute_buffered_rebalance(marked, cash, weights, direction, cost)
            delta = positions - marked
            sale = np.maximum(-delta, 0).sum()
            buy = np.maximum(delta, 0).sum()
            # If sale proceeds cannot fund buys on that close, only existing cash is usable.
            delayed_buy = min(buy, cash / (1 + cost))
            fresh = weights.sum()
            rows.append({"signal_date": day, "execution_date": execution, "cost_bps": round(cost * 10000),
                         "legacy_mark_return_pct": 100 * (nav - 1), "sale_pct": 100 * sale / nav,
                         "buy_pct": 100 * buy / nav, "two_sided_turnover_pct": 100 * turnover,
                         "fee_bps_of_pretrade_nav": 10000 * fee / nav,
                         "new_cash_gross_entry_pct": 100 * min(fresh, 1 / (1 + cost)),
                         "same_close_buy_pct_if_sales_unsettled": 100 * delayed_buy / nav,
                         "deferred_buy_pct_if_sales_unsettled": 100 * (buy - delayed_buy) / nav})
    return pd.DataFrame(rows)


def study_b(cross_asset, sector, output):
    data = prepare(cross_asset.signals.adjusted, cross_asset.signals.calendar)
    plans = {rule.name: build_signals(data, rule).targets for rule in CANDIDATES if rule.name in NAMES}
    dates = data.calendar
    first = dates[dates > plans[B.name].index[0]][0]
    comparison, environment, attribution, years, omitted_year, daily_pnl = [], [], [], [], [], []
    common = {}
    for cost in COSTS:
        common[cost] = common_books(data, sector, plans, cost)
        long = {name: fractional(data.prices, dates, target, first, cost) for name, target in plans.items()}
        for scope, books in (("common", common[cost]), ("long", long)):
            for name, book in books.items():
                for segment, days in segments(book.daily.index).items():
                    comparison.append({"sample": scope, "segment": segment, "strategy": name,
                                       "cost_bps": round(cost * 10000), "start": days[0], "end": days[-1],
                                       **metrics(book, days)})
                if scope == "long":
                    special = {"GFC_covered": ("2008-08-01", "2009-03-09"), "2010s": ("2010-01-01", "2019-12-31"),
                               "Covid": ("2020-02-01", "2020-04-30"), "2022": ("2022-01-01", "2022-12-31")}
                    for period, (start, end) in special.items():
                        days = book.daily.loc[start:end].index
                        environment.append({"strategy": name, "environment": period, "start": days[0], "end": days[-1],
                                            "cost_bps": round(cost * 10000), **metrics(book, days)})
                    daily = data.prices.pct_change().loc[book.daily.index]
                    selected = daily.index[daily.SPY.lt(0) & daily.IEF.lt(0)]
                    returns = book.daily.loc[selected, "return"]
                    environment.append({"strategy": name, "environment": "SPY_and_IEF_down_days",
                                        "cost_bps": round(cost * 10000), "sessions": len(selected),
                                        "mean_daily_net_return_pct": 100 * returns.mean(),
                                        "worst_daily_net_return_pct": 100 * returns.min()})
            if cost == COSTS[0]:
                y, asset, omit, pnl = concentration(books[B.name], data.prices, scope)
                years.append(y)
                attribution.append(asset)
                omitted_year.append(omit)
                daily_pnl.append(pnl.rename_axis("date").reset_index().assign(sample=scope))
    base = pd.DataFrame(comparison)
    frozen_targets = run_backtest(sector.signals, FROZEN_SECTOR_CONFIG, start_date=COMMON).targets
    windows, window_summary = competition_audit(data, sector, plans, common, frozen_targets)
    prices = data.prices.join(sector.signals.adjusted[["XLE", "XLP", "XLV"]], how="inner")
    for name, table in {
        "performance": base, "long_environments": pd.DataFrame(environment), "year_concentration": pd.concat(years),
        "asset_concentration": pd.concat(attribution), "leave_year": pd.concat(omitted_year),
        "daily_attribution": pd.concat(daily_pnl),
        "leave_asset": exclude_asset(data, base.set_index(["sample", "segment", "cost_bps", "strategy"]), first),
        "paired_b_vs_no_macro": bootstrap_vs_no_macro(common),
        "competition_windows": windows, "competition_summary": window_summary,
        "switch_friction": switch_friction(prices, dates, plans[B.name]),
    }.items():
        table.to_csv(output / f"{name}.csv", index=False)
