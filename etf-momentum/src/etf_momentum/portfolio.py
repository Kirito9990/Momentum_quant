"""Shared close-of-session allocation and transaction-cost calculation."""

from decimal import Decimal

import numpy as np


def plan_rebalance(
    current_weights: np.ndarray,
    target_weights: np.ndarray,
    nav: float | Decimal,
    cost_rate: float | Decimal,
    cash_reserve: float | Decimal = 0,
) -> tuple[np.ndarray, float | Decimal, float | Decimal]:
    """Return target position values, two-sided turnover and modeled fees.

    Float and Decimal arrays keep their own arithmetic through the allocation.
    """
    turnover = np.abs(target_weights - current_weights).sum()
    fees = nav * turnover * cost_rate
    investable_nav = nav - fees - cash_reserve
    if investable_nav < 0:
        raise ValueError("Modeled fees and cash reserve exceed available equity")
    return investable_nav * target_weights, turnover, fees


def execute_buffered_rebalance(
    positions: np.ndarray, cash: float, targets: np.ndarray, directions: np.ndarray, cost_rate: float,
) -> tuple[np.ndarray, float, float, float]:
    """Execute the selected deltas, with sales financing buys and proportional fees."""
    nav = cash + positions.sum()
    gaps = nav * targets - positions
    deltas = np.where(np.sign(gaps) == directions, gaps, 0.0)
    sales = np.maximum(-deltas, 0.0)
    buys = np.maximum(deltas, 0.0)
    cash_after_sales = cash + sales.sum() * (1.0 - cost_rate)
    requested_buys = buys.sum()
    if requested_buys > 0:
        buys *= min(1.0, cash_after_sales / ((1.0 + cost_rate) * requested_buys))
    traded = sales.sum() + buys.sum()
    fees = traded * cost_rate
    remaining_cash = max(0.0, cash_after_sales - buys.sum() * (1.0 + cost_rate))
    return positions - sales + buys, remaining_cash, traded / nav, fees


def rotate_stopped_positions_to_shy(
    positions: np.ndarray, stopped: np.ndarray, shy_index: int, cost_rate: float,
) -> tuple[float, float]:
    """Move only the stopped holdings' net sale proceeds into SHY in place."""
    sold = positions[stopped].sum()
    bought = sold * (1.0 - cost_rate) / (1.0 + cost_rate)
    positions[stopped] = 0.0
    positions[shy_index] += bought
    traded = sold + bought
    return traded, traded * cost_rate
