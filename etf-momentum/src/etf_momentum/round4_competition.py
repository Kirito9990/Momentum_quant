"""Paired, close-to-close competition research using a local manual cash book."""

from dataclasses import dataclass, replace
from decimal import Decimal
import json
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from .backtest_engine import run_backtest
from .config import FROZEN_SECTOR_CONFIG
from .execution_data import ExecutionSnapshot
from .state_engine import STRICT, PortfolioState, SimulatedBroker
from .v3_config import B, CANDIDATES, COMMON
from .v3_momentum import build_signals, prepare
from .v3_study import NO_MACRO, V1
from .whole_share_orders import Order

MODELS = (V1, NO_MACRO, B.name, "SPY_SHY")
OPEN = pd.Timestamp("2026-10-26 00:00", tz="Asia/Hong_Kong")
DEADLINE = pd.Timestamp("2027-01-27 06:00", tz="Asia/Hong_Kong")
OBS_COLUMNS = ("date", "nav", "holding_rate", "turnover", "had_trade")
FRICTIONS = ((5, 1), (15, 1), (5, 2))
BUFFER = {V1: .05, NO_MACRO: .05, B.name: .02, "SPY_SHY": .02}
GAP = Decimal(".02")
RESERVE = Decimal(".005")
SEED = 20261209


@dataclass(frozen=True)
class ManualBook:
    history: pd.DataFrame
    opening_nav: float
    last_actual_nav: float
    settled_cash: Decimal
    settlements: tuple[tuple[pd.Timestamp, Decimal], ...]
    holdings: dict[str, int]
    marks: dict[str, Decimal]
    incumbent: str
    label: str


@dataclass(frozen=True)
class Intent:
    weights: dict[str, float] | None = None
    exits: tuple[str, ...] = ()


def sessions() -> pd.DatetimeIndex:
    exchange = xcals.get_calendar("XNYS", start="2026-10-20", end="2027-02-03")
    close = exchange.schedule["close"]
    return pd.DatetimeIndex(close.index[(close >= OPEN) & (close <= DEADLINE)])


def parse_book(history: pd.DataFrame, current: dict, marks: pd.Series, sample: bool = False) -> ManualBook:
    if not set(OBS_COLUMNS).issubset(history.columns) or history.empty:
        raise ValueError("CSV requires date, nav, holding_rate, turnover and had_trade")
    data = history.loc[:, OBS_COLUMNS].copy()
    data["date"] = pd.to_datetime(data["date"], format="%Y-%m-%d", errors="raise")
    asof = pd.Timestamp(current["as_of"])
    expected = sessions()[sessions() <= asof]
    if (asof not in sessions() or not data.date.is_unique or not data.date.is_monotonic_increasing
            or not pd.DatetimeIndex(data.date).equals(expected) or expected[-1] != asof):
        raise ValueError("Daily observations must cover the full contest close sequence through as_of")
    for column in ("nav", "holding_rate", "turnover", "had_trade"):
        data[column] = pd.to_numeric(data[column], errors="raise")
        if np.isinf(data[column].to_numpy(dtype=float)).any():
            raise ValueError("Infinite manual values")
    if (not data.nav.gt(0).all() or not data.holding_rate.dropna().between(0, 1).all()
            or not data.turnover.dropna().ge(0).all() or not data.had_trade.dropna().isin([0, 1]).all()):
        raise ValueError("Invalid NAV, proportions or trade activity flags")
    contradiction = data.had_trade.eq(0) & data.turnover.gt(0)
    if contradiction.any():
        raise ValueError("Turnover is positive on an asserted no-trade session")
    if current["incumbent"] not in MODELS or current["nav_series_basis"] not in ("no_external_flows", "cashflow_neutral"):
        raise ValueError("Identify the incumbent model and a cashflow-neutral daily NAV basis")
    actual = Decimal(str(current["last_actual_nav"]))
    cash = Decimal(str(current["settled_cash"]))
    opening = float(current["opening_nav"])
    if not (np.isfinite(opening) and opening > 0 and actual.is_finite() and actual > 0 and cash.is_finite() and cash >= 0):
        raise ValueError("Invalid opening NAV, actual NAV or settled cash")
    holdings, closes = {}, {name: Decimal(str(price)) for name, price in marks.items()}
    for item in current["holdings"]:
        ticker, shares, price = item["ticker"], item["shares"], Decimal(str(item["close_usd"]))
        if ticker in holdings or ticker not in closes or type(shares) is not int or shares <= 0 or not price.is_finite() or price <= 0:
            raise ValueError("Only unique long whole-share tickers covered by the public snapshots are supported")
        holdings[ticker], closes[ticker] = shares, price
    settlements = tuple((pd.Timestamp(row["settles_on"]), Decimal(str(row["usd"]))) for row in current["settlements"])
    if any(pd.isna(due) or due <= asof or not value.is_finite() for due, value in settlements):
        raise ValueError("Cash settlements require finite values and dates after the snapshot")
    if cash + sum(min(value, Decimal(0)) for _, value in settlements) < 0:
        raise ValueError("Settled cash cannot cover the recorded pending debits under the research no-borrowing constraint")
    reported = cash + sum(closes[ticker] * shares for ticker, shares in holdings.items()) + sum(v for _, v in settlements)
    tolerance = max(Decimal(".05"), actual * Decimal(".0002"))
    if abs(reported - actual) > tolerance:
        raise ValueError("Current holdings, pending cash and settled cash fail the 2 bps NAV reconciliation")
    if current["nav_series_basis"] == "no_external_flows" and abs(Decimal(str(data.nav.iloc[-1])) - actual) > tolerance:
        raise ValueError("Unadjusted latest NAV and virtual cash book have a reconciliation difference")
    return ManualBook(data.set_index("date"), opening, float(actual), cash, settlements, holdings, closes,
                      current["incumbent"], "synthetic_example" if sample else "user_manual")


