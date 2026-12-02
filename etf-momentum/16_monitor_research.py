"""Run the cloud research monitor, or deliver its queued anomaly emails."""

import argparse
import json
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path


def load_state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise ValueError("研究状态无法读取，请核对状态分支") from error


def save_state(path, state):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def append_summary(markdown):
    if path := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(path).open("a", encoding="utf-8") as output:
            output.write(markdown + "\n")


def run(directory, initialize=False, snapshot_path=None, watchlist_path=None):
    import pandas as pd

    from etf_momentum.data_loader import latest_completed_session
    from etf_momentum.execution_data import download_execution_snapshot, read_execution_snapshot
    from etf_momentum.manual_watch import read_watchlist, watch_report
    from etf_momentum.research_monitor import collect, daily_report, validate_state

    directory.mkdir(parents=True, exist_ok=True)
    state_path = directory / "state.json"
    previous = None
    if state_path.exists():
        if initialize:
            raise ValueError("研究状态已经存在，请取消初始化选项")
        previous = load_state(state_path)
        last = validate_state(previous)
    elif not initialize:
        raise ValueError("缺少研究状态。首次部署须明确选择初始化，已有部署请恢复状态分支")

    snapshot = read_execution_snapshot(snapshot_path) if snapshot_path else None
    end = snapshot.closes.index[-1] if snapshot is not None else latest_completed_session(pd.Timestamp.now(tz="UTC"))
    if previous is not None and end < last:
        raise ValueError("研究状态日期晚于最近已完成交易日")
    holdings = read_watchlist(watchlist_path) if watchlist_path is not None else None
    prior_watch = previous.get("manual_watch", {}) if previous is not None else {}
    duplicate = previous is not None and end == last
    if duplicate and (holdings is None or prior_watch.get("holdings") == holdings):
        logging.info("美东 %s 已处理，无需重复下载或回放", end.date())
        append_summary(daily_report([previous["latest"]], duplicate=True) + "\n" + prior_watch.get("report", ""))
        return
    if snapshot is None:
        logging.info("全量下载并验证截至美东 %s 的公开行情", end.date())
        snapshot = download_execution_snapshot(directory.parent / "market" / "research_execution.csv", end)
    logging.info("行情验证通过：%s 至 %s，%d 个交易日，%d 个标的",
                 snapshot.closes.index[0].date(), end.date(), *snapshot.closes.shape)
    manual_report, manual_alerts = watch_report(snapshot, holdings) if holdings is not None else ("", {})
    state, rows, monthly = (previous, [previous["latest"]], {}) if duplicate else collect(snapshot, previous)
    if holdings is not None:
        state["manual_watch"] = {"holdings": holdings, "report": manual_report}
        for key, message in manual_alerts.items():
            if key not in state["alerts"]:
                state["alerts"][key] = message
                state["pending"].append(key)
    daily = daily_report(rows)
    if manual_report:
        daily += "\n" + manual_report
    (directory / "daily.md").write_text(daily, encoding="utf-8")
    for day, report in monthly.items():
        (directory / f"month-{day}.md").write_text(report, encoding="utf-8")
    save_state(state_path, state)
    append_summary(daily + ("\n" + "\n".join(monthly.values()) if monthly else ""))


def send_email(subject, body):
    names = ("SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM", "SMTP_TO")
    settings = {name: os.getenv(name) for name in names}
    missing = [name for name in names if not settings[name]]
    if missing:
        raise ValueError("请配置 GitHub Actions Secrets: " + ", ".join(missing))
    port = int(settings["SMTP_PORT"])
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings["SMTP_FROM"]
    message["To"] = settings["SMTP_TO"]
    message.set_content(body)
    host = settings["SMTP_HOST"]
    context = ssl.create_default_context()
    try:
        connection = (smtplib.SMTP_SSL(host, port, timeout=15, context=context) if port == 465
                      else smtplib.SMTP(host, port, timeout=15))
        with connection as smtp:
            if port != 465:
                smtp.starttls(context=context)
            smtp.login(settings["SMTP_USERNAME"], settings["SMTP_PASSWORD"])
            if smtp.send_message(message):
                raise RuntimeError("部分收件人拒收邮件")
    except (OSError, smtplib.SMTPException) as error:
        raise RuntimeError(f"SMTP 投递失败 ({type(error).__name__})") from None


def notify(directory, *, failed=False):
    url = (f"{os.getenv('GITHUB_SERVER_URL', 'https://github.com')}/"
           f"{os.getenv('GITHUB_REPOSITORY', '')}/actions/runs/{os.getenv('GITHUB_RUN_ID', '')}")
    if failed:
        summary = "## 研究监控运行失败\n\n本次检查出现异常，持仓风控可能无法判断。请在运行日志查看失败步骤。"
        append_summary(summary)
        send_email("ETF 研究监控运行失败", f"请查看运行日志。\n{url}")
        return
    from etf_momentum.research_monitor import validate_state

    path = directory / "state.json"
    state = load_state(path)
    validate_state(state)
    if state["pending"]:
        alerts = "\n".join(state["alerts"][key] for key in state["pending"])
        append_summary("## 待发送的风控事件\n\n" + "\n".join(
            f"- {state['alerts'][key]}" for key in state["pending"]
        ))
        send_email("ETF 研究风控提醒", f"触发对象与指标见下文。\n\n{alerts}\n\n{url}")
        state["pending"].clear()
        save_state(path, state)
        logging.info("已投递研究风控邮件")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("run", "notify", "failure"))
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--initialize", action="store_true")
    parser.add_argument("--snapshot", type=Path, help="仅用于离线研究验证")
    parser.add_argument("--watchlist", type=Path, help="手动模拟持仓 TOML 清单")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.operation == "run":
            run(args.state_dir, initialize=args.initialize, snapshot_path=args.snapshot, watchlist_path=args.watchlist)
        else:
            notify(args.state_dir, failed=args.operation == "failure")
    except Exception as error:
        parser.exit(1, f"研究监控异常：{error}\n")
