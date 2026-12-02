"""Daily observations of a reproducible, fictitious frozen-strategy portfolio."""

from datetime import date
from decimal import Decimal
from math import isfinite

import pandas as pd

from .config import BENCHMARK, FROZEN_SECTOR_CONFIG, RESEARCH_MONITOR_CASH, RESEARCH_MONITOR_GAP_CUSHION
from .state_engine import StateMachineBacktester
from .strategy import market_sma, monthly_target

PORTFOLIO = "frozen-research-v1"


def validate_state(state):
    """Reject foreign or damaged checkpoints before deciding to skip a run."""
    try:
        last = state["latest"]
        day = date.fromisoformat(last["day"])
        if (state["portfolio"] != PORTFOLIO or day.isoformat() != last["day"]
                or type(last["macro"]) is not bool or last["macro"] != (last["spy"] < last["sma"])
                or any(not isfinite(last[key]) or last[key] <= 0 for key in ("spy", "sma"))):
            raise ValueError("研究组合身份、交易日或市场指标异常")
        for symbol, position in last["positions"].items():
            if (symbol not in FROZEN_SECTOR_CONFIG.tickers
                    or type(position["shares"]) is not int or position["shares"] <= 0
                    or any(not isfinite(position[key]) or position[key] <= 0 for key in ("close", "adjusted", "peak"))
                    or position["peak"] < position["adjusted"] or not 0 <= position["drawdown"] < 1):
                raise ValueError("研究持仓或持有期高点异常")
        for symbol, reasons in last["risks"].items():
            if (symbol not in last["positions"] or symbol not in FROZEN_SECTOR_CONFIG.offensive_tickers
                    or not isinstance(reasons, list) or not reasons
                    or set(reasons) - {"macro_stop", "trailing_stop"}):
                raise ValueError("风控记录异常")
        alerts, pending = state["alerts"], state["pending"]
        if (not isinstance(alerts, dict) or not isinstance(pending, list)
                or any(not isinstance(k, str) or not isinstance(v, str) for k, v in alerts.items())
                or len(set(pending)) != len(pending) or not set(pending) <= alerts.keys()):
            raise ValueError("提醒队列异常")
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError("研究状态格式异常，请从状态分支恢复有效版本") from error
    return pd.Timestamp(day)


def collect(snapshot, previous):
    """Rebuild on one adjusted basis and publish observations only after the checkpoint."""
    prices = snapshot.signals.adjusted
    cfg = FROZEN_SECTOR_CONFIG
    engine = StateMachineBacktester(snapshot, RESEARCH_MONITOR_CASH, gap_cushion=RESEARCH_MONITOR_GAP_CUSHION)
    averages = market_sma(prices)
    end = prices.index[-1]
    last = validate_state(previous) if previous is not None else end - pd.Timedelta(days=1)
    if previous is not None and (last not in prices.index or last < engine.first_signal or last >= end):
        raise ValueError("研究状态的日期与已验证行情不一致")

    rows, monthly, peaks = [], {}, {}
    alerts = dict(previous["alerts"]) if previous else {}
    pending = list(previous["pending"]) if previous else []
    macro_before = previous["latest"]["macro"] if previous else False
    latest_month = engine.indicators.signal_dates[-1]

    def observe(day):
        nonlocal peaks, macro_before
        positions = engine.state.shares
        adjusted = {symbol: Decimal(str(prices.at[day, symbol])) for symbol in positions}
        peaks = {symbol: max(close, peaks.get(symbol, close)) for symbol, close in adjusted.items()}
        peaks.update(engine.holding_peaks)
        if day in engine.monthly_dates and (day > last or previous is None and day == latest_month):
            monthly[day.date().isoformat()] = monthly_report(engine, day)
        if day <= last:
            return
        iso = day.date().isoformat()
        macro = bool(engine.below_sma.at[day])
        new_alerts = {}
        if macro and not macro_before:
            new_alerts[f"{iso}/SPY/macro"] = (
                f"{iso}［虚构研究组合·市场信号］SPY 复权收盘 {prices.at[day, BENCHMARK]:.2f} 美元"
                f"，低于 SMA200 {averages.at[day]:.2f} 美元。"
            )
        macro_before = macro
        for symbol, reasons in sorted(engine.risk_reasons.items()):
            reason = "、".join({"macro_stop": "SPY 宏观风控", "trailing_stop": "持有期回撤超阈值"}[r] for r in reasons)
            close, peak = adjusted[symbol], peaks[symbol]
            market = (f" SPY 复权收盘 {prices.at[day, BENCHMARK]:.2f} 美元，"
                      f"SMA200 {averages.at[day]:.2f} 美元。" if "macro_stop" in reasons else "")
            new_alerts[f"{iso}/{symbol}"] = (
                f"{iso}［虚构研究组合］{symbol} 触发{reason}。"
                f"复权收盘 {close:.2f} 美元，高点 {peak:.2f} 美元，回撤 {1 - close / peak:.2%}。{market}"
            )
        for key, message in new_alerts.items():
            if key not in alerts:
                alerts[key] = message
                pending.append(key)
        rows.append({
            "day": iso, "spy": float(prices.at[day, BENCHMARK]), "sma": float(averages.at[day]), "macro": macro,
            "positions": {
                symbol: {"shares": positions[symbol], "close": float(snapshot.closes.at[day, symbol]),
                         "adjusted": float(close), "peak": float(peaks[symbol]),
                         "drawdown": float(1 - close / peaks[symbol])}
                for symbol, close in sorted(adjusted.items())
            },
            "risks": {symbol: list(reasons) for symbol, reasons in engine.risk_reasons.items()},
        })

    engine.run(observe=observe)
    if not rows or rows[-1]["day"] != end.date().isoformat():
        raise ValueError("缺少已完成交易日的研究持仓记录")
    state = {"portfolio": PORTFOLIO, "latest": rows[-1], "alerts": alerts, "pending": pending}
    validate_state(state)
    return state, rows, monthly


