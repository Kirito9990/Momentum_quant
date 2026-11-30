"""Compare monthly momentum windows and a SPY SMA200 filter in historical research."""

import argparse
from dataclasses import replace
from pathlib import Path

import pandas as pd

from etf_momentum.backtest_engine import performance, run_backtest
from etf_momentum.config import (
    LOOKBACK_DAYS, OOS_START_DATE, SENSITIVITY_LOOKBACKS, MonthlyConfig,
)
from etf_momentum.data_loader import load_prices, read_cached_snapshot
from etf_momentum.experiment_reporting import monthly_balanced_targets, print_table


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--refresh", action="store_true", help="Refresh the full public price cache")
    source.add_argument("--snapshot", type=Path, help="Replay an existing cache CSV without network access")
    args = parser.parse_args()
    snapshot = read_cached_snapshot(args.snapshot) if args.snapshot else load_prices(refresh=args.refresh)
    config = MonthlyConfig()

    baseline = monthly_balanced_targets(snapshot)
    results = {"每月再平衡 SPY/SHY 50/50": run_backtest(snapshot, config, targets=baseline)}
    windows = [f"动量 {window} 日" for window in SENSITIVITY_LOOKBACKS]
    for label, window in zip(windows, SENSITIVITY_LOOKBACKS):
        results[label] = run_backtest(snapshot, replace(config, lookback_days=window))
    results[f"动量 {LOOKBACK_DAYS} 日 + SMA200 防守"] = run_backtest(
        snapshot, replace(config, regime_filter=True),
    )

    dates = next(iter(results.values())).returns.index
    split = pd.Timestamp(OOS_START_DATE)
    print(f"统一口径 · TOP_K={config.top_k} · {config.abs_mom_mode} · 次交易日收盘成交")
    print(f"双边成交金额按 {config.transaction_cost * 10_000:g} bps 估算费用 · 50/50 基准从统一初始资金再平衡")
    for title, sessions in (
        ("全期", dates), ("样本内", dates[dates < split]), ("历史样本外区间", dates[dates >= split]),
    ):
        if sessions.empty:
            continue
        scores = {
            label: performance(result.returns.loc[sessions, "Strategy"], result.turnover.loc[sessions, "Strategy"], config)
            for label, result in results.items()
        }
        print(f"\n### {title}（{sessions[0].date()} 至 {sessions[-1].date()}）\n")
        print_table([
            (label, f"{metrics['CAGR (%)']:.2f}%", f"{metrics['Max Drawdown (%)']:.2f}%",
             f"{metrics['Sharpe Ratio']:.3f}", f"{metrics['Annualized Turnover (%)']:.2f}%")
            for label, metrics in scores.items()
        ])
        sharpes = pd.Series({label: scores[label]["Sharpe Ratio"] for label in windows}).dropna()
        if not sharpes.empty:
            leaders = "、".join(sharpes.index[sharpes.eq(sharpes.max())])
            print(f"\n四个窗口中，按净收益夏普比较的领先项为 {leaders}。")


if __name__ == "__main__":
    main()
