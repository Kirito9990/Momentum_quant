"""Compare precommitted and rescaled whole-share execution on identical data."""

import argparse
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

from etf_momentum.backtest_engine import performance, run_backtest
from etf_momentum.config import FROZEN_SECTOR_CONFIG, SECTOR_CACHE, MonthlyConfig
from etf_momentum.data_loader import latest_completed_session
from etf_momentum.execution_data import download_execution_snapshot, read_execution_snapshot
from etf_momentum.exposure_audit import exposure_health
from etf_momentum.state_engine import AUCTION, STRICT, PortfolioState, StateMachineBacktester
from etf_momentum.strategy import completed_month_ends


def compare_previous(previous, results, snapshot, output):
    """Outer-join every old and new order, including zero-fill legs."""
    keys = ["signal_date", "execution_date", "ticker"]
    orders = pd.read_csv(previous / "orders.csv", parse_dates=keys[:2])
    fills = pd.read_csv(previous / "fills.csv", parse_dates=keys[:2])
    previous_orders = orders.merge(fills[keys + ["delta_shares"]], on=keys, how="left",
                                  suffixes=("_requested", "_filled"), validate="one_to_one")
    previous_orders["requested_shares"] = previous_orders["delta_shares_requested"]
    previous_orders["execution_requested_shares"] = [
        int(int(qty) * Decimal(str(snapshot.splits.at[date, ticker])))
        if date in snapshot.splits.index else int(qty)
        for date, ticker, qty in previous_orders[["execution_date", "ticker", "requested_shares"]].itertuples(index=False)
    ]
    previous_orders["filled_shares"] = previous_orders["delta_shares_filled"].fillna(0).astype(int)
    previous_orders["clipped_shares"] = previous_orders["execution_requested_shares"] - previous_orders["filled_shares"]
    previous_orders["rejected_shares"] = 0
    cols = ["requested_shares", "execution_requested_shares", "filled_shares", "clipped_shares", "rejected_shares"]
    # A final signal can still be awaiting the next session.
    previous_orders.loc[~previous_orders.execution_date.isin(snapshot.closes.index), "clipped_shares"] = 0
    joined = previous_orders.set_index(keys)[cols].add_prefix("previous_")
    for mode, result in results.items():
        new = result.orders.rename(columns={"delta_shares": "requested_shares"}).merge(
            result.lifecycle.drop(columns="requested_shares"), on=keys, how="left", validate="one_to_one",
        )
        joined = joined.join(new.set_index(keys)[cols + ["reason"]].add_prefix(mode + "_"), how="outer")
    joined = joined.sort_index().reset_index()
    month_ends = completed_month_ends(snapshot.signals.adjusted, snapshot.signals.calendar)
    joined["is_month_end"] = joined.signal_date.isin(month_ends)
    joined.to_csv(output / "before_after_orders.csv", index=False)
    # Include quiet months so the comparison covers the whole review window.
    first = min(result.orders.signal_date.min() for result in results.values())
    for group, dates, column in (
        ("monthly_order_counts", month_ends[month_ends >= first], "signal_date"),
        ("execution_day_order_counts", joined.execution_date.dropna().unique(), "execution_date"),
    ):
        counts = pd.DataFrame(index=pd.DatetimeIndex(dates).sort_values().rename(column))
        for prefix in ("previous", *results):
            for metric in ("requested_shares", "filled_shares", "clipped_shares", "rejected_shares"):
                col = f"{prefix}_{metric}"
                counts[col] = joined[col].fillna(0).ne(0).groupby(joined[column]).sum().reindex(counts.index, fill_value=0)
        counts.to_csv(output / f"{group}.csv")



