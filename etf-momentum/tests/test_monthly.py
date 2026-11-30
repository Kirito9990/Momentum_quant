"""Hand checks and regressions for the monthly research and worksheet."""

import os
import runpy
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from etf_momentum import data_loader
from etf_momentum.backtest_engine import performance, run_backtest, sensitivity
from etf_momentum.config import (
    DEFENSIVE_CACHE, DUAL_UNIVERSE_ETFS, FROZEN_SECTOR_CONFIG, MONTHLY_ETFS, RISK_ETFS, MonthlyConfig,
    SECTOR_COMPARISON_ETFS, SENSITIVITY_LOOKBACKS, SENSITIVITY_TOP_K,
)
from etf_momentum.data_loader import PriceSnapshot, trading_calendar
from etf_momentum.order_sheet import build_order_sheet, parse_close_prices, parse_holdings
from etf_momentum.strategy import capped_inverse_volatility, compute_signals


@pytest.fixture
def snapshot():
    calendar = trading_calendar(pd.Timestamp("2020-03-12"))
    dates = calendar[calendar <= "2020-03-12"]
    days = np.arange(len(dates))
    growth = [.001, .002, -.001, -.002, .0003]
    returns = np.array(growth) + np.sin(days[:, None]) * .001
    adjusted = pd.DataFrame(100 * np.cumprod(1 + returns, axis=0),
                            index=dates, columns=list(MONTHLY_ETFS))
    return PriceSnapshot(adjusted, adjusted.iloc[-1], calendar)


def test_caps_redistribute_proportionally():
    vols = pd.Series({"A": .1, "B": .2, "C": .3})
    assert capped_inverse_volatility(vols, .50).tolist() == pytest.approx([.5, .3, .2])


@pytest.mark.parametrize(
    "growth,mode,expected",
    [
        ([.0001, .0002, -.001, -.002, .0003], "ZERO", [.5, .5, 0, 0, 0]),
        ([.0001, .0002, -.001, -.002, .0003], "SHY", [0, 0, 0, 0, 1]),
        ([.0001, .0004, -.001, -.002, .0003], "SHY", [0, .5, 0, 0, .5]),
        ([0, -.0002, -.001, -.002, .0003], "ZERO", [0, 0, 0, 0, 1]),
        ([.0003, .0003, -.001, -.002, .0003], "SHY", [0, 0, 0, 0, 1]),
    ],
)
def test_filters_and_fallback(snapshot, growth, mode, expected):
    days = np.arange(len(snapshot.adjusted))[:, None]
    prices = pd.DataFrame(100 * np.power(1 + np.array(growth), days),
                          index=snapshot.adjusted.index, columns=list(MONTHLY_ETFS))
    signals = compute_signals(prices, snapshot.calendar, MonthlyConfig(abs_mom_mode=mode))
    assert signals.targets.iloc[-1].tolist() == pytest.approx(expected)
    assert signals.targets.index[-1] == pd.Timestamp("2020-02-28")
    assert signals.momentum.iloc[-1, 0] == pytest.approx((1 + growth[0])**126 - 1)


def test_pre_warm_and_first_session_close_entry(snapshot):
    config = MonthlyConfig()
    result = run_backtest(snapshot, config)
    assert result.returns.index[0] == pd.Timestamp("2010-01-04")
    assert result.weights.iloc[0].tolist() == [0.0] * len(MONTHLY_ETFS)
    np.testing.assert_allclose(result.weights.loc["2010-01-05"], result.targets.loc["2009-12-31"])
    assert result.turnover.iloc[0].tolist() == [1.0, 1.0]
    assert result.returns.iloc[0].tolist() == pytest.approx([-config.transaction_cost] * 2)
    assert result.turnover.iloc[1].tolist() == [0.0, 0.0]


def test_month_end_signal_trades_at_next_close(snapshot):
    config = MonthlyConfig()
    signal_date = pd.Timestamp("2020-01-31")  # Friday
    execution_date = pd.Timestamp("2020-02-03")  # Monday
    first_return_date = pd.Timestamp("2020-02-04")  # Tuesday
    prices = snapshot.adjusted.copy()
    prices.loc["2020-01-02":signal_date] = prices.loc["2020-01-02"].to_numpy()
    result = run_backtest(replace(snapshot, adjusted=prices), config)
    changed = prices.copy()
    changed.loc[signal_date, "IWM"] *= 2  # Promote IWM into the month-end target.
    changed.loc[execution_date] = changed.loc[signal_date]
    changed.loc[execution_date, ["SPY", "IWM"]] *= [1.02, 1.10]
    changed.loc[first_return_date] = changed.loc[execution_date]
    changed.loc[first_return_date, "IWM"] *= 1.20
    revised = run_backtest(replace(snapshot, adjusted=changed), config)

    assert revised.schedule.loc[signal_date].to_dict() == {
        "execution_date": execution_date,
        "first_return_date": first_return_date,
    }
    assert_frame_equal(result.weights.loc[:execution_date], revised.weights.loc[:execution_date])
    assert_frame_equal(result.returns.loc[:signal_date], revised.returns.loc[:signal_date])
    assert revised.weights.loc[execution_date, ["SPY", "IWM"]].tolist() == pytest.approx([.5, 0.0])
    assert revised.weights.loc[first_return_date, ["SPY", "IWM"]].tolist() == pytest.approx([0.0, .5])
    assert revised.turnover.loc[signal_date, "Strategy"] == 0
    assert revised.pre_trade_weights.loc[execution_date, ["SPY", "QQQ", "IWM"]].tolist() == pytest.approx(
        [51 / 101, 50 / 101, 0]
    )
    expected_turnover = 51 / 101 + (.5 - 50 / 101) + .5
    assert revised.turnover.loc[execution_date, "Strategy"] == pytest.approx(expected_turnover)
    assert revised.turnover.loc[first_return_date, "Strategy"] == 0
    assert revised.returns.loc[execution_date, "Strategy"] == pytest.approx(
        .01 - 1.01 * expected_turnover * config.transaction_cost
    )
    assert revised.returns.loc[first_return_date, "Strategy"] == pytest.approx(.10)


