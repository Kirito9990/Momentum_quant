"""每日收盘监控。只读本地导入的比赛模拟成交及公开行情。"""

import argparse
import ctypes
import logging
import os
import sqlite3
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd

from etf_momentum.competition_monitor import daily_history, import_executions
from etf_momentum.config import SECTOR_CACHE
from etf_momentum.data_loader import latest_completed_session
from etf_momentum.execution_data import download_execution_snapshot, read_execution_snapshot

ROOT = Path(__file__).resolve().parent
BOOK = ROOT / "paper_books" / "competition"
REPORT = ROOT / "reports" / "generated" / "competition"


def desktop(message):
    # Interactive, time-limited native notification; works without a mail account.
    result = ctypes.windll.user32.MessageBoxTimeoutW(None, message, "ETF 模拟盘收盘监控",
                                                     0x40 | 0x10000, 0, 60000)
    if not result:
        raise OSError("Windows 桌面通知失败")


def write_csv(frame, path):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
        frame.to_csv(temporary, index=False, encoding="utf-8-sig")
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def run(notify):
    end = latest_completed_session(pd.Timestamp.now(tz="UTC"))
    inbox = BOOK / "imports"
    inbox.mkdir(parents=True, exist_ok=True)
    cache = SECTOR_CACHE.with_name("competition_execution.csv")
    with sqlite3.connect(BOOK / "monitor.sqlite3", timeout=60) as db:
        db.execute("BEGIN IMMEDIATE")
        import_executions(db, inbox)
        db.execute("CREATE TABLE IF NOT EXISTS progress (first_day TEXT, last_day TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS delivered (event TEXT PRIMARY KEY)")
        progress = db.execute("SELECT first_day,last_day FROM progress").fetchone()
        if progress and end < pd.Timestamp(progress[1]):
            raise ValueError("系统时钟早于已处理交易日")
        snapshot = None
        if cache.exists():
            try:
                snapshot = read_execution_snapshot(cache)
            except (ValueError, OSError):
                logging.warning("本地缓存校验失败，重新下载全量历史")
        if snapshot is None or snapshot.closes.index[-1] != end:
            logging.info("全量更新公开 ETF 历史，目标收盘日 %s", end.date())
            snapshot = download_execution_snapshot(cache, end)
        fills = db.execute("SELECT day,symbol,quantity FROM fills ORDER BY day,stamp,length(id),id").fetchall()
        start = pd.Timestamp(progress[0]) if progress else end
        history, events = daily_history(snapshot, fills, start)
        synced = any(day <= end.date().isoformat() for day, _, _ in fills)
        history["holdings_source"] = "imported_fills" if synced else "awaiting_fills"
        if not synced:
            history["shares"] = pd.NA
            events["pending-import"] = "等待比赛模拟成交 CSV。目前仅记录市场指标，持仓风控尚未启用。"
        delivered = {row[0] for row in db.execute("SELECT event FROM delivered")}
        pending = {k: v for k, v in events.items() if k not in delivered and
                   (k == "pending-import" or k[:10] >= start.date().isoformat())}
        write_csv(history, REPORT / "daily.csv")
        if not progress:
            db.execute("INSERT INTO progress VALUES (?,?)", (str(start.date()), str(end.date())))
        else:
            db.execute("UPDATE progress SET last_day=?", (str(end.date()),))
        # Keep desktop delivery retryable if Windows or the process fails.
        if pending:
            message = "\n".join(pending.values())
            logging.info(message)
            if notify:
                desktop(message)
                db.executemany("INSERT INTO delivered VALUES (?)", ((k,) for k in pending))
        logging.info("%s 收盘检查完成，已导入 %d 笔成交；日报 %s", end.date(), len(fills), REPORT / "daily.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notify", action="store_true", help="显示 Windows 桌面通知")
    args = parser.parse_args()
    REPORT.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(REPORT / "monitor.log", encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    try:
        run(args.notify)
    except Exception:
        logging.exception("本次收盘检查失败，详情见 monitor.log")
        if args.notify:
            desktop("收盘监控失败，请查看 reports/generated/competition/monitor.log。")
        sys.exit(1)
