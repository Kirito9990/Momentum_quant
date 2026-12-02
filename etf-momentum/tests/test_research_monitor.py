import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from etf_momentum.config import SECTOR_COMPARISON_ETFS, SECTOR_DATA_START_DATE
from etf_momentum.data_loader import trading_calendar
from etf_momentum.execution_data import FIELDS, prepare_execution_snapshot
from etf_momentum.manual_watch import read_watchlist, watch_report


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "16_monitor_research.py"
    spec = importlib.util.spec_from_file_location("research_cli", path)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    return cli


@pytest.fixture
def snapshots(monkeypatch):
    end = pd.Timestamp("2020-12-02")
    calendar = trading_calendar(end, SECTOR_DATA_START_DATE)
    dates = calendar[calendar <= end]
    columns = pd.MultiIndex.from_product([FIELDS, SECTOR_COMPARISON_ETFS])
    frame = pd.DataFrame(0., index=dates, columns=columns)
    base = pd.DataFrame({
        ticker: 100. + np.arange(len(dates)) * (0.06 + offset / 1000)
        for offset, ticker in enumerate(SECTOR_COMPARISON_ETFS)
    }, index=dates)
    base.loc["2020-11-30", "SPY"] = 80
    for field in ("Close", "Adj Close"):
        frame[field] = base
    calls = []
    current = [pd.Timestamp("2020-11-27")]

    def download(path, requested):
        calls.append(requested)
        return prepare_execution_snapshot(frame.loc[:requested], end=requested)

    monkeypatch.setattr("etf_momentum.data_loader.latest_completed_session", lambda now: current[0])
    monkeypatch.setattr("etf_momentum.execution_data.download_execution_snapshot", download)
    return current, calls


def test_watchlist_same_day_edit_and_email_deduplication(cloud, snapshots, tmp_path, monkeypatch):
    current, calls = snapshots
    current[0] = pd.Timestamp("2020-11-30")
    config = tmp_path / "holdings.toml"
    output = tmp_path / "research"
    config.write_text("[holdings]\n")
    cloud.run(output, initialize=True, watchlist_path=config)
    assert "清单为空" in (output / "daily.md").read_text(encoding="utf-8")
    config.write_text('[holdings]\nXLP = "2020-11-27"\n')
    cloud.run(output, watchlist_path=config)
    messages = []
    monkeypatch.setattr(cloud, "send_email", lambda subject, body: messages.append(body))
    cloud.notify(output)
    cloud.run(output, watchlist_path=config)
    cloud.notify(output)
    assert len(calls) == 2
    assert len(messages) == 1
    assert "［手动模拟持仓清单］XLP" in messages[0]
    assert "［虚构研究组合" in messages[0]
    assert all(word in messages[0] for word in ("SMA200", "回撤", "高点"))


def test_watchlist_hand_calculation_and_history_gaps(tmp_path):
    from types import SimpleNamespace

    days = pd.bdate_range(end="2020-12-02", periods=202)
    prices = pd.DataFrame({"SPY": 100., "XLP": 100., "GLD": 100.}, index=days)
    prices.loc[days[-2], ["XLP", "GLD"]] = 80
    prices.loc[days[-1], ["XLP", "GLD"]] = 79
    start = days[-3].date().isoformat()
    holdings = {"XLP": start, "GLD": start}
    snapshot = SimpleNamespace(signals=SimpleNamespace(adjusted=prices.loc[:days[-2]], calendar=days))
    report, alerts = watch_report(snapshot, holdings)
    assert "20.00%" in report and not alerts
    snapshot.signals.adjusted = prices
    report, alerts = watch_report(snapshot, holdings)
    assert "21.00%" in report and list(alerts) == [f"2020-12-02/manual/XLP/{start}"]
    report, alerts = watch_report(snapshot, {"XLP": "2020-12-02"})
    assert "高点 79.00" in report and not alerts
    with pytest.raises(ValueError, match="缺少有效交易日"):
        watch_report(snapshot, {"XLP": "2018-01-01"})
    prices.loc[days[-2], "XLP"] = np.nan
    with pytest.raises(ValueError, match="行情不完整"):
        watch_report(snapshot, holdings)
    config = tmp_path / "holdings.toml"
    config.write_text('[holdings]\nXLP = "bad"\n')
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        read_watchlist(config)


def test_watchlist_missing_history_keeps_checkpoint_and_reports_failure(cloud, snapshots, tmp_path, monkeypatch):
    config = tmp_path / "holdings.toml"
    output = tmp_path / "research"
    config.write_text("[holdings]\n")
    cloud.run(output, initialize=True, watchlist_path=config)
    path = output / "state.json"
    saved = path.read_bytes()
    config.write_text('[holdings]\nXLP = "2018-01-01"\n')
    with pytest.raises(ValueError, match="缺少有效交易日"):
        cloud.run(output, watchlist_path=config)
    assert path.read_bytes() == saved
    messages = []
    monkeypatch.setattr(cloud, "send_email", lambda subject, body: messages.append(subject))
    cloud.notify(output, failed=True)
    assert messages == ["ETF 研究监控运行失败"]


