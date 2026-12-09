import numpy as np
import pandas as pd
import pytest

from etf_momentum.v3_execution import Book
from etf_momentum.v5_baselines import baseline_windows, bottom_tail_mean
from etf_momentum.v5_factor_screen import Evidence, PRICE_FACTORS, diagnose, block_mean_interval

READY = Evidence(True, True, True, True)


def test_window_keeps_opening_nav_and_ignores_incomplete_stability_block():
    days = pd.bdate_range("2026-01-05", periods=7)
    daily = pd.DataFrame({"return": [-.10, .03, .03, .03, .03, -.20, .02], "cash_weight": 0.,
                          "turnover": [.2, 0, 0, 0, 0, 0, 0]}, index=days)
    book = Book(daily, pd.DataFrame(index=days), pd.DataFrame())
    result = baseline_windows(book, book, 6)
    assert result.loc[0, "max_drawdown"] < -.10
    assert result.positive_complete_5_session_blocks.tolist() == [1., 0.]
    assert not result.beats_V1.any()
    assert bottom_tail_mean(result.net_return) == result.net_return.min()


def fixture_panel():
    rows = []
    for date in pd.date_range("2020-01-31", periods=9, freq="ME", tz="UTC"):
        for i in range(10):
            rows.append({"signal_date": date.isoformat(), "security_id": str(i),
                         "membership_known_at": (date - pd.Timedelta(days=1)).isoformat(),
                         "factor_known_at": date.isoformat(),
                         "entry_close": (date + pd.Timedelta(days=1)).isoformat(),
                         "label_end": (date + pd.Timedelta(days=25)).isoformat(), "forward_return": i * .01,
                         "verified_realization": True, **dict.fromkeys(PRICE_FACTORS, i)})
    return pd.DataFrame(rows)


def test_evidence_gate_fails_closed():
    with pytest.raises(ValueError, match="blocked"):
        diagnose(fixture_panel(), Evidence(), "2020-01-01", "2020-10-01")


def test_late_membership_cannot_be_used():
    frame = fixture_panel()
    frame.loc[0, "membership_known_at"] = "2020-02-01T00:00:00Z"
    with pytest.raises(ValueError, match="point-in-time"):
        diagnose(frame, READY, "2020-01-01", "2020-10-01")


def test_delisting_missing_outcome_is_a_hard_stop():
    frame = fixture_panel()
    frame.loc[0, "verified_realization"] = False
    with pytest.raises(ValueError, match="delisted"):
        diagnose(frame, READY, "2020-01-01", "2020-10-01")


def test_factor_ranks_quintiles_and_chronological_label_boundary():
    _, result = diagnose(fixture_panel(), READY, "2020-01-01", "2020-10-01")
    assert list(result.index) == list(PRICE_FACTORS)
    assert result.months_with_ic.eq(8).all()
    np.testing.assert_allclose(result.mean_rank_ic, 1.)
    assert result.monotonic_mean_quintiles.all()
    assert result.loc["price_momentum", "q5"] == pytest.approx(.085)
    assert result.holm_primary_p.notna().all()


def test_block_inference_handles_short_and_reproducible_windows():
    assert np.isnan(block_mean_interval(np.arange(3), 3)).all()
    values = np.linspace(-.2, .4, 28)
    assert block_mean_interval(values, 3) == block_mean_interval(values, 3)
