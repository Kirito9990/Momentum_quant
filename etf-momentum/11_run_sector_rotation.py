"""Compare US sector and broad-market momentum over the same historical window."""

import argparse
from dataclasses import replace
from pathlib import Path

from etf_momentum.backtest_engine import performance, run_backtest
from etf_momentum.config import (
    REBALANCE_BUFFER, SECTOR_CACHE, SECTOR_COMPARISON_ETFS, SECTOR_DATA_START_DATE,
    SECTOR_TOP_K, MonthlyConfig,
)
from etf_momentum.data_loader import load_prices, read_cached_snapshot
from etf_momentum.experiment_reporting import monthly_balanced_targets, print_table
from etf_momentum.strategy import compute_signals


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

    broad = MonthlyConfig(
        ensemble_momentum=True, defensive_rotation=True, rebalance_buffer=REBALANCE_BUFFER,
        daily_macro_stop=True, daily_trailing_stop=True, monthly_regime_block=True,
        defensive_trend_filter=True, dual_sma_confirmation=True,
    )
    sectors = [replace(broad, sector_rotation=True, top_k=top_k) for top_k in SECTOR_TOP_K]
    # All strategies start from cash at the first next-close execution after sector warm-up.
    sector_targets = compute_signals(snapshot.adjusted, snapshot.calendar, sectors[0]).targets
    if sector_targets.empty:
        parser.error("Sector history is too short to compute a warmed-up month-end signal")
    first_signal = sector_targets.index[0]
    entry = snapshot.calendar[snapshot.calendar > first_signal][0]
    if entry > snapshot.adjusted.index[-1]:
        parser.error("Sector history ends before the first scheduled entry")

    results = {
        "SPY/SHY 50/50": run_backtest(snapshot, MonthlyConfig(), targets=monthly_balanced_targets(snapshot), start_date=entry),
        "宽基动量 Top 2": run_backtest(snapshot, broad, start_date=entry),
    }
    for config in sectors:
        results[f"行业动量 Top {config.top_k} 等权"] = run_backtest(snapshot, config, start_date=entry)
    dates = results["宽基动量 Top 2"].returns.index
    print(f"共同预热始于 {snapshot.adjusted.index[0].date()}，共同建仓于 {entry.date()} 收盘。")
    print(f"次交易日收盘模拟成交，估算费率 {broad.transaction_cost * 10_000:g} bps。")
    for label, section in (("全期", dates), ("2020 年", dates[dates.year == 2020]), ("2022 年", dates[dates.year == 2022])):
        if section.empty:
            continue
        rows = []
        for name, result in results.items():
            metrics = performance(result.returns.loc[section, "Strategy"], result.turnover.loc[section, "Strategy"], broad)
            rows.append((name, f"{metrics['CAGR (%)']:.2f}%", f"{metrics['Max Drawdown (%)']:.2f}%",
                         f"{metrics['Sharpe Ratio']:.3f}", f"{metrics['Annualized Turnover (%)']:.2f}%"))
        print(f"\n### {label}（{section[0].date()} 至 {section[-1].date()}）\n")
        print_table(rows)


if __name__ == "__main__":
    main()
