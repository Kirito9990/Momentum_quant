"""Estimate the frozen V6 Databento request envelope via metadata only."""

import json
import os
from dataclasses import dataclass
from decimal import Decimal

import pandas as pd

MINI = "EQUS.MINI"
SUMMARY = "EQUS.SUMMARY"
EQUITIES = ("SPY", "QQQ", "IWM")
PAST_SPY_QUOTE = Decimal("0.000004693866")


@dataclass(frozen=True)
class Request:
    tier: str
    name: str
    dataset: str
    schema: str
    symbols: tuple[str, ...]
    start: str
    end: str


REQUESTS = (
    Request("sample", "XLE daily", SUMMARY, "ohlcv-1d", ("XLE",),
            "2025-12-18T00:00Z", "2025-12-23T00:00Z"),
    Request("sample", "RTH minute sample", MINI, "ohlcv-1m", EQUITIES,
            "2025-12-19T14:30Z", "2025-12-19T21:00Z"),
    Request("sample", "SPY BBO opening", MINI, "bbo-1m", ("SPY",),
            "2025-12-19T14:30Z", "2025-12-19T14:33Z"),
    Request("sample", "SPY BBO closing", MINI, "bbo-1m", ("SPY",),
            "2025-12-19T20:57Z", "2025-12-19T21:00Z"),
    Request("sample", "Independent minute sample", MINI, "ohlcv-1m", EQUITIES,
            "2025-12-22T20:57Z", "2025-12-22T21:00Z"),
    Request("full", "All-hours minute upper envelope", MINI, "ohlcv-1m", EQUITIES,
            "2024-07-01T00:00Z", "2026-12-01T00:00Z"),
    Request("full", "SPY all-hours BBO upper envelope", MINI, "bbo-1m", ("SPY",),
            "2024-07-01T00:00Z", "2026-12-01T00:00Z"),
)


def quote(metadata, request, coverage):
    row = dict(vars(request))
    if coverage is None or request.schema not in coverage.get("schema", {}):
        return row | {"status": "schema_coverage_unverified"}
    available = coverage["schema"][request.schema]
    start = pd.Timestamp(request.start)
    end = pd.Timestamp(request.end)
    first = pd.Timestamp(available["start"])
    last = pd.Timestamp(available["end"])
    if request.tier == "full":
        start, end = max(start, first), min(end, last)
    elif start < first or end > last:
        return row | {"status": "sample_outside_schema_coverage"}
    if start >= end:
        return row | {"status": "no_coverage"}
    query = {
        "dataset": request.dataset, "schema": request.schema, "symbols": list(request.symbols),
        "start": start.isoformat(), "end": end.isoformat(), "stype_in": "raw_symbol",
    }
    row.update({"quoted_start": query["start"], "quoted_end": query["end"]})
    try:
        cost = Decimal(str(metadata.get_cost(**query)))
        if not cost.is_finite() or cost < 0:
            return row | {"status": "invalid_cost_estimate"}
        row["quoted_usd"] = str(cost)
        row["estimated_records"] = int(metadata.get_record_count(**query))
        return row | {"status": "metadata_only"}
    except Exception as exc:
        # SDK errors can contain request details. Report only the class.
        return row | {"status": "metadata_failed", "error_type": type(exc).__name__}


def quote_all(metadata):
    coverage = {}
    for dataset in (SUMMARY, MINI):
        try:
            coverage[dataset] = metadata.get_dataset_range(dataset=dataset)
        except Exception:
            coverage[dataset] = None
    rows = [quote(metadata, request, coverage[request.dataset]) for request in REQUESTS]
    totals = {}
    for tier in ("sample", "full"):
        selected = [row for row in rows if row["tier"] == tier]
        extra = PAST_SPY_QUOTE if tier == "sample" else Decimal(0)
        totals[tier] = str(sum((Decimal(row["quoted_usd"]) for row in selected), extra)) if all(
            row["status"] == "metadata_only" for row in selected
        ) else None
    return {
        "mode": "metadata_only",
        "prior_spy_daily_quote_usd": str(PAST_SPY_QUOTE),
        "catalog_coverage": coverage,
        "requests": rows,
        "estimated_total_usd": totals,
        "remaining_team_credit_usd": None,
        "team_credit_expiry": None,
    }


def main():
    if not os.environ.get("DATABENTO_API_KEY"):
        print(json.dumps({"status": "local_session_key_unavailable", "requests_sent": 0}))
        return 2

    import databento as db

    print(json.dumps(quote_all(db.Historical().metadata), indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
