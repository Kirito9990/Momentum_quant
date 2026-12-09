"""Hand-calculated timing, trading and attribution checks for the independent V2 books."""

import numpy as np
import pandas as pd
import pytest

from etf_momentum.config import SECTOR_ETFS, ReversionConfig
from etf_momentum.mean_reversion import entry_scores, simulate_reversion
from etf_momentum.multi_strategy import Sleeve, after_quarter_end, settle_net, simulate_sleeves
from etf_momentum.multi_strategy_metrics import attribution, paired_cagr_ci


def test_scores_match_hand_calculation_and_constant_window_is_ignored():
    prices = pd.DataFrame({"XLE": [1., 2., 3., 4.], "XLK": [5., 5., 5., 5.]})
    scores = entry_scores(prices, ReversionConfig("test", window=3))
    assert scores.loc[2, "XLE"] == pytest.approx(1 / np.sqrt(2 / 3))
    assert scores["XLK"].isna().all()
    rsi = entry_scores(pd.DataFrame({"XLE": [100., 110., 105.]}),
                       ReversionConfig("test", use_rsi=True, rsi_window=2))
    assert rsi.loc[2, "XLE"] == pytest.approx(100 * 10 / 15)


def test_close_timing_trailing_stop_and_no_future_signals(monkeypatch):
    sessions = pd.bdate_range("2024-01-02", periods=6)
    prices = pd.DataFrame(100.0, index=sessions, columns=[*SECTOR_ETFS, "SPY"])
    prices["XLE"] = [100., 80., 90., 81., 72., 71.]
    scores = pd.DataFrame(0.0, index=sessions, columns=SECTOR_ETFS)
    scores.loc[sessions[:3], "XLE"] = -2.0
    monkeypatch.setattr("etf_momentum.mean_reversion.entry_scores", lambda closes, rule: scores.loc[closes.index])
    rule = ReversionConfig("test", max_positions=1)
    result = simulate_reversion(prices, sessions, rule, 0.0)
    assert result.positions.loc[sessions[0], "XLE"] == 0
    assert result.positions.loc[sessions[1], "XLE"] == pytest.approx(.995)
    assert result.positions.loc[sessions[3], "XLE"] > 0
    assert result.positions.loc[sessions[4], "XLE"] == 0
    episode = result.episodes.iloc[0]
    assert episode["reason"] == "trailing_stop"
    assert episode["sessions"] == 3
    assert episode["net_return"] == pytest.approx(72 / 80 - 1)
    prefix = simulate_reversion(prices, sessions[:4], rule, 0.0)
    pd.testing.assert_frame_equal(result.positions.iloc[:4], prefix.positions)
    assert pd.isna(prefix.orders.iloc[-1]["execution_date"])


def test_held_slots_drift_and_time_limit_fills_on_correct_day(monkeypatch):
    sessions = pd.bdate_range("2024-01-02", periods=5)
    prices = pd.DataFrame(100.0, index=sessions, columns=[*SECTOR_ETFS, "SPY"])
    prices.loc[sessions[2]:, "XLB"] = 105
    scores = pd.DataFrame(-2.0, index=sessions, columns=SECTOR_ETFS)
    monkeypatch.setattr("etf_momentum.mean_reversion.entry_scores", lambda closes, rule: scores.loc[closes.index])
    result = simulate_reversion(prices, sessions, ReversionConfig("test", max_positions=2, holding_limit=2), .001)
    assert result.orders.iloc[:2]["symbol"].tolist() == ["XLB", "XLC"]
    assert result.positions.loc[sessions[2], "XLB"] / result.positions.loc[sessions[2], "XLC"] == pytest.approx(1.05)
    assert result.episodes["sessions"].tolist() == [2, 2]
    assert result.episodes["reason"].eq("time_limit").all()
    assert result.orders.loc[result.orders["execution_date"].eq(sessions[3]), "symbol"].tolist() == [
        "XLB", "XLC", "XLE", "XLF",
    ]
    assert result.cash.min() >= 0


def make_sleeve(dates, positions, cash):
    return Sleeve(pd.DataFrame({"XLE": positions}, index=dates), pd.Series(cash, index=dates))


def test_internal_trade_avoids_fee_and_keeps_cash_in_correct_sleeve():
    dates = pd.DatetimeIndex(["2024-01-02", "2024-01-03"])
    books = {"A": make_sleeve(dates, [.99, 0], [.0001, .9802]),
             "B": make_sleeve(dates, [0, .99], [1., .0001])}
    result = simulate_sleeves(books, (.5, .5), pd.DataFrame({"XLE": 100.}, index=dates), dates, .01)
    assert result.daily.loc[dates[1], "fees"] == 0
    assert result.daily.loc[dates[1], "turnover"] == 0
    assert result.daily.loc[dates[1], "internal_turnover"] == pytest.approx(.495 / .99505)
    assert result.sleeves["A"].loc[dates[1], "cash"] == pytest.approx(.49505)
    assert result.sleeves["B"].loc[dates[1], "cash"] == pytest.approx(.005)
    assert result.daily.loc[dates[1], "equity"] == pytest.approx(.99505)
    assert result.exposures.loc[dates[1], "XLE"] == pytest.approx(.495 / .99505)


def test_only_externally_unmatched_sleeve_pays_the_fee():
    external, fees = settle_net(np.array([[15., -2.], [-9., -3.]]), .01)
    np.testing.assert_allclose(external, [6., -5.])
    np.testing.assert_allclose(fees, [.08, .03])


def test_quarter_reset_restores_actual_capital_and_attribution_reconciles():
    dates = pd.DatetimeIndex(["2024-03-27", "2024-03-28", "2024-04-01"])
    books = {"A": make_sleeve(dates, [.99, 1.089, 1.089], [.0001, .0001, .0001]),
             "B": make_sleeve(dates, [0., 0., 0.], [1., 1., 1.])}
    closes = pd.DataFrame({"XLE": [100., 110., 110.]}, index=dates)
    result = simulate_sleeves(books, (.5, .5), closes, dates, .01)
    assert after_quarter_end(dates).equals(dates[-1:])
    assert result.sleeves["A"]["equity"].iloc[1] > result.sleeves["B"]["equity"].iloc[1]
    assert result.sleeves["A"]["equity"].iloc[-1] == pytest.approx(result.daily["equity"].iloc[-1] * .5)
    assert result.daily["trade_count"].iloc[-1] == 1
    assert sum(sleeve["transfer"].iloc[-1] for sleeve in result.sleeves.values()) == pytest.approx(0)
    parts = pd.DataFrame({name: sleeve["contribution"] for name, sleeve in result.sleeves.items()})
    np.testing.assert_allclose(parts.sum(axis=1), result.daily["return"], atol=1e-12)
    diagnostic = attribution(parts, result.daily["return"]).sum()
    assert diagnostic.iloc[0] == pytest.approx(100 * (result.daily["equity"].iloc[-1] - 1))
    assert diagnostic.iloc[1] == pytest.approx(100)


def test_paired_interval_zero_for_the_same_series():
    daily = pd.Series(np.linspace(-.01, .012, 35), index=pd.bdate_range("2025-01-01", periods=35))
    assert paired_cagr_ci(daily, daily) == pytest.approx((0., 0.))
