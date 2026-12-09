"""Checks for aligned comparisons and the independent V3-B archive."""

import json
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from etf_momentum.v2_forward_archive import digest
from etf_momentum.v3_b_audit import NAMES, b_contributions, outcome, path_stats, switch_friction, window_rows
from etf_momentum.v3_b_forward import FORWARD_MODELS, archive_record, seal_day, verify_chain, verify_ledger_prefix, verify_prior_signals
from etf_momentum.v3_config import TICKERS
from etf_momentum.v3_execution import fractional


def test_etf_attribution_accounts_for_next_close_entry_fee():
    days = pd.bdate_range("2024-01-02", periods=5)
    prices = pd.DataFrame(100., index=days, columns=TICKERS)
    prices.loc[days[3:], "SPY"] = 120.
    targets = pd.DataFrame(0., index=days[1:2], columns=TICKERS)
    targets.loc[:, "SPY"] = .5
    book = fractional(prices, days, targets, days[1], .01)
    linked = b_contributions(book, prices)
    assert linked.at[days[2], "SPY"] == pytest.approx(-.005)
    assert linked.at[days[3], "SPY"] == pytest.approx(.1)
    assert linked.sum().sum() == pytest.approx(.095)


def test_comparison_fees_drawdown_and_strict_ties():
    np.testing.assert_array_equal(outcome([.1, .1, .1], [.1, .2, 0]), ["tie", "loss", "win"])
    assert path_stats(np.array([[-.10, .02, .10]]))[0, 2] == pytest.approx(-10)
    days = pd.bdate_range("2024-01-02", periods=3)
    variants = {name: np.array([[0., -.001, .01]]) for name in NAMES}
    fees = {name: [.001] for name in NAMES}
    rows = window_rows(variants, 3, "fresh", days[:1], days[-1:], .001, fees, fees)
    assert rows.net_return.iloc[0] == pytest.approx(.999 * 1.01 - 1)
    assert rows.vs_v1.eq("tie").all()
    assert rows.fee_fraction_of_window_start_NAV.eq(.001).all()


def test_switch_uses_next_close_no_account_orders_and_separates_receivable():
    days = pd.DatetimeIndex(["2023-01-03", "2023-01-04"])
    prices = pd.DataFrame(100., index=days, columns=[*TICKERS, "XLE", "XLP", "XLV"])
    target = pd.DataFrame(0., index=days[:1], columns=TICKERS)
    target.loc[:, "SHY"] = .995
    row = switch_friction(prices, days, target).query("cost_bps==5").iloc[0]
    assert row.execution_date == days[1]
    assert row.sale_pct == pytest.approx(96.)
    assert row.buy_pct == pytest.approx(99.5)
    assert row.fee_bps_of_pretrade_nav == pytest.approx(9.775)
    assert row.deferred_buy_pct_if_sales_unsettled == pytest.approx(99.5 - 4. / 1.0005)


def _fixture_archive(root, date, previous):
    file = root / (date + ".zip")
    snapshot = b"fixture only"
    manifest = {"session": date, "mode": "historical_rehearsal", "phase": "test", "cohort_session": "2026-11-25",
                "first_observed_at_utc": "test", "first_execution_session": "2026-11-27", "recorded_at_utc": "test",
                "rule_files": {"strategy.py": "test"}, "previous": previous, "members": {"sample": digest(snapshot)}}
    with ZipFile(file, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("sample", snapshot)
    return file


def test_archive_identity_hash_link_and_exchange_holiday(tmp_path):
    first = _fixture_archive(tmp_path, "2026-11-25", None)
    second = _fixture_archive(tmp_path, "2026-11-27", archive_record(first))
    assert len(verify_chain(tmp_path, mode="historical_rehearsal")) == 2
    with pytest.raises(ValueError, match="identity"):
        verify_chain(tmp_path)
    _fixture_archive(tmp_path, "2026-11-27", {"file": first.name, "sha256": "wrong"})
    with pytest.raises(ValueError, match="identity"):
        verify_chain(tmp_path, mode="historical_rehearsal")
    assert second.exists()
    with pytest.raises(ValueError, match="freshly"):
        seal_day(tmp_path, first, second, observed=pd.Timestamp("2026-11-28 02:00Z"),
                 received=pd.Timestamp("2026-11-28 01:30Z"))


def test_old_observation_cannot_be_revised_silently(tmp_path):
    name = "ledger/B_dual-daily.csv"
    file = tmp_path / "prior.zip"
    with ZipFile(file, "w") as writer:
        writer.writestr(name, "date,NAV,cash_weight\n2026-11-25,1,1\n")
    out = tmp_path / name
    out.parent.mkdir()
    out.write_text("date,NAV,cash_weight\n2026-11-25,1,1\n2026-11-27,0.9995,0.005\n", encoding="utf-8")
    with ZipFile(file) as reader:
        verify_ledger_prefix(reader, tmp_path, "2026-11-25")
        out.write_text("date,NAV,cash_weight\n2026-11-25,1.02,1\n", encoding="utf-8")
        with pytest.raises(ValueError, match="sealed virtual positions"):
            verify_ledger_prefix(reader, tmp_path, "2026-11-25")


def test_previously_sealed_intent_cannot_change_while_book_was_still_cash():
    old = {name: {"seed": True, "risk_exit_symbols_to_SHY": [], "virtual_target_weights": {"SHY": .995}}
           for name in FORWARD_MODELS}
    new = {name: {**fields, "virtual_target_weights": {"SHY": .99500001}} for name, fields in old.items()}
    verify_prior_signals(old, new)
    new["B_dual"]["virtual_target_weights"] = {"GLD": .398, "SHY": .597}
    with pytest.raises(ValueError, match="sealed decision"):
        verify_prior_signals(old, new)
