import numpy as np
import pandas as pd
import pytest

from etf_momentum.intraday_overnight import (
    block_indices, break_even_bps, complete_common_history, decompose, gap_summary, holm,
    overnight_net, paired_inference, prediction_panel,
)


def prices(count=25):
    dates = pd.bdate_range("2020-01-01", periods=count)
    close = np.arange(count) + 50.0
    return pd.DataFrame({
        "Open": close - 1, "High": close + 1, "Low": close - 2, "Close": close,
        "Adj Close": close, "Volume": 10, "Dividends": 0, "Capital Gains": 0, "Stock Splits": 0,
    }, index=dates)


def test_split_dividend_and_attribution_by_hand():
    frame = prices(3)
    frame.loc[frame.index[1], ["Stock Splits", "Dividends"]] = [2, 1]
    result = decompose(frame)
    assert result.iloc[0]["nominal_close"] == 100
    assert result.iloc[1]["nominal_open"] == 50
    assert result.iloc[1]["gap"] == 0
    assert result.iloc[1]["overnight_distribution"] == pytest.approx(0.02)
    assert result.iloc[1]["A"] == pytest.approx(0.04)
    assert result.iloc[1]["B"] == pytest.approx(0.02)
    assert result.iloc[1]["intraday_close_base"] == pytest.approx(0.02)
    assert result.iloc[1]["C"] == pytest.approx(0.02)
    assert not result.iloc[1]["ordinary"]


def test_signal_is_two_completed_closes_before_return():
    frame = prices()
    result = decompose(frame)
    assert not result["eligible"].iloc[:21].any()
    assert result["eligible"].iloc[21]
    assert result.iloc[21]["signal_date"] == frame.index[19]
    assert result.iloc[21]["entry_date"] == frame.index[20]
    changed = frame.copy()
    changed.loc[frame.index[20], ["Close", "High"]] = [75, 76]
    assert decompose(changed)["eligible"].iloc[21] == result["eligible"].iloc[21]


def test_costs_exclude_entitlement_and_include_both_notionals():
    frame = pd.DataFrame({"gap": [0.006, 0.01], "overnight_distribution": [0.002, 0]})
    mask = pd.Series([True, False])
    got = overnight_net(frame, 5, mask)
    assert got.iloc[0] == pytest.approx(((1.006 * .9995 + .002) / 1.0005) - 1)
    assert got.iloc[1] == 0
    fee = break_even_bps(frame, mask)
    assert fee > 0
    assert overnight_net(frame, fee, mask).iloc[0] == pytest.approx(0)
    assert len(overnight_net(frame, 5, True)) == 2


def test_gap_diagnostic_has_no_response_outside_window():
    frame = pd.DataFrame({"gap": [-0.006, 0.005, -0.01], "C": [0.04, 0.01, 0.12],
                          "ordinary": [True, False, True]})
    panel = prediction_panel(frame)
    assert pd.isna(panel.iloc[-1]["next_day"])
    assert pd.isna(panel.iloc[0]["next_day"])
    same = gap_summary(panel, "same_day")
    assert same["events"] == 2
    assert same["signal_mean"] == pytest.approx(0.08)


def test_calendar_missing_term_fails_and_gaps_are_not_filled():
    frame = prices(2600)
    with pytest.raises(ValueError, match="Final expected session"):
        complete_common_history({"SPY": frame.iloc[:-1]}, frame.index)
    kept, excluded = complete_common_history({"SPY": frame.drop(frame.index[4])}, frame.index)
    assert excluded.tolist() == [frame.index[4]]
    assert kept[0] == frame.index[5]
    with pytest.raises(ValueError, match="duplicate"):
        complete_common_history({"SPY": pd.concat([frame, frame.iloc[[-1]]])}, frame.index)


def test_bootstrap_is_paired_contiguous_and_holm_monotone():
    idx = block_indices(50, 5)
    assert (idx < 50).all()
    assert (np.diff(idx.reshape(-1, 10, 5), axis=2) == 1).all()
    frame = decompose(prices(100)).iloc[21:]
    frame["eligible"] = True
    exact = paired_inference(frame, 5, "D_vs_B")
    assert exact["estimate"] == exact["ci_low"] == exact["ci_high"] == 0
    assert exact["p_raw"] == 1
    assert holm(pd.Series([0.01, 0.04, 0.015])).tolist() == pytest.approx([0.03, 0.04, 0.03])
