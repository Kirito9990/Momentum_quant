"""Compare a rotating defensive ETF sleeve with the original SHY fallback."""

import argparse
from dataclasses import replace
from pathlib import Path

from etf_momentum.backtest_engine import performance, run_backtest
from etf_momentum.config import DEFENSIVE_CACHE, DUAL_UNIVERSE_ETFS, REBALANCE_BUFFER, MonthlyConfig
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

    original = MonthlyConfig(ensemble_momentum=True, rebalance_buffer=REBALANCE_BUFFER)
    defensive = replace(original, defensive_rotation=True)
    defensive_label = "复合动量＋TLT/GLD 防守轮动"
    results = {
        "SPY/SHY 50/50 月度再平衡": run_backtest(snapshot, MonthlyConfig(), targets=monthly_balanced_targets(snapshot)),
        "复合动量＋SHY 兜底": run_backtest(snapshot, original),
        defensive_label: run_backtest(snapshot, defensive),
    }
    dates = results[defensive_label].returns.index
    print(f"6. 防守池实验 · 次交易日收盘模拟成交 · {original.rebalance_buffer:.0%} 权重差缓冲（动量组）")
    print(f"进攻额度失效时比较 TLT 与 GLD，最高分须为正，两者均无正分时使用 SHY。费率 {original.transaction_cost * 10_000:g} bps。")
    for label, sessions in (("全期", dates), ("2020 年", dates[dates.year == 2020]), ("2022 年", dates[dates.year == 2022])):
        if sessions.empty:
            continue
        scores = {
            name: performance(result.returns.loc[sessions, "Strategy"], result.turnover.loc[sessions, "Strategy"], original)
            for name, result in results.items()
        }
        print(f"\n### {label}（{sessions[0].date()} 至 {sessions[-1].date()}）\n")
        print_table([
            (name, f"{metrics['CAGR (%)']:.2f}%", f"{metrics['Max Drawdown (%)']:.2f}%",
             f"{metrics['Sharpe Ratio']:.3f}", f"{metrics['Annualized Turnover (%)']:.2f}%")
            for name, metrics in scores.items()
        ])
        drawdown = scores[defensive_label]["Max Drawdown (%)"]
        print(f"\n防守轮动版最大回撤在 20% 以内（{'达成' if drawdown >= -20 else '未达成'}）")


if __name__ == "__main__":
    main()
