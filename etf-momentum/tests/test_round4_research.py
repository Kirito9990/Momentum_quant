"""Calendar, simulation financing and causal ETF research checks."""

from dataclasses import replace
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from etf_momentum.config import SECTOR_ETFS
from etf_momentum.data_loader import trading_calendar
from etf_momentum.round4_competition import (
    V1, demo_book, hold_gate, numeric_participation, parse_book, sample_indices, scenario, sessions,
)
from etf_momentum.round4_neutral import make_experiment, residual_signal, shadow_book, spread_target


def test_contest_close_boundaries_and_full_observed_nav():
    dates = sessions()
    assert str(dates[0].date()) == "2026-10-26"
    assert str(dates[-1].date()) == "2027-01-26"
    assert pd.Timestamp("2026-11-26") not in dates
    assert pd.Timestamp("2026-11-27") in dates
    marks = pd.Series({"XLP": 50., "XLV": 50., "XLE": 50., "SHY": 50.})
    _, data, setup = demo_book(dates[:4], marks)
    with pytest.raises(ValueError, match="full contest"):
        parse_book(data.iloc[1:], setup, marks)
    data.loc[0, ["holding_rate", "turnover", "had_trade"]] = [0, np.nan, np.nan]
    book = parse_book(data, setup, marks)
    assert numeric_participation(book.history)["observed_empty_sessions"] is None
    assert hold_gate(.5, .2, 10) == "passes_numeric_proxy"
    assert hold_gate(.49, .2, 10) == "fails_numeric_proxy"
    assert hold_gate(None, 1, None) == "passes_numeric_proxy"


def test_manual_known_cash_and_holdings_reconcile():
    marks = pd.Series({"XLP": 50., "XLV": 50., "XLE": 50.})
    _, data, setup = demo_book(sessions()[:4], marks)
    setup["settled_cash"] += 80
    with pytest.raises(ValueError, match="reconciliation"):
        parse_book(data, setup, marks)


def test_simulated_switch_uses_whole_shares_and_no_same_close_proceeds():
    dates = sessions()
    marks = pd.Series({"XLP": 100., "XLV": 100., "XLE": 100., "SHY": 100.})
    book, _, _ = demo_book(dates[:4], marks)
    # Leave only 100 cash at the first close; switching 79,000 requires old position proceeds.
    book = replace(book, holdings={"XLP": 790}, settled_cash=Decimal(100), last_actual_nav=79100.)
    symbols = list(marks.index)
    factors = np.ones((3, len(symbols)))
    target = {"SHY": .995}
    early = scenario(book, dates[4:7], dates, factors, symbols, [None] * 3, target, "B_dual", 5, 1)
    late = scenario(book, dates[4:7], dates, factors, symbols, [None] * 3, target, "B_dual", 5, 2)
    stayed = scenario(book, dates[4:7], dates, factors, symbols, [None] * 3, None, V1, 5, 1)
    assert early["future_holding_incl_SHY"] > late["future_holding_incl_SHY"]
    assert early["future_holding_excl_SHY"] == 0
    assert early["one_off_switch_fee_fraction"] > 0
    assert early["future_rejected_integer_legs"] == 0
    assert stayed["total_fee_fraction"] == 0 and stayed["remaining_return"] == pytest.approx(0)


def test_paired_draws_include_starts_and_keep_contiguous_blocks():
    draws = list(sample_indices(200, 23))
    assert [d[2] for d in draws if d[0] == "historical"] == list(range(0, 178, 5))
    assert len([d for d in draws if d[0] == "blocks"]) == 450
    sample = next(d for d in draws if d[0] == "blocks" and d[1] == 10)
    assert np.diff(sample[3][:10]).tolist() == [1] * 9
    assert np.diff(sample[3][10:20]).tolist() == [1] * 9


def test_residual_coefficients_use_disjoint_history():
    dates = pd.bdate_range("2023-01-01", periods=200)
    rng = np.random.default_rng(91)
    values = pd.DataFrame(rng.normal(0, .01, size=(len(dates), 1 + len(SECTOR_ETFS))),
                          index=dates, columns=["SPY", *SECTOR_ETFS])
    original = residual_signal(values, 155, 5)
    changed = values.copy()
    changed.iloc[156:] += .4
    pd.testing.assert_series_equal(original, residual_signal(changed, 155, 5))
    changed.iloc[155, changed.columns.get_loc("XLK")] += .03
    assert residual_signal(changed, 155, 5).at["XLK"] - original.at["XLK"] == pytest.approx(.03)


def test_shadow_cost_accounting_zero_beta_is_not_presumed_and_gross_is_capped():
    dates = pd.bdate_range("2023-01-01", periods=5)
    features = pd.Series(np.arange(len(SECTOR_ETFS)), index=SECTOR_ETFS)
    target = spread_target(features)
    assert target.sum() == pytest.approx(0.)
    assert abs(target).sum() == pytest.approx(1.)
    returns = pd.DataFrame(0., index=dates, columns=SECTOR_ETFS)
    returns.loc[dates[2], SECTOR_ETFS[-1]] = .10
    returns.loc[dates[2], SECTOR_ETFS[0]] = .50
    ledger, _ = shadow_book(returns, {dates[1]: target}, .001, .01)
    assert ledger.at[dates[0], "return"] == 0.
    assert ledger.at[dates[2], "short_pnl"] < 0
    assert ledger.gross_exposure.le(1. + 1e-12).all()
    np.testing.assert_allclose(ledger["return"],
                               ledger.long_pnl + ledger.short_pnl - ledger.execution_fee - ledger.borrow_fee, atol=1e-12)


def test_signal_and_execution_labels_remain_separate_at_snapshot_end():
    calendar = trading_calendar(pd.Timestamp("2019-08-26"), "2018-06-19")
    dates = calendar[calendar <= "2019-08-26"]
    rng = np.random.default_rng(72)
    prices = pd.DataFrame(100 * np.exp(rng.normal(0., .01, (len(dates), 12)).cumsum(axis=0)),
                          index=dates, columns=["SPY", *SECTOR_ETFS])
    entries, signals, labels = make_experiment(prices, calendar)
    assert pd.Timestamp("2019-08-26") in entries["A_relative"]
    assert (signals.first_execution > signals.signal_date).all()
    assert (labels.exit_close > labels.entry_close).all()
    assert labels.exit_close.max() == prices.index[-1]
    assert not labels.entry_close.eq(pd.Timestamp("2019-08-26")).any()