@pytest.mark.parametrize("last_session,trades", [("2020-01-31", False), ("2020-02-03", True)])
def test_signal_near_snapshot_end(snapshot, last_session, trades):
    prices = snapshot.adjusted.copy()
    prices.loc["2020-01-31", "IWM"] *= 2
    config = MonthlyConfig()
    full = run_backtest(replace(snapshot, adjusted=prices), config)
    result = run_backtest(replace(snapshot, adjusted=prices.loc[:last_session]), config)

    assert result.weights.index[-1] == pd.Timestamp(last_session)
    assert result.schedule.loc["2020-01-31", "execution_date"] == pd.Timestamp("2020-02-03")
    assert result.schedule.loc["2020-01-31", "first_return_date"] == pd.Timestamp("2020-02-04")
    assert result.weights.iloc[-1]["IWM"] == 0.0
    assert bool(result.turnover.iloc[-1]["Strategy"] > 0) == trades
    assert bool(result.position_values.iloc[-1]["IWM"] > 0) == trades
    assert_frame_equal(result.equity, full.equity.loc[:last_session])


def test_weight_drift_rebalances_unchanged_target_and_reconciles_nav(snapshot):
    config = MonthlyConfig(transaction_cost=.01)
    prices = snapshot.adjusted.loc[:"2010-02-02"].copy()
    prices.loc["2010-01-04":] = prices.loc["2010-01-04"].to_numpy()
    prices.loc["2010-01-05":, "SPY"] *= 1.10
    result = run_backtest(replace(snapshot, adjusted=prices), config)

    assert result.targets.loc["2009-12-31"].tolist() == result.targets.loc["2010-01-29"].tolist()
    assert result.position_values.loc["2010-01-05", ["SPY", "QQQ"]].tolist() == pytest.approx(
        [.5445, .495]
    )
    assert result.weights.loc["2010-01-06", "SPY"] == pytest.approx(55 / 105)
    assert result.equity.loc["2010-01-05", "Strategy"] == pytest.approx(1.0395)
    assert result.turnover.loc["2010-01-05":"2010-01-29", "Strategy"].eq(0).all()

    # The same 50/50 target requires trading 5 out of 105 in both directions combined.
    assert result.pre_trade_weights.loc["2010-02-01", "SPY"] == pytest.approx(55 / 105)
    assert result.turnover.loc["2010-02-01", "Strategy"] == pytest.approx(5 / 105)
    assert result.fees.loc["2010-02-01"] == pytest.approx(.000495)
    assert result.equity.loc["2010-02-01", "Strategy"] == pytest.approx(1.039005)
    assert result.position_values.loc["2010-02-01", ["SPY", "QQQ"]].tolist() == pytest.approx(
        [1.039005 / 2] * 2
    )
    assert result.weights.loc["2010-02-02", "SPY"] == pytest.approx(.5)
    assert result.cash.ge(0).all()
    np.testing.assert_allclose(result.equity["Strategy"], result.position_values.sum(axis=1) + result.cash)
    np.testing.assert_allclose(result.equity, (1 + result.returns).cumprod())


def test_all_grid_variants_share_start(snapshot):
    table = sensitivity(snapshot, MonthlyConfig(), SENSITIVITY_LOOKBACKS, SENSITIVITY_TOP_K)
    assert len(table) == 8
    assert table["First session"].unique().tolist() == ["2010-01-04"]
    assert table["OOS Sharpe Ratio"].notna().all()


def test_sma200_caps_risk_at_month_end_without_future_prices(snapshot):
    prices = snapshot.adjusted.copy()
    prices["SPY"] = 100.0
    prices.loc["2020-01-31", "SPY"] = 90.0
    prices["IWM"] = prices["QQQ"] * 0.95
    config = MonthlyConfig(regime_filter=True)

    result = run_backtest(replace(snapshot, adjusted=prices), config)
    full_risk = compute_signals(prices, snapshot.calendar, MonthlyConfig()).targets
    assert result.targets.loc["2019-12-31"].tolist() == pytest.approx([0, .5, .5, 0, 0])
    assert full_risk.loc["2020-01-31"].tolist() == pytest.approx([0, .5, .5, 0, 0])
    assert result.targets.loc["2020-01-31"].tolist() == pytest.approx([0, .25, .25, 0, .5])
    assert result.position_values.loc["2020-01-31", "SHY"] == 0
    assert result.weights.loc["2020-02-03", "SHY"] == 0
    assert result.weights.loc["2020-02-04", "SHY"] == pytest.approx(.5)

    prices.loc["2020-02-03":, "SPY"] *= 10
    changed = run_backtest(replace(snapshot, adjusted=prices), config)
    assert_frame_equal(result.targets.loc[:"2020-01-31"], changed.targets.loc[:"2020-01-31"])


