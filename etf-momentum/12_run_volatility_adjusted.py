"""Compare all combinations of sector weighting, rank hysteresis and wider stops."""

import argparse
from dataclasses import replace
from itertools import product
from pathlib import Path

from etf_momentum.backtest_engine import performance, run_backtest
from etf_momentum.config import (
    FROZEN_SECTOR_CONFIG, SECTOR_CACHE, SECTOR_COMPARISON_ETFS, SECTOR_DATA_START_DATE,
    TRAILING_STOP_DRAWDOWN, MonthlyConfig,
)
from etf_momentum.data_loader import load_prices, read_cached_snapshot
from etf_momentum.experiment_reporting import monthly_balanced_targets, print_table
from etf_momentum.strategy import prepare_monthly_indicators


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--refresh", action="store_true", help="Refresh the sector comparison cache")
    source.add_argument("--snapshot", type=Path, help="Replay a saved sector comparison CSV offline")
    args = parser.parse_args()
    if args.snapshot:
        snapshot = read_cached_snapshot(args.snapshot, tickers=SECTOR_COMPARISON_ETFS, start_date=SECTOR_DATA_START_DATE)
    else:
        snapshot = load_prices(
            SECTOR_CACHE, refresh=args.refresh, tickers=SECTOR_COMPARISON_ETFS, start_date=SECTOR_DATA_START_DATE,
        )

    frozen = FROZEN_SECTOR_CONFIG
    original = replace(
        frozen, sector_inverse_volatility=False, trailing_stop_drawdown=TRAILING_STOP_DRAWDOWN,
    )
    indicators = prepare_monthly_indicators(snapshot.adjusted, snapshot.calendar, original)
    if indicators.signal_dates.empty:
        parser.error("Sector history is too short to compute a warmed-up month-end signal")
    entries = snapshot.adjusted.index[snapshot.adjusted.index > indicators.signal_dates[0]]
    if entries.empty:
        parser.error("Sector history ends before the first scheduled entry")
    entry = entries[0]

    baseline = run_backtest(snapshot, MonthlyConfig(), targets=monthly_balanced_targets(snapshot), start_date=entry)
    results = {"SPY/SHY 50/50": baseline}
    options = ("逆波动率", "排名滞回", "20% 止损")
    for inverse_vol, hysteresis, wider_stop in product((False, True), repeat=3):
        config = replace(
            original, sector_inverse_volatility=inverse_vol, sector_rank_hysteresis=hysteresis,
            trailing_stop_drawdown=frozen.trailing_stop_drawdown if wider_stop else original.trailing_stop_drawdown,
        )
        label = "＋".join(name for name, enabled in zip(options, (inverse_vol, hysteresis, wider_stop)) if enabled)
        results[label or "行业 Top 3 原版"] = run_backtest(snapshot, config, start_date=entry)

    dates = baseline.returns.index
    print(f"行业 Top {original.top_k} · {dates[0].date()} 至 {dates[-1].date()} · 次交易日收盘模拟成交 · 费率 {original.transaction_cost * 10_000:g} bps")
    metrics = {
        label: performance(result.returns["Strategy"], result.turnover["Strategy"], original)
        for label, result in results.items()
    }
    print()
    print_table([
        (label, f"{row['CAGR (%)']:.2f}%", f"{row['Max Drawdown (%)']:.2f}%",
         f"{row['Sharpe Ratio']:.5f}", f"{row['Annualized Turnover (%)']:.2f}%")
        for label, row in metrics.items()
    ])
    sharpe = metrics["SPY/SHY 50/50"]["Sharpe Ratio"]
    passing = [label for label, row in metrics.items() if label != "SPY/SHY 50/50"
               and row["Annualized Turnover (%)"] < 500 and row["Sharpe Ratio"] > sharpe]
    print("\n同时满足年化双边换手低于 500% 和夏普高于 50/50 的组合 " + ("、".join(passing) if passing else "无"))


if __name__ == "__main__":
    main()
