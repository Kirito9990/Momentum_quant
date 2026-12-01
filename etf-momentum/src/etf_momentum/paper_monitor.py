"""Persistent, close-by-close paper books with externally reported fills."""

import copy
import csv
import json
import os
from dataclasses import asdict, replace
from decimal import Decimal
from itertools import chain
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd

from .config import DEFENSIVE_ETF, FROZEN_SECTOR_CONFIG, MonthlyConfig, TRANSACTION_COST
from .execution_data import ExecutionSnapshot
from .exposure_audit import exposure_health
from .state_engine import (
    LIFECYCLE_COLUMNS, Fill, Order, OrderOutcome, PortfolioState, SimulatedBroker, StateMachineBacktester,
    record_outcomes,
)

PORTFOLIOS = ("frozen", "balanced", "equal_sectors", "no_daily_macro")
MAX_MODELED_COST_RATE = Decimal(".01")  # Bound modeled rates, preserve actual platform fees in full.
HIGH_CASH_RATIO = Decimal(".05")


def high_cash_idle_streak(states: list[dict], record: dict, monthly_dates: pd.DatetimeIndex) -> int:
    """Count consecutive high-cash closes after the first eligible signal close."""
    opened = pd.Timestamp(states[0]["date"] if states else record["date"])
    first_signal = monthly_dates.searchsorted(opened)
    if first_signal == len(monthly_dates):
        return 0
    activation = monthly_dates[first_signal].date().isoformat()
    streak = 0
    for row in chain((record,), reversed(states)):
        if row["date"] <= activation or Decimal(row["cash"]) <= Decimal(row["nav"]) * HIGH_CASH_RATIO:
            break
        streak += 1
    return streak


def read_fills(path: Path, date: pd.Timestamp | None = None) -> tuple[Fill, ...]:
    """Read the paper platform's per-fill export in the local input schema."""
    with path.open(newline="", encoding="utf-8-sig") as stream:
        rows = csv.DictReader(stream)
        required = {"ticker", "delta_shares", "price", "fee"}
        if not required.issubset(rows.fieldnames or ()):
            raise ValueError("Fill CSV requires ticker,delta_shares,price,fee")
        fills = []
        for row in rows:
            if date is not None and "execution_date" in row and pd.Timestamp(row["execution_date"]) != date:
                raise ValueError("Fill execution_date does not match the selected session")
            fills.append(Fill(row["ticker"].strip().upper(), int(row["delta_shares"]), Decimal(row["price"]),
                              Decimal(row["fee"])))
        return tuple(fills)


def reconcile_fills(prior, date, orders, fills):
    requested = {o.ticker: o.delta_shares for o in orders}
    executed = {t: 0 for t in requested}
    cash, shares = prior.cash, dict(prior.shares)
    for fill in sorted(fills, key=lambda f: f.delta_shares > 0):
        t, n = fill.ticker, fill.delta_shares
        if (not n or t not in requested or n * requested[t] <= 0
                or abs(executed[t] + n) > abs(requested[t])):
            raise ValueError(f"Fill does not match the pending quantity for {t}")
        if not fill.price.is_finite() or fill.price <= 0 or not fill.fee.is_finite() or fill.fee < 0:
            raise ValueError("Fill must have a positive finite price and a nonnegative finite fee")
        executed[t] += n
        new_shares = shares.get(t, 0) + n
        if new_shares < 0:
            raise ValueError(f"Reported fill creates a short position in {t}")
        if new_shares:
            shares[t] = new_shares
        else:
            shares.pop(t, None)
        cash -= n * fill.price + fill.fee
        if cash < 0:
            raise ValueError("Reported fills overdraw the paper book. Reconcile fees, fills and cash before advancing")
    outcomes = tuple(OrderOutcome(t, qty, qty - executed[t], 0, executed[t],
                                  "unfilled_at_close" if qty != executed[t] else "")
                     for t, qty in requested.items())
    return PortfolioState(date, cash, shares), outcomes