def test_experiment_cli_compares_all_variants(monkeypatch, capsys, snapshot):
    monkeypatch.setattr(data_loader, "load_prices", lambda **_: snapshot)
    script = Path(__file__).resolve().parents[1] / "4_run_experiments.py"
    monkeypatch.setattr(sys, "argv", [str(script)])
    runpy.run_path(str(script), run_name="__main__")

    report = capsys.readouterr().out
    for label in ("SPY/SHY 50/50", "动量 63 日", "动量 126 日", "动量 189 日", "动量 252 日", "SMA200 防守"):
        assert report.count(label) >= 3
    assert "### 全期（2010-01-04 至 2020-03-12）" in report
    assert "CAGR" in report and "MaxDD" in report and "Sharpe" in report and "年化双边换手" in report


def test_fixed_targets_use_monthly_execution_and_drift(snapshot):
    prices = snapshot.adjusted.loc[:"2010-02-02"].copy()
    prices.loc["2010-01-04":] = prices.loc["2010-01-04"].to_numpy()
    prices.loc["2010-01-05":, "SPY"] *= 1.10
    targets = pd.DataFrame(0.0, index=pd.to_datetime(["2009-12-31", "2010-01-29"]), columns=MONTHLY_ETFS)
    targets[["SPY", "SHY"]] = .5
    result = run_backtest(replace(snapshot, adjusted=prices), MonthlyConfig(transaction_cost=0), targets=targets)

    assert result.equity.loc["2010-01-05", "Strategy"] == pytest.approx(1.05)
    assert result.weights.loc["2010-02-01", "SPY"] == pytest.approx(55 / 105)
    assert result.turnover.loc["2010-01-29", "Strategy"] == 0
    assert result.turnover.loc["2010-02-01", "Strategy"] == pytest.approx(5 / 105)
    assert result.weights.loc["2010-02-02", "SPY"] == pytest.approx(.5)


def test_ensemble_uses_all_three_windows_and_sends_rejected_allotment_to_shy(snapshot):
    prices = snapshot.adjusted.copy()
    signal = pd.Timestamp("2020-01-31")
    signal_index = prices.index.get_loc(signal)
    prices.loc[:, ["SPY", "QQQ"]] = 100.0
    prices.loc[signal, "SPY"] = 120.0
    prices.loc[prices.index[signal_index - 63], "SPY"] = 96.0
    prices.loc[prices.index[signal_index - 126], "SPY"] = 100.0
    prices.loc[prices.index[signal_index - 252], "SPY"] = 120.0
    config = MonthlyConfig(ensemble_momentum=True, max_weight=.75)
    signals = compute_signals(prices, snapshot.calendar, config)

    assert signals.momentum.loc[signal, "SPY"] == pytest.approx((.25 + .20 + 0) / 3)
    assert signals.momentum.loc[signal, "QQQ"] == 0.0
    assert signals.targets.loc[signal].tolist() == pytest.approx([.25, 0, 0, 0, .75])
    assert signals.momentum.iloc[:252].isna().all().all()
    prices.loc["2020-02-03":] *= 2
    changed = compute_signals(prices, snapshot.calendar, config)
    assert_frame_equal(signals.targets.loc[:signal], changed.targets.loc[:signal])


def test_rebalance_buffer_uses_month_end_weights_and_funds_buys_with_sales(snapshot):
    prices = snapshot.adjusted.loc[:"2010-02-02"].copy()
    prices.loc["2010-01-04":] = prices.loc["2010-01-04"].to_numpy()
    prices.loc["2010-02-01":, "SPY"] *= 1.10
    targets = pd.DataFrame(0.0, index=pd.to_datetime(["2009-12-31", "2010-01-29"]), columns=MONTHLY_ETFS)
    targets.loc["2009-12-31", ["SPY", "QQQ"]] = [.55, .45]
    targets.loc["2010-01-29", ["SPY", "QQQ", "IWM"]] = [.50, .35, .15]
    config = MonthlyConfig(rebalance_buffer=.05, transaction_cost=.01)
    result = run_backtest(replace(snapshot, adjusted=prices), config, targets=targets)

    assert result.turnover.loc["2010-01-29", "Strategy"] == 0.0
    trade = pd.Timestamp("2010-02-01")
    initial_investment = 1 / 1.01
    marked_spy = .55 * initial_investment * 1.10
    marked_nav = (.55 * 1.10 + .45) * initial_investment
    sold = .45 * initial_investment - .35 * marked_nav
    bought = sold * .99 / 1.01
    assert result.pre_trade_weights.loc[trade, "SPY"] - .5 > .05
    assert result.position_values.loc[trade, ["SPY", "QQQ", "IWM"]].tolist() == pytest.approx(
        [marked_spy, .35 * marked_nav, bought]
    )
    assert result.turnover.loc[trade, "Strategy"] == pytest.approx((sold + bought) / marked_nav)
    assert result.fees.loc[trade] == pytest.approx((sold + bought) * .01)
    assert result.cash.loc[trade] == pytest.approx(0.0)
    assert result.equity.loc[trade, "Strategy"] == pytest.approx(marked_nav - (sold + bought) * .01)


