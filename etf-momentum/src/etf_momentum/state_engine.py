"""Offline next-close simulation with integer positions and a USD cash ledger."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

import pandas as pd

from .config import CASH_BUFFER, DEFENSIVE_ETF, FROZEN_SECTOR_CONFIG, TRANSACTION_COST, MonthlyConfig
from .execution_data import ExecutionSnapshot
from .strategy import market_below_sma, monthly_target, prepare_monthly_indicators
from .whole_share_orders import Order, SharePlan, plan_whole_share_orders


STRICT = "strict_precommitted"
AUCTION = "auction_rescaled"


def evaluate_held_risk(
    held_closes: Mapping[str, Decimal], prior_peaks: Mapping[str, Decimal],
    below_sma: bool, config: MonthlyConfig,
) -> tuple[dict[str, Decimal], dict[str, tuple[str, ...]]]:
    """Evaluate continuous sector holdings on one consistent adjusted-price basis."""
    peaks = {t: max(close, prior_peaks.get(t, close)) for t, close in held_closes.items()}
    threshold = 1 - Decimal(str(config.trailing_stop_drawdown))
    reasons = {}
    for ticker, peak in peaks.items():
        triggered = tuple(reason for reason, active in (
            ("macro_stop", config.daily_macro_stop and below_sma),
            ("trailing_stop", config.daily_trailing_stop and held_closes[ticker] < peak * threshold),
        ) if active)
        if triggered:
            reasons[ticker] = triggered
    return peaks, reasons


@dataclass(frozen=True)
class PortfolioState:
    date: pd.Timestamp
    cash: Decimal
    shares: Mapping[str, int]

    def __post_init__(self) -> None:
        cash = Decimal(str(self.cash))
        if not cash.is_finite() or cash < 0 or any(type(n) is not int or n <= 0 for n in self.shares.values()):
            raise ValueError("Cash must be nonnegative and holdings must be positive integer shares")
        object.__setattr__(self, "cash", cash)
        object.__setattr__(self, "shares", MappingProxyType(dict(self.shares)))

    def nav(self, prices: Mapping[str, Decimal]) -> Decimal:
        return self.cash + sum(prices[ticker] * n for ticker, n in self.shares.items())


@dataclass(frozen=True)
class Fill:
    ticker: str
    delta_shares: int
    price: Decimal
    fee: Decimal


@dataclass(frozen=True)
class OrderOutcome:
    ticker: str
    requested_shares: int
    rejected_shares: int
    clipped_shares: int
    filled_shares: int
    reason: str = ""
    affordable_fraction: Decimal | None = None


class SimulatedBroker:
    """Execute next-session orders and report the disposition of every leg."""

    def __init__(self, calendar: pd.DatetimeIndex, *, transaction_cost: float = TRANSACTION_COST,
                 cash_buffer: float = CASH_BUFFER, mode: str = STRICT) -> None:
        if not calendar.is_unique or not calendar.is_monotonic_increasing:
            raise ValueError("Broker requires an ordered and unique session calendar")
        if not 0 <= transaction_cost < .5 or not 0 <= cash_buffer < 1 or mode not in (STRICT, AUCTION):
            raise ValueError("Invalid transaction cost, cash buffer or execution mode")
        self.next_close = dict(zip(calendar[:-1], calendar[1:]))
        self.rate = Decimal(str(transaction_cost))
        self.cash_buffer = Decimal(str(cash_buffer))
        self.mode = mode

    def execute(
        self, state: PortfolioState, signal_date: pd.Timestamp, date: pd.Timestamp,
        prices: Mapping[str, Decimal], orders: tuple[Order, ...],
    ) -> tuple[PortfolioState, tuple[Fill, ...]]:
        """Compatibility entry point for callers that only need executed fills."""
        book, fills, outcomes = self.execute_audited(state, signal_date, date, prices, orders)
        if any(row.reason == "insufficient_shares" for row in outcomes):
            raise ValueError("Sell order exceeds held shares")
        return book, fills

    def execute_audited(
        self, state: PortfolioState, signal_date: pd.Timestamp, date: pd.Timestamp,
        prices: Mapping[str, Decimal], orders: tuple[Order, ...], *,
        slippage: Decimal = Decimal(0),
    ) -> tuple[PortfolioState, tuple[Fill, ...], tuple[OrderOutcome, ...]]:
        if date is None or self.next_close.get(signal_date) != date or state.date != signal_date:
            raise ValueError("Orders may only fill at the next trading close after the signal")
        if len({order.ticker for order in orders}) != len(orders):
            raise ValueError("Use one net order per ticker")
        symbols = set(state.shares) | {order.ticker for order in orders}
        if any(t not in prices or not prices[t].is_finite() or prices[t] <= 0 for t in symbols):
            raise ValueError("Each held or traded ETF requires a positive finite dollar close")
        if not slippage.is_finite() or not 0 <= slippage < 1:
            raise ValueError("Invalid adverse slippage rate")
        cash, shares = state.cash, dict(state.shares)
        fills, outcomes = [], []
        # Strict mode uses only whole-order accept/reject in a stable ticker order.
        if self.mode == STRICT:
            orders = tuple(sorted(orders, key=lambda order: (order.delta_shares > 0, order.ticker)))
        sales = [o for o in orders if o.delta_shares < 0]
        buys = [o for o in orders if o.delta_shares > 0]
        for order in sales:
            ticker, delta = order.ticker, order.delta_shares
            if shares.get(ticker, 0) < -delta:
                outcomes.append(OrderOutcome(ticker, delta, delta, 0, 0, "insufficient_shares"))
                continue
            price = prices[ticker] * (1 - slippage)
            gross = -delta * price
            fee = gross * self.rate
            cash += gross - fee
            shares[ticker] += delta
            if not shares[ticker]:
                del shares[ticker]
            fills.append(Fill(ticker, delta, price, fee))
            outcomes.append(OrderOutcome(ticker, delta, 0, 0, delta))

        scale = Decimal(1)
        exact_scale = Fraction(1)
        if buys and self.mode == AUCTION:
            reserve = (cash + sum(prices[t] * n for t, n in shares.items())) * self.cash_buffer
            wanted = sum(o.delta_shares * prices[o.ticker] for o in buys) * (1 + slippage) * (1 + self.rate)
            available = max(Decimal(0), cash - reserve)
            if wanted > available:
                scale = available / wanted
                exact_scale = Fraction(available) / Fraction(wanted)
        for order in buys:
            ticker, requested = order.ticker, order.delta_shares
            n = int(requested * exact_scale)
            price = prices[ticker] * (1 + slippage)
            gross = n * price
            fee = gross * self.rate
            if self.mode == STRICT and gross + fee > cash:
                outcomes.append(OrderOutcome(ticker, requested, requested, 0, 0, "insufficient_cash",
                                             cash / (gross + fee)))
                continue
            if n:
                cash -= gross + fee
                shares[ticker] = shares.get(ticker, 0) + n
                fills.append(Fill(ticker, n, price, fee))
            clipped = requested - n
            outcomes.append(OrderOutcome(ticker, requested, 0, clipped, n, "cash_reserve_or_budget" if clipped else "",
                                         scale if clipped else None))
        return PortfolioState(date, cash, shares), tuple(fills), tuple(outcomes)


@dataclass(frozen=True)
class StateMachineResult:
    ledger: pd.DataFrame
    orders: pd.DataFrame
    fills: pd.DataFrame
    states: tuple[PortfolioState, ...]
    pending: tuple[Order, ...]
    lifecycle: pd.DataFrame


class StateMachineBacktester:
    """Apply the frozen strategy to an offline whole-share portfolio."""

    def __init__(
        self, snapshot: ExecutionSnapshot, initial_cash: Decimal, *, mode: str = STRICT,
        gap_cushion: Decimal = Decimal(0), config: MonthlyConfig = FROZEN_SECTOR_CONFIG,
        portfolio: str = "frozen",
    ) -> None:
        self.config = config
        self.gap_cushion = gap_cushion
        self.portfolio = portfolio
        self.risk_reasons: dict[str, tuple[str, ...]] = {}
        self.signal_kind = "none"
        self.share_plan: SharePlan | None = None
        self.holding_indices: dict[str, Decimal] = {}
        self.snapshot = snapshot
        self.broker = SimulatedBroker(snapshot.signals.calendar, transaction_cost=config.transaction_cost,
                                      cash_buffer=config.cash_buffer, mode=mode)
        self.indicators = prepare_monthly_indicators(snapshot.signals.adjusted, snapshot.signals.calendar, config)
        if self.indicators.signal_dates.empty:
            raise ValueError("Execution snapshot has no warmed-up month-end signal")
        self.first_signal = self.indicators.signal_dates[0]
        self.initial = PortfolioState(self.first_signal, initial_cash, {})
        if self.initial.cash <= 0:
            raise ValueError("Initial cash must be positive")
        self.state = self.initial
        self.holding_peaks: dict[str, Decimal] = {}
        self.below_sma = market_below_sma(snapshot.signals.adjusted)
        self.monthly_dates = set(self.indicators.signal_dates)
        if not gap_cushion.is_finite() or not 0 <= gap_cushion < 1:
            raise ValueError("Gap cushion must be between zero and one")

    def generate_signals(self, current_date: pd.Timestamp, current_prices: Mapping[str, Decimal],
                         *, holding_returns: Mapping[str, Decimal] | None = None,
                         buying_cash_limit: Decimal | None = None, receivable: Decimal = Decimal(0)) -> tuple[Order, ...]:
        """Freeze quantities at today's close using prices and holdings known today."""
        self.share_plan = None
        config = self.config
        adjusted = self.snapshot.signals.adjusted.loc[current_date]
        held_closes = {ticker: Decimal(str(adjusted[ticker])) for ticker in config.offensive_tickers
                       if ticker in self.state.shares}
        if holding_returns is not None:
            held_closes = {
                t: self.holding_indices[t] * holding_returns[t] if t in self.holding_indices else Decimal(1)
                for t in held_closes
            }
            self.holding_indices = held_closes
        self.holding_peaks, self.risk_reasons = evaluate_held_risk(
            held_closes, self.holding_peaks, self.below_sma.at[current_date], config,
        )
        stopped = self.risk_reasons
        self.signal_kind = "risk_exit" if stopped else "none"
        target = {}
        if not stopped and current_date in self.monthly_dates:
            self.signal_kind = "monthly"
            if self.portfolio == "balanced":
                target = {"SPY": .5, "SHY": .5}
            else:
                weights = monthly_target(self.indicators, current_date, config,
                                         held_tickers=tuple(self.state.shares))
                if self.portfolio == "equal_sectors":
                    symbols = list(config.offensive_tickers)
                    weights.loc[symbols] = weights.loc[symbols].sum() / len(symbols)
                target = weights.to_dict()
        if not (target or stopped):
            return ()
        self.share_plan = plan_whole_share_orders(
            self.state.shares, self.state.cash, current_prices, target, fee=self.broker.rate,
            cash_buffer=self.broker.cash_buffer, rebalance_buffer=Decimal(str(config.rebalance_buffer)),
            gap_cushion=self.gap_cushion, stopped=stopped, buying_cash_limit=buying_cash_limit, receivable=receivable,
        )
        return self.share_plan.orders

    def prices_at(self, date: pd.Timestamp) -> dict[str, Decimal]:
        return {t: Decimal(str(value)) for t, value in self.snapshot.closes.loc[date].items()}

    def _apply_actions(
        self, date: pd.Timestamp, prices: Mapping[str, Decimal], pending: tuple[Order, ...],
    ) -> tuple[PortfolioState, tuple[Order, ...], Decimal, Decimal]:
        """Credit prior holders and express open orders in the post-split share basis."""
        ratios = self.snapshot.splits.loc[date]
        distributions = self.snapshot.distributions.loc[date]
        holdings = {}
        income = cash_in_lieu = Decimal(0)
        for ticker, n in self.state.shares.items():
            exact = n * Decimal(str(ratios[ticker]))
            whole = int(exact)
            if whole:
                holdings[ticker] = whole
            income += exact * Decimal(str(distributions[ticker]))
            cash_in_lieu += (exact - whole) * prices[ticker]
        adjusted_orders = []
        for order in pending:
            ratio = Decimal(str(ratios[order.ticker]))
            delta = int(order.delta_shares * ratio)
            if delta:
                adjusted_orders.append(Order(order.ticker, delta))
        state = PortfolioState(self.state.date, self.state.cash + income + cash_in_lieu, holdings)
        return state, tuple(adjusted_orders), income, cash_in_lieu

    def run(self, *, observe: Callable[[pd.Timestamp], None] | None = None) -> StateMachineResult:
        """Execute yesterday's queue, mark the book, then freeze tomorrow's orders."""
        self.holding_peaks.clear()
        self.state = self.initial
        ledger, orders, fills, states, lifecycle = [], [], [], [], []
        pending: tuple[Order, ...] = ()
        for date in self.snapshot.closes.loc[self.first_signal:].index:
            prices = self.prices_at(date)
            if date != self.first_signal:
                prior, executable, income, cash_in_lieu = self._apply_actions(date, prices, pending)
                self.holding_peaks = {ticker: peak for ticker, peak in self.holding_peaks.items()
                                      if ticker in prior.shares}
                nav_before = prior.nav(prices)
                self.state, executed, outcomes = self.broker.execute_audited(prior, prior.date, date, prices, executable)
                lifecycle.extend(record_outcomes(prior.date, date, pending, outcomes))
                nav = self.state.nav(prices)
                traded = sum(abs(fill.delta_shares) * fill.price for fill in executed)
                fees = sum((fill.fee for fill in executed), Decimal(0))
                ledger.append((date, nav, self.state.cash, nav - self.state.cash, fees,
                               income, cash_in_lieu, traded, float(traded / nav_before)))
                states.append(self.state)
                fills.extend((prior.date, date, fill.ticker, fill.delta_shares, fill.price, fill.fee)
                             for fill in executed)
            pending = self.generate_signals(date, prices)
            if observe is not None:
                observe(date)
            orders.extend((date, self.broker.next_close.get(date), order.ticker, order.delta_shares)
                          for order in pending)
        if not ledger:
            raise ValueError("Execution snapshot ends before the first scheduled fill session")
        return StateMachineResult(
            pd.DataFrame(ledger, columns=["date", "nav", "cash", "position_value", "fees", "distributions",
                                          "cash_in_lieu", "traded", "turnover"]).set_index("date"),
            pd.DataFrame(orders, columns=["signal_date", "execution_date", "ticker", "delta_shares"]),
            pd.DataFrame(fills, columns=["signal_date", "execution_date", "ticker", "delta_shares", "price", "fee"]),
            tuple(states), pending, pd.DataFrame(lifecycle, columns=LIFECYCLE_COLUMNS),
        )


LIFECYCLE_COLUMNS = [
    "signal_date", "execution_date", "ticker", "requested_shares", "execution_requested_shares",
    "rejected_shares", "clipped_shares", "filled_shares", "reason", "affordable_fraction",
]


def record_outcomes(signal_date, execution_date, pending, outcomes):
    """Keep signal-day share units and post-split execution units side by side."""
    by_ticker = {outcome.ticker: outcome for outcome in outcomes}
    for order in pending:
        outcome = by_ticker.get(order.ticker, OrderOutcome(order.ticker, 0, 0, 0, 0, "split_rounding"))
        yield (signal_date, execution_date, order.ticker, order.delta_shares, outcome.requested_shares,
               outcome.rejected_shares, outcome.clipped_shares, outcome.filled_shares, outcome.reason,
               outcome.affordable_fraction)
