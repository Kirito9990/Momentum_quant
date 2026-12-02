"""Close-based research on a manually maintained list of ETF holding periods."""

import tomllib
from datetime import date
from decimal import Decimal

import numpy as np
import pandas as pd

from .config import BENCHMARK, FROZEN_SECTOR_CONFIG
from .state_engine import evaluate_held_risk
from .strategy import market_sma


def read_watchlist(path):
    try:
        with path.open("rb") as stream:
            config = tomllib.load(stream)
    except (OSError, ValueError):
        raise ValueError("持仓清单无法读取，请检查 monitor_holdings.toml 的格式") from None
    if set(config) != {"holdings"} or not isinstance(config["holdings"], dict):
        raise ValueError("持仓清单仅接受 [holdings] 和 ETF 对应的起始日期")
    holdings = config["holdings"]
    for symbol, since in holdings.items():
        if symbol not in (*FROZEN_SECTOR_CONFIG.tickers, BENCHMARK):
            raise ValueError("持仓清单含有策略范围以外的 ETF 代码")
        try:
            if date.fromisoformat(since).isoformat() != since:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError(f"{symbol} 的连续持有起始日须使用带引号的 YYYY-MM-DD") from None
    return dict(sorted(holdings.items()))


def watch_report(snapshot, holdings):
    cfg = FROZEN_SECTOR_CONFIG
    prices = snapshot.signals.adjusted
    calendar = snapshot.signals.calendar
    end = prices.index[-1]
    day = end.date().isoformat()
    spy, sma = prices.at[end, BENCHMARK], market_sma(prices).at[end]
    if not np.isfinite([spy, sma]).all() or min(spy, sma) <= 0:
        raise ValueError("SPY 缺少有效收盘价或 SMA200 预热行情")
    macro = bool(spy < sma)
    macro_status = "触发宏观风控" if macro else "未触发宏观风控"
    market = f"SPY 复权收盘 {spy:.2f} 美元，SMA200 {sma:.2f} 美元"
    lines = ["## 手动模拟持仓清单", "", f"美东 {day}。{market}。{macro_status}。", ""]
    if not holdings:
        lines.append("清单为空，暂无需评估的 ETF。")
    alerts = {}
    for symbol, since in holdings.items():
        start = pd.Timestamp(since)
        if start < prices.index[0] or start > end or start not in calendar:
            raise ValueError(f"{symbol} 的持有起始日 {since} 缺少有效交易日行情")
        expected = calendar[(calendar >= start) & (calendar <= end)]
        history = prices[symbol].reindex(expected)
        if history.empty or not np.isfinite(history).all() or (history <= 0).any():
            raise ValueError(f"{symbol} 的持有期收盘行情不完整（{since} 至 {day}）")
        close, peak = (Decimal(str(value)) for value in (history.at[end], history.max()))
        drawdown = 1 - close / peak
        flags = ()
        if symbol in cfg.offensive_tickers:
            _, risks = evaluate_held_risk({symbol: close}, {symbol: peak}, macro, cfg)
            flags = risks.get(symbol, ())
        reasons = []
        if "macro_stop" in flags:
            reasons.append(f"SPY 跌破 SMA200（{market}）")
        if "trailing_stop" in flags:
            reasons.append(f"回撤严格超过 {cfg.trailing_stop_drawdown:.0%}")
        metrics = f"复权收盘 {close:.2f} 美元，高点 {peak:.2f} 美元，回撤 {drawdown:.2%}"
        status = "、".join(reasons) if reasons else (
            "未触发行业风控" if symbol in cfg.offensive_tickers else "记录回撤，适用清单的 SPY 市场观察"
        )
        lines.append(f"- {symbol} · 持有起始日 {since} · {metrics} · {status}")
        if reasons:
            alerts[f"{day}/manual/{symbol}/{since}"] = (
                f"{day}［手动模拟持仓清单］{symbol}，{status}。{metrics}。"
            )
    return "\n".join(lines) + "\n", alerts
