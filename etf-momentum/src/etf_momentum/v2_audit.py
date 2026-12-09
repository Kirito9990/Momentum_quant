"""Independent controls, event attribution and execution checks for V2."""

from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

import numpy as np
import pandas as pd

from .backtest_engine import drawdowns, performance, run_backtest
from .config import (
    BENCHMARK, DEFENSIVE_ETF, FROZEN_SECTOR_CONFIG, SECTOR_ETFS, TRADING_DAYS, V2_ALLOCATIONS,
    V2_AUDIT_CASH_RATES, V2_AUDIT_WEIGHT_STEPS, V2_COSTS, V2_OOS_START,
)
from .multi_strategy import Sleeve, after_quarter_end, simulate_sleeves
from .multi_strategy_metrics import attribution, evaluate, paired_cagr_ci
from .state_engine import AUCTION, STRICT, StateMachineBacktester
from .strategy import market_below_sma, market_sma
from .v2_experiment import A, B, EPISODE_COLUMNS, MIXES, as_sleeve, run_historical


EMPTY_EPISODES = pd.DataFrame(columns=EPISODE_COLUMNS)


def audit_segments(index: pd.DatetimeIndex) -> dict:
    return {"full": index, "IS": index[index < V2_OOS_START], "historical_OOS": index[index >= V2_OOS_START]}


def defensive_book(closes: pd.DataFrame, fund: str, cost: float) -> Sleeve:
    dates = closes.index
    if fund == "Cash":
        return Sleeve(pd.DataFrame(index=dates), pd.Series(1.0, index=dates))
    positions = closes[[DEFENSIVE_ETF]].div(closes[DEFENSIVE_ETF].iloc[0] * (1 + cost))
    return Sleeve(positions, pd.Series(0.0, index=dates))


def match_weight(measure, goal: float) -> tuple[float, bool]:
    """Bounded deterministic training-only bisection; report endpoint or residual mismatches."""
    low, high = 0.0, 1.0
    low_value, high_value = measure(low), measure(high)
    if low_value > high_value:
        raise ValueError("Audit bracket endpoints are not increasing")
    if not low_value < goal < high_value:
        return (low if abs(low_value - goal) < abs(high_value - goal) else high), False
    candidates = [(abs(low_value - goal), low), (abs(high_value - goal), high)]
    for _ in range(V2_AUDIT_WEIGHT_STEPS):
        middle = (low + high) / 2
        value = measure(middle)
        candidates.append((abs(value - goal), middle))
        if value < goal:
            low = middle
        else:
            high = middle
    return min(candidates)[1], True


def control_book(momentum, closes, calendar, cost: float, fund: str, weight: float, *, cash_rate: float = 0.0):
    inputs = {name: (sleeve, fraction) for name, sleeve, fraction in (
        (A, momentum, weight), (fund, defensive_book(closes, fund, cost), 1 - weight),
    ) if fraction > 0}
    return simulate_sleeves({name: spec[0] for name, spec in inputs.items()},
                            tuple(spec[1] for spec in inputs.values()), closes, calendar, cost, cash_rate=cash_rate)


