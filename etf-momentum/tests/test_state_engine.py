"""Hand-checked whole-share fills, order timing and holding-period stops."""

from dataclasses import replace
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from etf_momentum.config import SECTOR_COMPARISON_ETFS, SECTOR_DATA_START_DATE
from etf_momentum.data_loader import trading_calendar
from etf_momentum.execution_data import FIELDS, prepare_execution_snapshot
from etf_momentum.state_engine import AUCTION, Order, PortfolioState, SimulatedBroker, StateMachineBacktester


def test_gap_up_scales_all_buy_legs_after_sells_fees_and_reserve():
    friday, monday = dates = pd.DatetimeIndex(["2020-02-07", "2020-02-10"])
    broker = SimulatedBroker(dates, mode=AUCTION)
    old = PortfolioState(friday, Decimal("10"), {"XLK": 10})
    orders = (Order("XLV", 10), Order("XLF", 10), Order("XLK", -10))
    closes = {"XLK": Decimal("100"), "XLV": Decimal("120"), "XLF": Decimal("100")}

    state, fills = broker.execute(old, friday, monday, closes, orders)

    # Sale raises cash to 1009.50. With 5.04750 reserved, a 2201.10 buy basket
    # is scaled to about 45.63%; both 10-share legs floor to 4.
    assert [(fill.ticker, fill.delta_shares) for fill in fills] == [("XLK", -10), ("XLV", 4), ("XLF", 4)]
    assert dict(state.shares) == {"XLV": 4, "XLF": 4}
    assert state.cash == Decimal("129.06")
    assert state.cash >= Decimal("5.04750")
    assert state.nav(closes) == old.nav(closes) - sum(fill.fee for fill in fills)
    assert old.shares == {"XLK": 10}
    with pytest.raises(ValueError, match="next trading close"):
        broker.execute(old, friday, friday, closes, orders)
    with pytest.raises(ValueError, match="exceeds held shares"):
        broker.execute(old, friday, monday, closes, (Order("XLK", -11),))


@pytest.fixture
def market_frame():
    calendar = trading_calendar(pd.Timestamp("2019-07-09"), SECTOR_DATA_START_DATE)
    dates = calendar[calendar <= "2019-07-09"]
    frame = pd.DataFrame(0.0, index=dates, columns=pd.MultiIndex.from_product([FIELDS, SECTOR_COMPARISON_ETFS]))
    for ticker in SECTOR_COMPARISON_ETFS:
        rate = .002 if ticker in {"XLK", "SPY"} else .0002
        values = 100 * (1 + rate) ** np.arange(len(dates))
        frame.loc[:, ("Adj Close", ticker)] = values
        frame.loc[:, ("Close", ticker)] = values
    return frame


def test_orders_are_fixed_before_gap_and_fills_start_earning_after_close(market_frame):
    snapshot = prepare_execution_snapshot(market_frame)
    capital = Decimal("10000")
    original = StateMachineBacktester(snapshot, capital).run()
    gap = snapshot.closes.copy()
    gap.loc["2019-07-01":, "XLK"] *= 10
    changed = StateMachineBacktester(replace(snapshot, closes=gap), capital).run()
    signal = pd.Timestamp("2019-06-28")
    first = pd.Timestamp("2019-07-01")

    pd.testing.assert_frame_equal(original.orders.query("signal_date == @signal"),
                                  changed.orders.query("signal_date == @signal"))
    assert set(changed.fills.query("signal_date == @signal")["execution_date"]) == {first}
    assert changed.states[0].shares.get("XLK", 0) < original.states[0].shares["XLK"]
    assert changed.ledger.at[first, "nav"] == capital - changed.ledger.at[first, "fees"]
    assert (changed.ledger["cash"] >= 0).all()


