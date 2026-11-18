"""Central configuration for monthly ETF dual momentum."""

import math
from dataclasses import dataclass
from pathlib import Path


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