def compare_controls(snapshot, runs: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Calibrate controls once, never read held-out rows during matching, then replay all costs."""
    base = runs[V2_COSTS[0]]
    dates = base.momentum.equity.index
    closes = snapshot.adjusted.loc[dates]
    segments = audit_segments(dates)
    train = segments["IS"]
    fit_closes = closes.loc[train]
    fitting = as_sleeve(base.momentum)
    fitting = Sleeve(fitting.positions.loc[train], fitting.cash.loc[train])

    def volatility(daily):
        return daily["return"].std() * np.sqrt(TRADING_DAYS)

    def utilization(daily):
        return 1 - daily["cash_weight"].mean()

    fitted, weights, rows, series = {}, [], [], {}
    for mix, allocation in zip(MIXES, V2_ALLOCATIONS):
        train_mix = base.books[mix].daily.loc[train]
        for method, fund, objective in (("volatility", "Cash", volatility), ("volatility", "SHY", volatility),
                                        ("utilization", "Cash", utilization), ("nominal", "Cash", utilization),
                                        ("nominal", "SHY", volatility)):
            def measure(weight):
                key = (fund, weight)
                if key not in fitted:
                    fitted[key] = control_book(fitting, fit_closes, snapshot.calendar, V2_COSTS[0], fund, weight).daily
                return objective(fitted[key])

            target = objective(train_mix)
            weight, bracketed = (allocation, None) if method == "nominal" else match_weight(measure, target)
            weights.append({"mix": mix, "match": method, "defensive_asset": fund,
                            "momentum_weight": weight, "target": target, "observed": measure(weight),
                            "bracketed": bracketed})
            for cost, run in runs.items():
                book = control_book(as_sleeve(run.momentum), closes, snapshot.calendar, cost, fund, weight)
                bps = round(cost * 10_000)
                label = f"{mix}:{method}:{fund}:{bps}bps"
                series[label] = book.daily["return"]
                series[f"{mix}:MR:{bps}bps"] = run.books[mix].daily["return"]
                for segment, days in segments.items():
                    comparator = book.daily.loc[days]
                    blend = run.books[mix].daily.loc[days]
                    m = evaluate(blend, run.episodes[mix])
                    c = evaluate(comparator, EMPTY_EPISODES)
                    low, high = paired_cagr_ci(blend["return"], comparator["return"])
                    fields = ["CAGR (%)", "Annualized Volatility (%)", "Sharpe Ratio", "Max Drawdown (%)",
                              "Annualized Turnover (%)", "Mean capital use (%)", "Fees (% opening NAV)"]
                    rows.append({"mix": mix, "match": method, "defensive_asset": fund, "momentum_weight": weight,
                                 "cost_bps": bps, "segment": segment, "CI95 lower (pp)": low, "CI95 upper (pp)": high,
                                 **{f"blend {field}": m[field] for field in fields},
                                 **{f"control {field}": c[field] for field in fields}})
    return pd.DataFrame(weights), pd.DataFrame(rows), pd.DataFrame(series)


def macro_attribution(snapshot, frozen, no_macro) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Compare the full intervention and each skipped macro decision using the frozen engine."""
    dates = frozen.equity.index
    cfg = FROZEN_SECTOR_CONFIG
    macro = market_below_sma(snapshot.adjusted)
    sma = market_sma(snapshot.adjusted)
    results = {"frozen": frozen, "no_daily_macro": no_macro}
    overview = []
    for name, result in results.items():
        for segment, days in audit_segments(dates).items():
            overview.append({"strategy": name, "segment": segment,
                             **performance(result.returns.loc[days, "Strategy"], result.turnover.loc[days, "Strategy"], cfg),
                             "fee_units": result.fees.loc[days].sum()})

    def path(run):
        return pd.DataFrame({"equity": run.equity["Strategy"], "fee": run.fees, "turnover": run.turnover["Strategy"]})

    frozen_daily = path(frozen)
    disabled_daily = path(no_macro)
    daily = frozen_daily.add_prefix("frozen ").join(disabled_daily.add_prefix("no macro "))
    daily["equity gap change"] = (disabled_daily.equity - frozen_daily.equity).diff().fillna(
        disabled_daily.equity.iloc[0] - frozen_daily.equity.iloc[0])
    groups = list(frozen.risk_events[frozen.risk_events.macro_stop].groupby("signal_date", sort=True))
    executions = [events.execution_date.iloc[0] for _, events in groups]
    event_rows = []
    for i, (signal, events) in enumerate(groups):
        override = macro.copy()
        override.at[signal] = False
        with patch("etf_momentum.backtest_engine.market_below_sma", return_value=override):
            skipped = run_backtest(snapshot, cfg, start_date=dates[0])
        execution = executions[i]
        window_end = executions[i + 1] if i + 1 < len(groups) else dates[-1] + pd.Timedelta(days=1)
        window = dates[(dates >= execution) & (dates < window_end)]
        if window.empty:
            continue
        end = window[-1]
        full_dd = drawdowns(frozen.equity[["Strategy"]]).iloc[:, 0]
        skipped_dd = drawdowns(skipped.equity[["Strategy"]]).iloc[:, 0]
        future_macro = skipped.risk_events.loc[
            skipped.risk_events.macro_stop & skipped.risk_events.signal_date.gt(signal), "signal_date"]
        event_rows.append({
            "signal_date": signal, "execution_date": execution, "window_end": end,
            "symbols": " ".join(events.symbol), "also_trailing": " ".join(events.loc[events.trailing_stop, "symbol"]),
            "monthly_collision": signal in frozen.targets.index,
            "SPY adjusted close": snapshot.adjusted.at[signal, BENCHMARK], "SPY SMA200": sma.at[signal],
            "execution prior sector weight (%)": 100 * frozen.pre_trade_weights.loc[execution, list(SECTOR_ETFS)].sum(),
            "execution frozen fee": frozen.fees.at[execution], "execution skip fee": skipped.fees.at[execution],
            "execution frozen turnover": frozen.turnover.at[execution, "Strategy"],
            "execution skip turnover": skipped.turnover.at[execution, "Strategy"],
            "skip window return delta (pp)": 100 * ((1 + skipped.returns.loc[window, "Strategy"]).prod()
                                                     - (1 + frozen.returns.loc[window, "Strategy"]).prod()),
            "skip window max drawdown delta (pp)": 100 * (skipped_dd.loc[window].min() - full_dd.loc[window].min()),
            "skip window fee delta": skipped.fees.loc[window].sum() - frozen.fees.loc[window].sum(),
            "skip window turnover delta": (skipped.turnover.loc[window, "Strategy"]
                                           - frozen.turnover.loc[window, "Strategy"]).sum(),
            "skip terminal equity delta": skipped.equity["Strategy"].iloc[-1] - frozen.equity["Strategy"].iloc[-1],
            "next macro in skip replay": future_macro.min(),
            "policy window equity gap change": daily.loc[window, "equity gap change"].sum(),
            "policy window fee delta": (no_macro.fees - frozen.fees).loc[window].sum(),
            "policy window turnover delta": (no_macro.turnover["Strategy"] - frozen.turnover["Strategy"]).loc[window].sum(),
        })
    return pd.DataFrame(overview), pd.DataFrame(event_rows), daily


def compare_execution(execution) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, pd.DataFrame]]:
    """Compare V1 stock quantities and V2 fractional values on the same signal and action data."""
    cfg = FROZEN_SECTOR_CONFIG
    rows, daily, details = [], {}, {}
    initial = Decimal(100000)
    start = StateMachineBacktester(execution, initial).first_signal
    first_fill = execution.closes.loc[execution.closes.index > start].index[0]
    fractional = run_backtest(execution.signals, cfg, start_date=first_fill)
    daily["fractional equity"] = fractional.equity["Strategy"]
    daily["fractional cash weight"] = fractional.cash / fractional.equity["Strategy"]
    for segment, days in audit_segments(fractional.equity.index).items():
        rows.append({"model": "fractional", "segment": segment,
                     **performance(fractional.returns.loc[days, "Strategy"], fractional.turnover.loc[days, "Strategy"], cfg),
                     "fees (% initial)": 100 * fractional.fees.loc[days].sum(),
                     "mean cash (%)": 100 * daily["fractional cash weight"].loc[days].mean()})
    for capital, gap in ((initial, Decimal("0")), (initial, Decimal(".02")), (Decimal(1000000), Decimal(".02"))):
        for mode in (STRICT, AUCTION):
            model = f"{int(capital)}-{mode}-gap-{gap}"
            result = StateMachineBacktester(execution, capital, mode=mode, gap_cushion=gap).run()
            ledger = result.ledger.astype(float)
            if not ledger.index.equals(fractional.equity.index):
                raise ValueError("Whole-share and fractional evaluations have different sessions")
            nav = ledger.nav / float(capital)
            returns = nav.div(nav.shift(1, fill_value=1)) - 1
            daily[model + " equity"] = nav
            daily[model + " cash weight"] = ledger.cash / ledger.nav
            details[model + "-lifecycle"] = result.lifecycle
            details[model + "-fills"] = result.fills
            for segment, days in audit_segments(ledger.index).items():
                lifecycle = result.lifecycle[result.lifecycle.execution_date.isin(days)]
                rows.append({"model": model, "segment": segment, "capital": int(capital), "gap": float(gap),
                             **performance(returns.loc[days], ledger.turnover.loc[days], cfg),
                             "fees (% initial)": 100 * ledger.fees.loc[days].sum() / float(capital),
                             "mean cash (%)": 100 * (ledger.cash / ledger.nav).loc[days].mean(),
                             "max NAV gap (units)": (nav - fractional.equity["Strategy"]).loc[days].abs().max(),
                             "requested legs": len(lifecycle), "filled legs": lifecycle.filled_shares.ne(0).sum(),
                             "rejected legs": lifecycle.rejected_shares.ne(0).sum(),
                             "clipped legs": lifecycle.clipped_shares.ne(0).sum(),
                             "distributions (% initial)": 100 * ledger.distributions.loc[days].sum() / float(capital),
                             "cash in lieu": ledger.cash_in_lieu.loc[days].sum()})
    return pd.DataFrame(rows), pd.DataFrame(daily), details


