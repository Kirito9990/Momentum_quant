"""Plan precommitted net share orders using only signal-session information."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from .config import DEFENSIVE_ETF

EPSILON = Decimal("1e-12")


@dataclass(frozen=True)
class Order:
    ticker: str
    delta_shares: int

    def __post_init__(self) -> None:
        if not self.ticker or not isinstance(self.ticker, str) or type(self.delta_shares) is not int or not self.delta_shares:
            raise ValueError("Orders require a ticker and a nonzero integer share delta")


@dataclass(frozen=True)
class SharePlan:
    orders: tuple[Order, ...]
    target_values: dict[str, Decimal]
    inside_buffer: dict[str, bool]
    reserve: Decimal
    unconstrained_buy_notional: Decimal
    cash_limit_suppressed_usd: Decimal


def plan_whole_share_orders(
    holdings: Mapping[str, int], cash: Decimal, prices: Mapping[str, Decimal],
    target: Mapping[str, float | Decimal], *, fee: Decimal, cash_buffer: Decimal,
    rebalance_buffer: Decimal, gap_cushion: Decimal = Decimal(0), stopped: Iterable[str] = (),
    buying_cash_limit: Decimal | None = None, receivable: Decimal = Decimal(0),
) -> SharePlan:
    """Use conservative proceeds and costs to fix quantities before the next session."""
    rates = (fee, cash_buffer, rebalance_buffer, gap_cushion)
    if any(not rate.is_finite() or not 0 <= rate < 1 for rate in rates) or fee >= Decimal(".5"):
        raise ValueError("Invalid fee or buffer")
    if not cash.is_finite() or cash < 0 or any(type(n) is not int or n < 0 for n in holdings.values()):
        raise ValueError("Cash and whole-share holdings must be nonnegative")
    symbols = set(holdings) | set(target)
    stops = set(stopped)
    if stops:
        symbols.add(DEFENSIVE_ETF)
    if any(t not in prices or not prices[t].is_finite() or prices[t] <= 0 for t in symbols):
        raise ValueError("Each ETF requires a positive finite dollar close")
    if any(holdings.get(t, 0) <= 0 or t == DEFENSIVE_ETF for t in stops):
        raise ValueError("Emergency exits must refer to held non-SHY assets")
    values = {t: prices[t] * holdings.get(t, 0) for t in symbols}
    if not receivable.is_finite() or receivable < 0:
        raise ValueError("Receivables must be finite and nonnegative")
    nav = cash + receivable + sum(values.values())
    if nav <= 0:
        raise ValueError("Portfolio equity must be positive")
    reserve = nav * cash_buffer
    changes, target_values, inside = {}, {}, {}
    if stops:
        # Emergency batch exclusively owns the close. Leave every unstopped holding untouched.
        changes = {t: -holdings[t] for t in stops}
        proceeds = sum(values[t] for t in stops) * (1 - gap_cushion) * (1 - fee)
        unit_cost = prices[DEFENSIVE_ETF] * (1 + gap_cushion) * (1 + fee)
        changes[DEFENSIVE_ETF] = int(proceeds // unit_cost)
    else:
        weights = {t: Decimal(str(target.get(t, 0))) for t in symbols}
        total = sum(weights.values())
        if any(not w.is_finite() or w < 0 for w in weights.values()) or abs(total - 1) > EPSILON:
            raise ValueError("Target weights must be finite, nonnegative and sum to one")
        turnover_estimate = sum(abs(weights[t] / total - values[t] / nav) for t in symbols)
        # The unbuffered worksheet reports its pre-existing estimated fee in target values.
        budget = nav - reserve - (nav * fee * turnover_estimate if rebalance_buffer == 0 else 0)
        for t in sorted(symbols):
            weight = weights[t] / total
            gap = weight - values[t] / nav
            inside[t] = abs(gap) <= rebalance_buffer + EPSILON
            target_values[t] = max(Decimal(0), budget) * weight
            delta = int(target_values[t] // prices[t]) - holdings.get(t, 0)
            if rebalance_buffer == 0 or (not inside[t] and delta * gap > 0):
                changes[t] = delta
    gross_sales = sum(-n * prices[t] for t, n in changes.items() if n < 0)
    gross_buys = sum(n * prices[t] for t, n in changes.items() if n > 0)
    unconstrained_cash = max(Decimal(0), cash + gross_sales * (1 - gap_cushion) * (1 - fee) - reserve)
    available = unconstrained_cash
    if buying_cash_limit is not None:
        if not buying_cash_limit.is_finite() or buying_cash_limit < 0:
            raise ValueError("Confirmed buying cash must be finite and nonnegative")
        available = min(available, max(Decimal(0), buying_cash_limit - reserve))
    cost = gross_buys * (1 + gap_cushion) * (1 + fee)
    unconstrained_scale = Fraction(unconstrained_cash) / Fraction(cost) if cost > unconstrained_cash else Fraction(1)
    scale = Fraction(available) / Fraction(cost) if cost > available else Fraction(1)
    unconstrained_notional = suppressed_notional = Decimal(0)
    orders = []
    for t in sorted(changes, key=lambda ticker: (changes[ticker] > 0, ticker)):
        delta = changes[t]
        if delta > 0:
            unconstrained_shares = int(delta * unconstrained_scale)
            delta = int(delta * scale)
            unconstrained_notional += unconstrained_shares * prices[t]
            suppressed_notional += (unconstrained_shares - delta) * prices[t]
        if delta:
            orders.append(Order(t, delta))
    return SharePlan(tuple(orders), target_values, inside, reserve, unconstrained_notional, suppressed_notional)