def scan_gaps(snapshot, capital, output):
    """Compare both executions and portfolios at each fixed cushion and account size."""
    rates = tuple(map(Decimal, ("0", ".0025", ".005", ".01", ".015", ".02", ".025", ".03")))
    capitals = tuple(dict.fromkeys((Decimal("100000"), Decimal("1000000"), capital)))
    first_signal = StateMachineBacktester(snapshot, capitals[0]).first_signal
    dates = None
    rows = []
    if output:
        output.mkdir(parents=True, exist_ok=True)
    for initial_cash in capitals:
        for mode in (STRICT, AUCTION):
            print(f"\n初始模拟现金 ${initial_cash:,.0f} | {mode}")
            print("| 组合 | 缓冲 | CAGR | MaxDD | Sharpe | 年化双边换手 | 拒单 | 缩量 | 资金约束日 | 最低现金 USD | 平均现金占比 | 日均持仓率 | 空仓日 |")
            print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
            for gap in rates:
                for label, config in (("frozen", FROZEN_SECTOR_CONFIG), ("balanced", MonthlyConfig())):
                    engine = StateMachineBacktester(snapshot, initial_cash, mode=mode, gap_cushion=gap,
                                                     config=config, portfolio=label)
                    # Both books start from the first warmed-up frozen month end.
                    engine.first_signal = first_signal
                    engine.initial = PortfolioState(first_signal, initial_cash, {})
                    result = engine.run()
                    ledger = result.ledger
                    nav = ledger["nav"].astype(float)
                    if dates is None:
                        dates = nav.index
                    if not nav.index.equals(dates):
                        raise ValueError("Gap scan requires identical evaluation sessions")
                    returns = nav.div(nav.shift(1, fill_value=float(initial_cash))).sub(1)
                    metrics = performance(returns, ledger["turnover"], config)
                    audit = result.lifecycle
                    cash = ledger["cash"].astype(float)
                    health = exposure_health(zip(ledger["position_value"], ledger["nav"]))
                    rejects = int(audit.rejected_shares.ne(0).sum())
                    clips = int(audit.clipped_shares.ne(0).sum())
                    constrained_days = audit.loc[audit.reason.isin(
                        ["insufficient_cash", "cash_reserve_or_budget"]), "execution_date"].nunique()
                    row = dict(portfolio=label, mode=mode, initial_cash_usd=initial_cash, gap_cushion=float(gap),
                               **metrics, rejected_orders=rejects, clipped_orders=clips, cash_constraint_days=constrained_days,
                               minimum_cash_usd=cash.min(), average_cash_pct=100 * (cash / nav).mean(),
                               average_invested_pct=health["average_invested_pct"], cash_only_days=health["empty_sessions"],
                               exposure_warnings=" ".join(health["warnings"]))
                    rows.append(row)
                    print(f"| {label} | {gap:.2%} | {metrics['CAGR (%)']:.2f}% | {metrics['Max Drawdown (%)']:.2f}%"
                          f" | {metrics['Sharpe Ratio']:.5f} | {metrics['Annualized Turnover (%)']:.2f}%"
                          f" | {rejects} | {clips} | {constrained_days} | {cash.min():.2f}"
                          f" | {row['average_cash_pct']:.2f}% | {health['average_invested_pct']:.2f}% | {health['empty_sessions']} |")
                    if output:
                        directory = output / str(initial_cash) / mode
                        directory.mkdir(parents=True, exist_ok=True)
                        audit.to_csv(directory / f"{label}_{gap * 100:.2f}pct_orders.csv", index=False)
    if output:
        pd.DataFrame(rows).to_csv(output / "gap_scan.csv", index=False)
    print("本地收盘口径出现空仓即预警，超过 10 日标记超线。")
    for initial_cash in capitals:
        for mode in (STRICT, AUCTION):
            examined = [row for row in rows if row["initial_cash_usd"] == initial_cash and row["mode"] == mode
                        and row["portfolio"] == "frozen" and row["cash_only_days"]]
            if examined:
                entries = ", ".join(f"{row['gap_cushion']:.2%}={row['cash_only_days']}日"
                                    + ("（超线）" if row["cash_only_days"] > 10 else "") for row in examined)
                print(f"${initial_cash:,.0f} {mode} 冻结版空仓 {entries}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--snapshot", type=Path, help="Replay an execution CSV offline")
    source.add_argument("--refresh", action="store_true", help="Download public price and corporate action history")
    parser.add_argument("--end", type=pd.Timestamp, help="Final US session for --refresh (YYYY-MM-DD)")
    parser.add_argument("--capital", type=Decimal, default=Decimal("100000"), help="Initial simulated USD cash")
    parser.add_argument("--gap-cushion", type=Decimal, default=Decimal(0))
    parser.add_argument("--output", type=Path, help="Save daily ledger, orders and fills in mode subdirectories")
    parser.add_argument("--previous-output", type=Path, help="Previous orders.csv and fills.csv directory")
    parser.add_argument("--scan-gaps", action="store_true", help="Scan the eight fixed execution cushions")
    args = parser.parse_args()
    if args.scan_gaps and (args.gap_cushion or args.previous_output):
        parser.error("--scan-gaps sets its own cushions and does not use --previous-output")
    if args.previous_output and not args.output:
        parser.error("--previous-output requires --output")
    if args.end is not None and not args.refresh:
        parser.error("--end requires --refresh")
    cache = SECTOR_CACHE.with_name("sector_execution.csv")
    try:
        if args.refresh:
            end = args.end if args.end is not None else latest_completed_session(pd.Timestamp.now(tz="UTC"))
            snapshot = download_execution_snapshot(cache, end)
        else:
            snapshot = read_execution_snapshot(args.snapshot or cache)
        if args.scan_gaps:
            scan_gaps(snapshot, args.capital, args.output)
            return
        results = {mode: StateMachineBacktester(snapshot, args.capital, mode=mode,
                                                gap_cushion=args.gap_cushion).run()
                   for mode in (STRICT, AUCTION)}
    except (FileNotFoundError, ValueError, InvalidOperation) as error:
        parser.error(str(error))
    config = FROZEN_SECTOR_CONFIG
    dates = results[STRICT].ledger.index
    old = run_backtest(snapshot.signals, config, start_date=dates[0])
    print(f"{dates[0].date()} 至 {dates[-1].date()} | 初始模拟现金 ${args.capital:,.2f}"
          f" | 跳空缓冲 {args.gap_cushion:.2%}")
    print("| 模式 | CAGR | MaxDD | Sharpe | 年化双边换手 | 成交日 | 申请笔数 | 缩量笔数 | 拒单笔数 | 资金不足日 |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for mode, result in (("fractional_reference", None), *results.items()):
        if result is None:
            daily_returns, turnover = old.returns["Strategy"], old.turnover["Strategy"]
            counts = ["—"] * 4
        else:
            nav = result.ledger["nav"].astype(float)
            daily_returns = nav.div(nav.shift(1, fill_value=float(args.capital))).sub(1)
            turnover = result.ledger["turnover"]
            audit = result.lifecycle
            counts = [len(result.orders), audit["clipped_shares"].ne(0).sum(),
                      audit["rejected_shares"].ne(0).sum(), audit.loc[audit.reason.isin(
                          ["insufficient_cash", "cash_reserve_or_budget"]), "execution_date"].nunique()]
            if args.output is not None:
                directory = args.output / mode
                directory.mkdir(parents=True, exist_ok=True)
                shares = pd.DataFrame([dict(state.shares) for state in result.states], index=dates)
                shares = shares.reindex(columns=list(config.tickers)).fillna(0).astype(int)
                daily = result.ledger.join(shares.add_prefix("shares_"))
                daily["invested_ratio"] = daily["position_value"] / daily["nav"]
                daily["cash_only_session"] = daily["position_value"].eq(0)
                daily.to_csv(directory / "daily_ledger.csv")
                result.orders.to_csv(directory / "orders.csv", index=False)
                result.fills.to_csv(directory / "fills.csv", index=False)
                audit.to_csv(directory / "order_lifecycle.csv", index=False)
        if not daily_returns.index.equals(dates):
            raise ValueError("Execution models must use identical evaluation sessions")
        row = performance(daily_returns, turnover, config)
        fields = [mode, f"{row['CAGR (%)']:.2f}%", f"{row['Max Drawdown (%)']:.2f}%",
                  f"{row['Sharpe Ratio']:.5f}", f"{row['Annualized Turnover (%)']:.2f}%",
                  turnover.gt(0).sum(), *counts]
        print("| " + " | ".join(map(str, fields)) + " |")
    for mode, result in results.items():
        health = exposure_health(zip(result.ledger["position_value"], result.ledger["nav"]))
        print(f"{mode} 本地日均持仓率 {health['average_invested_pct']:.2f}% | 空仓 {health['empty_sessions']} 个交易日")
        for warning in health["warnings"]:
            print(warning)
    if args.previous_output:
        compare_previous(args.previous_output, results, snapshot, args.output)


if __name__ == "__main__":
    main()
