"""Generate causal cross-asset targets and exposure diagnostics."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .v3_config import (
    COV_WINDOW, EQUITY, LONG_WINDOWS, RISK, SHY_RESERVE, SHORT_WINDOWS, TICKERS, TREND_WINDOW, Candidate,
)
from .v3_risk import allocation, market_states, risk_share, volatility_multiplier


@dataclass(frozen=True)
class Inputs:
    prices: pd.DataFrame
    calendar: pd.DatetimeIndex
    momentum: dict
    above: pd.DataFrame
    covariance: np.ndarray
    states: pd.DataFrame
    warmup: pd.Timestamp


@dataclass(frozen=True)
class Signals:
    targets: pd.DataFrame
    audit: pd.DataFrame
    risk: pd.DataFrame


def period_ends(calendar: pd.DatetimeIndex, frequency: str) -> pd.DatetimeIndex:
    periods = calendar.to_period("M" if frequency == "M" else "W-FRI")
    return calendar[~periods.duplicated(keep="last")]


def prepare(prices: pd.DataFrame, calendar: pd.DatetimeIndex) -> Inputs:
    prices = prices.loc[:, list(TICKERS)]
    if not np.isfinite(prices.to_numpy()).all() or (prices <= 0).any().any():
        raise ValueError("V3 requires finite prices without forward-filling")
    adjusted = prices.loc[:, list(RISK)]
    momentum = {windows: sum(adjusted.div(adjusted.shift(w)) - 1 for w in windows) / len(windows)
                for windows in (LONG_WINDOWS, SHORT_WINDOWS)}
    covariance = prices.pct_change().rolling(COV_WINDOW).cov().to_numpy().reshape(len(prices), len(TICKERS), len(TICKERS))
    if len(prices) <= max(LONG_WINDOWS):
        raise ValueError("V3 needs 252 returns for common warm-up")
    return Inputs(prices, calendar, momentum, adjusted.gt(adjusted.rolling(TREND_WINDOW).mean()),
                  covariance, market_states(prices), prices.index[max(LONG_WINDOWS)])


def pick(scores: pd.Series, above: pd.Series, candidate: Candidate) -> tuple[str, ...]:
    names = scores.loc[list(candidate.universe)]
    if candidate.selector == "static":
        return tuple(names.index)
    if candidate.selector in ("absolute", "dual"):
        names = names[names.gt(0) & above.loc[names.index]]
    ordered = sorted(names.index, key=lambda ticker: (-names[ticker], ticker))
    return tuple(ordered if candidate.selector == "absolute" else ordered[:candidate.top])


def build_signals(data: Inputs, candidate: Candidate) -> Signals:
    monthly = set(period_ends(data.calendar, candidate.frequency))
    weekly = set(period_ends(data.calendar, "W")) if candidate.vol or candidate.regime != "none" else set()
    if candidate.selector == "spy":
        return Signals(pd.DataFrame([{"SPY": 1.}], index=[data.warmup]).reindex(columns=TICKERS, fill_value=0),
                       pd.DataFrame(), pd.DataFrame())
    rows, risk_rows, targets = [], [], {}
    symbols: tuple[str, ...] = ()
    original = np.zeros(len(RISK))
    info = None
    for date in data.prices.index[data.prices.index >= data.warmup]:
        refresh = date in monthly
        if not refresh and date not in weekly:
            continue
        if candidate.selector == "balanced":
            if refresh:
                targets[date] = np.array([.5, 0, 0, 0, 0, 0, 0, 0, 0, .5])
            continue
        ix = data.prices.index.get_loc(date)
        covariance = data.covariance[ix, :len(RISK), :len(RISK)]
        if refresh:
            symbols = pick(data.momentum[candidate.windows].loc[date], data.above.loc[date], candidate)
            chosen = np.array([RISK.index(ticker) for ticker in symbols], dtype=int)
            selected_covariance = covariance[np.ix_(chosen, chosen)]
            result, info = allocation(symbols, selected_covariance, candidate.weighting)
            original = np.zeros(len(RISK))
            original[chosen] = result
            sample_risk = risk_share(result, selected_covariance)
            for i, ticker in enumerate(symbols):
                risk_rows.append((date, ticker, 1 / len(symbols), info["predicted_risk"][i], sample_risk[i], result[i]))
        if info is None:
            # Weekly overlays start after that strategy has generated its first base signal.
            continue
        scale, forecast = volatility_multiplier(original, covariance)
        regime = float(data.states.at[date, candidate.regime]) if candidate.regime != "none" else 1.
        effective = float(regime * (scale if candidate.vol else 1.))
        weights = np.zeros(len(TICKERS))
        weights[:-1] = original * effective * (1 - SHY_RESERVE)
        if candidate.defense == "SHY":
            weights[-1] = max(0., 1 - SHY_RESERVE - weights.sum())
        targets[date] = weights
        rows.append((date, refresh, " ".join(symbols), info["fallback"] if refresh else "",
                     info["erc_residual"] if refresh else np.nan, info["cap_binding"] if refresh else False,
                     data.states.at[date, "score"], regime, scale if candidate.vol else 1., forecast,
                     weights[:-1].sum(), weights[-1], weights[:len(EQUITY)].sum()))
    output = pd.DataFrame.from_dict(targets, orient="index", columns=TICKERS).sort_index()
    output.index = pd.DatetimeIndex(output.index, name="signal_date")
    audit = pd.DataFrame(rows, columns=["signal_date", "selection_refresh", "selected", "fallback", "rc_residual",
                                       "cap_binding", "state_score", "regime_multiplier", "vol_multiplier",
                                       "forecast_risk_vol", "risky_weight", "SHY_weight", "equity_weight"])
    risk = pd.DataFrame(risk_rows, columns=["signal_date", "ticker", "target_rc_share", "forecast_rc_share",
                                          "common_sample_rc_share", "base_weight"])
    return Signals(output, audit, risk)
