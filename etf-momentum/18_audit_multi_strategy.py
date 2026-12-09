"""Run V2's second-round audit from the two complete historical research snapshots."""

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pandas as pd

from etf_momentum.config import (
    SECTOR_COMPARISON_ETFS, SECTOR_DATA_START_DATE, V2_COSTS, V2_HISTORY_END,
)
from etf_momentum.data_loader import read_cached_snapshot
from etf_momentum.execution_data import read_execution_snapshot
from etf_momentum.v2_audit import (
    audit_prefixes, compare_controls, compare_execution, macro_attribution, rate_sensitivity, verify_accounting,
)
from etf_momentum.v2_experiment import common_start, run_historical


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--execution", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("reports/generated/v2-audit"))
    args = parser.parse_args()
    snapshot = read_cached_snapshot(args.snapshot, tickers=SECTOR_COMPARISON_ETFS, start_date=SECTOR_DATA_START_DATE)
    execution = read_execution_snapshot(args.execution)
    if not all(frame.adjusted.index[-1] == pd.Timestamp(V2_HISTORY_END) for frame in (snapshot, execution.signals)):
        parser.error(f"Both snapshots must end on {V2_HISTORY_END}; retain the same historical cutoff")
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    start = common_start(snapshot)
    runs = {cost: run_historical(snapshot, start, cost) for cost in V2_COSTS}
    base = runs[V2_COSTS[0]]
    verify_accounting(snapshot, runs).to_csv(output / "accounting_checks.csv", index=False)
    prefixes = audit_prefixes(snapshot, start, base, ("2019-07-03", "2020-02-27", "2022-01-21", "2023-03-31", "2023-04-03"))
    macro, events, macro_daily = macro_attribution(snapshot, base.momentum, base.no_macro)
    for name, frame in (("prefixes", prefixes), ("macro_summary", macro), ("macro_events", events),
                        ("macro_daily", macro_daily)):
        frame.to_csv(output / f"{name}.csv", index=isinstance(frame.index, pd.DatetimeIndex), index_label="date")
    calibration, controls, returns = compare_controls(snapshot, runs)
    for name, frame in (("control_calibration", calibration), ("controls", controls), ("controls_daily", returns),
                        ("cash_and_rf", rate_sensitivity(snapshot, base, calibration))):
        frame.to_csv(output / f"{name}.csv", index=isinstance(frame.index, pd.DatetimeIndex), index_label="date")
    fills, daily, details = compare_execution(execution)
    fills.to_csv(output / "execution_summary.csv", index=False)
    daily.to_csv(output / "execution_daily.csv", index_label="date")
    for name, frame in details.items():
        frame.to_csv(output / f"{name}.csv", index=False)
    source_difference = snapshot.adjusted.pct_change().sub(execution.signals.adjusted.pct_change()).abs().max()
    source_difference.to_csv(output / "snapshot_max_daily_return_difference.csv", header=["max absolute difference"])
    (output / "manifest.json").write_text(json.dumps({
        "evaluation_start": str(start.date()), "history_end": V2_HISTORY_END,
        "source_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in (args.snapshot, args.execution)},
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Audit saved to {output.resolve()}")


if __name__ == "__main__":
    main()