def load_manual(folder: Path, marks: pd.Series) -> ManualBook:
    return parse_book(pd.read_csv(folder / "daily.csv"), json.loads((folder / "snapshot.json").read_text(encoding="utf-8-sig")),
                      marks)


def hold_gate(hold: float | None, turnover: float | None, empty: int | None) -> str:
    if (turnover is not None and turnover >= 1) or (hold is not None and empty is not None and hold >= .5 and empty <= 10):
        return "passes_numeric_proxy"
    if hold is None or turnover is None or empty is None:
        return "unknown_inputs"
    return "fails_numeric_proxy"


def numeric_participation(history: pd.DataFrame) -> dict:
    hold = float(history.holding_rate.mean()) if history.holding_rate.notna().all() else None
    turnover = float(history.turnover.mean()) if history.turnover.notna().all() else None
    zero = history.holding_rate.eq(0)
    activity = history.had_trade.mask(history.had_trade.isna() & history.turnover.gt(0), 1.)
    empty = int((zero & activity.eq(0)).sum()) if hold is not None and not (zero & activity.isna()).any() else None
    return {"observed_holding_rate": hold, "observed_turnover": turnover, "observed_empty_sessions": empty,
            "observed_threshold_proxy": hold_gate(hold, turnover, empty),
            "official_qualification": "unknown", "official_SHY_coverage": "unknown"}


def prices_and_targets(cross: ExecutionSnapshot, sector: ExecutionSnapshot):
    prices = sector.signals.adjusted.join(cross.signals.adjusted.drop(columns=sector.signals.adjusted.columns,
                                                                    errors="ignore"), how="inner")
    marks = sector.closes.iloc[-1].combine_first(cross.closes.iloc[-1]).reindex(prices.columns)
    plans = {}
    for name, macro in ((V1, True), (NO_MACRO, False)):
        model = run_backtest(sector.signals, replace(FROZEN_SECTOR_CONFIG, daily_macro_stop=macro), start_date=COMMON)
        intents = {date: Intent({k: float(v) * .995 for k, v in row.items() if v > 0})
                   for date, row in model.targets.iterrows()}
        for date, events in model.risk_events.groupby("signal_date"):
            intents[date] = Intent(exits=tuple(events.symbol))
        plans[name] = intents
    inputs = prepare(cross.signals.adjusted, cross.signals.calendar)
    for model in (B, next(c for c in CANDIDATES if c.name == "SPY_SHY")):
        target = build_signals(inputs, model).targets
        plans[model.name] = {date: Intent({k: float(v) for k, v in row.items() if v > 0}) for date, row in target.iterrows()}
    return prices, marks, plans


