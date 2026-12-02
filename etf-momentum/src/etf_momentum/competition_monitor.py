"""Replay local paper executions against one validated, consistently adjusted price history."""

import csv
import re
import sqlite3
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

from .config import BENCHMARK, FROZEN_SECTOR_CONFIG
from .state_engine import evaluate_held_risk
from .strategy import completed_month_ends, market_sma


def import_executions(db: sqlite3.Connection, folder: Path) -> None:
    """Import single-account Flex execution CSVs. Overlap is safe; disagreements are errors."""
    db.execute("""CREATE TABLE IF NOT EXISTS fills (
        id TEXT PRIMARY KEY, day TEXT, stamp TEXT, symbol TEXT, quantity INTEGER, price TEXT)""")
    for path in sorted(folder.glob("*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            columns = {re.sub(r"[^a-z0-9]", "", name.lower()): name for name in reader.fieldnames or ()}
            required = {"tradedate", "datetime", "symbol", "buysell", "quantity", "tradeprice", "tradeid"}
            if not required <= columns.keys():
                raise ValueError(f"{path.name}: 缺少 Flex 成交字段 {sorted(required - columns.keys())}")
            for line, raw in enumerate(reader, 2):
                try:
                    row = {key: raw[name].strip() for key, name in columns.items()}
                    symbol, side, trade_id = row["symbol"], row["buysell"], row["tradeid"]
                    if (not trade_id or symbol not in (*FROZEN_SECTOR_CONFIG.tickers, BENCHMARK)
                            or side not in ("BUY", "SELL")
                            or row.get("levelofdetail", "EXECUTION").upper() != "EXECUTION"
                            or row.get("assetclass", "STK") != "STK"
                            or row.get("currencyprimary", row.get("currency", "USD")) != "USD"):
                        raise ValueError("需要单一模拟账户的策略 ETF 美元逐笔成交")
                    day = datetime.strptime(row["tradedate"].replace("-", ""), "%Y%m%d").date()
                    stamp = re.sub(r"[;, :T-]", "", row["datetime"])
                    datetime.strptime(stamp, "%Y%m%d%H%M%S")
                    qty, price = Decimal(row["quantity"]), Decimal(row["tradeprice"])
                    if (not qty.is_finite() or not qty or qty != int(qty) or not price.is_finite()
                            or price <= 0 or side == "BUY" and qty < 0):
                        raise ValueError("需要有效的整股成交与正成交价")
                    delta = abs(int(qty)) * (1 if side == "BUY" else -1)
                    values = (trade_id, day.isoformat(), stamp, symbol, delta, str(price.normalize()))
                    existing = db.execute("SELECT * FROM fills WHERE id=?", (trade_id,)).fetchone()
                    if existing and existing != values:
                        raise ValueError("成交编号与已导入内容冲突，请核对撤销或更正记录")
                    if not existing:
                        db.execute("INSERT INTO fills VALUES (?,?,?,?,?,?)", values)
                except (ArithmeticError, ValueError, AttributeError) as exc:
                    raise ValueError(f"{path.name} 第 {line} 行: {exc}") from exc


def daily_history(snapshot, fills, start):
    """Rebuild peaks on each refresh, including missed sessions and late fills."""
    prices = snapshot.signals.adjusted
    averages = market_sma(prices)
    month_ends = set(completed_month_ends(prices, snapshot.signals.calendar))
    executions = defaultdict(list)
    for day, symbol, quantity in fills:
        date = pd.Timestamp(day)
        if date <= prices.index[-1] and date not in prices.index:
            raise ValueError(f"{day} 不在行情交易日内，请核对成交日期或历史覆盖")
        executions[date].append((symbol, quantity))
    shares, peaks = {}, {}
    last_fill = None
    cfg = FROZEN_SECTOR_CONFIG
    rows, events = [], {}
    first = min([start, *executions])
    for date in prices.index[prices.index >= first]:
        for symbol in list(shares):
            shares[symbol] = int(shares[symbol] * Decimal(str(snapshot.splits.at[date, symbol])))
            if not shares[symbol]:
                del shares[symbol]
                peaks.pop(symbol, None)
        for symbol, delta in executions[date]:
            last_fill = date.date().isoformat()
            shares[symbol] = shares.get(symbol, 0) + delta
            if shares[symbol] < 0:
                raise ValueError(f"{date.date()} {symbol} 卖出超过持仓，请补齐此前模拟成交")
            if not shares[symbol]:
                del shares[symbol]
                peaks.pop(symbol, None)
        adjusted = {t: Decimal(str(prices.at[date, t])) for t in shares.keys() | {BENCHMARK}}
        held = {t: adjusted[t] for t in cfg.offensive_tickers if t in shares}
        sma = averages.at[date]
        if pd.isna(sma):
            raise ValueError(f"{date.date()} 缺少 SMA200 预热行情")
        macro = prices.at[date, BENCHMARK] < sma
        peaks, reasons = evaluate_held_risk(held, peaks, macro, cfg)
        day = date.date().isoformat()
        if date in month_ends:
            events[day + '/monthly'] = f"{day} 美股月末收盘，请运行 3_monthly_signal.py 复核月度策略。"
        for symbol, close in sorted(adjusted.items()):
            peak = peaks.get(symbol)
            flags = reasons.get(symbol, ())
            rows.append(dict(session=day, symbol=symbol, shares=shares.get(symbol, 0),
                             last_imported_fill_session=last_fill,
                             close_usd=snapshot.closes.at[date, symbol], adjusted_close=float(close),
                             holding_peak_adjusted=float(peak) if peak else None,
                             drawdown_pct=float(100 * (1 - close / peak)) if peak else None,
                             spy_adjusted_close=float(adjusted[BENCHMARK]), spy_sma200=sma,
                             spy_below_sma200=bool(macro), risk=",".join(flags)))
            for flag in flags:
                reason = "SPY 跌破 200 日均线" if flag == "macro_stop" else "持有期回撤超过策略阈值"
                events[f"{day}/{symbol}/{flag}"] = f"{day} {symbol}：{reason}，请复核模拟持仓。"
    return pd.DataFrame(rows), events
