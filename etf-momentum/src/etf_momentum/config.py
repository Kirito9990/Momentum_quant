"""Central configuration for monthly ETF dual momentum."""

import math
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path


RISK_ETFS = ("SPY", "QQQ", "IWM", "MDY")
DEFENSIVE_ETF = "SHY"
BENCHMARK = "SPY"
MONTHLY_ETFS = (*RISK_ETFS, DEFENSIVE_ETF)
DEFENSIVE_CANDIDATES = ("TLT", "GLD")
DUAL_UNIVERSE_ETFS = (*MONTHLY_ETFS, *DEFENSIVE_CANDIDATES)
SECTOR_ETFS = ("XLK", "XLV", "XLF", "XLE", "XLY", "XLP", "XLI", "XLB", "XLRE", "XLU", "XLC")
SECTOR_COMPARISON_ETFS = (*DUAL_UNIVERSE_ETFS, *SECTOR_ETFS)
SECTOR_DATA_START_DATE = "2018-06-19"
SECTOR_TOP_K = (3, 4)
DATA_START_DATE = "2008-06-01"
BACKTEST_START_DATE = "2010-01-01"
OOS_START_DATE = "2020-01-01"
LOOKBACK_DAYS = 126
VOL_WINDOW = 60
TOP_K = 2
MAX_WEIGHT = 0.50
ABS_MOM_MODE = "ZERO"
REGIME_SMA_WINDOW = 200
REGIME_CONFIRMATION_WINDOW = 50
BEAR_RISK_CAP = 0.50
TRANSACTION_COST = 0.0005
RF_ANNUAL = 0.02
TRADING_DAYS = 252
CASH_BUFFER = 0.005
SENSITIVITY_LOOKBACKS = (63, 126, 189, 252)
ENSEMBLE_LOOKBACKS = (63, 126, 252)
REBALANCE_BUFFER = 0.05
TRAILING_STOP_DRAWDOWN = 0.15
SECTOR_WIDE_TRAILING_STOP = 0.20
SECTOR_INCUMBENT_BONUS = 0.10
SENSITIVITY_TOP_K = (1, 2)
MONTHLY_CACHE = Path(__file__).resolve().parents[2] / "data_cache" / "monthly_prices.csv"
DEFENSIVE_CACHE = MONTHLY_CACHE.with_name("defensive_prices.csv")
SECTOR_CACHE = MONTHLY_CACHE.with_name("sector_prices.csv")
RESEARCH_MONITOR_CASH = Decimal("100000")
RESEARCH_MONITOR_GAP_CUSHION = Decimal("0.02")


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
    regime_filter: bool = False
    ensemble_momentum: bool = False
    rebalance_buffer: float = 0.0
    defensive_rotation: bool = False
    daily_macro_stop: bool = False
    daily_trailing_stop: bool = False
    monthly_regime_block: bool = False
    defensive_trend_filter: bool = False
    dual_sma_confirmation: bool = False
    sector_rotation: bool = False
    sector_inverse_volatility: bool = False
    sector_rank_hysteresis: bool = False
    trailing_stop_drawdown: float = TRAILING_STOP_DRAWDOWN

    @property
    def offensive_tickers(self) -> tuple[str, ...]:
        return SECTOR_ETFS if self.sector_rotation else RISK_ETFS

    @property
    def tickers(self) -> tuple[str, ...]:
        if self.sector_rotation:
            return (*SECTOR_ETFS, DEFENSIVE_ETF, *DEFENSIVE_CANDIDATES)
        return DUAL_UNIVERSE_ETFS if self.defensive_rotation else MONTHLY_ETFS

    def __post_init__(self) -> None:
        if type(self.lookback_days) is not int or self.lookback_days < 1:
            raise ValueError("lookback_days must be a positive integer")
        if type(self.vol_window) is not int or self.vol_window < 2:
            raise ValueError("vol_window must be an integer of at least two")
        if type(self.top_k) is not int or not 1 <= self.top_k <= len(self.offensive_tickers):
            raise ValueError("top_k must be within the number of risk ETFs")
        if not 0 < self.max_weight <= 1:
            raise ValueError("max_weight must be in (0, 1]")
        if self.abs_mom_mode not in ("ZERO", "SHY"):
            raise ValueError("abs_mom_mode must be ZERO or SHY")
        if self.ensemble_momentum and (self.abs_mom_mode != "ZERO" or self.regime_filter):
            raise ValueError("Ensemble momentum requires the ZERO filter and no SMA regime filter")
        if self.defensive_rotation and not self.ensemble_momentum:
            raise ValueError("Defensive rotation requires ensemble momentum")
        if self.monthly_regime_block and not self.defensive_rotation:
            raise ValueError("Monthly regime block requires defensive rotation")
        if self.defensive_trend_filter and not self.monthly_regime_block:
            raise ValueError("Defensive trend filter requires the monthly regime block")
        if self.dual_sma_confirmation and not self.monthly_regime_block:
            raise ValueError("Dual SMA confirmation requires the monthly regime block")
        if self.sector_rotation and not self.defensive_rotation:
            raise ValueError("Sector rotation requires defensive rotation")
        if (self.sector_inverse_volatility or self.sector_rank_hysteresis) and not self.sector_rotation:
            raise ValueError("Sector weighting and rank hysteresis require sector rotation")
        if not 0 < self.trailing_stop_drawdown < 1:
            raise ValueError("trailing_stop_drawdown must be in (0, 1)")
        if not 0 <= self.rebalance_buffer < 1:
            raise ValueError("rebalance_buffer must be in [0, 1)")
        if not 0 <= self.transaction_cost < 0.5 or not 0 <= self.cash_buffer < 1:
            raise ValueError("Invalid transaction cost or cash buffer")
        if not math.isfinite(self.rf_annual):
            raise ValueError("rf_annual must be finite")