def test_ensemble_cli_reports_requested_checks(monkeypatch, capsys, snapshot):
    monkeypatch.setattr(data_loader, "load_prices", lambda **_: snapshot)
    script = Path(__file__).resolve().parents[1] / "5_run_ensemble_experiments.py"
    monkeypatch.setattr(sys, "argv", [str(script)])
    runpy.run_path(str(script), run_name="__main__")

    report = capsys.readouterr().out
    for label in ("SPY/SHY 50/50", "126 日动量 + 缓冲", "复合动量 + 缓冲", "最大回撤在 20% 以内", "夏普高于 50/50"):
        assert report.count(label) == 3


@pytest.mark.parametrize(
    "offense,tlt,gld,expected",
    [
        ((120, 110), 130, 150, {"SPY": .5, "QQQ": .5}),
        ((120, 100), 130, 110, {"SPY": .5, "TLT": .5}),
        ((100, 90), 110, 130, {"GLD": 1.0}),
        ((100, 90), 130, 130, {"TLT": 1.0}),
        ((100, 90), 100, 90, {"SHY": 1.0}),
    ],
)
def test_defensive_rotation_routes_only_unused_offensive_weight(snapshot, offense, tlt, gld, expected):
    date = pd.Timestamp("2020-01-31")
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=DUAL_UNIVERSE_ETFS)
    prices.loc[date, ["SPY", "QQQ", "TLT", "GLD", "SHY"]] = [*offense, tlt, gld, 200]
    config = MonthlyConfig(ensemble_momentum=True, defensive_rotation=True)
    signal = compute_signals(prices, snapshot.calendar, config).targets.loc[date]
    assert signal[signal > 0].to_dict() == pytest.approx(expected)


def test_defensive_rotation_executes_next_close_and_ignores_future_prices(snapshot):
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=DUAL_UNIVERSE_ETFS)
    signal = pd.Timestamp("2020-01-31")
    execution = pd.Timestamp("2020-02-03")
    first_return = pd.Timestamp("2020-02-04")
    prices.loc[signal:, "GLD"] = 110
    prices.loc[execution:, "GLD"] = 120
    prices.loc[first_return:, "GLD"] = 132
    config = MonthlyConfig(ensemble_momentum=True, defensive_rotation=True, rebalance_buffer=.05)
    result = run_backtest(replace(snapshot, adjusted=prices), config)
    assert result.weights.loc[execution, "SHY"] == pytest.approx(1)
    assert result.weights.loc[execution, "GLD"] == 0
    assert result.fees.loc[signal] == 0
    assert result.returns.loc[execution, "Strategy"] < 0
    assert result.weights.loc[first_return, "GLD"] == pytest.approx(1)
    assert result.returns.loc[first_return, "Strategy"] == pytest.approx(.10)
    assert result.fees.loc[execution] > 0
    prices.loc[execution:, "TLT"] *= 2
    changed = run_backtest(replace(snapshot, adjusted=prices), config)
    assert_frame_equal(result.targets.loc[:signal], changed.targets.loc[:signal])


def test_defensive_cli_uses_seven_etf_cache_and_reports_comparisons(monkeypatch, capsys, snapshot):
    prices = snapshot.adjusted.assign(TLT=100.0, GLD=100.0)

    def load(cache_path, *, refresh, tickers):
        assert cache_path == DEFENSIVE_CACHE
        assert tickers == DUAL_UNIVERSE_ETFS
        return replace(snapshot, adjusted=prices)

    monkeypatch.setattr(data_loader, "load_prices", load)
    script = Path(__file__).resolve().parents[1] / "6_run_defensive_experiments.py"
    monkeypatch.setattr(sys, "argv", [str(script)])
    runpy.run_path(str(script), run_name="__main__")

    report = capsys.readouterr().out
    for label in ("SPY/SHY 50/50", "SHY 兜底", "TLT/GLD 防守轮动", "最大回撤在 20% 以内"):
        assert report.count(label) == 2


def test_daily_trailing_stop_uses_holding_peak_and_waits_for_next_month(snapshot):
    prices = snapshot.adjusted.loc[:"2010-02-03"].copy()
    prices.loc[:, :] = 100.0
    prices.loc["2010-01-05", "QQQ"] = 120.0
    prices.loc["2010-01-06", "QQQ"] = 102.0  # Exactly 15% below peak.
    prices.loc["2010-01-07", "QQQ"] = 100.0
    prices.loc["2010-01-08", "QQQ"] = 90.0
    prices.loc["2010-02-01":, "QQQ"] = 95.0  # Below the prior holding's stop level.
    targets = pd.DataFrame(0.0, index=pd.to_datetime(["2009-12-31", "2010-01-29"]), columns=MONTHLY_ETFS)
    targets[["SPY", "QQQ"]] = .5
    config = MonthlyConfig(daily_trailing_stop=True, rebalance_buffer=.05, transaction_cost=.01)
    result = run_backtest(replace(snapshot, adjusted=prices), config, targets=targets)

    assert result.risk_events.to_dict("records") == [{
        "signal_date": pd.Timestamp("2010-01-07"), "execution_date": pd.Timestamp("2010-01-08"),
        "symbol": "QQQ", "macro_stop": False, "trailing_stop": True,
    }]
    assert result.turnover.loc["2010-01-07", "Strategy"] == 0
    sold = .50 / 1.01 * .9
    bought = sold * .99 / 1.01
    assert result.position_values.loc["2010-01-08", ["SPY", "QQQ", "SHY"]].tolist() == pytest.approx(
        [.50 / 1.01, 0, bought]
    )
    assert result.turnover.loc["2010-01-08", "Strategy"] == pytest.approx((sold + bought) / (.95 / 1.01))
    assert result.fees.loc["2010-01-08"] == pytest.approx((sold + bought) * .01)
    assert result.position_values.loc["2010-01-08":"2010-01-29", "QQQ"].eq(0).all()
    assert result.position_values.loc["2010-02-01", "QQQ"] > 0