def rate_sensitivity(snapshot, run, calibration: pd.DataFrame) -> pd.DataFrame:
    cost = V2_COSTS[0]
    dates = run.momentum.equity.index
    closes = snapshot.adjusted.loc[dates]
    a = as_sleeve(run.momentum)
    b = as_sleeve(next(iter(run.reversion.values())))
    rows = []
    for cash_rate in V2_AUDIT_CASH_RATES:
        books = {name: simulate_sleeves(sleeves, weights, closes, snapshot.calendar, cost, cash_rate=cash_rate)
                 for name, sleeves, weights in (
                     (A, {A: a}, (1.0,)), (B, {B: b}, (1.0,)),
                     *((mix, {A: a, B: b}, (w, 1 - w)) for mix, w in zip(MIXES, V2_ALLOCATIONS)),
                 )}
        matched = calibration[calibration["match"].eq("volatility")]
        for mix, _, fund, weight, *_ in matched.itertuples(index=False, name=None):
            books[f"{mix} risk-matched {fund}"] = control_book(a, closes, snapshot.calendar, cost, fund, weight,
                                                              cash_rate=cash_rate)
        for rf in V2_AUDIT_CASH_RATES:
            for name, book in books.items():
                for segment, days in audit_segments(dates).items():
                    rows.append({"strategy": name, "segment": segment, "cash_rate": cash_rate, "annual_rf": rf,
                                 **evaluate(book.daily.loc[days], run.episodes.get(name, EMPTY_EPISODES), annual_rf=rf)})
    return pd.DataFrame(rows)