def test_trailing_high_resets_on_full_exit_and_executes_after_holiday(market_frame):
    snapshot = prepare_execution_snapshot(market_frame)
    signal_prices = snapshot.signals.adjusted.copy()
    signal_prices.loc["2019-07-01":"2019-07-09", "XLK"] = [100, 200, 160, 159, 99, 100]
    revised = replace(snapshot, signals=replace(snapshot.signals, adjusted=signal_prices))
    backtester = StateMachineBacktester(revised, Decimal("10000"))
    result = backtester.run()
    stop = result.orders.query("ticker == 'XLK' and delta_shares < 0").iloc[0]
    assert stop["signal_date"] == pd.Timestamp("2019-07-05")
    assert stop["execution_date"] == pd.Timestamp("2019-07-08")
    states = {state.date: state for state in result.states}
    assert stop["delta_shares"] == -states[stop["signal_date"]].shares["XLK"]
    assert "XLK" not in states[stop["execution_date"]].shares
    assert "XLK" not in backtester.holding_peaks
    backtester.state = PortfolioState(pd.Timestamp("2019-07-09"), Decimal("1000"), {"XLK": 1})
    prices = revised.closes.loc["2019-07-09"].map(lambda price: Decimal(str(price)))
    assert not backtester.generate_signals(backtester.state.date, prices)
    assert backtester.holding_peaks["XLK"] == Decimal("100")


def test_frozen_macro_exit_sells_held_industry_and_requests_shy(market_frame):
    snapshot = prepare_execution_snapshot(market_frame)
    signal_prices = snapshot.signals.adjusted.copy()
    signal_prices.loc["2019-07-05", "SPY"] = 50
    revised = replace(snapshot, signals=replace(snapshot.signals, adjusted=signal_prices))
    result = StateMachineBacktester(revised, Decimal("10000")).run()
    states = {state.date: state for state in result.states}
    trigger = pd.Timestamp("2019-07-05")
    fill = pd.Timestamp("2019-07-08")
    orders = result.orders.query("signal_date == @trigger").set_index("ticker")["delta_shares"]
    assert orders["XLK"] == -states[trigger].shares["XLK"]
    assert orders["SHY"] > 0
    assert dict(states[fill].shares).keys() == {"SHY"}


def test_split_preserves_dollar_close_basis_and_adjusts_pending_orders(market_frame):
    market_frame.loc["2019-07-01", ("Stock Splits", "XLK")] = 2
    market_frame.loc["2019-07-01", ("Dividends", "XLK")] = 1.25
    snapshot = prepare_execution_snapshot(market_frame)
    assert snapshot.closes.loc["2019-06-28", "XLK"] == market_frame.loc["2019-06-28", ("Close", "XLK")] * 2
    assert snapshot.closes.loc["2019-07-01", "XLK"] == market_frame.loc["2019-07-01", ("Close", "XLK")]
    backtester = StateMachineBacktester(snapshot, Decimal("10000"))
    backtester.state = PortfolioState(pd.Timestamp("2019-06-28"), Decimal("50"), {"XLK": 10})
    state, orders, income, cash_in_lieu = backtester._apply_actions(
        pd.Timestamp("2019-07-01"), {"XLK": Decimal("100")}, (Order("XLK", -10),),
    )
    assert state.shares["XLK"] == 20
    assert orders == (Order("XLK", -20),)
    assert income == Decimal("25")
    assert state.cash == Decimal("75")
    assert cash_in_lieu == 0