def monthly_report(engine, day):
    indicators, cfg = engine.indicators, engine.config
    weights = monthly_target(indicators, day, cfg, held_tickers=tuple(engine.state.shares))
    regime = "防守" if day in indicators.blocked_dates else "允许行业进攻"
    execution = engine.broker.next_close[day].date()
    lines = [
        f"# 月度动量研究 · {day.date()}", "",
        f"虚构研究组合。月末入场状态为**{regime}**，计划模拟成交日为美东 {execution} 收盘。", "",
    ]
    if engine.risk_reasons:
        lines.extend(["当日研究组合已触发日度风控，策略优先处理风控。以下为月度模型目标。", ""])
    lines.extend(["| ETF | 复合动量 | 年化波动率 | 模型目标权重 |", "|---|---:|---:|---:|"])
    for symbol, score in indicators.momentum.loc[day].sort_values(ascending=False).items():
        vol = indicators.volatility.at[day, symbol]
        lines.append(f"| {symbol} | {score:.2%} | {vol:.2%} | {weights[symbol]:.2%} |")
    return "\n".join(lines) + "\n"


def daily_report(rows, *, duplicate=False):
    prefix = "该交易日已处理，复用研究状态。" if duplicate else f"本次记录 {len(rows)} 个已收盘交易日。"
    lines = ["# ETF 每日收盘研究", "", "组合来源为公开历史行情回放的虚构研究组合。", "", prefix, ""]
    for row in rows:
        macro = "触发宏观风控" if row["macro"] else "未触发宏观风控"
        holdings = row["positions"]
        risk = ("风控涉及 " + "、".join(sorted(row["risks"])) if row["risks"] else
                "持仓已评估，未触发持仓风控" if holdings else "已知空仓，无 ETF 可评估")
        lines.extend([f"## 美东 {row['day']}", "",
                      f"SPY 复权收盘 {row['spy']:.2f}，SMA200 {row['sma']:.2f}。{macro}。{risk}。", ""])
        for symbol, item in holdings.items():
            lines.append(f"- {symbol} {item['shares']} 股，收盘 {item['close']:.2f}，"
                         f"复权收盘 {item['adjusted']:.2f}，复权高点 {item['peak']:.2f}，回撤 {item['drawdown']:.2%}")
        lines.append("")
    return "\n".join(lines)