def latest_intents(plans: dict, asof: pd.Timestamp, incumbent: str) -> dict:
    result = {incumbent: None}
    for model, dated in plans.items():
        if model != incumbent:
            signal = max(date for date, intent in dated.items() if date <= asof and intent.weights is not None)
            result[model] = dated[signal].weights
    return result


def sample_indices(count: int, horizon: int):
    if count < horizon:
        raise ValueError("Insufficient aligned history for full competition horizon")
    for start in range(0, count - horizon + 1, 5):
        yield "historical", 0, start, np.arange(start, start + horizon)
    rng = np.random.default_rng(SEED)
    for block in (5, 10, 20):
        width = min(block, horizon)
        for index in range(150):
            bands = rng.integers(0, count - width + 1, size=(horizon + width - 1) // width)
            yield "blocks", block, index, (bands[:, None] + np.arange(width)).ravel()[:horizon]


def fixed_orders(holdings: dict, prices: dict, target: dict, nav: Decimal, budget: Decimal, fee: Decimal,
                 buffer: float, *, force: bool = False) -> tuple[tuple[Order, ...], bool]:
    """Fix shares using the preceding close; buys draw only on the provided settlement budget."""
    sells, buys = [], []
    for ticker in sorted(set(target) | set(holdings)):
        value = prices[ticker] * holdings.get(ticker, 0)
        weight = Decimal(str(target.get(ticker, 0.)))
        diff = weight - value / nav
        if not (force or abs(diff) > Decimal(str(buffer)) + Decimal("1e-12")):
            continue
        shares = int(nav * weight // prices[ticker]) - holdings.get(ticker, 0)
        if shares < 0:
            sells.append(Order(ticker, shares))
        if shares > 0:
            buys.append(Order(ticker, shares))
    need = sum((order.delta_shares * prices[order.ticker] for order in buys), Decimal(0)) * (1 + fee) * (1 + GAP)
    usable = max(Decimal(0), budget - nav * RESERVE)
    scale = min(Decimal(1), usable / need) if need else Decimal(1)
    amount = (Order(order.ticker, int(order.delta_shares * scale)) for order in buys if int(order.delta_shares * scale))
    return tuple([*sells, *amount]), scale < 1


def _risk_weights(exits, holdings, marks, nav):
    stopped = set(exits).intersection(holdings)
    if not stopped:
        return None
    values = {symbol: float(quantity * marks[symbol] / nav) for symbol, quantity in holdings.items()
              if symbol not in stopped}
    values["SHY"] = values.get("SHY", 0.) + sum(float(holdings[stock] * marks[stock] / nav) for stock in stopped)
    return values


def scenario(book: ManualBook, remaining: pd.DatetimeIndex, calendar: pd.DatetimeIndex,
             returns: np.ndarray, symbols: list[str], instructions: list[Intent | None],
             opening_target: dict | None, model: str, fee_bps: int, lag: int) -> dict:
    """Historical event replay. No order details are serialized."""
    broker = SimulatedBroker(calendar, transaction_cost=fee_bps / 10000, mode=STRICT)
    holdings, cash = book.holdings.copy(), book.settled_cash
    mark = np.array([float(book.marks[ticker]) for ticker in symbols])
    places = {ticker: i for i, ticker in enumerate(symbols)}
    pending = list(book.settlements)
    target = opening_target
    target_is_switch = target is not None
    costs = switch_cost = Decimal(0)
    nav_history, exposed, excluding, turnover, empty_in, empty_ex = [], [], [], [], [], []
    rejects = cash_days = 0
    for i, day in enumerate(remaining):
        prior_day = calendar[calendar.get_loc(day) - 1]
        # Size to money available at that execution close, excluding today's prospective sale proceeds.
        pending_before = sum((value for _, value in pending), Decimal(0))
        cash += sum((value for due, value in pending if due <= day), Decimal(0))
        pending = [(due, value) for due, value in pending if due > day]
        positive_reserve = -sum((min(Decimal(0), value) for _, value in pending), Decimal(0))
        order_prices = {name: Decimal(str(mark[places[name]])) for name in holdings}
        nav = cash + sum((value for _, value in pending), Decimal(0)) + sum((q * order_prices[t] for t, q in holdings.items()), Decimal(0))
        other = instructions[i]
        if other is not None and (target is None or not target_is_switch):
            proposed = _risk_weights(other.exits, holdings, order_prices, nav) if other.exits else other.weights
            if proposed is not None:
                target, target_is_switch = proposed, False
        old_rebalance = target is not None
        orders, limited = (), False
        if old_rebalance:
            order_prices.update({name: Decimal(str(mark[places[name]])) for name in target})
            orders, limited = fixed_orders(holdings, order_prices, target, nav, cash - positive_reserve,
                                           broker.rate, BUFFER[model], force=target_is_switch or bool(other and other.exits))
        mark *= returns[i]
        execution = {name: Decimal(str(mark[places[name]])) for name in set(holdings) | {order.ticker for order in orders}}
        equity_before = cash + sum((value for _, value in pending), Decimal(0)) + sum((q * execution[t] for t, q in holdings.items()), Decimal(0))
        sell = tuple(order for order in orders if order.delta_shares < 0)
        buy = tuple(order for order in orders if order.delta_shares > 0)
        initial = PortfolioState(prior_day, cash, holdings)
        if sell:
            sold, sale_fills, _ = broker.execute_audited(initial, prior_day, day, execution, sell)
            proceeds = sold.cash - cash
            if proceeds:
                pending.append((calendar[calendar.get_loc(day) + lag], proceeds))
            holdings = dict(sold.shares)
        else:
            sale_fills = ()
        if buy:
            initial = PortfolioState(prior_day, cash - positive_reserve, holdings)
            bought, buy_fills, outcomes = broker.execute_audited(initial, prior_day, day, execution, buy)
            rejects += sum(bool(outcome.rejected_shares) for outcome in outcomes)
            cash, holdings = bought.cash + positive_reserve, dict(bought.shares)
        else:
            buy_fills = ()
        fills = (*sale_fills, *buy_fills)
        fees = sum((fill.fee for fill in fills), Decimal(0))
        traded = sum((abs(fill.delta_shares) * fill.price for fill in fills), Decimal(0))
        if target_is_switch:
            switch_cost += fees
        costs += fees
        cash_days += int(limited)
        marked = sum((q * execution[t] for t, q in holdings.items()), Decimal(0))
        total = cash + sum((value for _, value in pending), Decimal(0)) + marked
        if total <= 0 or cash < 0:
            raise ValueError("Unfunded virtual ledger")
        shy = execution.get("SHY", Decimal(0)) * holdings.get("SHY", 0)
        nav_history.append(float(total))
        exposed.append(float(marked / total))
        excluding.append(float((marked - shy) / total))
        turnover.append(float(traded / equity_before))
        empty_in.append((marked == 0) and not fills)
        empty_ex.append((marked - shy == 0) and not any(fill.ticker != "SHY" for fill in fills))
        # Allow deferred execution after a sale or a recorded incoming settlement, with sizing refreshed before its fill.
        waiting = any(value > 0 for _, value in pending)
        if not old_rebalance or not limited or (not waiting and pending_before <= 0):
            target, target_is_switch = None, False

    known = book.history.nav.to_numpy()
    future = np.asarray(nav_history) * known[-1] / book.last_actual_nav
    equity = np.r_[book.opening_nav, known, future]
    daily = equity[1:] / equity[:-1] - 1
    volatility = daily.std(ddof=1)
    weeks = pd.DatetimeIndex(book.history.index.append(remaining)).to_period("W-FRI")
    positive = (1 + pd.Series(daily)).groupby(weeks).prod().gt(1).mean()
    known_turnover = book.history.turnover
    turnover_metric = (known_turnover.sum() + sum(turnover)) / len(daily) if known_turnover.notna().all() else np.nan
    return {"full_return": equity[-1] / equity[0] - 1, "remaining_return": future[-1] / known[-1] - 1,
            "sharpe": (daily.mean() - .02 / 252) * np.sqrt(252) / volatility if volatility > 0 else np.nan,
            "max_drawdown": (equity / np.maximum.accumulate(equity) - 1).min(), "annual_vol": volatility * np.sqrt(252),
            "positive_weeks": positive, "future_holding_incl_SHY": np.mean(exposed),
            "future_holding_excl_SHY": np.mean(excluding), "future_empty_incl_SHY": sum(empty_in),
            "future_empty_excl_SHY": sum(empty_ex), "full_turnover_if_known": turnover_metric,
            "future_cash_constraint_days": cash_days, "future_rejected_integer_legs": rejects,
            "total_fee_fraction": float(costs) / book.last_actual_nav,
            "one_off_switch_fee_fraction": float(switch_cost) / book.last_actual_nav}


def summarize(scenarios: pd.DataFrame, incumbent: str) -> pd.DataFrame:
    keys = ["family", "block", "analogue", "fee_bps", "settlement_sessions"]
    reference = scenarios.loc[scenarios.model.eq(incumbent)].set_index(keys)
    pairs = scenarios.join(reference[["full_return", "sharpe", "max_drawdown", "positive_weeks"]].add_prefix("incumbent_"),
                          on=keys, validate="many_to_one")
    if pairs.incumbent_full_return.isna().any():
        raise ValueError("An incumbent scenario has no aligned counterpart")
    rows = []
    for names, frame in pairs.groupby(["family", "block", "fee_bps", "settlement_sessions", "model"], sort=False):
        metrics = dict(zip(["family", "block", "fee_bps", "settlement_sessions", "model"], names))
        metrics["paired_samples"] = len(frame)
        for field in ("full_return", "remaining_return", "sharpe", "max_drawdown", "annual_vol", "positive_weeks"):
            p05, median, p95 = frame[field].quantile([.05, .50, .95])
            metrics.update({f"{field}_p05": p05, f"{field}_median": median, f"{field}_p95": p95})
        for field in ("full_return", "sharpe", "max_drawdown", "positive_weeks"):
            difference = (frame[field] - frame["incumbent_" + field]).dropna()
            metrics[f"{field}_win_rate"] = difference.gt(1e-12).mean()
            metrics[f"{field}_tie_rate"] = difference.abs().le(1e-12).mean()
        cutoff = frame.remaining_return.quantile(.05)
        metrics["remaining_lower_tail_mean"] = frame.loc[frame.remaining_return <= cutoff, "remaining_return"].mean()
        available = frame.conditional_numeric_proxy.ne("unknown_inputs")
        metrics["conditional_numeric_pass_rate"] = (frame.loc[available, "conditional_numeric_proxy"]
                                                     .eq("passes_numeric_proxy").mean())
        metrics["official_qualification"] = "unknown"
        for field in ("one_off_switch_fee_fraction", "total_fee_fraction", "future_holding_incl_SHY",
                      "future_holding_excl_SHY", "future_cash_constraint_days", "future_rejected_integer_legs"):
            metrics[f"{field}_median"] = frame[field].median()
        rows.append(metrics)
    return pd.DataFrame(rows)


def demo_book(dates, marks: pd.Series):
    """Fabricated account path and holdings, deliberately independent of any competition account."""
    settled = 4000.
    holdings = {ticker: int(25000 / marks[ticker]) for ticker in ("XLP", "XLV", "XLE")}
    holds = sum(shares * marks[ticker] for ticker, shares in holdings.items())
    actual = holds + settled
    indices = np.arange(len(dates))
    shape = np.exp(.0004 * indices + .012 * np.sin(indices / 4))
    data = pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "nav": actual * shape / shape[-1],
                         "holding_rate": .95, "turnover": np.where(indices % 10 == 0, .30, 0),
                         "had_trade": (indices % 10 == 0).astype(int)})
    setup = {"as_of": dates[-1].date().isoformat(), "last_actual_nav": actual, "opening_nav": float(data.nav.iloc[0] / 1.001),
             "incumbent": V1, "nav_series_basis": "no_external_flows", "settled_cash": settled,
             "holdings": [{"ticker": ticker, "shares": shares, "close_usd": float(marks[ticker])}
                          for ticker, shares in holdings.items()], "settlements": []}
    return parse_book(data, setup, marks, sample=True), data, setup


