"""Parameters frozen by reports/v3-research-protocol.md."""

from dataclasses import dataclass, replace


RISK = ("SPY", "QQQ", "IWM", "VEA", "VWO", "IEF", "TLT", "GLD", "DBC")
TICKERS = (*RISK, "SHY")
US_EQUITY, EQUITY = RISK[:3], RISK[:5]
BUCKETS = {"equity": EQUITY, "treasury": ("IEF", "TLT"), "real": ("GLD", "DBC")}
CAPS = {"equity": .55, "treasury": .55, "real": .40}
EXPOSURES = {"US_equity": US_EQUITY, "developed_ex_US": ("VEA",), "emerging": ("VWO",),
             **BUCKETS, "gold": ("GLD",), "commodity": ("DBC",), "defense": ("SHY",)}
FIRST_OBSERVATIONS = dict(zip(TICKERS, (
    "1993-01-29", "1999-03-10", "2000-05-26", "2007-07-26", "2005-03-10",
    "2002-07-30", "2002-07-30", "2004-11-18", "2006-02-06", "2002-07-30",
)))
END, COMMON, HOLDOUT = "2026-11-30", "2019-07-01", "2023-01-01"
LONG_WINDOWS, SHORT_WINDOWS, COV_WINDOW, TREND_WINDOW = (63, 126, 252), (21, 63, 126), 63, 200
COSTS, RATES, BLOCKS, SEED, RESAMPLES = (.0005, .0015, .003), (0, .02, .04), (10, 20, 60), 20261209, 1000
BUFFER, SHY_RESERVE, SHRINKAGE, VOL_TARGET = .02, .005, .25, .10
REGIME_FLOOR, REGIME_STEP = .40, .15
REGIME_VOL, REGIME_DD, REGIME_CORR = .25, -.10, .80


@dataclass(frozen=True)
class Candidate:
    name: str
    selector: str = "dual"
    weighting: str = "inverse"
    frequency: str = "M"
    windows: tuple[int, ...] = LONG_WINDOWS
    top: int = 4
    regime: str = "none"
    vol: bool = False
    defense: str = "SHY"
    universe: tuple[str, ...] = RISK


B = Candidate("B_dual")
C = replace(B, name="C_ERC_shrink", weighting="erc_shrink")
D = replace(B, name="D_continuous", regime="continuous")
E = replace(B, name="E_vol10", vol=True)
F = replace(C, name="F_complete", regime="continuous", vol=True)
CANDIDATES = (
    Candidate("SPY", selector="spy"),
    Candidate("SPY_SHY", selector="balanced"),
    Candidate("static_equal", selector="static", weighting="equal"),
    Candidate("static_inverse", selector="static"),
    Candidate("absolute", selector="absolute"),
    Candidate("relative", selector="relative"),
    B, C, D, E, F,
    replace(F, name="F_no_ERC", weighting="inverse"),
    replace(F, name="F_no_state", regime="none"),
    replace(F, name="F_no_vol", vol=False),
    replace(B, name="B_weekly", frequency="W"),
    replace(B, name="B_short", windows=SHORT_WINDOWS),
    replace(B, name="B_all", top=len(RISK)),
    replace(B, name="B_equal", weighting="equal"),
    replace(B, name="B_US_equity", universe=US_EQUITY),
    replace(B, name="C_ERC_sample", weighting="erc_sample"),
    replace(B, name="D_binary", regime="binary"),
    replace(F, name="F_cash", defense="cash"),
)
FAMILY = (B.name, C.name, D.name, E.name, F.name)
STRICT_NAMES = ("V1", B.name, C.name, D.name, E.name, F.name, "B_weekly")
REGIMES = {"GFC_covered": ("2008-01-01", "2009-03-09"), "Covid": ("2020-02-01", "2020-04-30"),
           "stock_bond_2022": ("2022-01-01", "2022-12-31"), "2023_2024": ("2023-01-01", "2024-12-31")}