@pytest.mark.parametrize(
    "holdings,cash,gap,expected",
    [
        ({}, "10000", "0", {"XLK": 49, "XLV": 49}),
        ({"XLK": 40, "SHY": 50}, "1000", "0", {"SHY": -50, "XLK": 9, "XLV": 49}),
        ({"XLK": 55, "SHY": 45}, "0", "0", {"SHY": -45, "XLV": 44}),
        ({"XLK": 55, "SHY": 45}, "0", ".1", {"SHY": -45, "XLV": 36}),
    ],
)
def test_worksheet_and_engine_share_identical_signal_orders(market_frame, monkeypatch, holdings, cash, gap, expected):
    from etf_momentum import state_engine
    from etf_momentum.order_sheet import build_order_sheet

    engine = StateMachineBacktester(prepare_execution_snapshot(market_frame), Decimal("10000"),
                                   gap_cushion=Decimal(gap))
    date = engine.first_signal
    prices = {t: Decimal("100") for t in engine.config.tickers}
    weights = pd.Series({"XLK": .5, "XLV": .5}).reindex(engine.config.tickers, fill_value=0.0)
    monkeypatch.setattr(state_engine, "monthly_target", lambda *a, **k: weights)
    engine.state = PortfolioState(date, Decimal(cash), holdings)
    sheet = build_order_sheet(weights, pd.Series(prices), engine.state.nav(prices), .005, holdings,
                              rebalance_buffer=.05, gap_cushion=Decimal(gap))
    assert engine.generate_signals(date, prices) == sheet.orders
    assert {o.ticker: o.delta_shares for o in sheet.orders} == expected


@pytest.mark.parametrize(
    "limit,shares,cut",
    [(None, 8, 0), ("1000", 8, 0), ("950", 8, 0), ("650", 5, 300), ("100", 0, 800)],
)
def test_share_plan_audits_only_cash_cap_after_whole_share_rounding(limit, shares, cut):
    from etf_momentum.whole_share_orders import plan_whole_share_orders

    plan = plan_whole_share_orders(
        {}, Decimal(1000), {"SHY": Decimal(100)}, {"SHY": 1},
        fee=Decimal(".01"), cash_buffer=Decimal(".1"), rebalance_buffer=Decimal(".05"),
        buying_cash_limit=None if limit is None else Decimal(limit),
    )

    # Reserve and fees already limit the unconstrained plan to 8 shares.
    assert plan.unconstrained_buy_notional == Decimal(800)
    assert plan.cash_limit_suppressed_usd == Decimal(cut)
    assert plan.orders == ((Order("SHY", shares),) if shares else ())


def test_frozen_book_tracks_suppressed_buys_and_cash_idle_streak(market_frame):
    from etf_momentum.paper_monitor import advance_book

    snapshot = prepare_execution_snapshot(market_frame)
    signal, execution, following = pd.to_datetime(["2019-06-28", "2019-07-01", "2019-07-02"])
    book = advance_book(snapshot, signal, None, capital=Decimal(10000), settled_cash=Decimal(0))
    frozen = book["portfolios"]["frozen"]
    state = frozen["states"][-1]
    assert not frozen["pending"]
    assert Decimal(state["cash_limit_suppressed_usd"]) == Decimal(state["unconstrained_buy_notional"]) > 0
    assert state["high_cash_idle_days"] == 0
    assert "cash_limit_suppressed_usd" not in book["portfolios"]["balanced"]["states"][-1]

    book = advance_book(snapshot, execution, book)
    state = book["portfolios"]["frozen"]["states"][-1]
    assert Decimal(state["cash_limit_suppressed_usd"]) == 0
    assert state.pop("high_cash_idle_days") == 1  # A legacy row can be counted from cash and NAV.
    book = advance_book(snapshot, following, book)
    assert book["portfolios"]["frozen"]["states"][-1]["high_cash_idle_days"] == 2

    idle_book = advance_book(snapshot, execution, None, capital=Decimal(10000))
    idle_book = advance_book(snapshot, following, idle_book)
    assert idle_book["portfolios"]["frozen"]["states"][-1]["high_cash_idle_days"] == 0


def test_cash_idle_streak_resets_at_exactly_five_percent():
    from etf_momentum.paper_monitor import high_cash_idle_streak

    month_ends = pd.DatetimeIndex(["2019-06-28"])
    states = [
        {"date": "2019-06-28", "cash": "100", "nav": "100"},
        {"date": "2019-07-01", "cash": "10", "nav": "100"},
    ]
    boundary = {"date": "2019-07-02", "cash": "5", "nav": "100"}
    assert high_cash_idle_streak(states, boundary, month_ends) == 0
    assert high_cash_idle_streak(
        [*states, boundary], {"date": "2019-07-03", "cash": "5.01", "nav": "100"}, month_ends,
    ) == 1