FROZEN_SECTOR_CONFIG = MonthlyConfig(
    top_k=3,
    ensemble_momentum=True,
    defensive_rotation=True,
    sector_rotation=True,
    sector_inverse_volatility=True,
    sector_rank_hysteresis=False,
    monthly_regime_block=True,
    dual_sma_confirmation=True,
    defensive_trend_filter=True,
    daily_macro_stop=True,
    daily_trailing_stop=True,
    trailing_stop_drawdown=SECTOR_WIDE_TRAILING_STOP,
    rebalance_buffer=REBALANCE_BUFFER,
)


@dataclass(frozen=True)
class ReversionConfig:
    name: str
    entry: float = -1.5
    holding_limit: int = 10
    trend_filter: bool = False
    use_rsi: bool = False
    window: int = 20
    rsi_window: int = 5
    rsi_exit: float = 50.0
    max_positions: int = 4
    trailing_stop: float = 0.10
    cash_buffer: float = CASH_BUFFER


REVERSION_CANDIDATES = (
    ReversionConfig("Z20_base"),
    ReversionConfig("Z20_mild", entry=-1.0),
    ReversionConfig("Z20_strict", entry=-2.0),
    ReversionConfig("Z20_short", holding_limit=5),
    ReversionConfig("Z20_long", holding_limit=15),
    ReversionConfig("Z20_trend", trend_filter=True),
    ReversionConfig("RSI5", entry=25, use_rsi=True),
)
V2_ALLOCATIONS = (0.8, 0.7, 0.6, 0.5)
V2_COSTS = (TRANSACTION_COST, 0.0015, 0.003)
V2_HISTORY_END = "2026-11-30"
V2_OOS_START = "2023-01-01"
V2_FORWARD_START = "2026-12-10"
V2_WALK_START = 2022
V2_WALK_MIN_TRADES = 25
V2_CORRELATION_WINDOW = 63
V2_SHARPE_WINDOW = 126
V2_BOOTSTRAP = (20, 2000, 20261209)
V2_AUDIT_CASH_RATES = (0.0, 0.02, 0.04)
V2_AUDIT_WEIGHT_STEPS = 12
V2_FORWARD_PRICE_TOLERANCE = 2e-6
V2_FORWARD_LEDGER_TOLERANCE = 2e-5