def test_daily_macro_stop_at_month_end_overrides_next_close_rebalance(snapshot):
    prices = snapshot.adjusted.loc[:"2010-02-02"].reindex(columns=DUAL_UNIVERSE_ETFS).copy()
    prices.loc[:, :] = 100.0
    prices.loc["2010-01-29", "SPY"] = 90.0
    targets = pd.DataFrame(0.0, index=pd.to_datetime(["2009-12-31", "2010-01-29"]), columns=DUAL_UNIVERSE_ETFS)
    targets[["QQQ", "GLD"]] = .5
    config = MonthlyConfig(ensemble_momentum=True, defensive_rotation=True, rebalance_buffer=.05, daily_macro_stop=True)
    result = run_backtest(replace(snapshot, adjusted=prices), config, targets=targets)

    assert result.risk_events.to_dict("records") == [{
        "signal_date": pd.Timestamp("2010-01-29"), "execution_date": pd.Timestamp("2010-02-01"),
        "symbol": "QQQ", "macro_stop": True, "trailing_stop": False,
    }]
    assert result.position_values.loc["2010-01-29", "QQQ"] > 0
    assert result.position_values.loc["2010-02-01", "QQQ"] == 0
    assert result.position_values.loc["2010-02-01", "SHY"] > 0
    assert result.position_values.loc["2010-02-01", "GLD"] == result.position_values.loc["2010-01-29", "GLD"]
    np.testing.assert_allclose(result.equity["Strategy"], result.position_values.sum(axis=1) + result.cash)


def test_daily_risk_cli_reports_comparisons(monkeypatch, capsys, snapshot):
    prices = snapshot.adjusted.assign(TLT=100.0, GLD=100.0)
    monkeypatch.setattr(data_loader, "load_prices", lambda *_, **__: replace(snapshot, adjusted=prices))
    script = Path(__file__).resolve().parents[1] / "7_run_intra_month_risk.py"
    monkeypatch.setattr(sys, "argv", [str(script)])
    runpy.run_path(str(script), run_name="__main__")

    report = capsys.readouterr().out
    for label in ("双池月度原版", "双池＋宏观熔断", "双池＋追踪止损", "双池＋两项日度风控"):
        assert report.count(label) == 3
    assert "2020 年 3 月" in report and "20% 以内" in report


@pytest.mark.parametrize(
    "spy_close,defensive_close,expected",
    [(90, 110, {"GLD": 1.0}), (100, 90, {"SHY": 1.0}), (110, 110, {"QQQ": .5, "IWM": .5})],
)
def test_month_end_regime_blocks_entry_at_or_below_sma(snapshot, spy_close, defensive_close, expected):
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=DUAL_UNIVERSE_ETFS)
    signal = pd.Timestamp("2020-01-31")
    execution = pd.Timestamp("2020-02-03")
    prices.loc[signal:, ["SPY", "QQQ", "IWM", "GLD"]] = [spy_close, 120, 115, defensive_close]
    config = MonthlyConfig(
        ensemble_momentum=True, defensive_rotation=True, rebalance_buffer=.05,
        daily_macro_stop=True, daily_trailing_stop=True, monthly_regime_block=True,
    )
    result = run_backtest(replace(snapshot, adjusted=prices), config)
    control = compute_signals(prices, snapshot.calendar, replace(config, monthly_regime_block=False))
    assert control.targets.loc[signal, list(RISK_ETFS)].sum() == pytest.approx(1.0)
    target = result.targets.loc[signal]
    assert target[target > 0].to_dict() == pytest.approx(expected)
    positions = result.position_values.loc[execution]
    assert set(positions[positions > 0].index) == set(expected)
    if spy_close <= 100:
        assert result.position_values.loc[execution:"2020-02-27", list(RISK_ETFS)].eq(0).all().all()

    prices.loc[execution:, "SPY"] *= 2
    revised = compute_signals(prices, snapshot.calendar, config)
    assert_frame_equal(result.targets.loc[:signal], revised.targets.loc[:signal])