@pytest.mark.parametrize("macro", [True, False])
def test_emergency_month_end_discards_monthly_batch(market_frame, monkeypatch, macro):
    from etf_momentum import state_engine
    from etf_momentum.backtest_engine import run_backtest

    date = pd.Timestamp("2019-07-31")
    calendar = trading_calendar(pd.Timestamp("2019-08-02"), SECTOR_DATA_START_DATE)
    prices = market_frame.reindex(calendar[calendar <= "2019-08-02"]).ffill()
    if macro:
        prices.loc[date, ("Adj Close", "SPY")] = 75
    else:
        prices.loc[date, ("Adj Close", "XLK")] *= .75
    snapshot = prepare_execution_snapshot(prices)
    engine = StateMachineBacktester(snapshot, Decimal("10000"))
    targets = pd.DataFrame(0.0, index=[engine.first_signal, date], columns=engine.config.tickers)
    targets.loc[engine.first_signal, ["XLK", "XLV"]] = .5
    targets.loc[date, "TLT"] = 1
    monkeypatch.setattr(state_engine, "monthly_target", lambda _, when, *a, **k: targets.loc[when])
    result = engine.run()
    same_day = result.orders.loc[result.orders.signal_date.eq(date)].set_index("ticker").delta_shares
    assert set(same_day.index) == ({"XLK", "XLV", "SHY"} if macro else {"XLK", "SHY"})
    assert same_day["SHY"] > 0
    old = run_backtest(snapshot.signals, engine.config, start_date="2019-07-01", targets=targets)
    assert old.position_values.loc["2019-08-01", "TLT"] == 0
    assert old.position_values.loc["2019-08-01", "XLK"] == 0
    assert (old.position_values.loc["2019-08-01", "XLV"] == 0) == macro


def test_strict_cash_rejection_after_sale_gaps_down_and_buy_gaps_up():
    friday, monday = dates = pd.DatetimeIndex(["2020-02-07", "2020-02-10"])
    old = PortfolioState(friday, Decimal("15"), {"XLK": 10})
    closes = {"XLK": Decimal("10"), "XLV": Decimal("100"), "XLF": Decimal("200")}
    orders = (Order("XLV", 1), Order("XLF", 1), Order("XLK", -10))
    state, fills, outcomes = SimulatedBroker(dates).execute_audited(old, friday, monday, closes, orders)
    assert [(f.ticker, f.delta_shares) for f in fills] == [("XLK", -10), ("XLV", 1)]
    assert state.cash == Decimal("14.90")
    assert outcomes[1].affordable_fraction == Decimal("114.95") / Decimal("200.10")
    assert int(outcomes[1].affordable_fraction * outcomes[1].requested_shares) == 0
    assert [(o.ticker, o.requested_shares, o.rejected_shares, o.clipped_shares, o.filled_shares, o.reason)
            for o in outcomes] == [("XLK", -10, 0, 0, -10, ""),
                                     ("XLF", 1, 1, 0, 0, "insufficient_cash"),
                                     ("XLV", 1, 0, 0, 1, "")]
    _, _, auction = SimulatedBroker(dates, mode=AUCTION).execute_audited(old, friday, monday, closes, orders)
    assert sum(o.clipped_shares for o in auction) == 2
    assert sum(o.rejected_shares for o in auction) == 0


