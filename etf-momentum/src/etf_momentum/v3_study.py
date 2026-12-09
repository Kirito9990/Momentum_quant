"""Pre-registered V3 experiments on fixed historical samples."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from .backtest_engine import run_backtest
from .config import FROZEN_SECTOR_CONFIG
from .state_engine import STRICT, StateMachineBacktester
from .v3_config import (
    B, C, CANDIDATES, COMMON, COSTS, D, E, EQUITY, EXPOSURES, F, FAMILY, HOLDOUT,
    RATES, REGIMES, RISK, STRICT_NAMES, TICKERS,
)
from .v3_evaluation import (
    annual_beta, competition_summary, competition_windows, equity_weight, fit_scalar, holm,
    metrics, paired_statistics, segments,
)
from .v3_execution import Book, fractional, whole
from .v3_momentum import build_signals, period_ends, prepare
from .v3_risk import risk_share


V1 = "V1"
NO_MACRO = "V1_no_daily_macro"


def v1_book(execution, start, cost, *, macro=True) -> Book:
    result = run_backtest(execution.signals, replace(FROZEN_SECTOR_CONFIG, transaction_cost=cost, daily_macro_stop=macro),
                          start_date=start)
    equity = result.equity["Strategy"]
    weights = result.position_values.div(equity, axis=0)
    daily = pd.DataFrame({"equity": equity, "return": result.returns["Strategy"],
                          "cash_weight": result.cash / equity, "turnover": result.turnover["Strategy"],
                          "fees": result.fees})
    return Book(daily, weights, result.risk_events)


def v1_whole(execution, capital: int, cushion: Decimal) -> Book:
    engine = StateMachineBacktester(execution, Decimal(capital), mode=STRICT, gap_cushion=cushion)
    result = engine.run()
    ledger = result.ledger.astype(float)
    nav = ledger.nav / capital
    weights = pd.DataFrame([{t: n * execution.closes.at[state.date, t] / ledger.nav.at[state.date]
                             for t, n in state.shares.items()} for state in result.states], index=ledger.index).fillna(0)
    daily = pd.DataFrame({"equity": nav, "return": nav.div(nav.shift(fill_value=1)) - 1,
                          "cash_weight": ledger.cash / ledger.nav, "turnover": ledger.turnover, "fees": ledger.fees / capital})
    return Book(daily, weights, result.lifecycle)


def simple_targets(reference: pd.DataFrame, fraction: float, base: str) -> pd.DataFrame:
    result = reference * fraction if base == "diversified" else reference * 0.
    if base == "SPY":
        result.loc[:, "SPY"] = fraction * .995
    result.loc[:, "SHY"] = .995 - result.loc[:, list(RISK)].sum(axis=1)
    return result


def fitted_controls(prices, cal, plans, common: dict) -> tuple[dict, pd.DataFrame]:
    start = pd.Timestamp(COMMON)
    train_prices = prices.loc[: "2022-12-31"]
    reference = plans["static_inverse"].targets
    train_spy = common["SPY"].daily.loc[: "2022-12-31", "return"]
    objectives = {
        "vol": lambda book: float(book.daily["return"].std() * np.sqrt(252)),
        "beta": lambda book: annual_beta(book.daily["return"], train_spy),
        "equity": lambda book: float(equity_weight(book.weights).mean()),
    }
    rows, controls, cache = [], {}, {}
    for name in (*FAMILY, "B_weekly"):
        source = common[name]
        train = Book(source.daily.loc[train_spy.index], source.weights.loc[train_spy.index], source.trades)
        matches = [("vol", "diversified"), ("vol_spy", "SPY")]
        if name in (B.name, F.name):
            matches.extend((("beta", "SPY"), ("equity", "SPY")))
        for kind, base in matches:
            objective = objectives["vol" if kind == "vol_spy" else kind]
            goal = objective(train)

            def fit(weight):
                if (base, weight) not in cache:
                    cache[base, weight] = fractional(train_prices, cal, simple_targets(reference, weight, base), start, COSTS[0])
                return objective(cache[base, weight])

            weight, fitted, bracketed = fit_scalar(fit, goal)
            label = f"{name}_match_{kind}"
            controls[label] = simple_targets(reference, weight, base)
            rows.append({"strategy": name, "comparison": label, "match": kind, "base": base,
                         "weight": weight, "train_target": goal, "train_achieved": fitted, "bracketed": bracketed})
    return controls, pd.DataFrame(rows)


def prefixes(data, plans, long_base, common_base, first) -> pd.DataFrame:
    prices, cal = data.prices, data.calendar
    rows = []
    for text in ("2008-09-12", "2019-11-29", "2020-02-27", "2023-03-31", "2023-04-03"):
        day = pd.Timestamp(text)
        sample = long_base if day < pd.Timestamp(COMMON) else common_base
        start = first if day < pd.Timestamp(COMMON) else pd.Timestamp(COMMON)
        short = prepare(prices.loc[:day], cal)
        for candidate in CANDIDATES:
            name = candidate.name
            plan = build_signals(short, candidate)
            pd.testing.assert_frame_equal(plan.targets, plans[name].targets.loc[:day], check_exact=True)
            partial = fractional(short.prices, cal, plan.targets, start, COSTS[0])
            pd.testing.assert_frame_equal(partial.daily, sample[name].daily.loc[:day], check_exact=True)
            pd.testing.assert_frame_equal(partial.weights, sample[name].weights.loc[:day], check_exact=True)
            expected = sample[name].trades
            pd.testing.assert_frame_equal(partial.trades, expected[expected.execution_date.le(day)].reset_index(drop=True),
                                          check_dtype=False, check_exact=True)
        rows.append({"through": day, "strategies_checked": len(CANDIDATES), "match": True})
    return pd.DataFrame(rows)


def walk_forward(data, plans, books, v1_execution):
    rows, training = [], []
    for label, years in (("long", (2013, 2016, 2019, 2022, 2025)), ("common", tuple(range(2022, 2027)))):
        reference = books[label, COSTS[0]]
        dates = reference[B.name].daily.index
        for i, year in enumerate(years):
            upper = years[i + 1] if i + 1 < len(years) else 2027
            fit, test = dates[dates.year < year], dates[(dates.year >= year) & (dates.year < upper)]
            if not len(fit) or not len(test):
                continue
            fitted = {name: metrics(reference[name], fit)["Sharpe Ratio"] for name in FAMILY}
            selected = max(fitted, key=fitted.get)
            training.extend({"sample": label, "start": test[0], "fit_end": fit[-1], "strategy": name,
                             "training_sharpe": value, "selected": name == selected} for name, value in fitted.items())
            for name, signal in plans.items():
                if name not in reference:
                    continue
                book = fractional(data.prices.loc[:test[-1]], data.calendar, signal.loc[:test[-1]], test[0], COSTS[0])
                rows.append({"sample": label, "start": test[0], "end": test[-1], "strategy": name,
                             "selected": name == selected, **metrics(book, test)})
            if label == "common":
                window = replace(v1_execution, signals=replace(v1_execution.signals,
                                                              adjusted=v1_execution.signals.adjusted.loc[:test[-1]]))
                for name in (V1, NO_MACRO):
                    book = v1_book(window, test[0], COSTS[0], macro=name == V1)
                    rows.append({"sample": label, "start": test[0], "end": test[-1], "strategy": name,
                                 "selected": False, **metrics(book, test)})
    return pd.DataFrame(rows), pd.DataFrame(training)


def regimes(data, base) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    dates = base["SPY"].daily.index
    lagged = data.states.score.shift().reindex(dates).astype(int)
    labels = lagged.ne(lagged.shift()).cumsum()
    runs = lagged.groupby(labels.rename("state_run")).agg(["first", "size"]).rename(
        columns={"first": "score", "size": "sessions"})
    transitions = pd.crosstab(lagged.shift(), lagged).rename_axis(index="from_score", columns="to_score")
    selections = {f"state_{n}": lagged.eq(n).to_numpy() for n in range(5)}
    for name, (begin, end) in REGIMES.items():
        selections[name] = (dates >= begin) & (dates <= end)
    file = data.prices.pct_change().loc[dates]
    selections["equity_and_IEF_down"] = (file["SPY"] < 0) & (file["IEF"] < 0)
    selections["severe_equity_and_IEF_down"] = (file["SPY"] <= -.02) & (file["IEF"] <= -.005)
    rows = []
    for name, book in base.items():
        r = book.daily["return"]
        for group, index in selections.items():
            days = dates[np.asarray(index)]
            if days.empty:
                continue
            returns = r.loc[days]
            weights = book.weights.shift().loc[days]
            rows.append({"strategy": name, "environment": group, "sessions": len(days),
                         "net_group_return": (1 + returns).prod() - 1,
                         "mean_daily_return": returns.mean(), "worst_daily_return": returns.min(),
                         "mean_preclose_equity_weight": equity_weight(weights).mean(),
                         "mean_preclose_SHY_weight": weights.reindex(columns=["SHY"], fill_value=0).SHY.mean(),
                         "mean_daily_turnover": book.daily.turnover.loc[days].mean()})
    counts = runs.groupby("score").sessions.agg(["sum", "count", "mean", "max"])
    counts["frequency"] = counts["sum"] / len(lagged)
    return pd.DataFrame(rows), counts.reset_index(), transitions


def strict_comparison(execution, v1_execution, plans, common, folder: Path) -> pd.DataFrame:
    rows = []
    for name in STRICT_NAMES:
        for capital, cushion in ((100000, Decimal(".02")), (1000000, Decimal(".02")), (100000, Decimal(0))):
            book = (v1_whole(v1_execution, capital, cushion) if name == V1 else
                    whole(execution, plans[name].targets, pd.Timestamp(COMMON), capital, COSTS[0], cushion))
            reference = common[name]
            if not book.daily.index.equals(reference.daily.index):
                raise ValueError("Whole and fractional book dates are different")
            book.trades.to_csv(folder / f"{name}-{capital}-gap-{cushion}-orders.csv", index=False)
            book.daily.to_csv(folder / f"{name}-{capital}-gap-{cushion}-daily.csv", index_label="date")
            for segment, dates in segments(book.daily.index).items():
                selected = book.trades[book.trades.execution_date.isin(dates)]
                buys = selected[selected.requested_shares > 0]
                rows.append({"strategy": name, "segment": segment, "capital": capital, "gap": float(cushion),
                             "buy_legs": len(buys), "rejected_buy_legs": int(buys.rejected_shares.ne(0).sum()),
                             "fractional_CAGR_pct": metrics(reference, dates)["CAGR (%)"],
                             "max_absolute_NAV_difference": (book.daily.equity - reference.daily.equity).loc[dates].abs().max(),
                             **metrics(book, dates)})
    return pd.DataFrame(rows)


def conclusions(comparison, bootstrap, strict, walk, calibration) -> pd.DataFrame:
    indexed = comparison.query("sample == 'common' and segment == 'historical_holdout'").set_index(["strategy", "cost_bps"])
    gates = []
    for name in (*FAMILY, "B_weekly"):
        matched = f"{name}_match_vol"
        net = [indexed.loc[(name, b), "CAGR (%)"] - indexed.loc[(V1, b), "CAGR (%)"] for b in (5, 15, 30)]
        risk = indexed.loc[(name, 5), "Max Drawdown (%)"] - indexed.loc[(V1, 5), "Max Drawdown (%)"]
        vol = indexed.loc[(name, 5), "Annualized Volatility (%)"] - indexed.loc[(V1, 5), "Annualized Volatility (%)"]
        risk_net = indexed.loc[(name, 5), "CAGR (%)"] - indexed.loc[(matched, 5), "CAGR (%)"]
        risk_dd = indexed.loc[(name, 5), "Max Drawdown (%)"] - indexed.loc[(matched, 5), "Max Drawdown (%)"]
        sharpes = [indexed.loc[(name, b), "Sharpe Ratio"] - indexed.loc[(matched, b), "Sharpe Ratio"] for b in (5, 15, 30)]
        sliced = strict.query("strategy == @name and capital == 100000 and gap == .02 and segment == 'historical_holdout'").iloc[0]
        execution_pass = (sliced["rejected_buy_legs"] <= .02 * sliced["buy_legs"]
                          and sliced["fractional_CAGR_pct"] - sliced["CAGR (%)"] <= 2)
        evidence = bootstrap.query("strategy == @name and reference == 'V1' and block == 20").iloc[0]
        risk_evidence = bootstrap.query("strategy == @name and reference == @matched and block == 20").iloc[0]
        held = walk.query("sample == 'common' and start >= '2023-01-01'")
        picked = held[held.strategy.eq(name)].set_index("start")
        gain_years = (picked["CAGR (%)"] > held[held.strategy.eq(V1)].set_index("start")["CAGR (%)"]).sum()
        match_years = (picked["Sharpe Ratio"] > held[held.strategy.eq(matched)].set_index("start")["Sharpe Ratio"]).sum()
        robust_return = gain_years >= len(picked) / 2
        robust_risk = match_years >= len(picked) / 2
        match_available = calibration.loc[calibration.comparison.eq(matched), "bracketed"].iloc[0]
        gates.append({"strategy": name, "CAGR_delta_5bps": net[0], "CAGR_delta_15bps": net[1],
                      "CAGR_delta_30bps": net[2], "drawdown_delta_vs_V1": risk, "annual_vol_delta_vs_V1": vol,
                      "matched_CAGR_delta_5bps": risk_net, "matched_Sharpe_delta_5bps": sharpes[0],
                      "matched_drawdown_delta_5bps": risk_dd, "execution_pass": execution_pass,
                      "primary_vol_match_bracketed": match_available,
                      "better_return_folds": gain_years, "better_matched_sharpe_folds": match_years,
                      "return_route": bool(net[0] >= 1 and net[1] >= .5 and net[2] >= 0 and risk >= -2 and vol <= 2
                                           and robust_return and execution_pass and evidence.low95_pp > 0
                                           and evidence.holm_p <= .05),
                      "risk_route": bool(match_available and sharpes[0] >= .15 and min(sharpes[1:]) >= 0 and risk_net >= -1 and risk_dd >= 2
                                         and robust_risk and execution_pass and risk_evidence.low95_pp >= -1)})
    return pd.DataFrame(gates)


def run_study(execution, v1_execution, folder: Path) -> dict[str, pd.DataFrame]:
    data = prepare(execution.signals.adjusted, execution.signals.calendar)
    prices, cal = data.prices, data.calendar
    plans = {candidate.name: build_signals(data, candidate) for candidate in CANDIDATES}
    targets = {name: plan.targets for name, plan in plans.items()}
    first_signal = plans[B.name].targets.index[0]
    first = cal[cal > first_signal][0]
    holdings, books, comparison = {}, {}, []
    signals_dir = folder / "signals"
    signals_dir.mkdir(exist_ok=True)
    for name, plan in plans.items():
        plan.targets.to_csv(signals_dir / f"{name}-targets.csv", index_label="signal_date")
        plan.audit.to_csv(signals_dir / f"{name}-signals.csv", index=False)
        plan.risk.to_csv(signals_dir / f"{name}-forecast-rc.csv", index=False)
    for scope, begin in (("long", first), ("common", pd.Timestamp(COMMON))):
        for cost in COSTS:
            current = {name: fractional(prices, cal, target, begin, cost) for name, target in targets.items()}
            if scope == "common":
                current.update({V1: v1_book(v1_execution, begin, cost),
                                NO_MACRO: v1_book(v1_execution, begin, cost, macro=False)})
            books[scope, cost] = current
    long = books["long", COSTS[0]]
    common = books["common", COSTS[0]]
    checked = prefixes(data, plans, long, common, first)
    checked.to_csv(folder / "prefixes.csv", index=False)
    controls, control_table = fitted_controls(prices, cal, plans, common)
    for cost in COSTS:
        books["common", cost].update({name: fractional(prices, cal, frame, pd.Timestamp(COMMON), cost)
                                      for name, frame in controls.items()})
    for (scope, cost), current in books.items():
        for name, book in current.items():
            for segment, days in segments(book.daily.index).items():
                reference = current["SPY"].daily.loc[days, "return"]
                comparison.append({"sample": scope, "cost_bps": round(cost * 10000), "strategy": name,
                                   "segment": segment, "start": days[0], "end": days[-1],
                                   "spy_beta": annual_beta(book.daily.loc[days, "return"], reference),
                                   **metrics(book, days)})
    comparison_frame = pd.DataFrame(comparison)
    comparison_frame.to_csv(folder / "metrics.csv", index=False)
    control_table.to_csv(folder / "calibration.csv", index=False)
    for scope, current in (("long", long), ("common", common)):
        path = folder / scope
        path.mkdir(exist_ok=True)
        for name, book in current.items():
            book.daily.to_csv(path / f"{name}-daily.csv", index_label="date")
            book.trades.to_csv(path / f"{name}-trades.csv", index=False)
            book.weights.to_csv(path / f"{name}-weights.csv", index_label="date")
            exposures = pd.DataFrame({group: book.weights.reindex(columns=members, fill_value=0).sum(axis=1)
                                      for group, members in EXPOSURES.items()})
            exposures["equity"] = equity_weight(book.weights)
            exposures["cash"] = book.daily.cash_weight
            holdings[scope, name] = exposures.mean()
            exposures.to_csv(path / f"{name}-exposures.csv", index_label="date")
    for name in (B.name, C.name, "C_ERC_sample", "B_equal", F.name):
        book = common[name]
        actual = []
        for date in targets[name].index.intersection(book.weights.index):
            ix = prices.index.get_loc(date)
            weights = book.weights.loc[date, list(TICKERS)].to_numpy()
            distribution = risk_share(weights, data.covariance[ix])
            actual.extend((date, ticker, weights[i], distribution[i]) for i, ticker in enumerate(TICKERS))
        pd.DataFrame(actual, columns=["signal_date", "ticker", "actual_weight", "estimated_rc_share"]).to_csv(
            signals_dir / f"{name}-actual-holdings-rc.csv", index=False)
    print("V3 portfolios, cash controls and prefix comparisons complete", flush=True)
    rolling, training = walk_forward(data, {**targets, **controls}, books, v1_execution)
    rolling.to_csv(folder / "walk_forward.csv", index=False)
    comparisons = [
        ("static_equal", "SPY_SHY"), (B.name, "B_US_equity"), ("B_weekly", B.name), (C.name, B.name),
        ("C_ERC_sample", B.name), (D.name, B.name), (D.name, "D_binary"), (E.name, B.name), (F.name, B.name),
        (F.name, "F_no_ERC"), (F.name, "F_no_state"), (F.name, "F_no_vol"),
    ]
    comparisons.extend((name, ref) for name in (*FAMILY, "B_weekly") for ref in (V1, f"{name}_match_vol"))
    comparisons.extend((name, f"{name}_match_{criterion}") for name in (B.name, F.name) for criterion in ("beta", "equity"))
    bootstrap = []
    for name, ref in dict.fromkeys(comparisons):
        selected = common[name].daily.loc[HOLDOUT:, "return"]
        other = common[ref].daily.loc[HOLDOUT:, "return"]
        bootstrap.extend({"strategy": name, "reference": ref, **row} for row in paired_statistics(selected, other))
    stats = pd.DataFrame(bootstrap)
    keep = stats.block.eq(20)
    stats.loc[keep, "holm_p"] = holm(stats.loc[keep, "one_sided_p"])
    alternate = []
    for name in (*FAMILY, "B_weekly"):
        reference = f"{name}_match_vol_spy"
        alternate.extend({"strategy": name, "reference": reference, **row} for row in paired_statistics(
            common[name].daily.loc[HOLDOUT:, "return"], common[reference].daily.loc[HOLDOUT:, "return"]))
    stats = pd.concat([stats, pd.DataFrame(alternate)], ignore_index=True)
    stats.to_csv(folder / "paired_bootstrap.csv", index=False)
    print("V3 walk-forward and bootstrap complete", flush=True)
    scenario_rows = []
    for cash_rate in RATES:
        scenario_plans = {name: targets[name] for name in (B.name, C.name, D.name, E.name, F.name, "F_cash")}
        scenario_plans.update({name: controls[name] for name in (f"{B.name}_match_vol", f"{F.name}_match_vol")})
        for name, target in scenario_plans.items():
            book = fractional(prices, cal, target, pd.Timestamp(COMMON), COSTS[0], cash_rate=cash_rate)
            for rf in RATES:
                for segment, days in segments(book.daily.index).items():
                    scenario_rows.append({"strategy": name, "cash_yield": cash_rate, "reference_rf": rf,
                                          "segment": segment, **metrics(book, days, rf)})
    competition, detail = [], []
    for name, book in common.items():
        for width in (21, 42, 63):
            sample = competition_windows(book, common[V1], width)
            competition.append(competition_summary(sample, name, width, "overlapping"))
            competition.append(competition_summary(sample.iloc[::width], name, width, "disjoint"))
            detail.append(sample.assign(strategy=name, sessions=width))
    pd.concat(detail, ignore_index=True).to_csv(folder / "competition_windows.csv", index=False)
    state_summary, runs, transition = regimes(data, long)
    state_common, _, _ = regimes(data, common)
    transition.to_csv(folder / "state_transition.csv")
    print("V3 scenario, risk state and competition distribution complete", flush=True)
    strict_dir = folder / "whole-share"
    strict_dir.mkdir(exist_ok=True)
    strict = strict_comparison(execution, v1_execution, plans, common, strict_dir)
    return {
        "metrics": comparison_frame, "control_calibration": control_table, "prefixes": checked,
        "walk_forward": rolling, "walk_training": training, "paired_bootstrap": stats,
        "cash_rf_sensitivity": pd.DataFrame(scenario_rows), "competition_summary": pd.DataFrame(competition),
        "environments": pd.concat([state_summary.assign(sample="long"), state_common.assign(sample="common")]),
        "state_frequency": runs, "whole_share": strict,
        "gates": conclusions(comparison_frame, stats, strict, rolling, control_table),
        "mean_exposures": pd.DataFrame(holdings).T.rename_axis(["sample", "strategy"]).reset_index(),
        "state_variables": data.states, "asset_correlations": prices.pct_change().corr(),
    }
