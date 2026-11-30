"""Next-close portfolio valuation and common performance statistics."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import (
    BACKTEST_START_DATE, BENCHMARK, DEFENSIVE_ETF, OOS_START_DATE,
    TRADING_DAYS, MonthlyConfig,
)
from .data_loader import PriceSnapshot
from .portfolio import execute_buffered_rebalance, plan_rebalance, rotate_stopped_positions_to_shy
from .strategy import compute_signals, market_below_sma, monthly_target, prepare_monthly_indicators


@dataclass(frozen=True)
class BacktestResult:
    returns: pd.DataFrame
    equity: pd.DataFrame
    turnover: pd.DataFrame
    weights: pd.DataFrame  # Start-of-session weights used to earn each day's return.
    targets: pd.DataFrame
    schedule: pd.DataFrame
    pre_trade_weights: pd.DataFrame  # After marking to the close, before trading.
    position_values: pd.DataFrame  # Closing market values after trading and fees.
    cash: pd.Series
    fees: pd.Series
    risk_events: pd.DataFrame


def run_backtest(
    snapshot: PriceSnapshot, config: MonthlyConfig, *, targets: pd.DataFrame | None = None,
    start_date: str | pd.Timestamp = BACKTEST_START_DATE,
) -> BacktestResult:
    """Trade at the next session's close; apply new weights after that close."""
    prices = snapshot.adjusted
    stateful_ranking = config.sector_rank_hysteresis
    if stateful_ranking:
        if targets is not None:
            raise ValueError("Rank hysteresis computes targets from the actual portfolio")
        indicators = prepare_monthly_indicators(prices, snapshot.calendar, config)
        targets = pd.DataFrame(index=indicators.signal_dates, columns=indicators.momentum.columns, dtype=float)
    elif targets is None:
        targets = compute_signals(prices, snapshot.calendar, config).targets
    else:
        if (not targets.index.is_unique or not targets.index.is_monotonic_increasing
                or not targets.index.isin(prices.index.intersection(snapshot.calendar)).all()
                or not targets.columns.is_unique or set(targets.columns) != set(config.tickers)):
            raise ValueError("Targets must use the configured ETFs and unique, observed signal sessions")
        targets = targets.loc[:, list(config.tickers)].astype(float)
        if (not np.isfinite(targets.to_numpy()).all() or (targets < 0).any().any()
                or (targets.sum(axis=1) > 1.0 + 1e-12).any()):
            raise ValueError("Target weights must be finite, nonnegative and sum to at most one")
    sessions = snapshot.calendar.to_series()
    schedule = pd.DataFrame({
        "execution_date": sessions.shift(-1),
        "first_return_date": sessions.shift(-2),
    }).reindex(targets.index).rename_axis("signal_date")
    execution_dates = schedule["execution_date"].dropna()
    execution_targets = targets.loc[execution_dates.index].set_axis(execution_dates)
    expected_dates = snapshot.calendar[
        (snapshot.calendar >= pd.Timestamp(start_date)) &
        (snapshot.calendar <= prices.index[-1])
    ]
    evaluation_prices = prices.loc[start_date:, targets.columns]
    if evaluation_prices.empty or not evaluation_prices.index.equals(expected_dates):
        raise ValueError("Incomplete pre-warm or backtest coverage at the common start date")
    first_session = expected_dates[0]
    available_targets = execution_targets.loc[:first_session]
    if available_targets.empty:
        raise ValueError("Incomplete pre-warm or backtest coverage at the common start date")

    # Seed both portfolios from cash at the first evaluation close.
    if stateful_ranking:
        seed_date = execution_dates.index[execution_dates <= first_session][-1]
        seed = monthly_target(indicators, seed_date, config)
        targets.loc[seed_date] = seed
        pending_target = seed.to_numpy()
        decision_rows = expected_dates.isin(targets.index)
    else:
        trading_targets = execution_targets.reindex(expected_dates)
        trading_targets.loc[first_session] = available_targets.iloc[-1]
        trade_rows = trading_targets.notna().all(axis=1).to_numpy()
        target_values = trading_targets.to_numpy()
        pending_target = target_values[0]
    if config.rebalance_buffer and not stateful_ranking:
        decision_targets = targets.reindex(expected_dates)
        decision_rows = decision_targets.notna().all(axis=1).to_numpy()
        decision_values = decision_targets.to_numpy()
    if config.rebalance_buffer:
        cutoff = config.rebalance_buffer + 1e-12
        # Before the first evaluation close the portfolio holds cash only.
        directions = np.where(pending_target > cutoff, 1.0, 0.0)
    gross_returns = evaluation_prices.div(evaluation_prices.shift(1))
    gross_returns.iloc[0] = 1.0
    price_factors = gross_returns.to_numpy()
    if not np.isfinite(price_factors).all() or (price_factors <= 0).any():
        raise ValueError("Invalid price changes in backtest coverage")

    risk_enabled = config.daily_macro_stop or config.daily_trailing_stop
    risk_events = []
    if risk_enabled:
        symbols = evaluation_prices.columns
        offensive = symbols.isin(config.offensive_tickers)
        shy_index = symbols.get_loc(DEFENSIVE_ETF)
        closes = evaluation_prices.to_numpy()
        below_sma = market_below_sma(prices).loc[expected_dates].to_numpy() if config.daily_macro_stop else None
        next_sessions = sessions.shift(-1).reindex(expected_dates)
        holding_peaks = np.zeros(len(symbols))
        pending_stops = np.zeros(len(symbols), dtype=bool)

    # The daily recurrence runs on arrays; pandas handles alignment and reporting.
    position_history = np.empty_like(price_factors)
    pre_trade_history = np.empty_like(price_factors)
    cash_history = np.empty(len(expected_dates))
    fees = np.zeros(len(expected_dates))
    turnover = np.zeros(len(expected_dates))
    positions = np.zeros(evaluation_prices.shape[1])
    cash = 1.0
    for day, factors in enumerate(price_factors):
        positions *= factors
        nav_before_trade = cash + positions.sum()
        pre_trade_history[day] = positions / nav_before_trade
        target = pending_target if stateful_ranking else (target_values[day] if trade_rows[day] else None)
        if target is not None:
            if risk_enabled and pending_stops.any():
                # An emergency exit owns its sell legs and SHY buy on a shared execution close.
                trade_directions = directions.copy() if config.rebalance_buffer else np.sign(target - pre_trade_history[day])
                trade_directions[pending_stops] = 0.0
                trade_directions[shy_index] = 0.0
                positions, cash, turnover[day], fees[day] = execute_buffered_rebalance(
                    positions, cash, target, trade_directions, config.transaction_cost,
                )
            elif config.rebalance_buffer:
                positions, cash, turnover[day], fees[day] = execute_buffered_rebalance(
                    positions, cash, target, directions, config.transaction_cost,
                )
            else:
                positions, turnover[day], fees[day] = plan_rebalance(
                    pre_trade_history[day], target, nav_before_trade, config.transaction_cost,
                )
                nav_after_fees = nav_before_trade - fees[day]
                cash = nav_after_fees * max(0.0, 1.0 - target.sum())
        pending_target = None
        if risk_enabled:
            if pending_stops.any():
                traded, stop_fees = rotate_stopped_positions_to_shy(
                    positions, pending_stops, shy_index, config.transaction_cost,
                )
                turnover[day] += traded / nav_before_trade
                fees[day] += stop_fees

            held = offensive & (positions > 0)
            holding_peaks = np.where(held, np.maximum(holding_peaks, closes[day]), 0.0)
            macro_hits = held & (below_sma[day] if below_sma is not None else False)
            trailing_hits = held & config.daily_trailing_stop & (
                closes[day] < holding_peaks * (1.0 - config.trailing_stop_drawdown - 1e-12)
            )
            pending_stops = macro_hits | trailing_hits
            for index in np.flatnonzero(pending_stops):
                risk_events.append((
                    expected_dates[day], next_sessions.iloc[day], symbols[index],
                    bool(macro_hits[index]), bool(trailing_hits[index]),
                ))
        if stateful_ranking and decision_rows[day]:
            date = expected_dates[day]
            held_tickers = tuple(evaluation_prices.columns[positions > 0])
            signal = monthly_target(indicators, date, config, held_tickers=held_tickers)
            targets.loc[date] = signal
            pending_target = signal.to_numpy()
        if config.rebalance_buffer and decision_rows[day]:
            closing_weights = positions / (cash + positions.sum())
            decision_target = pending_target if stateful_ranking else decision_values[day]
            gaps = decision_target - closing_weights
            directions = np.where(np.abs(gaps) > cutoff, np.sign(gaps), 0.0)
        position_history[day] = positions
        cash_history[day] = cash

    position_values = pd.DataFrame(position_history, index=expected_dates, columns=evaluation_prices.columns)
    cash_balances = pd.Series(cash_history, index=expected_dates, name="Cash")
    strategy_nav = position_values.sum(axis=1) + cash_balances
    pre_trade_weights = pd.DataFrame(pre_trade_history, index=expected_dates, columns=evaluation_prices.columns)
    weights = position_values.div(strategy_nav, axis=0).shift(1, fill_value=0.0)

    benchmark_turnover = pd.Series(0.0, index=expected_dates)
    benchmark_turnover.iloc[0] = 1.0
    benchmark_prices = prices.loc[expected_dates, BENCHMARK]
    equity = pd.DataFrame({
        "Strategy": strategy_nav,
        "SPY benchmark": (1.0 - config.transaction_cost) * (benchmark_prices / benchmark_prices.iloc[0]),
    })
    if not np.isfinite(equity.to_numpy()).all() or (equity <= 0).any().any():
        raise ValueError("Invalid modeled NAV")
    returns = equity.div(equity.shift(1, fill_value=1.0)).sub(1.0)
    if not np.isfinite(returns.to_numpy()).all() or (returns <= -1).any().any():
        raise ValueError("Invalid modeled returns")
    turnover_frame = pd.DataFrame({"Strategy": turnover, "SPY benchmark": benchmark_turnover})
    if stateful_ranking:
        targets = targets.dropna(how="all")
        schedule = schedule.loc[targets.index]
    return BacktestResult(
        returns=returns,
        equity=equity,
        turnover=turnover_frame,
        weights=weights,
        targets=targets,
        schedule=schedule,
        pre_trade_weights=pre_trade_weights,
        position_values=position_values,
        cash=cash_balances,
        fees=pd.Series(fees, index=expected_dates, name="Fees"),
        risk_events=pd.DataFrame(risk_events, columns=[
            "signal_date", "execution_date", "symbol", "macro_stop", "trailing_stop",
        ]),
    )


