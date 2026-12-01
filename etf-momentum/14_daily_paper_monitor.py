"""Advance a local paper trading ledger and print the next-session orders."""

import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

from etf_momentum.config import SECTOR_CACHE
from etf_momentum.data_loader import latest_completed_session
from etf_momentum.execution_data import download_execution_snapshot, read_execution_snapshot
from etf_momentum.paper_monitor import advance_book, read_fills, save_book


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--book", type=Path, required=True, help="Path to the local paper JSON ledger")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--snapshot", type=Path, help="Replay a local execution snapshot")
    source.add_argument("--refresh", action="store_true", help="Fetch the latest completed public US closes")
    parser.add_argument("--date", type=pd.Timestamp, help="Session to process when replaying a snapshot")
    parser.add_argument("--capital", type=Decimal, help="Simulated USD cash when opening a book")
    parser.add_argument("--gap-cushion", type=Decimal, help="Optional fraction applied to sizing, fixed at initialization")
    parser.add_argument("--settled-cash", type=Decimal, help="Confirmed platform USD cash available to buy")
    parser.add_argument("--dividend-credit", type=Decimal, default=Decimal(0), help="Net USD dividend actually credited today")
    parser.add_argument("--dividend-withheld", type=Decimal, default=Decimal(0), help="Confirmed withholding on that dividend")
    fills = parser.add_mutually_exclusive_group()
    fills.add_argument("--fills", type=Path, help="CSV for the frozen paper book's completed prior orders")
    fills.add_argument("--no-fills", action="store_true", help="Confirm no pending orders filled")
    fills.add_argument("--simulate", action="store_true", help="Model frozen fills for a rehearsal")
    args = parser.parse_args()
    if args.refresh and args.date is not None:
        parser.error("--date is for offline replay")
    cache = SECTOR_CACHE.with_name("sector_execution.csv")
    try:
        if args.refresh:
            end = latest_completed_session(pd.Timestamp.now(tz="UTC"))
            snapshot = download_execution_snapshot(cache, end)
        else:
            snapshot = read_execution_snapshot(args.snapshot or cache)
        date = args.date if args.date is not None else snapshot.closes.index[-1]
        if not args.snapshot and not args.refresh and args.date is None:
            if date != latest_completed_session(pd.Timestamp.now(tz="UTC")):
                raise ValueError("Execution cache is stale. Refresh or choose an explicit offline snapshot")
        reported = read_fills(args.fills, date) if args.fills else () if args.no_fills else None
        args.book.parent.mkdir(parents=True, exist_ok=True)
        lock = args.book.with_name(args.book.name + ".lock")
        try:
            handle = lock.open("x")
        except FileExistsError as error:
            raise ValueError("Paper book is locked by another run") from error
        try:
            old = json.loads(args.book.read_text(encoding="utf-8")) if args.book.exists() else None
            book = advance_book(snapshot, date, old, capital=args.capital, reported=reported,
                                simulate_frozen=args.simulate, gap_cushion=args.gap_cushion,
                                settled_cash=args.settled_cash, dividend_credit=args.dividend_credit,
                                dividend_withheld=args.dividend_withheld)
            save_book(args.book, book)
        finally:
            handle.close()
            lock.unlink()
    except (OSError, ValueError, InvalidOperation) as error:
        parser.error(str(error))

    print(f"模拟账本 {book['last_session']}")
    for name, item in book["portfolios"].items():
        state = item["states"][-1]
        health = item["exposure_health"]
        print(f"{name:16} 净值 ${Decimal(state['nav']):,.2f}  账面现金 ${Decimal(item['cash']):,.2f}"
              f"  日均持仓 {health['average_invested_pct']:.2f}%  空仓 {health['empty_sessions']} 日")
    frozen = book["portfolios"]["frozen"]
    print(f"冻结版应收分配 ${Decimal(frozen['pending_distributions']):,.2f}")
    state = frozen["states"][-1]
    print(f"冻结版资金审计  原计划买入 ${Decimal(state['unconstrained_buy_notional']):,.2f}"
          f"  现金上限削减 ${Decimal(state['cash_limit_suppressed_usd']):,.2f}")
    print(f"冻结版收盘现金占比 {Decimal(state['cash']) / Decimal(state['nav']):.2%}"
          f"  高现金闲置连续 {state['high_cash_idle_days']} 个交易日")
    for warning in (*frozen["cash_warnings"], *frozen["exposure_health"]["warnings"]):
        print(f"现金提醒  {warning}")
    next_session = pd.Timestamp(frozen["pending_execution_session"])
    print(f"冻结版计划  {next_session.date()} 收盘  {frozen['pending_kind']}")
    for ticker, reasons in frozen["risk_reasons"].items():
        print(f"{ticker} 风控  {', '.join(reasons)}")
    for order in frozen["pending"]:
        n = order["delta_shares"]
        print(f"[{'BUY' if n > 0 else 'SELL'}] {abs(n)} shares of {order['ticker']}")
    if not frozen["pending"]:
        print("本日无新增模拟订单。")
    observed = {k: Decimal(v) for k, v in book["observed"].items()}
    if observed["notional"]:
        commission = observed["commission"] / observed["notional"] * 10000
        slippage = observed["slippage"] / observed["notional"] * 10000
        print(f"已报告纸面成交  佣金 {commission:.2f} bps  收盘滑点 {slippage:+.2f} bps")


if __name__ == "__main__":
    main()
