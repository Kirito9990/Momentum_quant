"""Hand calculations for causal V3 signals, constraints and cash reconciliation."""

from dataclasses import replace
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from etf_momentum.data_loader import PriceSnapshot, trading_calendar
from etf_momentum.execution_data import ExecutionSnapshot
from etf_momentum.v3_config import B, F, TICKERS
from etf_momentum.v3_evaluation import competition_windows, holm, paired_statistics
from etf_momentum.v3_execution import fractional, whole
from etf_momentum.v3_momentum import build_signals, period_ends, pick, prepare
from etf_momentum.v3_risk import allocation, capped_weights, risk_share, solve_erc, volatility_multiplier


def prices_at(dates, *, first_ticker=None):
    result = pd.DataFrame(100., index=dates, columns=TICKERS)
    if first_ticker is not None:
        result.loc[:, "SPY"] = first_ticker
    return result


def test_erc_matches_two_asset_hand_result_and_differs_from_inverse_vol():
    diagonal = np.diag([.01, .04])
    target = np.array([2 / 3, 1 / 3])
    raw, reason = solve_erc(diagonal, target)
    assert not reason
    np.testing.assert_allclose(raw, target, atol=1e-7)
    matrix = np.array([[1., .8, .1], [.8, 1., .2], [.1, .2, 1.]])
    initial = np.ones(3) / 3
    erc, reason = solve_erc(matrix, initial)
    assert not reason and not np.allclose(erc, initial)
    np.testing.assert_allclose(risk_share(erc, matrix), initial, atol=1e-8)


def test_group_caps_and_singular_fallback():
    np.testing.assert_allclose(capped_weights(np.array([.7, .2, .1]), ("SPY", "QQQ", "GLD")), [.55 * 7 / 9, .55 * 2 / 9, .4])
    raw, audit = allocation(("SPY", "IEF"), np.ones((2, 2)), "erc_sample")
    np.testing.assert_allclose(raw, [.5, .5])
    assert audit["fallback"] == "singular_inverse"
    np.testing.assert_allclose(audit["predicted_risk"], [.5, .5])
    assert volatility_multiplier(np.array([1.]), np.array([[.04 / 252]])) == pytest.approx((.5, .2))
    assert volatility_multiplier(np.array([0.]), np.array([[.04 / 252]])) == (1., 0.)


def test_dual_filter_strict_and_ties():
    candidate = replace(B, universe=("SPY", "QQQ", "GLD", "TLT"), top=2)
    ranks = pd.Series({"SPY": .2, "QQQ": .2, "GLD": .0, "TLT": .3})
    above = pd.Series({"SPY": True, "QQQ": True, "GLD": True, "TLT": False})
    assert pick(ranks, above, candidate) == ("QQQ", "SPY")
    assert pick(ranks, above, replace(candidate, selector="relative")) == ("TLT", "QQQ")
    assert pick(ranks, above, replace(candidate, selector="absolute")) == ("QQQ", "SPY")


def test_week_and_month_close_respect_the_full_exchange_calendar():
    calendar = trading_calendar(pd.Timestamp("2025-04-18"), "2025-04-01")
    assert pd.Timestamp("2025-04-17") in period_ends(calendar, "W")
    assert pd.Timestamp("2025-04-16") not in period_ends(calendar, "W")
    assert pd.Timestamp("2025-04-17") not in period_ends(calendar, "M")


def test_fractional_order_earns_only_after_execution_and_cash_is_conserved():
    days = pd.bdate_range("2024-01-02", periods=5)
    prices = prices_at(days, first_ticker=[100, 100, 200, 220, 220])
    targets = pd.DataFrame(0., index=days[1:2], columns=TICKERS)
    targets.loc[:, "SPY"] = .5
    book = fractional(prices, days, targets, days[1], .01)
    assert book.weights.at[days[1], "SPY"] == 0
    assert book.daily.at[days[2], "equity"] == pytest.approx(.995)
    assert book.daily.at[days[3], "equity"] == pytest.approx(1.045)
    assert book.trades.iloc[0][["signal_date", "execution_date"]].tolist() == [days[1], days[2]]
    np.testing.assert_allclose(book.weights.sum(axis=1) + book.daily.cash_weight, 1.)


def test_whole_precommit_handles_split_and_nominal_next_close():
    days = pd.bdate_range("2024-01-02", periods=5)
    nominal = prices_at(days, first_ticker=[100, 100, 55, 56, 55])
    prices = prices_at(days, first_ticker=[50, 50, 55, 56, 55])
    split = pd.DataFrame(1., index=days, columns=TICKERS)
    split.loc[days[2], "SPY"] = 2
    distributions = prices * 0.
    distributions.loc[days[4], "SPY"] = 1.
    snap = ExecutionSnapshot(PriceSnapshot(prices, nominal.iloc[-1], days), nominal, distributions, split)
    targets = pd.DataFrame(0., index=days[1:2], columns=TICKERS)
    targets.loc[:, "SPY"] = .5
    result = whole(snap, targets, days[1], 1000, 0., Decimal(0))
    first_order = result.trades.iloc[0]
    assert first_order.requested_shares == 5
    assert first_order.execution_requested_shares == first_order.filled_shares == 10
    assert result.daily.equity.iloc[-1] == pytest.approx(1.01)


def test_causal_state_and_target_prefix():
    cal = trading_calendar(pd.Timestamp("2020-03-30"), "2018-01-02")
    days = cal[cal <= "2020-03-30"]
    steps = np.arange(len(days))
    close = pd.DataFrame({ticker: 100 * np.exp(steps / 3000 + .03 * np.sin(steps / (7 + i)))
                          for i, ticker in enumerate(TICKERS)}, index=days)
    cut = pd.Timestamp("2020-02-28")
    full = build_signals(prepare(close, cal), F)
    early = build_signals(prepare(close.loc[:cut], cal), F)
    pd.testing.assert_frame_equal(early.targets, full.targets.loc[:cut], check_exact=True)
    assert full.targets.sum(axis=1).le(1).all()
    assert full.audit.regime_multiplier.between(.4, 1.).all()
    assert full.audit.vol_multiplier.between(0., 1.).all()


def test_inference_and_window_metrics_use_aligned_returns():
    dates = pd.bdate_range("2024-01-02", periods=72)
    returns = pd.Series(np.resize([-.01, .02], len(dates)), index=dates)
    assert all(row["low95_pp"] == row["high95_pp"] == 0 for row in paired_statistics(returns, returns))
    np.testing.assert_allclose(holm(pd.Series([.01, .03, .04])), [.03, .06, .06])
    prices = prices_at(dates, first_ticker=100 * (1 + returns).cumprod().to_numpy())
    targets = pd.DataFrame(0., index=dates[:1], columns=TICKERS)
    targets.loc[:, "SPY"] = 1.
    book = fractional(prices, dates, targets, dates[1], 0.)
    windows = competition_windows(book, book, 21)
    assert len(windows) == 51 and not windows.beats_V1.any()
    assert windows.max_drawdown.le(0.).all()
