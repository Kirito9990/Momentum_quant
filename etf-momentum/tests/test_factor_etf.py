import numpy as np
import pandas as pd
import pytest

from etf_momentum.factor_etf import FACTORS, TICKERS, cap_map, invest, plans, risk_alloc, sleeves, unit


def test_risk_caps_and_erc_budget_with_binding_cap():
    weights = cap_map(np.array([9., 1., 1., 1., 1.]))
    assert weights.sum() == pytest.approx(1.)
    assert weights.min() > 0 and weights.max() == pytest.approx(.35)
    cov = np.diag([.0001, .002, .002, .002, .002])
    inverse, erc, fallback, residual = risk_alloc(cov)
    assert not fallback
    assert abs(erc.sum()-1) < 1e-8
    assert erc.max() <= .35000001
    assert np.isfinite(residual) and inverse.sum() == pytest.approx(1.)


def test_close_execution_uses_only_earlier_target_and_preserves_book():
    days = pd.bdate_range("2024-02-01", periods=4)
    values = pd.DataFrame(100., index=days, columns=TICKERS)
    values.loc[days[1]:, "MTUM"] = 200.
    values.loc[days[2]:, "MTUM"] = 220.
    signals = {days[0]: unit("MTUM")}
    rebalanced = invest(values,days[0],signals,unit("SHY"),.001)
    book = rebalanced.book
    assert book.weights.loc[days[0],"SHY"] > .999
    assert book.weights.loc[days[1],"MTUM"] > .999
    assert book.daily.loc[days[1],"return"] < 0
    assert book.daily.loc[days[2],"return"] == pytest.approx(.10)
    np.testing.assert_allclose(rebalanced.contributions.sum(axis=1),book.daily["return"],atol=2e-14)
    turnover = (book.weights.sum(axis=1)+book.daily.cash_weight)
    np.testing.assert_allclose(turnover,1)
    assert len(book.trades.query("ticker == 'MTUM'")) == 1


def test_active_ranking_is_point_in_time_with_defense_and_caps():
    days = pd.bdate_range("2020-01-01", periods=580)
    prices = pd.DataFrame({name:100*np.exp(np.arange(len(days))*rate)
                           for name,rate in zip(TICKERS,[.001,.001,.0003,0.,0.,.0006,0.])},index=days)
    full, _ = plans(prices)
    prefix, _ = plans(prices.iloc[:450])
    for date,w in prefix["F4"].items():
        np.testing.assert_allclose(w,full["F4"][date])
        assert w[TICKERS.index(FACTORS[0])] == .5 and w[TICKERS.index(FACTORS[1])] == .5
    weak = prices.copy()
    weak.loc[:,list(FACTORS)] = 100.
    under, _ = plans(weak)
    assert all(np.array_equal(w,unit("SHY")) for w in under["F4"].values())


def test_held_sleeves_drift_without_extra_rebalance():
    date = pd.bdate_range("2026-01-05",periods=2)
    a = pd.Series([.10,.10],index=date)
    b = pd.Series([-.10,-.10],index=date)
    result = sleeves(a,b,.5)
    assert result.iloc[0] == pytest.approx(0.)
    assert result.iloc[1] == pytest.approx(.01)

def test_zero_volume_day_marks_but_does_not_trade_the_affected_leg():
    days = pd.bdate_range("2024-02-01", periods=4)
    flat = pd.DataFrame(100., index=days, columns=TICKERS)
    volumes = pd.DataFrame(True, index=days, columns=TICKERS)
    volumes.loc[days[1], "MTUM"] = False
    rebalance = invest(flat, days[0], {days[0]: unit("MTUM")}, unit("SHY"), .001, volume_ok=volumes)
    assert rebalance.book.daily.at[days[1], "no_volume_trade_legs"] == 1
    assert rebalance.book.weights.MTUM.eq(0).all()
    assert rebalance.book.daily.at[days[1], "cash_weight"] == pytest.approx(1.)