def verify_accounting(snapshot, runs: dict) -> pd.DataFrame:
    rows = []
    quarter_entries = after_quarter_end(snapshot.calendar)
    next_session = snapshot.calendar.to_series().shift(-1)
    for cost, run in runs.items():
        for name, rule_book in run.reversion.items():
            orders = rule_book.orders.dropna(subset=["execution_date"])
            assert orders.execution_date.eq(orders.signal_date.map(next_session)).all()
            np.testing.assert_allclose(orders.fee, orders.value * cost, atol=1e-12, rtol=0)
            initial_cash = rule_book.cash.shift(fill_value=1)
            balance_change = orders.assign(signed=np.where(orders.side.eq("sell"), orders.value, -orders.value)
                                           - orders.fee).groupby("execution_date").signed.sum()
            np.testing.assert_allclose(rule_book.cash.sub(initial_cash),
                                       balance_change.reindex(rule_book.cash.index, fill_value=0), atol=1e-12, rtol=0)
            rows.append({"strategy": name, "cost_bps": round(cost * 10000), "orders_or_net_legs": len(orders),
                         "quarters": 0, "verified": True})
        for mix, weight in zip(MIXES, V2_ALLOCATIONS):
            book = run.books[mix]
            fills, daily = book.executions, book.daily
            left, right = book.sleeves[A], book.sleeves[B]
            np.testing.assert_allclose(fills[A] + fills[B], fills.external_value, atol=1e-12, rtol=0)
            np.testing.assert_allclose(fills[A].abs() + fills[B].abs(), fills.gross_value, atol=1e-12, rtol=0)
            np.testing.assert_allclose(fills.external_value.abs() * cost, fills.fee, atol=1e-12, rtol=0)
            fee = fills.groupby("date").fee.sum().reindex(daily.index, fill_value=0)
            np.testing.assert_allclose(fee, daily.fees, atol=1e-12, rtol=0)
            np.testing.assert_allclose(left.equity + right.equity, daily.equity, atol=1e-12, rtol=0)
            np.testing.assert_allclose(left.transfer + right.transfer, 0, atol=1e-12, rtol=0)
            np.testing.assert_allclose(book.exposures.sum(axis=1) + daily.cash_weight, 1, atol=1e-12, rtol=0)
            parts = pd.DataFrame({A: left.contribution, B: right.contribution})
            np.testing.assert_allclose(parts.sum(axis=1), daily["return"], atol=1e-12, rtol=0)
            np.testing.assert_allclose(attribution(parts, daily["return"]).sum(),
                                       [100 * (daily.equity.iloc[-1] - 1), 100], atol=1e-10, rtol=0)
            quarters = daily[daily.capital_rebalance].index
            assert quarters.equals(daily.index[1:].intersection(quarter_entries))
            np.testing.assert_allclose(left.equity.loc[quarters] / daily.equity.loc[quarters], weight, atol=1e-10, rtol=0)
            rows.append({"strategy": mix, "cost_bps": round(cost * 10000), "orders_or_net_legs": len(fills),
                         "quarters": len(quarters), "verified": True})
    return pd.DataFrame(rows)