@pytest.mark.parametrize(
    "spy_close,tlt_close,gld_close,winner",
    [(90, 109, 106, "GLD"), (100, 110, 106, "GLD"), (90, 109, 100, "SHY"),
     (90, 111, 106, "TLT"), (110, 109, 106, "TLT")],
)
def test_defensive_trend_filter_uses_each_etfs_own_sma(snapshot, spy_close, tlt_close, gld_close, winner):
    signal = pd.Timestamp("2020-01-31")
    execution = pd.Timestamp("2020-02-03")
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=DUAL_UNIVERSE_ETFS)
    day = prices.index.get_loc(signal)
    prices.iloc[day - 199:day, prices.columns.get_loc("TLT")] = 110.0
    prices.loc[prices.index[[day - 63, day - 126]], "TLT"] = 100.0
    prices.loc[prices.index[day - 1], "TLT"] = 130.0  # Prior 199 TLT closes average exactly 110.
    prices.loc[signal:, ["SPY", "TLT", "GLD"]] = [spy_close, tlt_close, gld_close]
    config = MonthlyConfig(
        ensemble_momentum=True, defensive_rotation=True, rebalance_buffer=.05,
        daily_macro_stop=True, daily_trailing_stop=True, monthly_regime_block=True,
        defensive_trend_filter=True,
    )
    signals = compute_signals(prices, snapshot.calendar, config)
    assert signals.momentum.loc[signal, "TLT"] > max(0, signals.momentum.loc[signal, "GLD"])
    result = run_backtest(replace(snapshot, adjusted=prices), config)
    expected = {winner: 1.0} if spy_close <= 100 else {"SPY": .5, winner: .5}
    target = result.targets.loc[signal]
    assert target[target > 0].to_dict() == pytest.approx(expected)
    if spy_close <= 100 and winner != "TLT":
        assert result.position_values.loc[execution, "TLT"] == 0

    prices.loc[execution:, ["SPY", "TLT", "GLD"]] *= 2
    revised = compute_signals(prices, snapshot.calendar, config)
    assert_frame_equal(result.targets.loc[:signal], revised.targets.loc[:signal])


@pytest.mark.parametrize(
    "recent_close,prior_close,spy_close,holdings",
    [(90, 110, 120, {"GLD": 1.0}), (100, 100, 100, {"GLD": 1.0}),
     (110, 100, 120, {"QQQ": .5, "IWM": .5}), (110, 100, 95, {"GLD": 1.0})],
)
def test_dual_sma_requires_both_month_end_conditions(snapshot, recent_close, prior_close, spy_close, holdings):
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=DUAL_UNIVERSE_ETFS)
    signal = pd.Timestamp("2020-01-31")
    execution = pd.Timestamp("2020-02-03")
    day = prices.index.get_loc(signal)
    prices.iloc[day - 199:day - 49, prices.columns.get_loc("SPY")] = prior_close
    prices.iloc[day - 49:day, prices.columns.get_loc("SPY")] = recent_close
    prices.loc[signal:, ["SPY", "QQQ", "IWM", "GLD"]] = [spy_close, 140, 135, 110]
    config = MonthlyConfig(
        ensemble_momentum=True, defensive_rotation=True, rebalance_buffer=.05,
        daily_macro_stop=True, daily_trailing_stop=True, monthly_regime_block=True,
        defensive_trend_filter=True, dual_sma_confirmation=True,
    )
    result = run_backtest(replace(snapshot, adjusted=prices), config)
    target = result.targets.loc[signal]
    assert target[target > 0].to_dict() == pytest.approx(holdings)
    if recent_close == 90:
        sma200 = (150 * 110 + 49 * 90 + 120) / 200
        sma50 = (49 * 90 + 120) / 50
        assert sma50 < sma200 < spy_close
        control = compute_signals(prices, snapshot.calendar, replace(config, dual_sma_confirmation=False))
        assert control.targets.loc[signal, ["QQQ", "IWM"]].to_list() == pytest.approx([.5, .5])
        assert result.position_values.loc[execution, ["QQQ", "IWM"]].eq(0).all()
        prices.loc[execution:, "SPY"] *= 2
        revised = compute_signals(prices, snapshot.calendar, config)
        assert_frame_equal(result.targets.loc[:signal], revised.targets.loc[:signal])


@pytest.mark.parametrize("top_k,qualified", [(3, 4), (4, 4), (4, 2)])
def test_sector_rotation_allocates_equal_slots_and_reserves_spy_for_regime(snapshot, top_k, qualified):
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=SECTOR_COMPARISON_ETFS)
    signal = pd.Timestamp("2020-01-31")
    ranked = ["XLK", "XLV", "XLF", "XLE"][:qualified]
    prices.loc[signal, ["SPY", "QQQ", "GLD"]] = [200, 300, 110]
    prices.loc[signal, ranked] = [150, 140, 130, 120][:qualified]
    config = MonthlyConfig(
        sector_rotation=True, top_k=top_k, ensemble_momentum=True, defensive_rotation=True,
        monthly_regime_block=True, defensive_trend_filter=True, dual_sma_confirmation=True,
    )
    signals = compute_signals(prices, snapshot.calendar, config)
    expected = dict.fromkeys(ranked[:top_k], 1 / top_k)
    if qualified < top_k:
        expected["GLD"] = (top_k - qualified) / top_k
    target = signals.targets.loc[signal]
    assert "SPY" not in signals.targets.columns and "QQQ" not in signals.targets.columns
    assert target[target > 0].to_dict() == pytest.approx(expected)


