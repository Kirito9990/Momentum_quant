"""集中读取当前阶段使用的数据配置；planned_* 留待后续阶段实现。"""

import json
import math
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DataConfig:
    expected_symbols: tuple[str, ...]
    min_rows: int
    large_move_threshold: float

    def __post_init__(self) -> None:
        symbols = self.expected_symbols
        if (
            not isinstance(symbols, tuple)
            or not symbols
            or any(not isinstance(s, str) or not s or s.strip() != s or s == "date" for s in symbols)
            or len(set(symbols)) != len(symbols)
        ):
            raise ValueError("expected_symbols 必须是非空、无重复、无首尾空格的名称元组，不能含 date")
        if type(self.min_rows) is not int or self.min_rows < 1:
            raise ValueError("min_rows 必须为正整数")
        threshold = self.large_move_threshold
        if (
            type(threshold) not in (int, float)
            or not math.isfinite(threshold)
            or threshold <= 0
        ):
            raise ValueError("large_move_threshold 必须为有限正数，例如 0.5 表示 50%")


def load_data_config(path: str | Path) -> DataConfig:
    """读取 JSON 的 data 段；不执行或宣称已验证未来的策略参数。"""
    with Path(path).open(encoding="utf-8") as handle:
        document = json.load(handle)
    if not isinstance(document, dict) or not isinstance(document.get("data"), dict):
        raise ValueError("配置必须含 data 对象")
    values = document["data"].copy()
    required = {"expected_symbols", "min_rows", "large_move_threshold"}
    if set(values) != required:
        raise ValueError(f"data 配置项必须恰好为 {sorted(required)}")
    if not isinstance(values["expected_symbols"], list):
        raise ValueError("JSON 中 expected_symbols 必须是数组")
    values["expected_symbols"] = tuple(values["expected_symbols"])
    return DataConfig(**values)


# Monthly dual-momentum research. The earlier weekly study has separate JSON settings.
RISK_ETFS = ("SPY", "QQQ", "IWM", "MDY")
DEFENSIVE_ETF = "SHY"
BENCHMARK = "SPY"
MONTHLY_ETFS = (*RISK_ETFS, DEFENSIVE_ETF)
DATA_START_DATE = "2008-06-01"
BACKTEST_START_DATE = "2010-01-01"
OOS_START_DATE = "2020-01-01"
LOOKBACK_DAYS = 126
VOL_WINDOW = 60
TOP_K = 2
MAX_WEIGHT = 0.50
ABS_MOM_MODE = "ZERO"
TRANSACTION_COST = 0.0005
RF_ANNUAL = 0.02
TRADING_DAYS = 252
CASH_BUFFER = 0.005
SENSITIVITY_LOOKBACKS = (63, 126, 189, 252)
SENSITIVITY_TOP_K = (1, 2)
MONTHLY_CACHE = Path(__file__).resolve().parents[2] / "data_cache" / "monthly_prices.csv"


@dataclass(frozen=True)
class MonthlyConfig:
    """Parameters shared by monthly research and the manual sizing helper."""

    lookback_days: int = LOOKBACK_DAYS
    vol_window: int = VOL_WINDOW
    top_k: int = TOP_K
    max_weight: float = MAX_WEIGHT
    abs_mom_mode: str = ABS_MOM_MODE
    transaction_cost: float = TRANSACTION_COST
    rf_annual: float = RF_ANNUAL
    cash_buffer: float = CASH_BUFFER

    def __post_init__(self) -> None:
        if type(self.lookback_days) is not int or self.lookback_days < 1:
            raise ValueError("lookback_days must be a positive integer")
        if type(self.vol_window) is not int or self.vol_window < 2:
            raise ValueError("vol_window must be an integer of at least two")
        if type(self.top_k) is not int or not 1 <= self.top_k <= len(RISK_ETFS):
            raise ValueError("top_k must be within the number of risk ETFs")
        if not 0 < self.max_weight <= 1:
            raise ValueError("max_weight must be in (0, 1]")
        if self.abs_mom_mode not in ("ZERO", "SHY"):
            raise ValueError("abs_mom_mode must be ZERO or SHY")
        if not 0 <= self.transaction_cost < 0.5 or not 0 <= self.cash_buffer < 1:
            raise ValueError("Invalid transaction cost or cash buffer")
        if not math.isfinite(self.rf_annual):
            raise ValueError("rf_annual must be finite")