def save_book(path: Path, book: dict) -> None:
    """Replace a complete day atomically after all four portfolios reconcile."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as stream:
            temporary = Path(stream.name)
            json.dump(book, stream, default=str, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _record_attribution(day, *, date, adjusted, monthly_execution, risk_execution,
                        prior, state, fills, costs, exit_events, rotations):
    """Track full attack/defense regime round trips and exit counterfactuals."""
    offense = FROZEN_SECTOR_CONFIG.offensive_tickers
    had_risk = any(prior.shares.get(t, 0) for t in offense)
    has_risk = any(state.shares.get(t, 0) for t in offense)
    if had_risk and not has_risk:
        rotations.append({"exit": day, "exit_cost": str(costs), "defense_cost": "0", "reentry": None})
    elif has_risk and not had_risk and rotations and not rotations[-1]["reentry"]:
        rotation = rotations[-1]
        total = costs + Decimal(rotation["exit_cost"]) + Decimal(rotation["defense_cost"])
        rotation.update(reentry=day, reentry_cost=str(costs), round_trip_cost=str(total))
    elif not had_risk and not has_risk and rotations and rotations[-1]["reentry"] is None:
        rotation = rotations[-1]
        rotation["defense_cost"] = str(Decimal(rotation["defense_cost"]) + costs)

    if risk_execution:
        sold = {t: sum(-f.delta_shares * f.price for f in fills if f.ticker == t and f.delta_shares < 0)
                for t in offense}
        value = sum(sold.values())
        if value:
            basket = {t: str(Decimal(v) / value) for t, v in sold.items() if v}
            exit_events.append({"exit": day, "basket": basket, "exit_cost": str(costs), "comparison_end": None})
    if monthly_execution:
        for event in exit_events:
            if event["exit"] == day:
                continue
            restored = all(state.shares.get(t, 0) > 0 for t in event["basket"])
            if event["comparison_end"] is not None and (not restored or event.get("restored_session")):
                continue
            start = pd.Timestamp(event["exit"])
            bench = float(adjusted.at[date, DEFENSIVE_ETF] / adjusted.at[start, DEFENSIVE_ETF] - 1)
            held = sum(float(w) * (adjusted.at[date, t] / adjusted.at[start, t] - 1)
                       for t, w in event["basket"].items())
            if event["comparison_end"] is None:
                event.update(comparison_end=day, shy_return=bench, original_basket_return=float(held),
                             difference=float(bench - held), industry_exposure_at_comparison=has_risk)
            if restored and not event.get("restored_session"):
                event.update(restored_session=day, difference_until_restored=float(bench - held))


def advance_book(
    snapshot: ExecutionSnapshot, date: pd.Timestamp, book: dict | None, *,
    capital: Decimal | None = None, reported: tuple[Fill, ...] | None = None,
    simulate_frozen: bool = False, gap_cushion: Decimal | None = None,
    settled_cash: Decimal | None = None, dividend_credit: Decimal = Decimal(0),
    dividend_withheld: Decimal = Decimal(0),
) -> dict:
    """Advance all books by exactly one US session. Use only earlier observed costs for modeled fills."""
    day = date.date().isoformat()
    start = book is None
    calendar = snapshot.signals.calendar
    if date not in snapshot.closes.index:
        raise ValueError("The selected session has no completed close in the execution snapshot")
    for value in (settled_cash, dividend_credit, dividend_withheld):
        if value is not None and (not value.is_finite() or value < 0):
            raise ValueError("Platform cash, dividends and withholding must be finite and nonnegative")
    if start and (dividend_credit or dividend_withheld):
        raise ValueError("Open the book before confirming dividend payments")
    if reported is not None and simulate_frozen:
        raise ValueError("Choose either reported or simulated frozen fills")
    if start:
        if capital is None or not capital.is_finite() or capital <= 0:
            raise ValueError("Initializing the book requires positive --capital")
        if reported:
            raise ValueError("Start from cash before reporting fills")
        cushion = gap_cushion if gap_cushion is not None else Decimal(0)
        book = {"version": 1, "gap_cushion": str(cushion), "last_session": None, "portfolios": {},
                "observed": {"notional": "0", "commission": "0", "slippage": "0"}}
    else:
        if book.get("version") != 1:
            raise ValueError("Unsupported paper book version")
        if capital is not None:
            raise ValueError("Capital may only be supplied when opening a book")
        cushion = Decimal(book["gap_cushion"])
        if gap_cushion is not None and gap_cushion != cushion:
            raise ValueError("Use the gap cushion recorded at initialization")
        last = pd.Timestamp(book["last_session"])
        loc = calendar.get_indexer([date])[0]
        if loc <= 0 or calendar[loc - 1] != last:
            raise ValueError("Advance exactly one trading session. The book already records earlier dates")
        book = copy.deepcopy(book)
        if book["portfolios"]["frozen"]["pending"] and reported is None and not simulate_frozen:
            raise ValueError("Supply the frozen fills, --no-fills or --simulate for the pending orders")

    model = {k: Decimal(v) for k, v in book["observed"].items()}
    raw_fee = Decimal(str(TRANSACTION_COST))
    raw_slippage = Decimal(0)
    if model["notional"] > 0:
        raw_fee = model["commission"] / model["notional"]
        raw_slippage = model["slippage"] / model["notional"]
    fee = min(MAX_MODELED_COST_RATE, max(Decimal(0), raw_fee))
    slippage = min(MAX_MODELED_COST_RATE, max(Decimal(0), raw_slippage))
    frozen = FROZEN_SECTOR_CONFIG
    adjusted = snapshot.signals.adjusted
    observed = model.copy()
    for name in PORTFOLIOS:
        config = frozen
        if name == "balanced":
            config = MonthlyConfig()
        elif name == "no_daily_macro":
            config = replace(frozen, daily_macro_stop=False)
        engine = StateMachineBacktester(snapshot, capital if start else Decimal(1), config=config,
                                         portfolio=name, gap_cushion=cushion)
        if date < engine.first_signal:
            raise ValueError("The selected session precedes strategy warm-up")
        prices = engine.prices_at(date)
        is_frozen = name == "frozen"
        receivable = Decimal(0)
        dividend_adjustment = Decimal(0)
        if start:
            item = {"states": [], "orders": [], "fills": [], "order_lifecycle": [], "round_trips": [], "daily_exits": []}
            book["portfolios"][name] = item
            state = PortfolioState(date, capital, {})
            prior = state
            fill_source = "initial_cash"
            income = cash_in_lieu = costs = Decimal(0)
            performed, original, kind = (), (), "none"
            returns = {}
        else:
            item = book["portfolios"][name]
            engine.state = PortfolioState(last, Decimal(item["cash"]), item["shares"])
            engine.holding_indices = {t: Decimal(v) for t, v in item["holding_indices"].items()}
            engine.holding_peaks = {t: Decimal(v) for t, v in item["holding_peaks"].items()}
            original = tuple(Order(**o) for o in item["pending"])
            kind = item["pending_kind"]
            prior, orders, income, cash_in_lieu = engine._apply_actions(date, prices, original)
            if is_frozen:
                receivable = Decimal(item.get("pending_distributions", "0")) + income
                paid = dividend_credit + dividend_withheld
                dividend_adjustment = max(Decimal(0), paid - receivable)
                receivable = max(Decimal(0), receivable - paid)
                prior = PortfolioState(prior.date, prior.cash - income + dividend_credit, prior.shares)
            if name == "frozen" and not simulate_frozen:
                performed = reported or ()
                state, outcomes = reconcile_fills(prior, date, orders, performed)
                fill_source = "platform_reported" if reported is not None else "no_orders"
            else:
                broker = SimulatedBroker(calendar, transaction_cost=fee, cash_buffer=config.cash_buffer)
                state, performed, outcomes = broker.execute_audited(prior, last, date, prices, orders,
                                                                   slippage=slippage)
                fill_source = "modeled"
            for row in record_outcomes(last, date, original, outcomes):
                lifecycle = dict(zip(LIFECYCLE_COLUMNS, (last.date().isoformat(), day, *row[2:])))
                # A fill-only export cannot distinguish cancel, reject and other unfilled outcomes.
                lifecycle["unfilled_shares"] = 0
                if lifecycle["reason"] == "unfilled_at_close":
                    lifecycle["unfilled_shares"] = lifecycle["rejected_shares"]
                    lifecycle["rejected_shares"] = 0
                item["order_lifecycle"].append(lifecycle)
            costs = Decimal(0)
            # The original signal close is stored with the order, independent of later vendor revisions.
            for fill in performed:
                t, n = fill.ticker, fill.delta_shares
                signal_close = Decimal(item["signal_prices"][t]) / Decimal(str(snapshot.splits.at[date, t]))
                close_cost = n * (fill.price - prices[t])
                costs += close_cost + fill.fee
                if fill_source == "platform_reported":
                    observed["notional"] += abs(n) * prices[t]
                    observed["commission"] += fill.fee
                    observed["slippage"] += close_cost
                item["fills"].append(dict(asdict(fill), session=day, signal_session=last.date().isoformat(),
                                          source=fill_source, signal_close=Decimal(item["signal_prices"][t]),
                                          split_adjusted_signal_close=signal_close, execution_close=prices[t],
                                          slippage_vs_signal=n * (fill.price - signal_close),
                                          slippage_vs_execution_close=close_cost))
            for t in set(engine.holding_indices) - set(prior.shares):
                engine.holding_indices.pop(t)
                engine.holding_peaks.pop(t)
            returns = {t: Decimal(str(adjusted.at[date, t])) / Decimal(str(adjusted.at[last, t]))
                       for t in engine.holding_indices}
        engine.state = state
        buy_limit = settled_cash if is_frozen else None
        orders = engine.generate_signals(date, prices, holding_returns=returns, buying_cash_limit=buy_limit,
                                         receivable=receivable)
        cash_warnings = []
        if is_frozen:
            if dividend_adjustment:
                cash_warnings.append(
                    f"平台确认分红总额超出预提 ${dividend_adjustment:,.2f}，已记为分红调整。"
                )
            if buy_limit is not None and abs(buy_limit - state.cash) > Decimal(".01"):
                cash_warnings.append("平台已结算现金与账面现金有差额，买单按已确认现金上限规划。")
            if buy_limit is not None and engine.signal_kind != "none":
                cash_warnings.append("买单预算已用平台已结算美元现金封顶，未把预计卖款算进平台上限。")
            if buy_limit is None and not simulate_frozen and any(o.delta_shares > 0 for o in orders):
                cash_warnings.append("未提供平台已结算美元现金，买单是估算。提交前核对平台可用资金及卖款结算。")
        _record_attribution(day, date=date, adjusted=adjusted,
                            monthly_execution=not start and last in engine.monthly_dates,
                            risk_execution=kind == "risk_exit", prior=prior, state=state, fills=performed,
                            costs=costs, exit_events=item["daily_exits"], rotations=item["round_trips"])
        position_value = state.nav(prices) - state.cash
        nav = position_value + state.cash + receivable
        record = {"date": day, "signal_kind": engine.signal_kind, "cash": str(state.cash), "shares": dict(state.shares),
                  "nav": str(nav), "position_value": str(position_value), "invested_ratio": str(position_value / nav),
                  "cash_only_session": position_value == 0, "distributions": str(income),
                  "pending_distributions": str(receivable), "dividend_credit": str(dividend_credit if is_frozen else 0),
                  "dividend_withheld": str(dividend_withheld if is_frozen else 0),
                  "dividend_adjustment": str(dividend_adjustment),
                  "platform_settled_cash": None if buy_limit is None else str(buy_limit),
                  "settled_cash_difference": None if buy_limit is None else str(buy_limit - state.cash),
                  "cash_in_lieu": str(cash_in_lieu),
                  "holding_indices": {t: str(v) for t, v in engine.holding_indices.items()},
                  "holding_peaks": {t: str(v) for t, v in engine.holding_peaks.items()},
                  "fill_source": fill_source, "modeled_fee_rate": str(fee), "modeled_slippage_rate": str(slippage),
                  "raw_modeled_fee_rate": str(raw_fee), "raw_modeled_slippage_rate": str(raw_slippage)}
        if is_frozen:
            plan = engine.share_plan
            record.update(
                unconstrained_buy_notional=str(plan.unconstrained_buy_notional if plan else 0),
                cash_limit_suppressed_usd=str(plan.cash_limit_suppressed_usd if plan else 0),
                high_cash_idle_days=high_cash_idle_streak(item["states"], record, engine.indicators.signal_dates),
            )
        item["states"].append(record)
        item["exposure_health"] = exposure_health(
            (Decimal(row["position_value"]), Decimal(row["nav"]))
            if "position_value" in row else (Decimal(row["nav"]) - Decimal(row["cash"]), Decimal(row["nav"]))
            for row in item["states"]
        )
        item.update({k: record[k] for k in ("cash", "shares", "holding_indices", "holding_peaks", "pending_distributions")})
        item["orders"].extend(dict(asdict(order), signal_session=day, signal_close=str(prices[order.ticker]),
                                   reason=engine.signal_kind) for order in orders)
        item.update(pending=[asdict(order) for order in orders], pending_kind=engine.signal_kind,
                    pending_execution_session=engine.broker.next_close.get(date).date().isoformat(),
                    cash_warnings=cash_warnings,
                    risk_reasons={t: list(reasons) for t, reasons in engine.risk_reasons.items()},
                    signal_prices={o.ticker: str(prices[o.ticker]) for o in orders})
    book["last_session"] = day
    book["observed"] = {k: str(v) for k, v in observed.items()}
    return book