@pytest.mark.parametrize("capital, adjustment", [("10000", "0"), ("1000000", "6")])
def test_daily_book_ex_date_continuity_and_reported_fill_cost(market_frame, capital, adjustment):
    from etf_momentum.paper_monitor import advance_book
    from etf_momentum.state_engine import Fill

    snapshot = prepare_execution_snapshot(market_frame)
    signal, entry, ex_date = pd.to_datetime(["2019-06-28", "2019-07-01", "2019-07-02"])
    book = advance_book(snapshot, signal, None, capital=Decimal(capital))
    qty = next(o["delta_shares"] for o in book["portfolios"]["frozen"]["pending"] if o["ticker"] == "XLK")
    close = Decimal(str(snapshot.closes.at[entry, "XLK"]))
    opened = advance_book(snapshot, entry, book, reported=(Fill("XLK", qty - 1, close + 1, Decimal("2")),))
    assert Decimal(opened["observed"]["slippage"]) == qty - 1
    assert opened["portfolios"]["frozen"]["holding_peaks"] == {"XLK": "1"}
    assert all(len(p["states"]) == 2 for p in opened["portfolios"].values())
    lifecycle = {row["ticker"]: row for row in opened["portfolios"]["frozen"]["order_lifecycle"]}
    assert lifecycle["XLK"]["unfilled_shares"] == 1
    assert lifecycle["XLK"]["rejected_shares"] == 0

    # Both adjacent adjusted closes are read on the same revised basis.
    adj = snapshot.signals.adjusted.copy()
    adj["XLK"] *= .6
    adj.at[ex_date, "XLK"] = adj.at[entry, "XLK"]
    nominal = snapshot.closes.copy()
    nominal.at[ex_date, "XLK"] = nominal.at[entry, "XLK"] - 50
    cash_income = snapshot.distributions.copy()
    cash_income.at[ex_date, "XLK"] = 50
    revised = replace(snapshot, signals=replace(snapshot.signals, adjusted=adj), closes=nominal,
                      distributions=cash_income)
    updated = advance_book(revised, ex_date, opened)
    frozen = updated["portfolios"]["frozen"]
    assert Decimal(frozen["holding_peaks"]["XLK"]) == Decimal(1)
    assert frozen["pending"] == []
    assert Decimal(frozen["states"][-1]["distributions"]) == (qty - 1) * 50
    assert Decimal(frozen["states"][-1]["nav"]) == Decimal(frozen["states"][-2]["nav"])
    assert Decimal(frozen["cash"]) == Decimal(opened["portfolios"]["frozen"]["cash"])
    assert Decimal(frozen["pending_distributions"]) == (qty - 1) * 50
    assert Decimal(updated["portfolios"]["balanced"]["pending_distributions"]) == 0
    pay_date = pd.Timestamp("2019-07-03")
    adjustment = Decimal(adjustment)
    credit = Decimal((qty - 1) * 50) + adjustment - 2
    paid = advance_book(revised, pay_date, updated, dividend_credit=credit, dividend_withheld=Decimal(2),
                        settled_cash=Decimal("15"))
    frozen_paid = paid["portfolios"]["frozen"]
    assert Decimal(frozen_paid["cash"]) - Decimal(frozen["cash"]) == credit
    assert Decimal(frozen_paid["pending_distributions"]) == 0
    before, after = frozen_paid["states"][-2:]
    assert Decimal(after["dividend_adjustment"]) == adjustment
    nav_delta = Decimal(after["nav"]) - Decimal(before["nav"])
    market_move = Decimal(after["position_value"]) - Decimal(before["position_value"])
    assert nav_delta - market_move == adjustment - 2
    assert any("分红调整" in warning for warning in frozen_paid["cash_warnings"]) == bool(adjustment)
    assert Decimal(frozen["states"][-1]["modeled_fee_rate"]) == Decimal("2") / ((qty - 1) * close)
    with pytest.raises(ValueError, match="one trading session"):
        advance_book(revised, ex_date, updated)



def test_local_exposure_warning_crosses_ten_sessions():
    from etf_momentum.exposure_audit import exposure_health

    health = exposure_health([(Decimal(0), Decimal(100))] * 11 + [(Decimal(90), Decimal(100))])
    assert health["average_invested_pct"] == 7.5
    assert health["empty_sessions"] == 11
    assert any("超过 10 日" in warning for warning in health["warnings"])
