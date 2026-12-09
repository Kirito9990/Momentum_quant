"""Run the registered V3 multi-asset experiments using local public snapshots."""

import argparse
import hashlib
import json
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from etf_momentum.execution_data import read_execution_snapshot
from etf_momentum.v3_config import CAPS, CANDIDATES, COMMON, COSTS, END, TICKERS
from etf_momentum.v3_data import fetch_v3, load_v3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot", type=Path)
    source.add_argument("--refresh", type=Path, metavar="NEW_V3_CACHE")
    parser.add_argument("--execution-v1", type=Path)
    parser.add_argument("--data-check", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("reports/generated/v3"))
    args = parser.parse_args()
    if not args.data_check and not args.execution_v1:
        parser.error("Independent V1 execution snapshot is required for full experiments")
    snapshot_path = args.snapshot or args.refresh
    data = load_v3(snapshot_path) if args.snapshot else fetch_v3(snapshot_path)
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    data.quality.to_csv(out / "data_quality.csv", index=False)
    print(data.quality[["ticker", "first_valid", "observations"]].to_string(index=False), flush=True)
    if args.data_check:
        return

    from etf_momentum.v3_charts import write_charts
    from etf_momentum.v3_study import run_study

    v1 = read_execution_snapshot(args.execution_v1)
    if str(v1.closes.index[-1].date()) != END:
        parser.error("V1 snapshot must share the registered end date")
    v3_returns = data.execution.signals.adjusted.pct_change()
    v1_returns = v1.signals.adjusted.pct_change()
    common = v3_returns.columns.intersection(v1_returns.columns)
    difference = (v3_returns.loc[COMMON:, common] - v1_returns.loc[COMMON:, common]).abs().max()
    difference.to_csv(out / "shared_source_difference.csv", header=["max_abs_daily_return_difference"])
    tables = run_study(data.execution, v1, out)
    for name, frame in tables.items():
        frame.to_csv(out / f"{name}.csv", index=name in {"state_variables", "asset_correlations"})
    write_charts(tables, out)
    manifest = {
        "input_source": "Yahoo Finance via yfinance, XNYS exchange sessions",
        "snapshots_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (snapshot_path, args.execution_v1)},
        "registered_end": END, "common_start": COMMON, "tickers": TICKERS, "asset_caps": CAPS, "costs": COSTS,
        "candidates": [asdict(c) for c in CANDIDATES], "python": sys.version.split()[0],
        "software": {n: version(n) for n in ("numpy", "pandas", "matplotlib", "exchange-calendars", "yfinance")},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"V3 research saved to {out.resolve()}")


if __name__ == "__main__":
    main()