def drawdowns(equity: pd.DataFrame) -> pd.DataFrame:
    """Include the initial 1.0 capital in the running peak."""
    return equity / equity.cummax().clip(lower=1.0) - 1


def performance(returns: pd.Series, turnover: pd.Series, config: MonthlyConfig) -> dict[str, float]:
    """Compute daily-return metrics on a full or rebased segment."""
    if returns.empty:
        raise ValueError("Performance window has no trading sessions")
    growth = (1 + returns).cumprod()
    std = returns.std(ddof=1)
    return {
        "Cumulative Return (%)": 100 * (growth.iloc[-1] - 1),
        "CAGR (%)": 100 * (growth.iloc[-1] ** (TRADING_DAYS / len(returns)) - 1),
        "Annualized Volatility (%)": 100 * std * np.sqrt(TRADING_DAYS),
        "Sharpe Ratio": (
            (returns - config.rf_annual / TRADING_DAYS).mean() / std * np.sqrt(TRADING_DAYS)
            if std > 0 else np.nan
        ),
        "Max Drawdown (%)": 100 * (growth / growth.cummax().clip(lower=1.0) - 1).min(),
        "Annualized Turnover (%)": 100 * turnover.mean() * TRADING_DAYS,
    }


def comparison(result: BacktestResult, config: MonthlyConfig) -> pd.DataFrame:
    """Compare strategy and benchmark on the exact same sessions."""
    return pd.DataFrame({
        name: performance(result.returns[name], result.turnover[name], config)
        for name in result.returns
    }).T


def sensitivity(
    snapshot: PriceSnapshot, config: MonthlyConfig, lookbacks: tuple[int, ...],
    top_ks: tuple[int, ...],
) -> pd.DataFrame:
    """Report all fixed-grid IS/OOS results without selecting an optimum."""
    from dataclasses import replace

    rows = []
    for lookback in lookbacks:
        for top_k in top_ks:
            variant = replace(config, lookback_days=lookback, top_k=top_k)
            result = run_backtest(snapshot, variant)
            row = {"Lookback": lookback, "Top K": top_k,
                   "First session": result.returns.index[0].date().isoformat()}
            for label, mask in [
                ("IS", result.returns.index < pd.Timestamp(OOS_START_DATE)),
                ("OOS", result.returns.index >= pd.Timestamp(OOS_START_DATE)),
            ]:
                metrics = performance(
                    result.returns.loc[mask, "Strategy"],
                    result.turnover.loc[mask, "Strategy"], variant,
                )
                for key in ("Sharpe Ratio", "CAGR (%)", "Max Drawdown (%)"):
                    row[f"{label} {key}"] = metrics[key]
            rows.append(row)
    return pd.DataFrame(rows)
