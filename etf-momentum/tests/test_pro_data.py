from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from etf_momentum.pro_data import MarketSlice, compare_sessions, databento_sample, vendor_daily


def market_slice():
    return MarketSlice.create("EQUS.SUMMARY", "ohlcv-1d", "SPY", "2025-12-18T00:00Z",
                              "2025-12-23T00:00Z")


@pytest.mark.parametrize(("quote", "state"), [("0.001", "nonzero_quote_payload_skipped"),
                                             ("NaN", "unverified_quote"), ("-1", "unverified_quote")])
def test_cost_failure_cannot_request_market_payload(quote, state):
    client = Mock()
    client.metadata.list_schemas.return_value = ["ohlcv-1d"]
    client.metadata.get_cost.return_value = quote
    report, frame = databento_sample(client, market_slice(), True)
    assert report["status"] == state and frame is None
    client.timeseries.get_range.assert_not_called()


def test_quote_and_payload_are_exactly_same_and_payload_requires_opt_in():
    client = Mock()
    client.metadata.list_schemas.return_value = ["ohlcv-1d"]
    client.metadata.get_cost.return_value = "0"
    client.timeseries.get_range.return_value = SimpleNamespace(to_df=lambda: pd.DataFrame({"close": [101.0]}))
    report, _ = databento_sample(client, market_slice(), False)
    assert report["status"] == "zero_quote_metadata_only"
    client.timeseries.get_range.assert_not_called()
    report, _ = databento_sample(client, market_slice(), True)
    assert report["rows"] == 1
    assert client.metadata.get_cost.call_args == client.timeseries.get_range.call_args


def test_scope_prevents_broad_or_timezone_ambiguous_reads():
    for symbol, start, end in [("ALL_SYMBOLS", "2025-12-18T00:00Z", "2025-12-23T00:00Z"),
                               ("SPY", "2025-12-18", "2025-12-23"),
                               ("SPY", "2025-12-18T00:00Z", "2026-01-23T00:00Z")]:
        with pytest.raises(ValueError):
            MarketSlice.create("EQUS.SUMMARY", "ohlcv-1d", symbol, start, end)


def test_daily_summary_and_utc_bar_are_different_measures():
    frame = pd.DataFrame({"close": [101.0], "volume": [100]}, index=pd.DatetimeIndex(["2025-12-18T00:00Z"]))
    assert "official_close" in vendor_daily(frame, "EQUS.SUMMARY")
    assert "vendor_daily_close" in vendor_daily(frame, "EQUS.MINI")


def test_no_signal_day_skips_next_session_missing_or_stale_quotes():
    days = pd.DatetimeIndex(["2025-12-18", "2025-12-19", "2025-12-22"], name="session")
    close = pd.Series(pd.to_datetime(["2025-12-18T21:00Z", "2025-12-19T21:00Z", "2025-12-22T21:00Z"]), index=days)
    yahoo = pd.DataFrame({"yahoo_nominal_close": [100, 51, 55], "yahoo_adj_close": [50, 52, 55],
                          "yahoo_split": [1, 2, 1], "yahoo_cash": [0, 1, 0], "yahoo_volume": [100, 200, 300]},
                         index=days)
    provider = pd.DataFrame({"session": days[1:], "official_close": [51.0, -1.0], "bid": [50.9, 55.0],
                             "ask": [51.1, 55.1], "quote_utc": ["2025-12-19T20:59:30Z", "2025-12-22T21:00Z"],
                             "event_split": [2.0, None], "event_cash": [1.0, None]})
    report = compare_sessions(yahoo, provider, close)
    assert report.next_session_official_close.iloc[0] == 51
    assert pd.isna(report.next_session_official_close.iloc[1])
    assert report.near_close_spread_bps.iloc[1] == pytest.approx(39.215686)
    assert not report.quote_valid_at_preclose.iloc[2]
    assert report.official_close_invalid.iloc[2]
    assert report.split_delta.iloc[1] == report.cash_delta.iloc[1] == 0
    assert report.total_return_delta_bps.isna().all()


def test_split_and_distribution_basis_is_computed_when_both_closes_exist():
    days = pd.DatetimeIndex(["2025-12-18", "2025-12-19"])
    yahoo = pd.DataFrame({"yahoo_nominal_close": [100, 51], "yahoo_adj_close": [50, 52],
                          "yahoo_split": [1, 2], "yahoo_cash": [0, 1], "yahoo_volume": [100, 200]}, index=days)
    provider = pd.DataFrame({"session": days, "official_close": [100, 51], "event_split": [1, 2], "event_cash": [0, 1]})
    result = compare_sessions(yahoo, provider, pd.Series(pd.to_datetime(["2025-12-18T21:00Z", "2025-12-19T21:00Z"]), index=days))
    assert result.total_return_delta_bps.iloc[1] == pytest.approx(0)

def test_index_one_probe_is_a_bounded_get_and_returns_no_private_rows(monkeypatch):
    import json
    from io import BytesIO

    from etf_momentum.pro_data import index_one_probe

    opener = Mock()
    opener.open.return_value = BytesIO(json.dumps({"count": 1, "items": [{"time": "sample", "value": 123}] }).encode())
    monkeypatch.setattr("etf_momentum.pro_data.build_opener", Mock(return_value=opener))
    result = index_one_probe("index-values-eod", "idx_local", "2025-12-19T21:00Z", "example-key", "example-token")
    request = opener.open.call_args.args[0]
    assert request.get_method() == "GET" and "limit=1" in request.full_url
    assert "example-key" not in request.full_url
    assert result["fields_verified"] == ["time", "value"] and "items" not in result
    with pytest.raises(ValueError):
        index_one_probe("deploy", "idx_local", "2025-12-19T21:00Z", "key", "token")
