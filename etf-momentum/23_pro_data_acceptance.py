"""Bounded read-only acceptance for licensed vendors and public Yahoo evidence."""

import argparse
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import exchange_calendars as xcals
import pandas as pd

from etf_momentum.pro_data import (
    INDEX_TABLES, SCHEMA_LIMIT, MarketSlice, compare_sessions, databento_sample,
    index_one_probe, vendor_daily, yahoo_sample,
)

ROOT = Path(__file__).resolve().parent


def normalized_sample(frame, market, market_session):
    if market.schema == "ohlcv-1d":
        return vendor_daily(frame, market.dataset)
    if not market_session:
        raise ValueError("A session is required when saving a near-close intraday slice")
    day = pd.Timestamp(market_session)
    clock = xcals.get_calendar("XNYS", start=day - pd.Timedelta(days=12), end=day + pd.Timedelta(days=12))
    close = clock.session_close(day)
    tick_time = pd.DatetimeIndex(frame.index)
    if tick_time.tzinfo is None or tick_time.hasnans or not tick_time.is_unique:
        raise ValueError("Intraday sample timestamps must be unique and timezone-aware")
    if not (close - pd.Timedelta(minutes=1) >= market.start and market.end == close):
        raise ValueError("Intraday requests for comparison must end at the regular close and cover the final minute")
    if market.schema == "ohlcv-1m":
        last = frame.loc[tick_time == close - pd.Timedelta(minutes=1)]
        return pd.DataFrame({"session": [day], "regular_last_minute_close": [last["close"].iloc[0] if len(last) else None]})
    available = frame.loc[(tick_time >= close - pd.Timedelta(minutes=1)) & (tick_time < close)].sort_index()
    if available.empty:
        return pd.DataFrame({"session": [day]})
    last = available.iloc[-1]
    return pd.DataFrame({"session": [day], "quote_utc": [available.index[-1].isoformat()],
                         "bid": [last["bid_px_00"]], "ask": [last["ask_px_00"]]})


def save_local(frame, label):
    directory = ROOT / "data_cache" / "pro_data"
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, prefix=label + "-", suffix=".csv", delete=False) as file:
        path = Path(file.name)
    frame.to_csv(path, index=False)
    return str(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="task", required=True)
    db = sub.add_parser("databento")
    db.add_argument("--dataset", default="EQUS.SUMMARY")
    db.add_argument("--schema", default="ohlcv-1d", choices=SCHEMA_LIMIT)
    db.add_argument("--symbol", default="SPY")
    db.add_argument("--start", required=True)
    db.add_argument("--end", required=True)
    db.add_argument("--read-zero-cost", action="store_true")
    db.add_argument("--save-local", action="store_true", help="Use only if the data license permits local research storage")
    db.add_argument("--market-session", help="Session date for a near-close intraday slice")
    io = sub.add_parser("index-one")
    io.add_argument("--table", choices=INDEX_TABLES, default=INDEX_TABLES[0])
    io.add_argument("--when", required=True)
    io.add_argument("--confirmed-included-read", action="store_true")
    comparison = sub.add_parser("compare")
    comparison.add_argument("--provider", action="append", type=Path, default=[])
    comparison.add_argument("--yahoo", required=True, type=Path)
    comparison.add_argument("--yahoo-volume", required=True, type=Path)
    comparison.add_argument("--symbol", required=True)
    comparison.add_argument("--start", required=True)
    comparison.add_argument("--end", required=True)
    args = parser.parse_args()
    if args.task == "databento":
        key = os.environ.get("DATABENTO_API_KEY")
        result = {"status": "credential_unavailable"}
        if key:
            sample = MarketSlice.create(args.dataset, args.schema, args.symbol, args.start, args.end)
            try:
                vendor = import_module("databento")
            except ModuleNotFoundError:
                result = {"status": "databento_sdk_unavailable"}
            else:
                try:
                    result, frame = databento_sample(vendor.Historical(key), sample, args.read_zero_cost)
                    if args.save_local and frame is not None and not frame.empty:
                        result["local_file"] = save_local(normalized_sample(frame, sample, args.market_session), args.symbol)
                except Exception as error:
                    # Provider exception messages can include credentials or access-controlled identifiers.
                    result = {"status": "provider_call_or_normalization_failed", "error_type": type(error).__name__}
    elif args.task == "index-one":
        key = os.environ.get("INDEXONE_API_KEY")
        token = os.environ.get("INDEXONE_ID_TOKEN")
        index_id = os.environ.get("INDEXONE_WORKFLOW_ID")
        if not all((key, token, index_id)):
            result = {"status": "credential_or_authorized_workflow_unavailable"}
        elif not args.confirmed_included_read:
            result = {"status": "included_read_rights_unconfirmed"}
        else:
            result = index_one_probe(args.table, index_id, args.when, key, token)
    else:
        start, end = pd.Timestamp(args.start), pd.Timestamp(args.end)
        if start.tzinfo is not None or end.tzinfo is not None or not pd.Timedelta(0) <= end - start <= pd.Timedelta(days=6):
            parser.error("Compare up to seven calendar dates using session dates, not timestamps")
        cal = xcals.get_calendar("XNYS", start=start - pd.Timedelta(days=12), end=end + pd.Timedelta(days=12))
        yahoo, closes = yahoo_sample(args.yahoo, args.yahoo_volume, args.symbol, args.start, args.end, cal.schedule.close)
        source = pd.DataFrame(index=pd.DatetimeIndex([], name="session"))
        for path in args.provider:
            incoming = pd.read_csv(path, parse_dates=["session"]).set_index("session")
            if len(incoming) > 7 or set(incoming.columns) & set(source.columns):
                parser.error("Require at most seven rows per input and one source for each metric")
            source = source.join(incoming, how="outer")
        result_frame = compare_sessions(yahoo, source.reset_index(), closes)
        result = {"status": "provider_files_checked" if args.provider else "yahoo_baseline_only",
                  "sessions": len(result_frame), "yahoo_missing": int(result_frame.yahoo_missing.sum()),
                  "matched_official_closes": int(result_frame.official_close_delta_bps.count()),
                  "matched_next_official_closes": int(result_frame.next_session_official_delta_bps.count()),
                  "yahoo_split_sessions": int(result_frame.yahoo_split.fillna(1).ne(1).sum()),
                  "yahoo_cash_distribution_sessions": int(result_frame.yahoo_cash.fillna(0).ne(0).sum()),
                  "yahoo_volume_sessions": int(result_frame.yahoo_volume.count()),
                  "input_sha256": [hashlib.sha256(x.read_bytes()).hexdigest()
                                   for x in [args.yahoo, args.yahoo_volume, *args.provider]]}
        if args.provider:
            result["local_file"] = save_local(result_frame.rename_axis("session").reset_index(), args.symbol + "-comparison")
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
