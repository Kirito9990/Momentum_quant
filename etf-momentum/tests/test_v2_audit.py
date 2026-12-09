"""Independent counterfactual, interest and write-once archive checks."""

from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from etf_momentum.config import SECTOR_COMPARISON_ETFS, SECTOR_ETFS, ReversionConfig
from etf_momentum.data_loader import trading_calendar
from etf_momentum.mean_reversion import simulate_reversion
from etf_momentum.multi_strategy import Sleeve, simulate_sleeves
from etf_momentum.multi_strategy_metrics import evaluate
from etf_momentum.v2_audit import EMPTY_EPISODES, defensive_book, match_weight
from etf_momentum.v2_forward_archive import check_prior_market, seal_archive, verify_journal


def test_defensive_funds_and_training_match():
    dates = pd.bdate_range("2023-01-02", periods=3)
    close = pd.DataFrame({"SHY": [100., 105., 102.]}, index=dates)
    cost = .001
    for name, fee in (("Cash", 0), ("SHY", cost / (1 + cost))):
        book = simulate_sleeves({name: defensive_book(close, name, cost)}, (1.,), close, dates, cost)
        assert book.daily.fees.iloc[0] == pytest.approx(fee)
        assert book.daily.fees.iloc[1:].sum() == 0
    weight, bracketed = match_weight(lambda w: .01 + .12 * w, .07)
    assert bracketed and weight == pytest.approx(.5)
    assert match_weight(lambda w: .01 + .12 * w, .001) == (0., False)


def test_cash_interest_is_from_prior_close_and_reference_rate_changes_only_metrics():
    dates = pd.bdate_range("2023-01-02", periods=3)
    close = pd.DataFrame({"SHY": [100., 103., 101.]}, index=dates)
    cash = Sleeve(pd.DataFrame(index=dates), pd.Series(1., index=dates))
    book = simulate_sleeves({"cash": cash}, (1.,), close, dates, 0., cash_rate=.04)
    assert book.daily.equity.iloc[0] == 1.
    assert book.daily.equity.iloc[-1] == pytest.approx(1.04 ** (2 / 252))
    assert book.sleeves["cash"].contribution.iloc[-1] == pytest.approx(1.04 ** (1 / 252) - 1)
    invested = simulate_sleeves({"SHY": defensive_book(close, "SHY", 0.)}, (1.,), close, dates, 0.)
    low = evaluate(invested.daily, EMPTY_EPISODES, annual_rf=0)
    high = evaluate(invested.daily, EMPTY_EPISODES, annual_rf=.04)
    assert low["CAGR (%)"] == high["CAGR (%)"]
    assert low["Sharpe Ratio"] > high["Sharpe Ratio"]


def test_reversion_locks_selection_but_sizes_to_actual_execution_close(monkeypatch):
    days = pd.bdate_range("2023-01-02", periods=4)
    closes = pd.DataFrame(100., index=days, columns=[*SECTOR_ETFS, "SPY"])
    closes.loc[days[2], "XLE"] = 200.
    scores = pd.DataFrame(0., index=days, columns=SECTOR_ETFS)
    scores.loc[days[:3], "XLE"] = -2.
    scores.loc[days[1], "XLF"] = -2.
    monkeypatch.setattr("etf_momentum.mean_reversion.entry_scores", lambda closes, rule: scores.loc[closes.index])
    rule = ReversionConfig("timing", holding_limit=10, max_positions=2)
    run = simulate_reversion(closes, days, rule, 0.)
    first_buy = .995 / 2
    cash = 1 - first_buy
    mark = 2 * first_buy
    second_buy = min((mark + cash) * .995 / 2, cash - (mark + cash) * .005)
    second = run.orders[run.orders.symbol.eq("XLF")].iloc[0]
    assert second.signal_date == days[1] and second.execution_date == days[2]
    assert second.value == pytest.approx(second_buy)
    assert run.positions.loc[days[1], "XLF"] == 0


def make_snapshot(path: Path, end: str) -> None:
    calendar = trading_calendar(pd.Timestamp(end), "2018-06-19")
    dates = calendar[calendar <= end]
    cycle = np.arange(len(dates))
    closes = pd.DataFrame({ticker: 90 + .01 * cycle + np.sin(cycle / (3 + i)) * (1 + i / 15)
                           for i, ticker in enumerate(SECTOR_COMPARISON_ETFS)}, index=dates)
    for ticker in SECTOR_COMPARISON_ETFS:
        closes[f"close_{ticker}"] = np.nan
        closes.loc[dates[-1], f"close_{ticker}"] = closes.loc[dates[-1], ticker]
    closes.to_csv(path, index_label="date")


def test_archive_is_consecutive_and_byte_preserving(tmp_path, monkeypatch):
    monkeypatch.setattr("etf_momentum.v2_forward_archive.V2_FORWARD_START", "2020-01-02")
    root = tmp_path / "journal"
    snapshot = tmp_path / "source.csv"
    for day in ("2020-01-02", "2020-01-03"):
        make_snapshot(snapshot, day)
        now = pd.Timestamp(f"{day} 22:00:00", tz="UTC")
        path, created = seal_archive(root, snapshot, now=now)
        assert created
        with ZipFile(path) as archive:
            assert archive.read("snapshot.csv") == snapshot.read_bytes()
            assert "signals.json" in archive.namelist()
            assert "ledger-30bps/RSI5-orders.csv" in archive.namelist()
        before = path.read_bytes()
        assert seal_archive(root, snapshot, now=now) == (path, False)
        assert path.read_bytes() == before
    assert len(verify_journal(root)) == 2
    recovery = pd.Timestamp("2020-01-07 22:00:00", tz="UTC")
    with pytest.raises(ValueError, match="prior session"):
        seal_archive(root, snapshot, now=recovery)
    make_snapshot(snapshot, "2020-01-07")
    new_root = tmp_path / "new-journal"
    new, created = seal_archive(new_root, snapshot, now=recovery, cohort="2020-01-07")
    assert created and verify_journal(new_root) == [new]
    assert len(verify_journal(root)) == 2


def test_price_scale_does_not_trigger_revision_but_changed_return_does():
    old = pd.DataFrame({"SPY": [101., 102., 103.]}, index=pd.bdate_range("2020-01-02", periods=3))
    check_prior_market(old, old * 2)
    new = old * 2
    new.iloc[1, 0] += .1
    with pytest.raises(ValueError, match="history changed"):
        check_prior_market(old, new)