def test_sector_rotation_uses_configured_risk_pool_for_daily_exit(snapshot):
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=SECTOR_COMPARISON_ETFS)
    signal = pd.Timestamp("2020-01-31")
    entry = pd.Timestamp("2020-02-03")
    prices.loc[signal:, "SPY"] = 110.0
    prices.loc[signal:, ["XLK", "XLV", "XLF"]] = [130, 125, 120]
    prices.loc["2020-02-05":, "XLK"] = 105.0
    config = MonthlyConfig(
        sector_rotation=True, top_k=3, ensemble_momentum=True, defensive_rotation=True,
        monthly_regime_block=True, defensive_trend_filter=True, dual_sma_confirmation=True,
        daily_macro_stop=True, daily_trailing_stop=True, rebalance_buffer=.05,
    )
    result = run_backtest(replace(snapshot, adjusted=prices), config, start_date=entry)
    assert result.returns.index[0] == entry
    assert result.weights.iloc[0].eq(0).all()
    assert result.risk_events.iloc[0].to_dict() == {
        "symbol": "XLK", "signal_date": pd.Timestamp("2020-02-05"),
        "execution_date": pd.Timestamp("2020-02-06"), "macro_stop": False, "trailing_stop": True,
    }
    assert result.position_values.loc["2020-02-06", "XLK"] == 0
    assert result.position_values.loc["2020-02-06", "SHY"] > 0
    assert result.fees.loc["2020-02-06"] > 0


def test_sector_inverse_volatility_weights_top_three_and_caps_lowest_volatility(snapshot):
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=SECTOR_COMPARISON_ETFS)
    signal = pd.Timestamp("2020-01-31")
    prices.loc[signal, ["XLK", "XLV", "XLF"]] = [130.0, 120.0, 110.0]
    config = MonthlyConfig(
        top_k=3, ensemble_momentum=True, defensive_rotation=True, sector_rotation=True,
        sector_inverse_volatility=True,
    )
    signals = compute_signals(prices, snapshot.calendar, config)

    # Each asset has 59 flat daily returns and one jump of 30%, 20% or 10%.
    expected_vol = np.array([.3, .2, .1]) * np.sqrt(252 / 60)
    assert signals.volatility.loc[signal, ["XLK", "XLV", "XLF"]].tolist() == pytest.approx(expected_vol)
    target = signals.targets.loc[signal]
    # XLF would get 6/11, then the cap leaves half the portfolio for XLK and XLV in a 2:3 ratio.
    assert target[target > 1e-12].to_dict() == pytest.approx({"XLK": .2, "XLV": .3, "XLF": .5})


@pytest.mark.parametrize("stop_drawdown,expected_industry", [(.15, "XLE"), (.20, "XLK")])
def test_sector_rank_bonus_uses_actual_positions_after_stop(snapshot, stop_drawdown, expected_industry):
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=SECTOR_COMPARISON_ETFS)
    initial_signal = pd.Timestamp("2020-01-31")
    next_signal = pd.Timestamp("2020-02-28")
    entry = pd.Timestamp("2020-02-03")
    prices.loc[initial_signal:, ["XLK", "XLV", "XLF"]] = [120.0, 140.0, 130.0]
    prices.loc["2020-02-05", "XLK"] = 150.0
    prices.loc[next_signal:, "XLE"] = 121.0
    config = MonthlyConfig(
        top_k=3, ensemble_momentum=True, defensive_rotation=True, sector_rotation=True,
        sector_rank_hysteresis=True, daily_trailing_stop=True, trailing_stop_drawdown=stop_drawdown,
        rebalance_buffer=.05,
    )
    result = run_backtest(replace(snapshot, adjusted=prices), config, start_date=entry)

    assert result.targets.loc[initial_signal, "XLK"] == pytest.approx(1 / 3)
    assert bool(result.position_values.loc[next_signal, "XLK"] > 0) == (expected_industry == "XLK")
    assert result.targets.loc[next_signal, expected_industry] == pytest.approx(1 / 3)
    other = "XLE" if expected_industry == "XLK" else "XLK"
    assert result.targets.loc[next_signal, other] == 0
    if stop_drawdown == .20:
        assert result.risk_events.empty  # The drop from 150 to 120 is exactly 20%.
    else:
        assert result.risk_events["execution_date"].tolist() == [pd.Timestamp("2020-02-07")]


def test_missing_prewarm_is_rejected(snapshot):
    short = replace(snapshot, adjusted=snapshot.adjusted.loc["2009-12-01":])
    with pytest.raises(ValueError, match="pre-warm"):
        run_backtest(short, MonthlyConfig())


def test_sharpe_uses_daily_excess_returns():
    daily = pd.Series([.001, -.009, .011])
    actual = performance(daily, pd.Series([1., 0., 0.]), MonthlyConfig())
    expected = (.001 - .02 / 252) / .01 * np.sqrt(252)
    assert actual["Sharpe Ratio"] == pytest.approx(expected)
    assert actual["Max Drawdown (%)"] == pytest.approx(-.9)


