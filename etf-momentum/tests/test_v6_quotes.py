import runpy
from pathlib import Path

from types import SimpleNamespace

CLI = runpy.run_path(str(Path(__file__).resolve().parents[1] / "27_v6_databento_quotes.py"))


def test_metadata_quote_has_bounded_dates_totals_and_no_download():
    mock = SimpleNamespace(
        get_dataset_range=lambda **_: {"schema": {
            schema: {"start": "2025-01-01T00:00Z", "end": "2026-01-01T00:00Z"}
            for schema in ("ohlcv-1m", "bbo-1m", "ohlcv-1d")
        }},
        get_cost=lambda **_: 0.01,
        get_record_count=lambda **_: 12,
    )
    result = CLI["quote_all"](mock)
    assert result["estimated_total_usd"] == {"sample": "0.050004693866", "full": "0.02"}
    assert all(row["estimated_records"] == 12 for row in result["requests"])
    assert all(row["quoted_start"].startswith("2025-01-01") for row in result["requests"] if row["tier"] == "full")
    assert result["remaining_team_credit_usd"] is None


def test_missing_metadata_remains_unknown_even_with_known_prior_quote():
    mock = SimpleNamespace(get_dataset_range=lambda **_: {"schema": {}})
    result = CLI["quote_all"](mock)
    assert result["prior_spy_daily_quote_usd"] == "0.000004693866"
    assert result["estimated_total_usd"] == {"sample": None, "full": None}
    assert all(row["status"] == "schema_coverage_unverified" for row in result["requests"])
