"""Compare daily emergency exits for the monthly defensive-rotation strategy."""

import argparse
from dataclasses import replace
from pathlib import Path

from etf_momentum.backtest_engine import drawdowns, performance, run_backtest
from etf_momentum.config import (
    DEFENSIVE_CACHE, DUAL_UNIVERSE_ETFS, REBALANCE_BUFFER, REGIME_SMA_WINDOW,
    TRAILING_STOP_DRAWDOWN, MonthlyConfig,
)
from etf_momentum.data_loader import load_prices, read_cached_snapshot
from etf_momentum.experiment_reporting import monthly_balanced_targets, print_table


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--refresh", action="store_true", help="Refresh the full seven-ETF price cache")
    source.add_argument("--snapshot", type=Path, help="Replay a seven-ETF cache CSV offline")
    args = parser.parse_args()
    if args.snapshot:
        snapshot = read_cached_snapshot(args.snapshot, tickers=DUAL_UNIVERSE_ETFS)
    else:
        snapshot = load_prices(DEFENSIVE_CACHE, refresh=args.refresh, tickers=DUAL_UNIVERSE_ETFS)

    original = MonthlyConfig(ensemble_momentum=True, defensive_rotation=True, rebalance_buffer=REBALANCE_BUFFER)
    combined = "双池＋两项日度风控"
    results = {
        "SPY/SHY 50/50": run_backtest(snapshot, MonthlyConfig(), targets=monthly_balanced_targets(snapshot)),
        "双池月度原版": run_backtest(snapshot, original),
        "双池＋宏观熔断": run_backtest(snapshot, replace(original, daily_macro_stop=True)),
        "双池＋追踪止损": run_backtest(snapshot, replace(original, daily_trailing_stop=True)),
        combined: run_backtest(snapshot, replace(original, daily_macro_stop=True, daily_trailing_stop=True)),
    }
    dates = results[combined].returns.index
    print(f"日度风控 · SPY 收盘低于 SMA{REGIME_SMA_WINDOW} 或持仓回撤超过 {TRAILING_STOP_DRAWDOWN:.0%}")
    print(f"次交易日收盘模拟成交 · {original.transaction_cost * 10_000:g} bps 估算费率 · 历史探索实验")
    for label, section in (
        ("全期", dates), ("2020 年", dates[dates.year == 2020]),
        ("2020 年 3 月", dates[(dates.year == 2020) & (dates.month == 3)]),
        ("2022 年", dates[dates.year == 2022]),
    ):
        if section.empty:
            continue
        rows = []
        for name, result in results.items():
            metrics = performance(result.returns.loc[section, "Strategy"], result.turnover.loc[section, "Strategy"], original)
            rows.append((name, f"{metrics['CAGR (%)']:.2f}%", f"{metrics['Max Drawdown (%)']:.2f}%",
                         f"{metrics['Sharpe Ratio']:.3f}", f"{metrics['Annualized Turnover (%)']:.2f}%"))
        print(f"\n### {label}（{section[0].date()} 至 {section[-1].date()}，区间内重算回撤）\n")
        print_table(rows)

    result = results[combined]
    full_drawdown = drawdowns(result.equity)["Strategy"]
    trough = full_drawdown.idxmin()
    print(f"\n两项风控全期最大回撤 {full_drawdown.loc[trough]:.2%}，谷底 {trough.date()}。"
          f"20% 以内（{'达成' if full_drawdown.loc[trough] >= -.20 else '未达成'}）。")
    events = result.risk_events
    march = events.loc[events["signal_date"].between("2020-02-01", "2020-03-31")]
    if not march.empty:
        print("\n### 2020 年 2–3 月风控记录\n")
        print("| 触发日 | 计划成交日 | ETF | 触发条件 |")
        print("| --- | --- | --- | --- |")
        for event in march.itertuples(index=False):
            reasons = [reason for reason, hit in (("SMA200", event.macro_stop), ("追踪止损", event.trailing_stop)) if hit]
            print(f"| {event.signal_date.date()} | {event.execution_date.date()} | {event.symbol} | {'＋'.join(reasons)} |")


if __name__ == "__main__":
    main()
