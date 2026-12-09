"""Validated public fixed-universe closes, company actions and volume."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
import os

import numpy as np
import pandas as pd

from .data_loader import trading_calendar
from .execution_data import ExecutionSnapshot, FIELDS, prepare_execution_snapshot
from .v3_config import END, FIRST_OBSERVATIONS, TICKERS


@dataclass(frozen=True)
class ResearchData:
    execution: ExecutionSnapshot
    volume: pd.DataFrame
    quality: pd.DataFrame


def load_v3(path: Path, end: str = END) -> ResearchData:
    raw = pd.read_csv(path, header=[0, 1], index_col=0, parse_dates=True, float_precision="round_trip")
    if (raw.empty or not raw.index.is_unique or not raw.index.is_monotonic_increasing
            or not isinstance(raw.index, pd.DatetimeIndex) or raw.index.hasnans):
        raise ValueError("V3 price cache requires unique and ordered US sessions")
    end = pd.Timestamp(end)
    if raw.index[-1] != end:
        raise ValueError("V3 snapshot must terminate at the designated close")
    columns = pd.MultiIndex.from_product([(*FIELDS, "Volume"), TICKERS])
    if not raw.columns.is_unique or not columns.isin(raw.columns).all():
        raise ValueError("Required fields or fixed pool missing from Yahoo snapshot")
    first = max(FIRST_OBSERVATIONS.values())
    calendar = trading_calendar(end, min(FIRST_OBSERVATIONS.values()))
    quality = []
    for ticker, begin in FIRST_OBSERVATIONS.items():
        series = raw.loc[:, pd.IndexSlice[:, ticker]]
        price = raw["Adj Close"][ticker].dropna()
        expected = calendar[(calendar >= begin) & (calendar <= end)]
        if not price.index.equals(expected) or not np.isfinite(series.loc[expected, columns[columns.get_level_values(1) == ticker]]).all().all():
            raise ValueError(f"Missing sessions or invalid fields during listed history for {ticker}")
        volume = raw["Volume"][ticker].loc[expected]
        if (volume < 0).any():
            raise ValueError(f"Invalid volume for {ticker}")
        # Yahoo's close and volume are in its split-adjusted quotation basis.
        dollar = raw["Close"][ticker].loc[expected] * volume
        rolling = dollar.rolling(30).mean().dropna()
        quality.append({"ticker": ticker, "first_valid": expected[0], "last_valid": expected[-1],
                        "observations": len(expected), "zero_volume_days": int(volume.eq(0).sum()),
                        "trailing_30d_mean_dollar_volume": rolling.iloc[-1],
                        "common_history_30d_below_3m_sessions": int(rolling.loc[first:].lt(3e6).sum()),
                        "min_nominal_vendor_close": raw["Close"][ticker].loc[first:].min(),
                        "max_abs_adjusted_daily_return": price.pct_change().abs().max()})
    execution = prepare_execution_snapshot(raw.loc[first:], tickers=TICKERS, start_date=first, end=end)
    return ResearchData(execution, raw.loc[first:, "Volume"].loc[:, list(TICKERS)], pd.DataFrame(quality))


def fetch_v3(path: Path, end: str = END) -> ResearchData:
    import yfinance as yf

    path.parent.mkdir(parents=True, exist_ok=True)
    yf.set_tz_cache_location(str(path.parent / "v3-yfinance"))
    frame = yf.download(list(TICKERS), start="1993-01-01", end=(pd.Timestamp(end) + pd.Timedelta(days=1)).date().isoformat(),
                        actions=True, auto_adjust=False, repair=False, ignore_tz=True, keepna=True,
                        progress=False, threads=4, timeout=25)
    with NamedTemporaryFile(dir=path.parent, suffix=".csv", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        frame.to_csv(temporary, index_label="date")
        validated = load_v3(temporary, end)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return validated
