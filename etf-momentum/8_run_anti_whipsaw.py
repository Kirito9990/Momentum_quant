"""Measure the effect of a month-end entry block with daily exits enabled."""

import argparse
from dataclasses import replace
from pathlib import Path

from etf_momentum.backtest_engine import drawdowns, performance, run_backtest
from etf_momentum.config import (
    DEFENSIVE_CACHE, DUAL_UNIVERSE_ETFS, REBALANCE_BUFFER, REGIME_SMA_WINDOW, MonthlyConfig,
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

    daily_risk = MonthlyConfig(
        ensemble_momentum=True, defensive_rotation=True, rebalance_buffer=REBALANCE_BUFFER,
        daily_macro_stop=True, daily_trailing_stop=True,
    )
    before = run_backtest(snapshot, daily_risk)
    after = run_backtest(snapshot, replace(daily_risk, monthly_regime_block=True))
    results = {
        "SPY/SHY 50/50": run_backtest(snapshot, MonthlyConfig(), targets=monthly_balanced_targets(snapshot)),
        "双池＋两项日度风控": before,
        "双池＋两项日度风控＋入场锁": after,
    }
    dates = before.returns.index
    print(f"月末 SPY ≤ SMA{REGIME_SMA_WINDOW} 时屏蔽进攻池，两组动量均开启日度熔断与追踪止损。")
    print(f"次交易日收盘模拟成交，费率 {daily_risk.transaction_cost * 10_000:g} bps。")
    for label, section in (("全期", dates), ("2020 年", dates[dates.year == 2020]), ("2022 年", dates[dates.year == 2022])):
        if section.empty:
            continue
        rows = []
        for name, result in results.items():
            metrics = performance(result.returns.loc[section, "Strategy"], result.turnover.loc[section, "Strategy"], daily_risk)
            rows.append((name, f"{metrics['CAGR (%)']:.2f}%", f"{metrics['Max Drawdown (%)']:.2f}%",
                         f"{metrics['Sharpe Ratio']:.3f}", f"{metrics['Annualized Turnover (%)']:.2f}%"))
        print(f"\n### {label}（{section[0].date()} 至 {section[-1].date()}）\n")
        print_table(rows)

    trough = drawdowns(after.equity)["Strategy"].idxmin()
    print(f"\n进攻 ETF 紧急退出次数（每只分别计数，已成交）"
          f"加锁前 {before.risk_events['execution_date'].isin(dates).sum()}，"
          f"加锁后 {after.risk_events['execution_date'].isin(dates).sum()}。")
    print(f"加锁版全期最大回撤谷底为 {trough.date()}。")


if __name__ == "__main__":
    main()