def test_cash_buffer_and_deltas():
    weights = pd.Series([.5, 0, 0, 0, .5], index=list(MONTHLY_ETFS))
    price = pd.Series([100.] * 5, index=list(MONTHLY_ETFS))
    holdings = parse_holdings("SPY:37,SHY:64")
    worksheet = build_order_sheet(weights, price, Decimal("10100"), .01, holdings)
    table = worksheet.table
    assert table["Target shares"].tolist() == [49, 0, 0, 0, 49]
    assert table.loc["SPY", "Trade delta"] == "+BUY 12"
    assert table.loc["SHY", "Trade delta"] == "-SELL 15"
    assert table.loc["SPY", "Current weight (%)"] == pytest.approx(100 * 3700 / 10100)
    assert table.loc["SPY", "Target delta (USD)"] == pytest.approx(1298.825)
    assert table.loc["SHY", "Trade value (USD)"] == -1500
    assert worksheet.modeled_fees == pytest.approx(Decimal("1.35"))
    assert worksheet.estimated_cash == pytest.approx(Decimal("298.65"))
    assert worksheet.estimated_cash >= worksheet.cash_reserve
    assert "Trade delta" not in build_order_sheet(weights, price, Decimal("10000"), .005).table
    with pytest.raises(ValueError, match="market values exceed equity"):
        build_order_sheet(weights, price, Decimal("10000"), .005, holdings)
    with pytest.raises(ValueError):
        parse_holdings("SPY:1,SPY:2")


@pytest.mark.parametrize("quotes", ["SPY:100", "SPY:0", "SPY:NaN", "SPY:100,SPY:100", "SPY:abc"])
def test_incomplete_or_invalid_manual_prices(quotes):
    with pytest.raises(ValueError):
        parse_close_prices(quotes)


def test_monthly_cli_uses_manual_prices_and_lists_sells_first(monkeypatch, capsys, snapshot):
    prices = pd.DataFrame(100.0, index=snapshot.adjusted.index, columns=SECTOR_COMPARISON_ETFS)
    prices.loc["2020-02-28":, ["SPY", "XLK", "XLV", "XLF"]] = [120, 130, 130, 130]
    monkeypatch.setattr(data_loader, "load_prices", lambda *_, **__: replace(snapshot, adjusted=prices))
    script = Path(__file__).resolve().parents[1] / "3_monthly_signal.py"
    closes = ",".join(f"{symbol}:100" for symbol in FROZEN_SECTOR_CONFIG.tickers)
    monkeypatch.setattr(sys, "argv", [
        str(script), "--capital", "10000", "--holdings", "XLK:31,SHY:30",
        "--prices", closes, "--price-date", "2020-03-12",
    ])
    runpy.run_path(str(script), run_name="__main__")

    report = capsys.readouterr().out
    assert "manual 2020-03-12" in report
    assert "计划成交日已过" in report
    assert report.index("[SELL] 30 shares of SHY") < report.index("[BUY] 33 shares of XLV")
    assert "XLK 跳过交易：差值在缓冲带内" in report
    assert "预留目标 $50.00" in report


def test_buffered_worksheet_holds_exact_boundary_and_caps_buys_after_fees():
    target = pd.Series({"XLK": .50, "XLV": .50, "SHY": 0.0})
    closes = pd.Series(100.0, index=target.index)
    worksheet = build_order_sheet(
        target, closes, Decimal("10000"), .005, {"XLK": 55, "SHY": 45}, rebalance_buffer=.05,
    )
    assert worksheet.table["Inside buffer"].to_dict() == {"XLK": True, "XLV": False, "SHY": False}
    assert worksheet.table["Trade shares"].to_dict() == {"XLK": 0, "XLV": 44, "SHY": -45}
    assert worksheet.modeled_fees == Decimal("4.45")
    assert worksheet.estimated_cash == Decimal("95.55")
    assert worksheet.estimated_cash >= worksheet.cash_reserve


def test_latest_session_uses_exchange_early_close():
    assert data_loader.latest_completed_session(pd.Timestamp("2024-11-29 17:59Z")) == pd.Timestamp("2024-11-27")
    assert data_loader.latest_completed_session(pd.Timestamp("2024-11-29 18:00Z")) == pd.Timestamp("2024-11-29")


def test_cache_refreshes_complete_history_and_preserves_old_file_on_failure(snapshot, tmp_path, monkeypatch):
    current = pd.Timestamp("2020-03-12 22:00Z")
    adjusted = snapshot.adjusted.copy()
    for column in data_loader.QUOTE_COLUMNS:
        adjusted[column] = np.nan
    adjusted.loc[adjusted.index[-1], data_loader.QUOTE_COLUMNS] = 101
    revisions = iter([adjusted, adjusted * 2, adjusted * 3, adjusted.iloc[1:]])
    calls = []

    def download(session, cache_dir, tickers, *, start_date):
        assert tickers == MONTHLY_ETFS
        assert start_date == "2008-06-01"
        calls.append(session)
        return next(revisions)

    monkeypatch.setattr(data_loader, "download_snapshot", download)
    cache = tmp_path / "prices.csv"
    initial = data_loader.load_prices(cache, now=current)
    os.utime(cache, (current.timestamp(), current.timestamp()))
    assert_frame_equal(data_loader.load_prices(cache, now=current).adjusted, initial.adjusted)
    assert len(calls) == 1
    forced = data_loader.load_prices(cache, now=current, refresh=True)
    assert forced.adjusted.iloc[0, 0] == pytest.approx(2 * initial.adjusted.iloc[0, 0])
    os.utime(cache, (current.timestamp() - 86_401, current.timestamp() - 86_401))
    expired = data_loader.load_prices(cache, now=current)
    assert expired.adjusted.iloc[0, 0] == pytest.approx(3 * initial.adjusted.iloc[0, 0])
    before = cache.read_bytes()
    with pytest.raises(ValueError, match="expected trading"):
        data_loader.load_prices(cache, now=current, refresh=True)
    assert cache.read_bytes() == before
