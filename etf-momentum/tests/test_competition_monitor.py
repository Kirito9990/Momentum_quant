import importlib.util
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pandas as pd
import pytest

from etf_momentum.competition_monitor import daily_history, import_executions


def test_download_retries_entire_ticker_and_validates_before_publish(tmp_path, monkeypatch):
    import yfinance
    from etf_momentum import execution_data
    from etf_momentum.config import SECTOR_COMPARISON_ETFS

    day = pd.Timestamp("2018-06-19")
    columns = pd.MultiIndex.from_product([execution_data.FIELDS, SECTOR_COMPARISON_ETFS])
    complete = pd.DataFrame(1., index=pd.DatetimeIndex([day]), columns=columns)
    calls = []
    def fetch(tickers, **kwargs):
        calls.append(tickers)
        assert kwargs["start"] == "2018-06-19" and kwargs["end"] == "2018-06-20"
        if len(tickers) == 1:
            return complete.loc[:, pd.IndexSlice[:, tickers]]
        return complete.drop(columns=[("Close", "SPY")])
    monkeypatch.setattr(yfinance, "set_tz_cache_location", lambda path: None)
    monkeypatch.setattr(yfinance, "download", fetch)
    path = tmp_path / "prices.csv"
    snap = execution_data.download_execution_snapshot(path, day)
    assert snap.closes.at[day, "SPY"] == 1 and calls[-1] == ["SPY"]
    saved = path.read_bytes()
    complete.loc[day, ("Close", "SPY")] = 0
    with pytest.raises(ValueError, match="invalid closes"):
        execution_data.download_execution_snapshot(path, day)
    assert path.read_bytes() == saved


def sample():
    days = pd.bdate_range(end="2024-05-03", periods=210)
    prices = pd.DataFrame({"SPY": 100., "XLP": 100.}, index=days)
    for day, close in (("2024-04-29", 80.), ("2024-04-30", 79.), ("2024-05-01", 60.)):
        prices.loc[day, "XLP"] = close
    prices.loc["2024-05-01", "SPY"] = 99.
    splits = pd.DataFrame(1., index=days, columns=prices.columns)
    splits.loc["2024-05-02", "XLP"] = 2.
    return SimpleNamespace(closes=prices, splits=splits,
                           signals=SimpleNamespace(adjusted=prices, calendar=pd.bdate_range(days[0], "2024-05-31")))


def test_drawdown_boundary_month_end_and_reentry():
    fills = [("2024-04-26", "XLP", 4), ("2024-05-01", "XLP", -4), ("2024-05-01", "XLP", 2)]
    rows, alerts = daily_history(sample(), fills, pd.Timestamp("2024-04-26"))
    sector = rows[rows.symbol == "XLP"].set_index("session")
    assert sector.loc["2024-04-29", "drawdown_pct"] == 20
    assert sector.loc["2024-04-29", "risk"] == ""
    assert sector.loc["2024-04-30", "risk"] == "trailing_stop"
    assert "2024-04-30/monthly" in alerts
    assert "2024-04-29/monthly" not in alerts
    assert sector.loc["2024-05-01", "risk"] == "macro_stop"
    assert sector.loc["2024-05-01", "holding_peak_adjusted"] == 60
    assert sector.loc["2024-05-01", "spy_sma200"] == pytest.approx(99.995)
    assert sector.loc["2024-05-02", "shares"] == 4
    assert "2024-05-03/monthly" not in alerts


def test_incomplete_history_and_future_fills():
    snap = sample()
    start = pd.Timestamp("2024-05-03")
    rows, _ = daily_history(snap, [("2024-05-06", "XLP", 3)], start)
    assert rows.symbol.tolist() == ["SPY"]
    with pytest.raises(ValueError, match="超过持仓"):
        daily_history(snap, [("2024-05-03", "XLP", -4)], start)
    with pytest.raises(ValueError, match="不在行情交易日"):
        daily_history(snap, [("2024-04-28", "XLP", 3)], start)


HEADER = "TradeID,TradeDate,Date/Time,Symbol,Buy/Sell,Quantity,TradePrice\n"
ROW = "123,20240426,20240426;160000,XLP,BUY,4,90.50\n"


def test_flex_overlap_and_conflict(tmp_path):
    db = sqlite3.connect(":memory:")
    (tmp_path / "one.csv").write_text(HEADER + ROW)
    (tmp_path / "two.csv").write_text(HEADER + ROW)
    import_executions(db, tmp_path)
    assert db.execute("SELECT quantity FROM fills").fetchall() == [(4,)]
    (tmp_path / "two.csv").write_text(HEADER + ROW.replace("BUY,4", "BUY,5"))
    with pytest.raises(ValueError, match="冲突"):
        import_executions(db, tmp_path)


@pytest.fixture
def cli(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "15_monitor_competition.py"
    spec = importlib.util.spec_from_file_location("competition_cli", path)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(cli, "BOOK", tmp_path / "competition")
    monkeypatch.setattr(cli, "REPORT", tmp_path)
    monkeypatch.setattr(cli, "SECTOR_CACHE", tmp_path / "prices.csv")
    return cli


def test_daily_run_restart_and_late_import(tmp_path, monkeypatch, cli):
    snap = sample()
    monkeypatch.setattr(cli, "latest_completed_session", lambda _: snap.closes.index[-1])
    monkeypatch.setattr(cli, "download_execution_snapshot", lambda *args: snap)
    messages = []
    monkeypatch.setattr(cli, "desktop", messages.append)
    cli.run(True)
    cli.run(True)
    assert len(messages) == 1 and "等待" in messages[0]
    assert pd.read_csv(tmp_path / "daily.csv").shares.isna().all()
    (cli.BOOK / "imports" / "fills.csv").write_text(HEADER + ROW)
    cli.run(True)
    rows = pd.read_csv(tmp_path / "daily.csv")
    assert rows.loc[rows.symbol == "XLP", "shares"].iloc[-1] == 8
    assert len(messages) == 1


def test_late_run_catches_up_risk_and_month_end(tmp_path, monkeypatch, cli):
    snap = sample()
    current = [pd.Timestamp("2024-04-26")]
    def snapshot_through(cache, end):
        return SimpleNamespace(closes=snap.closes.loc[:end], splits=snap.splits.loc[:end],
                               signals=SimpleNamespace(adjusted=snap.signals.adjusted.loc[:end],
                                                       calendar=snap.signals.calendar))
    monkeypatch.setattr(cli, "latest_completed_session", lambda _: current[0])
    monkeypatch.setattr(cli, "download_execution_snapshot", snapshot_through)
    messages = []
    monkeypatch.setattr(cli, "desktop", messages.append)
    inbox = cli.BOOK / "imports"
    inbox.mkdir(parents=True)
    (inbox / "fills.csv").write_text(HEADER + ROW)
    cli.run(True)
    current[0] = pd.Timestamp("2024-05-03")
    cli.run(True)
    cli.run(True)
    assert len(messages) == 1
    assert "2024-04-30 XLP" in messages[0] and "3_monthly_signal.py" in messages[0]
    assert "2024-05-01 XLP" in messages[0]