def competition_study(history_cross, history_sector, current_cross, current_sector, manual: Path | None, output: Path):
    historic, _, plans = prices_and_targets(history_cross, history_sector)
    public, nominal, now = prices_and_targets(current_cross, current_sector)
    asof = public.index[-1]
    if nominal.isna().any() or not (nominal > 0).all() or not historic.columns.equals(public.columns):
        raise ValueError("Public marks require the same complete common asset universe")
    if (history_cross.closes.index[-1] != history_sector.closes.index[-1]
            or current_cross.closes.index[-1] != current_sector.closes.index[-1]
            or historic.index[-1] > asof):
        raise ValueError("Align both snapshot pairs, and keep historical analogs no later than the current statement close")
    contest = sessions()
    remaining = contest[contest > asof]
    if asof not in contest or remaining.empty:
        raise ValueError("As-of must be a completed contest session with remaining play")
    if manual is None:
        book, data, setup = demo_book(contest[contest <= asof], nominal)
        examples = output / "synthetic_input"
        examples.mkdir(exist_ok=True)
        data.to_csv(examples / "daily.csv", index=False)
        (examples / "snapshot.json").write_text(json.dumps(setup, indent=2) + "\n", encoding="utf-8")
    else:
        book = load_manual(manual, nominal)
        if book.history.index[-1] != asof:
            raise ValueError("Manual snapshot as-of and both public snapshots must agree")
    known = numeric_participation(book.history)
    market = historic.div(historic.shift()).loc[COMMON:]
    values = market.to_numpy()
    if not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError("Missing or nonpositive aligned historical marks")
    symbols = list(market.columns)
    event_dates = historic.index.to_series().shift(1).loc[market.index]
    intents = {model: [dated.get(date) for date in event_dates] for model, dated in plans.items()}
    opening = latest_intents(now, asof, book.incumbent)
    xc = xcals.get_calendar("XNYS", start="2026-10-20", end="2027-02-03")
    calendar = xc.sessions
    rows = []
    for fee, lag in FRICTIONS:
        for family, block, analogue, choice in sample_indices(len(market), len(remaining)):
            marks = values[choice]
            for name in MODELS:
                decisions = [None, *(intents[name][i] for i in choice[1:])]
                row = scenario(book, remaining, calendar, marks, symbols, decisions, opening[name], name, fee, lag)
                # Existing aggregate holding percentage does not identify the historical SHY portion.
                # Only the reported-security treatment can extend the supplied observed metrics.
                holding = known["observed_holding_rate"]
                empty = known["observed_empty_sessions"]
                full_holding = ((holding * len(book.history) + row["future_holding_incl_SHY"] * len(remaining))
                                / len(contest)) if holding is not None else None
                full_empty = empty + row["future_empty_incl_SHY"] if empty is not None else None
                full_turnover = row["full_turnover_if_known"]
                rows.append({"sample": book.label, "model": name, "family": family, "block": block, "analogue": analogue,
                             "fee_bps": fee, "settlement_sessions": lag, "analogue_start": market.index[choice[0]],
                             "analogue_end": market.index[choice[-1]], "full_holding_incl_SHY_if_known": full_holding,
                             "full_empty_incl_SHY_if_known": full_empty,
                             "conditional_numeric_proxy": hold_gate(full_holding, full_turnover if np.isfinite(full_turnover) else None,
                                                                    full_empty),
                             **row})
        print(f"Competition scenarios completed up to {fee} bps / settlement {lag}", flush=True)
    detail = pd.DataFrame(rows)
    summary = summarize(detail, book.incumbent)
    detail.to_csv(output / "scenarios.csv", index=False)
    summary.to_csv(output / "summary.csv", index=False)
    (output / "context.json").write_text(json.dumps({
        "sample": book.label, "incumbent": book.incumbent, "official_end_hong_kong": DEADLINE.isoformat(),
        "first_us_close": contest[0].date().isoformat(), "last_us_close": contest[-1].date().isoformat(),
        "observed_through_us_close": asof.date().isoformat(), "observed_sessions": len(book.history),
        "remaining_us_sessions": [day.date().isoformat() for day in remaining],
        "historical_first_session": market.index[0].date().isoformat(), "historical_last_session": market.index[-1].date().isoformat(),
        **known,
    }, indent=2, allow_nan=False) + "\n", encoding="utf-8")
