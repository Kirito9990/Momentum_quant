"""Independent bounded market-data acceptance helpers. No strategy or trading imports."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

import numpy as np
import pandas as pd

from .data_loader import trading_calendar

SCHEMA_LIMIT = {"ohlcv-1d": pd.Timedelta(days=7),
                "ohlcv-1m": pd.Timedelta(minutes=3), "bbo-1m": pd.Timedelta(minutes=3)}
INDEX_TABLES = ("index-values-eod", "index-holdings", "index-weightings",
                "index-universes", "index-corporate-actions")
INDEX_QUERY = "https://api.indexone.io/query"
INDEX_BODY_LIMIT = 512 * 1024
NUMERIC_SAMPLE = ("official_close", "vendor_daily_close", "vendor_daily_volume", "regular_last_minute_close",
                  "event_split", "event_cash", "bid", "ask")


@dataclass(frozen=True)
class MarketSlice:
    dataset: str
    schema: str
    symbol: str
    start: pd.Timestamp
    end: pd.Timestamp

    @classmethod
    def create(cls, dataset, schema, symbol, start, end):
        if not re.fullmatch(r"[A-Z0-9]+\.[A-Z0-9]+", dataset) or not re.fullmatch(r"[A-Z0-9][A-Z0-9./-]{0,11}", symbol):
            raise ValueError("Provide one explicit dataset and one raw ticker")
        if schema not in SCHEMA_LIMIT:
            raise ValueError("Sample payload schema is outside the acceptance scope")
        first, last = pd.Timestamp(start), pd.Timestamp(end)
        if first.tzinfo is None or last.tzinfo is None:
            raise ValueError("Both request boundaries need explicit UTC offsets")
        first, last = first.tz_convert("UTC"), last.tz_convert("UTC")
        if not pd.Timedelta(0) < last - first <= SCHEMA_LIMIT[schema]:
            raise ValueError("Sample time span exceeds the schema limit")
        if schema == "ohlcv-1d" and (first != first.normalize() or last != last.normalize()):
            raise ValueError("Daily sample boundaries must be UTC midnights")
        return cls(dataset, schema, symbol, first, last)

    def parameters(self):
        return {"dataset": self.dataset, "schema": self.schema, "symbols": [self.symbol],
                "stype_in": "raw_symbol", "start": self.start.isoformat(), "end": self.end.isoformat()}


def databento_sample(client, sample, read_zero_cost):
    """Quote an identical explicit request before any payload call."""
    coverage = client.metadata.get_dataset_range(dataset=sample.dataset)
    schemas = client.metadata.list_schemas(dataset=sample.dataset)
    result = {"dataset": sample.dataset, "schema": sample.schema, "symbol": sample.symbol,
              "start_utc": sample.start.isoformat(), "end_utc_exclusive": sample.end.isoformat(),
              "catalog_range": coverage, "catalog_schemas": schemas}
    if sample.schema not in schemas:
        return {**result, "status": "schema_not_listed"}, None
    params = sample.parameters()
    try:
        quote = Decimal(str(client.metadata.get_cost(**params)))
    except (InvalidOperation, TypeError):
        return {**result, "status": "unverified_quote"}, None
    if not quote.is_finite() or quote < 0:
        return {**result, "status": "unverified_quote"}, None
    result["quoted_usd"] = str(quote)
    if quote != 0:
        return {**result, "status": "nonzero_quote_payload_skipped"}, None
    if not read_zero_cost:
        return {**result, "status": "zero_quote_metadata_only"}, None
    frame = client.timeseries.get_range(**params).to_df()
    return {**result, "status": "sample_received" if len(frame) else "empty_sample", "rows": len(frame)}, frame


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def index_one_probe(table, index_id, timestamp, api_key, id_token):
    """Run a single bounded GET on a team-owned workflow, with neither mutation nor pagination."""
    if table not in INDEX_TABLES or not re.fullmatch(r"idx_[A-Za-z0-9]+", index_id or ""):
        raise ValueError("Require an authorized index workflow ID and an allowed data table")
    when = pd.Timestamp(timestamp)
    if when.tzinfo is None:
        raise ValueError("Exact Index One time needs an explicit offset")
    utc = when.tz_convert("UTC").strftime("%Y-%m-%d %H:%M:%S")
    query = urlencode({"table": table, "pk": index_id, "sk": utc, "limit": 1,
                       "attributes": "time,value" if table == "index-values-eod" else "time"})
    request = Request(f"{INDEX_QUERY}?{query}", headers={"Accept": "application/json", "x-api-key": api_key,
                                                        "Authorization": id_token}, method="GET")
    try:
        with build_opener(RejectRedirect()).open(request, timeout=10) as response:
            body = response.read(INDEX_BODY_LIMIT + 1)
        if len(body) > INDEX_BODY_LIMIT:
            return {"status": "response_too_large"}
        payload = json.loads(body)
        count = payload.get("count") if isinstance(payload, dict) else None
        if type(count) is not int or not 0 <= count <= 1:
            return {"status": "unexpected_response"}
        return {"status": "workflow_row_visible" if count else "no_matching_workflow_row", "rows": count,
                "table": table, "time_utc": utc, "fields_verified": ["time", "value"] if count and
                table == "index-values-eod" and all(k in payload["items"][0] for k in ("time", "value")) else
                ["time"] if count and "time" in payload["items"][0] else []}
    except HTTPError as error:
        return {"status": "http_error", "http_status": error.code}
    except (URLError, OSError, ValueError, IndexError, KeyError, TypeError):
        return {"status": "response_unavailable"}


def vendor_daily(frame, dataset):
    """Keep consolidated EOD separate from a UTC OHLCV bucket built from venue trades."""
    stamps = pd.DatetimeIndex(frame.index)
    if stamps.tzinfo is None or stamps.hasnans or not stamps.is_unique:
        raise ValueError("Require unique and timezone-aware Databento daily labels")
    utc = stamps.tz_convert("UTC")
    if not utc.equals(utc.normalize()):
        raise ValueError("Require UTC midnight labels for daily bars")
    column = "official_close" if dataset == "EQUS.SUMMARY" else "vendor_daily_close"
    return pd.DataFrame({"session": utc.tz_localize(None), column: frame["close"].to_numpy(),
                         "vendor_daily_volume": frame["volume"].to_numpy()})


def compare_sessions(yahoo, provider, closes_utc):
    """Align on every expected XNYS label and keep missing and incompatible measures visible."""
    calendar = pd.DatetimeIndex(closes_utc.index)
    if (calendar.tzinfo is not None or not calendar.is_unique or not calendar.is_monotonic_increasing
            or not yahoo.index.is_unique or not yahoo.index.isin(calendar).all()):
        raise ValueError("Yahoo sample or exchange calendar is not correctly keyed by session")
    supplied = provider.copy()
    supplied["session"] = pd.to_datetime(supplied["session"], format="%Y-%m-%d")
    supplied = supplied.set_index("session")
    if not supplied.index.is_unique or not supplied.index.isin(calendar).all():
        raise ValueError("External sample has duplicate or unexpected sessions")
    out = yahoo.reindex(calendar).copy()
    for column in NUMERIC_SAMPLE:
        raw = pd.to_numeric(supplied[column], errors="raise").reindex(calendar) if column in supplied else np.nan
        series = pd.Series(raw, index=calendar, dtype=float)
        zero_allowed = column in {"event_cash", "vendor_daily_volume"}
        invalid = series.notna() & (~np.isfinite(series) | (series < 0 if zero_allowed else series <= 0))
        out[column + "_invalid"] = invalid
        out[column] = series.mask(invalid)
    out["yahoo_missing"] = out["yahoo_nominal_close"].isna()
    out["official_close_missing"] = out["official_close"].isna()
    out["official_close_delta_bps"] = (out["official_close"] / out["yahoo_nominal_close"] - 1) * 10_000
    out["official_close_review_gt_10bps"] = out["official_close_delta_bps"].abs().gt(10).where(~out["official_close_missing"])
    out["utc_bar_close_delta_bps"] = (out["vendor_daily_close"] / out["yahoo_nominal_close"] - 1) * 10_000
    out["last_minute_vs_yahoo_bps"] = (out["regular_last_minute_close"] / out["yahoo_nominal_close"] - 1) * 10_000
    out["volume_ratio_vendor_to_yahoo"] = out["vendor_daily_volume"] / out["yahoo_volume"].where(out["yahoo_volume"] > 0)
    if "quote_utc" in supplied and not supplied["quote_utc"].dropna().astype(str).str.contains(r"(?:Z|[+-]\d{2}:\d{2})$").all():
        raise ValueError("External quote timestamps need explicit offsets")
    quote_time = (pd.to_datetime(supplied["quote_utc"], format="ISO8601", utc=True, errors="raise").reindex(calendar)
                  if "quote_utc" in supplied else pd.Series(pd.NaT, index=calendar, dtype="datetime64[ns, UTC]"))
    age = pd.to_datetime(closes_utc, utc=True) - quote_time
    quote_ok = age.gt(pd.Timedelta(0)) & age.le(pd.Timedelta(minutes=1)) & out["ask"].ge(out["bid"])
    out["near_close_spread_bps"] = (10_000 * (out["ask"] - out["bid"]) /
                                    ((out["ask"] + out["bid"]) / 2)).where(quote_ok)
    out["quote_valid_at_preclose"] = quote_ok
    out["split_delta"] = out["event_split"] - out["yahoo_split"]
    out["cash_delta"] = out["event_cash"] - out["yahoo_cash"]
    event_return = (out["official_close"] + out["event_cash"]) * out["event_split"] / out["official_close"].shift(1) - 1
    out["total_return_delta_bps"] = (event_return - out["yahoo_adj_close"].pct_change(fill_method=None)) * 10_000
    out["next_session_official_close"] = out["official_close"].shift(-1)
    out["next_session_yahoo_nominal_close"] = out["yahoo_nominal_close"].shift(-1)
    out["next_session_official_delta_bps"] = out["official_close_delta_bps"].shift(-1)
    return out


def yahoo_sample(close_source, volume_source, symbol, start, end, close_calendar):
    """Read the frozen Yahoo source and the existing nominal-price bridge without changing either."""
    from .execution_data import read_execution_snapshot

    raw_vol = pd.read_csv(volume_source, header=[0, 1], index_col=0, parse_dates=True, float_precision="round_trip")
    tape = read_execution_snapshot(close_source)
    window = trading_calendar(pd.Timestamp(end), start)
    window = window[(window >= start) & (window <= end)]
    return pd.DataFrame({
        "yahoo_nominal_close": tape.closes[symbol].reindex(window),
        "yahoo_adj_close": tape.signals.adjusted[symbol].reindex(window),
        "yahoo_split": tape.splits[symbol].reindex(window),
        "yahoo_cash": tape.distributions[symbol].reindex(window),
        "yahoo_volume": raw_vol[("Volume", symbol)].reindex(window) if ("Volume", symbol) in raw_vol else np.nan,
    }), close_calendar.reindex(window)
