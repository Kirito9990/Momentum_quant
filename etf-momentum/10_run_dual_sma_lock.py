"""Compare single- and dual-SMA entry rules in historical simulations."""

import argparse
from dataclasses import replace
from pathlib import Path

from etf_momentum.backtest_engine import performance, run_backtest
from etf_momentum.config import (
    DEFENSIVE_CACHE, DUAL_UNIVERSE_ETFS, REBALANCE_BUFFER, REGIME_CONFIRMATION_WINDOW,
    REGIME_SMA_WINDOW, MonthlyConfig,
)
from etf_momentum.data_loader import load_prices, read_cached_snapshot
from etf_momentum.experiment_reporting import monthly_balanced_targets, print_table


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--refresh", action="store_true", help="Refresh the seven-ETF cache")
    source.add_argument("--snapshot", type=Path, help="Replay a saved seven-ETF cache offline")
    args = parser.parse_args()
    if args.snapshot:
        snapshot = read_cached_snapshot(args.snapshot, tickers=DUAL_UNIVERSE_ETFS)
    else:
        snapshot = load_prices(DEFENSIVE_CACHE, refresh=args.refresh, tickers=DUAL_UNIVERSE_ETFS)

    single_sma = MonthlyConfig(
        ensemble_momentum=True, defensive_rotation=True, rebalance_buffer=REBALANCE_BUFFER,
        daily_macro_stop=True, daily_trailing_stop=True, monthly_regime_block=True,
        defensive_trend_filter=True,
    )
    before = run_backtest(snapshot, single_sma)
    after = run_backtest(snapshot, replace(single_sma, dual_sma_confirmation=True))
    results = {
        "SPY/SHY 50/50": run_backtest(snapshot, MonthlyConfig(), targets=monthly_balanced_targets(snapshot)),
        "单均线入场锁（第 9 步）": before,
        "双均线入场锁（第 10 步）": after,
    }
    dates = before.returns.index
    print(f"月末 SPY 收盘和 SMA{REGIME_CONFIRMATION_WINDOW} 均须严格高于 SMA{REGIME_SMA_WINDOW}。")
    print(f"次交易日收盘模拟成交，估算费率 {single_sma.transaction_cost * 10_000:g} bps。")
    for label, section in (("全期", dates), ("2022 年", dates[dates.year == 2022])):
        if section.empty:
            continue
        rows = []
        for name, result in results.items():
            metrics = performance(
                result.returns.loc[section, "Strategy"], result.turnover.loc[section, "Strategy"], single_sma,
            )
            rows.append((name, f"{metrics['CAGR (%)']:.2f}%", f"{metrics['Max Drawdown (%)']:.2f}%",
                         f"{metrics['Sharpe Ratio']:.3f}", f"{metrics['Annualized Turnover (%)']:.2f}%"))
        print(f"\n### {label}（{section[0].date()} 至 {section[-1].date()}）\n")
        print_table(rows)

    changed = before.targets.ne(after.targets).any(axis=1)
    print(f"\n历史月末目标变更 {changed.sum()} 次，其中 2022 年 {changed[changed.index.year == 2022].sum()} 次。")


if __name__ == "__main__":
    main()
