"""Compare ensemble momentum and a monthly no-trade band using historical prices."""

import argparse
from dataclasses import replace
from pathlib import Path

import pandas as pd

from etf_momentum.backtest_engine import performance, run_backtest
from etf_momentum.config import ENSEMBLE_LOOKBACKS, OOS_START_DATE, REBALANCE_BUFFER, MonthlyConfig
from etf_momentum.data_loader import load_prices, read_cached_snapshot
from etf_momentum.experiment_reporting import monthly_balanced_targets, print_table


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--refresh", action="store_true", help="Refresh the full public price cache")
    source.add_argument("--snapshot", type=Path, help="Replay an existing cache CSV offline")
    args = parser.parse_args()
    snapshot = read_cached_snapshot(args.snapshot) if args.snapshot else load_prices(refresh=args.refresh)

    original = MonthlyConfig()
    ensemble = replace(original, ensemble_momentum=True)
    buffered = replace(ensemble, rebalance_buffer=REBALANCE_BUFFER)
    baseline_label = "SPY/SHY 50/50 月度再平衡"
    original_label = "126 日动量"
    combined_label = "复合动量 + 缓冲"
    results = {
        baseline_label: run_backtest(snapshot, original, targets=monthly_balanced_targets(snapshot)),
        original_label: run_backtest(snapshot, original),
        "126 日动量 + 缓冲": run_backtest(snapshot, replace(original, rebalance_buffer=REBALANCE_BUFFER)),
        "复合动量": run_backtest(snapshot, ensemble),
        combined_label: run_backtest(snapshot, buffered),
    }
    dates = results[baseline_label].returns.index
    split = pd.Timestamp(OOS_START_DATE)
    windows = "/".join(map(str, ENSEMBLE_LOOKBACKS))
    print(f"{windows} 日等权得分 · 得分须大于零 · 超过 {REBALANCE_BUFFER:.0%} 权重差才触发交易")
    print(f"次交易日收盘模拟成交 · {original.transaction_cost * 10_000:g} bps 估算费率 · 已查看历史用于探索")
    for title, sessions in (
        ("全期", dates), ("2010–2019", dates[dates < split]), ("2020 年以来", dates[dates >= split]),
    ):
        if sessions.empty:
            continue
        scores = {
            label: performance(result.returns.loc[sessions, "Strategy"], result.turnover.loc[sessions, "Strategy"], original)
            for label, result in results.items()
        }
        print(f"\n### {title}（{sessions[0].date()} 至 {sessions[-1].date()}）\n")
        print_table([
            (label, f"{metrics['CAGR (%)']:.2f}%", f"{metrics['Max Drawdown (%)']:.2f}%",
             f"{metrics['Sharpe Ratio']:.3f}", f"{metrics['Annualized Turnover (%)']:.2f}%")
            for label, metrics in scores.items()
        ])
        checks = (
            ("换手低于 126 日原版", scores[combined_label]["Annualized Turnover (%)"] < scores[original_label]["Annualized Turnover (%)"]),
            ("最大回撤在 20% 以内", scores[combined_label]["Max Drawdown (%)"] >= -20.0),
            ("夏普高于 50/50", scores[combined_label]["Sharpe Ratio"] > scores[baseline_label]["Sharpe Ratio"]),
        )
        print("\n" + " · ".join(f"{label}（{'达成' if passed else '未达成'}）" for label, passed in checks))


if __name__ == "__main__":
    main()
