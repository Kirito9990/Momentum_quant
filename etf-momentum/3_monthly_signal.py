"""Print the frozen sector strategy's monthly worksheet for paper trading."""

import argparse
import json
from datetime import date as calendar_date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from etf_momentum.config import (
    BENCHMARK, FROZEN_SECTOR_CONFIG, SECTOR_CACHE, SECTOR_COMPARISON_ETFS, SECTOR_DATA_START_DATE,
)
from etf_momentum.data_loader import load_prices, read_cached_snapshot
from etf_momentum.order_sheet import build_order_sheet, parse_close_prices, parse_holdings
from etf_momentum.strategy import monthly_target, prepare_monthly_indicators


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--refresh", action="store_true", help="Refresh the sector price cache")
    source.add_argument("--snapshot", type=Path, help="Replay a saved sector price cache offline")
    parser.add_argument("--paper-book", type=Path, help="Read the frozen pending orders from a daily JSON book")
    parser.add_argument("--capital", help="Paper portfolio equity in USD, including current holdings")
    parser.add_argument("--holdings", help="Whole shares, e.g. XLK:15,SHY:20. Use an empty string for cash only.")
    parser.add_argument("--prices", help="Optional manual USD closes for all worksheet ETFs, in ETF:price format")
    parser.add_argument("--price-date", type=calendar_date.fromisoformat, help="Date of manual closes (YYYY-MM-DD)")
    parser.add_argument("--gap-cushion", type=Decimal, default=Decimal(0),
                        help="Execution sizing haircut as a fraction, e.g. 0.01")
    args = parser.parse_args()
    if args.paper_book:
        if any((args.snapshot, args.refresh, args.capital, args.holdings is not None, args.prices,
                args.price_date, args.gap_cushion)):
            parser.error("--paper-book uses the inputs and orders already saved by the daily monitor")
        try:
            book = json.loads(args.paper_book.read_text(encoding="utf-8"))
            frozen = book["portfolios"]["frozen"]
            print(f"模拟账本 {book['last_session']} | 计划成交 {frozen['pending_execution_session']} | {frozen['pending_kind']}")
            for warning in frozen.get("cash_warnings", ()):
                print(f"现金提醒  {warning}")
            for order in frozen["pending"]:
                n = order["delta_shares"]
                print(f"[{'BUY' if n > 0 else 'SELL'}] {abs(n)} shares of {order['ticker']}")
            if not frozen["pending"]:
                print("本日无新增模拟订单。")
        except (OSError, ValueError, KeyError) as error:
            parser.error(str(error))
        return
    config = FROZEN_SECTOR_CONFIG
    # A pre-existing SPY position can be reduced during a simulated migration.
    supported_holdings = (*config.tickers, BENCHMARK)
    try:
        value = args.capital if args.capital is not None else input("模拟组合总净值（USD，含持仓市值）: ")
        capital = Decimal(value)
        if not capital.is_finite() or capital <= 0:
            raise ValueError("Capital must be a finite positive USD amount")
        entered_holdings = args.holdings if args.holdings is not None else input("模拟持仓（如 XLK:15,SHY:20，空仓直接回车）: ")
        holdings = parse_holdings(entered_holdings, supported_holdings)
        tickers = supported_holdings if holdings.get(BENCHMARK, 0) else config.tickers
        manual_prices = parse_close_prices(args.prices, tickers) if args.prices is not None else None
        holdings = {symbol: shares for symbol, shares in holdings.items() if shares}
        if args.price_date is not None and manual_prices is None:
            raise ValueError("--price-date requires --prices")
    except (ValueError, InvalidOperation, EOFError) as error:
        parser.error(f"Invalid sizing inputs: {error}")

    if args.snapshot:
        snapshot = read_cached_snapshot(args.snapshot, tickers=SECTOR_COMPARISON_ETFS, start_date=SECTOR_DATA_START_DATE)
    else:
        snapshot = load_prices(
            SECTOR_CACHE, refresh=args.refresh, tickers=SECTOR_COMPARISON_ETFS, start_date=SECTOR_DATA_START_DATE,
        )
    indicators = prepare_monthly_indicators(snapshot.adjusted, snapshot.calendar, config)
    if indicators.signal_dates.empty:
        parser.error("No completed month-end signal with sufficient history")
    signal_date = indicators.signal_dates[-1]
    target = monthly_target(indicators, signal_date, config, held_tickers=tuple(holdings)).reindex(tickers, fill_value=0.0)
    regime = "锁定进攻池" if signal_date in indicators.blocked_dates else "允许进攻池入选"
    last_session = snapshot.adjusted.index[-1].date()
    closes = manual_prices if manual_prices is not None else snapshot.latest_close
    if args.price_date is not None and args.price_date != last_session:
        parser.error(f"Manual closes must match the latest completed U.S. session ({last_session})")
    try:
        worksheet = build_order_sheet(
            target, closes, capital, config.cash_buffer, holdings,
            transaction_cost=config.transaction_cost, rebalance_buffer=config.rebalance_buffer, gap_cushion=args.gap_cushion,
        )
    except (ValueError, InvalidOperation) as error:
        parser.error(f"Invalid sizing inputs: {error}")
    sheet = worksheet.table
    sheet.insert(0, "复合动量 (%)", 100 * indicators.momentum.loc[signal_date])
    sheet.insert(1, "年化波动率 (%)", 100 * indicators.volatility.loc[signal_date])
    planned_date = snapshot.calendar[snapshot.calendar > signal_date][0].date()
    if manual_prices is None:
        quote_label = f"Yahoo Finance {last_session}"
    else:
        quote_label = f"manual {args.price_date or '(date not supplied)'}"
    print("\n=== 行业 Top 3 月末调仓清单 | 模拟盘 ===")
    print(f"信号日 {signal_date.date()} | 计划成交 {planned_date} 收盘 | 估算报价 {quote_label}")
    if planned_date <= last_session:
        print("计划成交日已过，本清单是历史信号的股数估算。")
    print(f"SPY 双均线状态 {regime} | 现金预留 {config.cash_buffer:.2%}")
    columns = ["复合动量 (%)", "年化波动率 (%)", "Current weight (%)", "Target weight (%)",
               "Close (USD)", "Current shares", "Target shares"]
    print(sheet[columns].rename(columns={
        "Current weight (%)": "当前权重 (%)", "Target weight (%)": "策略目标权重 (%)",
        "Close (USD)": "收盘价 (USD)", "Current shares": "当前股数", "Target shares": "预计成交后股数",
    }).to_string(float_format="{:.2f}".format, na_rep="—"))

    orders = worksheet.orders
    print("\n=== 模拟交易清单 | 先卖后买 ===")
    for order in orders:
        symbol, shares = order.ticker, order.delta_shares
        action = "SELL" if shares < 0 else "BUY"
        amount = abs(sheet.at[symbol, "Trade value (USD)"])
        print(f"[{action}] {abs(shares)} shares of {symbol} | 预估金额 ${amount:,.2f}")
    if not orders:
        print("本次无整股交易。")
    for symbol, row in sheet.loc[sheet["Trade shares"].eq(0)].iterrows():
        if row["Target weight (%)"] > 0 or row["Current shares"] > 0:
            reason = "差值在缓冲带内" if row["Inside buffer"] else "可交易股数为零"
            print(f"{symbol} 跳过交易：{reason}")
    print(f"\n估算当前现金 ${worksheet.current_cash:,.2f} | 估算费用 ${worksheet.modeled_fees:,.2f}")
    print(f"估算成交后现金 ${worksheet.estimated_cash:,.2f} | 预留目标 ${worksheet.cash_reserve:,.2f}")
    if worksheet.estimated_cash < worksheet.cash_reserve:
        print("当前现金及缓冲带允许的卖出回款不足以达到预留目标。")
    print("日度风控与月末同日冲突请以 14_daily_paper_monitor.py 的账本指令为准。")


if __name__ == "__main__":
    main()
