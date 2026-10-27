"""严格读取每日宽表价格；保留观测值，不插值、不排序、不自动纠错。"""

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .config import DataConfig


class PriceDataError(ValueError):
    """CSV 不满足研究数据契约。"""


@dataclass
class LoadedPrices:
    prices: pd.DataFrame
    large_moves: pd.DataFrame


def load_prices_csv(path: str | Path, config: DataConfig) -> LoadedPrices:
    """返回日期索引的 float64 价格表，以及超阈值的相邻观测收益。

    CSV: date,SYMBOL_1,SYMBOL_2,...；日期严格为 YYYY-MM-DD。
    文件不存在时保留 FileNotFoundError；结构或数值错误为 PriceDataError。
    """
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle, strict=True))
    except (csv.Error, UnicodeError) as error:
        raise PriceDataError(f"CSV 编码或语法错误：{error}") from error

    if not rows:
        raise PriceDataError("CSV 为空")
    header, *records = rows
    if not header or header[0] != "date":
        raise PriceDataError("第一列必须为 date")
    if any(not name or name != name.strip() for name in header):
        raise PriceDataError("列名不能为空或带首尾空格")
    if len(set(header)) != len(header):
        raise PriceDataError("列名重复")
    expected = set(config.expected_symbols)
    actual = set(header[1:])
    if actual != expected:
        raise PriceDataError(
            f"资产列不匹配：缺少 {sorted(expected - actual)}；多出 {sorted(actual - expected)}"
        )
    for row_number, row in enumerate(records, start=2):
        if len(row) != len(header):
            raise PriceDataError(f"CSV 第 {row_number} 条记录列数错误或存在空行")
    if len(records) < config.min_rows:
        raise PriceDataError(f"观测数不足：需要至少 {config.min_rows} 行，实际 {len(records)} 行")

    raw = pd.DataFrame(records, columns=header)
    if not raw["date"].str.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}").all():
        raise PriceDataError("日期必须严格使用 YYYY-MM-DD，不能为空或包含时间")
    try:
        dates = pd.DatetimeIndex(pd.to_datetime(raw["date"], format="%Y-%m-%d", errors="raise"))
    except (ValueError, OverflowError) as error:
        raise PriceDataError(f"日期无效：{error}") from error
    if dates.has_duplicates:
        raise PriceDataError("日期重复：每日只允许一条观测")
    if not dates.is_monotonic_increasing:
        raise PriceDataError("日期必须严格递增；请检查源文件，不自动排序")

    # 统一采用配置中的资产顺序，避免 CSV 列顺序影响后续排名的并列处理。
    cells = raw[list(config.expected_symbols)].apply(lambda column: column.str.strip())
    if cells.eq("").any().any():
        raise PriceDataError("价格存在缺失值；不会前向或后向填充")
    try:
        prices = cells.apply(pd.to_numeric, errors="raise").astype("float64")
    except (ValueError, OverflowError) as error:
        raise PriceDataError(f"价格必须为数值：{error}") from error
    if not np.isfinite(prices.to_numpy()).all():
        raise PriceDataError("价格必须为有限数值，不能含 NaN 或无穷大")
    if (prices <= 0).any().any():
        raise PriceDataError("价格必须严格大于零")
    prices.index = dates.rename("date")

    # r[t, i] = P[t, i] / P[t-1, i] - 1。首行没有前一期，不定义收益。
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        returns = prices.pct_change(fill_method=None).iloc[1:]
    if not np.isfinite(returns.to_numpy()).all():
        raise PriceDataError("价格比例导致数值溢出，请检查价格单位及极端数值")
    long_returns = returns.rename_axis(columns="symbol").stack()
    large_moves = (
        long_returns[long_returns.abs() > config.large_move_threshold]
        .rename("simple_return")
        .reset_index()
    )
    return LoadedPrices(prices=prices, large_moves=large_moves)
