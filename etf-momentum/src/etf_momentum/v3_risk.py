"""Risk allocations, covariance estimates and transparent market states."""

import numpy as np
import pandas as pd

from .v3_config import (
    BUCKETS, CAPS, COV_WINDOW, EQUITY, REGIME_CORR, REGIME_DD, REGIME_FLOOR, REGIME_STEP, REGIME_VOL,
    SHRINKAGE, TREND_WINDOW, VOL_TARGET,
)


def shrink_covariance(covariance: np.ndarray) -> np.ndarray:
    return (1 - SHRINKAGE) * covariance + SHRINKAGE * np.diag(np.diag(covariance))


def risk_share(weights: np.ndarray, covariance: np.ndarray) -> np.ndarray:
    components = weights * (covariance @ weights)
    return components / components.sum() if components.sum() > 0 else np.zeros(len(weights))


def capped_weights(weights: np.ndarray, symbols: tuple[str, ...]) -> np.ndarray:
    """Keep relative weights inside each asset group and redistribute group's capped excess."""
    groups = [np.array([i for i, name in enumerate(symbols) if name in members], dtype=int) for members in BUCKETS.values()]
    remaining = {group: cap for group, (indices, cap) in enumerate(zip(groups, CAPS.values())) if len(indices)}
    result = np.zeros(len(weights))
    budget = min(1, sum(remaining.values()))
    while remaining:
        masses = {group: weights[groups[group]].sum() for group in remaining}
        scale = budget / sum(masses.values()) if sum(masses.values()) else 0
        binding = [group for group, cap in remaining.items() if scale * masses[group] > cap + 1e-14]
        if not binding:
            for group in remaining:
                result[groups[group]] = weights[groups[group]] * scale
            break
        for group in binding:
            cap = remaining.pop(group)
            indices = groups[group]
            result[indices] = weights[indices] / masses[group] * cap
            budget -= cap
    return result


def solve_erc(covariance: np.ndarray, inverse: np.ndarray) -> tuple[np.ndarray, str]:
    """Solve the positive log-risk-budget system by cyclic coordinate descent."""
    if np.linalg.matrix_rank(covariance) != len(inverse):
        return inverse, "singular_inverse"
    scale = np.max(np.diag(covariance))
    normalized = covariance / scale
    x = inverse / np.sqrt(inverse @ normalized @ inverse)
    budget = 1 / len(x)
    for _ in range(150):
        for i in range(len(x)):
            variance = normalized[i, i]
            cross = normalized[i] @ x - variance * x[i]
            x[i] = (-cross + np.sqrt(cross**2 + 4 * variance * budget)) / (2 * variance)
        if np.max(np.abs(risk_share(x, normalized) - budget)) < 1e-8:
            return x / x.sum(), ""
    return inverse, "no_convergence_inverse"


def allocation(symbols: tuple[str, ...], covariance: np.ndarray, method: str) -> tuple[np.ndarray, dict]:
    if not symbols:
        return np.array([]), {"fallback": "no_eligible", "erc_residual": np.nan, "cap_binding": False}
    if covariance.shape != (len(symbols), len(symbols)) or not np.isfinite(covariance).all():
        raise ValueError("Covariance must cover every selected asset")
    variances = np.diag(covariance)
    fallback = ""
    if (variances <= 1e-14).any():
        raw = np.full(len(symbols), 1 / len(symbols))
        fallback = "zero_variance_equal"
    else:
        inverse = 1 / np.sqrt(variances)
        inverse /= inverse.sum()
        raw = np.full(len(symbols), 1 / len(symbols)) if method == "equal" else inverse
        if method.startswith("erc"):
            raw, fallback = solve_erc(shrink_covariance(covariance) if method.endswith("shrink") else covariance, inverse)
    capped = capped_weights(raw, symbols)
    model = shrink_covariance(covariance) if method.endswith("shrink") else covariance
    risk = risk_share(capped, model)
    return capped, {"fallback": fallback, "erc_residual": float(np.max(abs(risk - 1 / len(symbols)))),
                    "cap_binding": not np.allclose(capped, raw), "predicted_risk": risk}


def market_states(prices: pd.DataFrame) -> pd.DataFrame:
    spy = prices["SPY"]
    returns = prices.pct_change()
    correlations = returns.loc[:, EQUITY].rolling(COV_WINDOW).corr()
    pairs = np.triu_indices(len(EQUITY), k=1)
    mean_corr = correlations.to_numpy().reshape(len(prices), len(EQUITY), len(EQUITY))[:, pairs[0], pairs[1]].mean(axis=1)
    result = pd.DataFrame({"trend": spy > spy.rolling(TREND_WINDOW).mean(),
                           "vol20": returns["SPY"].rolling(20).std() * np.sqrt(252),
                           "drawdown126": spy / spy.rolling(126).max() - 1,
                           "equity_corr63": mean_corr}, index=prices.index)
    result["score"] = (result["trend"].astype(int) + result.vol20.le(REGIME_VOL)
                       + result.drawdown126.ge(REGIME_DD) + result.equity_corr63.le(REGIME_CORR))
    result["continuous"] = REGIME_FLOOR + REGIME_STEP * result.score
    result["binary"] = np.where(result.trend, 1., REGIME_FLOOR)
    return result


def volatility_multiplier(weights: np.ndarray, covariance: np.ndarray) -> tuple[float, float]:
    forecast = float(np.sqrt(252 * max(0., weights @ shrink_covariance(covariance) @ weights)))
    return (min(1., VOL_TARGET / forecast) if forecast else 1.), forecast