def test_explicit_init_persistence_catchup_and_duplicate(cloud, snapshots, tmp_path):
    current, calls = snapshots
    output = tmp_path / "content"
    with pytest.raises(ValueError, match="缺少研究状态"):
        cloud.run(output)
    assert calls == []
    cloud.run(output, initialize=True)
    with pytest.raises(ValueError, match="已经存在"):
        cloud.run(output, initialize=True)
    assert (output / "month-2020-10-30.md").exists()
    assert cloud.load_state(output / "state.json")["latest"]["positions"]

    # Emulate a fresh runner that restored only the checkpoint, then missed two closes.
    restored = tmp_path / "restored"
    restored.mkdir()
    path = restored / "state.json"
    path.write_bytes((output / "state.json").read_bytes())
    current[0] = pd.Timestamp("2020-12-02")
    cloud.run(restored)
    report = (restored / "daily.md").read_text(encoding="utf-8")
    assert all(day in report for day in ("2020-11-30", "2020-12-01", "2020-12-02"))
    monthly = (restored / "month-2020-11-30.md").read_text(encoding="utf-8")
    assert "复合动量" in monthly and "2020-12-01" in monthly
    state = cloud.load_state(path)
    assert state["latest"]["day"] == "2020-12-02"
    assert "2020-11-30/SPY/macro" in state["pending"]
    saved = path.read_bytes()
    cloud.run(restored)
    assert path.read_bytes() == saved
    assert calls == [pd.Timestamp("2020-11-27"), pd.Timestamp("2020-12-02")]
    assert "已处理" in (tmp_path / "summary.md").read_text(encoding="utf-8")


def test_risk_queue_survives_mail_failure_and_acknowledges_success(cloud, snapshots, tmp_path, monkeypatch):
    current, _ = snapshots
    current[0] = pd.Timestamp("2020-11-30")
    output = tmp_path / "content"
    cloud.run(output, initialize=True)
    path = output / "state.json"
    saved = path.read_bytes()

    def offline(subject, body):
        raise RuntimeError("SMTP unavailable")

    monkeypatch.setattr(cloud, "send_email", offline)
    with pytest.raises(RuntimeError, match="unavailable"):
        cloud.notify(output)
    assert path.read_bytes() == saved
    received = []
    monkeypatch.setattr(cloud, "send_email", lambda *message: received.append(message))
    cloud.notify(output)
    cloud.notify(output)
    assert len(received) == 1 and "2020-11-30" in received[0][1]
    assert not cloud.load_state(path)["pending"]
    assert "2020-11-30/SPY/macro" in cloud.load_state(path)["alerts"]


def test_operational_failure_notices_and_invalid_state(cloud, snapshots, tmp_path, monkeypatch):
    output = tmp_path / "content"
    output.mkdir()
    (output / "state.json").write_text('{"portfolio":"wrong"}', encoding="utf-8")
    with pytest.raises(ValueError, match="研究状态格式异常"):
        cloud.run(output)
    assert snapshots[1] == []
    sent = []
    monkeypatch.setattr(cloud, "send_email", lambda *message: sent.append(message))
    cloud.notify(output, failed=True)
    assert "运行失败" in sent[0][0]
    assert "持仓风控可能无法判断" in (tmp_path / "summary.md").read_text(encoding="utf-8")


def test_incomplete_market_data_cannot_advance_checkpoint(cloud, snapshots, tmp_path, monkeypatch):
    output = tmp_path / "content"
    cloud.run(output, initialize=True)
    state = output / "state.json"
    saved = state.read_bytes()
    snapshots[0][0] = pd.Timestamp("2020-12-02")

    def incomplete(*args):
        raise ValueError("missing trading session")

    monkeypatch.setattr("etf_momentum.execution_data.download_execution_snapshot", incomplete)
    with pytest.raises(ValueError, match="missing trading session"):
        cloud.run(output)
    assert state.read_bytes() == saved


@pytest.mark.parametrize("port", [465, 587])
def test_smtp_uses_tls_and_only_sends_when_configured(cloud, monkeypatch, port):
    settings = {"HOST": "mail.example.invalid", "PORT": str(port), "USERNAME": "research",
                "PASSWORD": "test-only", "FROM": "sender@example.invalid", "TO": "recipient@example.invalid"}
    for key, value in settings.items():
        monkeypatch.setenv(f"SMTP_{key}", value)
    events = []

    class SMTP:
        def __init__(self, host, port, **options):
            assert host == settings["HOST"]
            events.append("implicit TLS" if "context" in options else "connect")

        def __enter__(self):
            return self

        def __exit__(self, *exception):
            return False

        def starttls(self, *, context):
            events.append("start TLS")

        def login(self, username, password):
            events.append("login")

        def send_message(self, message):
            assert message["To"] == settings["TO"]
            events.append("send")
            return {}

    monkeypatch.setattr(cloud.smtplib, "SMTP", SMTP)
    monkeypatch.setattr(cloud.smtplib, "SMTP_SSL", SMTP)
    cloud.send_email("研究风控测试", "公开研究摘要")
    assert events == (["implicit TLS"] if port == 465 else ["connect", "start TLS"]) + ["login", "send"]
    monkeypatch.delenv("SMTP_PASSWORD")
    with pytest.raises(ValueError, match="SMTP_PASSWORD"):
        cloud.send_email("研究风控测试", "公开研究摘要")
