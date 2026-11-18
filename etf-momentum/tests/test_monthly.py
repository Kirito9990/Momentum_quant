"""Hand checks and regressions for the monthly research and worksheet."""

import os
from dataclasses import replace
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from etf_momentum import data_loader
from etf_momentum.backtest_engine import performance, run_backtest, sensitivity
from etf_momentum.config import MONTHLY_ETFS, MonthlyConfig, SENSITIVITY_LOOKBACKS, SENSITIVITY_TOP_K
from etf_momentum.data_loader import PriceSnapshot, trading_calendar
from etf_momentum.order_sheet import build_order_sheet, parse_holdings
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


def test_pre_warm_and_strict_shift(snapshot):
    config = MonthlyConfig()
    result = run_backtest(snapshot, config)
    assert result.returns.index[0] == pd.Timestamp("2010-01-04")
    np.testing.assert_allclose(result.weights.iloc[0], result.targets.loc["2009-12-31"])
    assert result.turnover.iloc[0].tolist() == [1, 1]
    changed = snapshot.adjusted.copy()
    target_day = pd.Timestamp("2020-01-31")
    changed.loc[target_day:, "IWM"] *= 2
    revised = run_backtest(replace(snapshot, adjusted=changed), config)
    assert_frame_equal(result.weights.loc[:target_day], revised.weights.loc[:target_day])
    assert revised.weights.loc["2020-02-03", "IWM"] == .5
    daily = changed.pct_change().loc["2020-02-03"]
    w = revised.weights.loc["2020-02-03"]
    turnover = (w - revised.weights.loc[target_day]).abs().sum()
    assert revised.returns.loc["2020-02-03", "Strategy"] == pytest.approx(
        w @ daily - turnover * config.transaction_cost
    )
    assert_frame_equal(result.returns.loc[:"2020-01-30"], revised.returns.loc[:"2020-01-30"])


def test_all_grid_variants_share_start(snapshot):
    table = sensitivity(snapshot, MonthlyConfig(), SENSITIVITY_LOOKBACKS, SENSITIVITY_TOP_K)
    assert len(table) == 8
    assert table["First session"].unique().tolist() == ["2010-01-04"]
    assert table["OOS Sharpe Ratio"].notna().all()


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
    holdings = parse_holdings("SPY:100,SHY:20")
    table = build_order_sheet(weights, price, Decimal("10000"), .005, holdings)
    assert table["Target shares"].tolist() == [49, 0, 0, 0, 49]
    assert table.loc["SPY", "Trade delta"] == "-SELL 51"
    assert table.loc["SHY", "Trade delta"] == "+BUY 29"
    assert "Trade delta" not in build_order_sheet(weights, price, Decimal("10000"), .005)
    with pytest.raises(ValueError):
        parse_holdings("SPY:1,SPY:2")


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

    def download(session, cache_dir):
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