def audit_prefixes(snapshot, start: pd.Timestamp, full, cutoffs: tuple[str, ...]) -> pd.DataFrame:
    """Check open orders, realized paths and contributor accounts through each prefix."""
    rows = []
    for text in cutoffs:
        end = pd.Timestamp(text)
        short = run_historical(replace(snapshot, adjusted=snapshot.adjusted.loc[:end]), start, V2_COSTS[0])
        for name, book in short.books.items():
            target = full.books[name]
            for actual, expected in ((book.daily, target.daily), (book.exposures, target.exposures),
                                     (book.executions, target.executions)):
                prior = (expected.loc[:end] if expected.index.inferred_type == "datetime64"
                         else expected[expected["date"].le(end)] if "date" in expected else expected)
                pd.testing.assert_frame_equal(actual.reset_index(drop=True), prior.reset_index(drop=True), check_exact=True)
            for sleeve, frame in book.sleeves.items():
                pd.testing.assert_frame_equal(frame, target.sleeves[sleeve].loc[:end], check_exact=True)
        for name, book in short.reversion.items():
            next_orders = full.reversion[name].orders
            prior = next_orders[next_orders.signal_date.le(end)].copy()
            still_pending = prior.execution_date.gt(end)
            prior.loc[still_pending, "execution_date"] = pd.NaT
            prior.loc[still_pending, ["value", "fee"]] = 0.
            pd.testing.assert_frame_equal(book.orders, prior.reset_index(drop=True), check_exact=True)
        rows.append({"through": end, "books": len(short.books), "candidate_order_streams": len(short.reversion),
                     "last_session_month_end": end in short.momentum.targets.index, "identical": True})
    return pd.DataFrame(rows)
