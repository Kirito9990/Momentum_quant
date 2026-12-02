"""Historical dollar closes and cash distributions for whole-share execution."""

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd

from .config import SECTOR_COMPARISON_ETFS, SECTOR_DATA_START_DATE
from .data_loader import PriceSnapshot, trading_calendar

FIELDS = ("Adj Close", "Close", "Dividends", "Capital Gains", "Stock Splits")


@dataclass(frozen=True)
class ExecutionSnapshot:
    signals: PriceSnapshot
    closes: pd.DataFrame
    distributions: pd.DataFrame
    splits: pd.DataFrame  # New shares per old share. One on ordinary days.


def prepare_execution_snapshot(
    frame: pd.DataFrame, *, tickers: tuple[str, ...] = SECTOR_COMPARISON_ETFS,
    start_date: str = SECTOR_DATA_START_DATE,
    end: pd.Timestamp | None = None,
) -> ExecutionSnapshot:
    """Restore each session's share basis from Yahoo's split-normalized history."""
    if frame.empty or not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans:
        raise ValueError("Execution snapshot requires dated historical closes")
    expected_columns = pd.MultiIndex.from_product([FIELDS, tickers])
    if not frame.columns.is_unique or not expected_columns.isin(frame.columns).all():
        raise ValueError("Execution snapshot requires Adj Close, Close and corporate action columns for every ETF")
    end = frame.index[-1] if end is None else end
    calendar = trading_calendar(end, start_date)
    if not frame.index.equals(calendar[calendar <= end]) or frame.index[-1] != end:
        raise ValueError("Execution snapshot does not cover every expected session through the requested end")
    frame = frame.loc[:, expected_columns].astype(float)
    if (not np.isfinite(frame.to_numpy()).all() or (frame < 0).any().any()
            or (frame[["Adj Close", "Close"]] <= 0).any().any()):
        raise ValueError("Execution snapshot has invalid closes or corporate actions")

    splits = frame["Stock Splits"].replace(0, 1)
    # A split is effective at its own close. Undo only later splits.
    vendor_basis = splits.shift(-1, fill_value=1).iloc[::-1].cumprod().iloc[::-1]
    closes = frame["Close"] * vendor_basis
    distributions = (frame["Dividends"] + frame["Capital Gains"]) * vendor_basis
    return ExecutionSnapshot(PriceSnapshot(frame["Adj Close"], closes.iloc[-1], calendar),
                             closes, distributions, splits)


def read_execution_snapshot(path: Path) -> ExecutionSnapshot:
    """Read a complete offline Yahoo-format snapshot."""
    frame = pd.read_csv(path, header=[0, 1], index_col=0, parse_dates=True, float_precision="round_trip")
    return prepare_execution_snapshot(frame)


def download_execution_snapshot(path: Path, end: pd.Timestamp) -> ExecutionSnapshot:
    """Download public daily history and atomically replace the execution cache."""
    import yfinance as yf

    path.parent.mkdir(parents=True, exist_ok=True)
    yf.set_tz_cache_location(str(path.parent / "yfinance"))
    def fetch(symbols):
        return yf.download(
            list(symbols), start=SECTOR_DATA_START_DATE,
            end=(end + pd.Timedelta(days=1)).date().isoformat(), interval="1d", actions=True,
            auto_adjust=False, repair=False, ignore_tz=True, keepna=True, progress=False, threads=False,
        )

    frame = fetch(SECTOR_COMPARISON_ETFS)
    if frame is None or frame.empty:
        raise ValueError("Yahoo Finance returned no execution history")
    # A failed ticker can coexist with successful tickers in a batch response.
    # Replace its entire history from this run, never patch individual prices.
    for symbol in SECTOR_COMPARISON_ETFS:
        columns = pd.MultiIndex.from_product([FIELDS, [symbol]])
        if columns.isin(frame.columns).all() and frame.loc[:, columns].notna().all().all():
            continue
        logging.warning("重新获取 %s 的完整行情历史", symbol)
        fresh = fetch([symbol])
        if fresh is None or fresh.empty or not columns.isin(fresh.columns).all():
            raise ValueError(f"Missing full execution history for {symbol} after retry")
        frame = pd.concat([frame.drop(columns=columns.intersection(frame.columns)), fresh.loc[:, columns]], axis=1)
    snapshot = prepare_execution_snapshot(frame, end=end)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix=".csv", delete=False) as handle:
            temporary = Path(handle.name)
        frame.loc[:, pd.MultiIndex.from_product([FIELDS, SECTOR_COMPARISON_ETFS])].to_csv(temporary)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return snapshot
