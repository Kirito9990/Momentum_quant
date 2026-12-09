"""Reproduce the public-market ETF references for the V5 research."""

import argparse
import hashlib
import json
from pathlib import Path

from etf_momentum.execution_data import read_execution_snapshot
from etf_momentum.v3_data import load_v3
from etf_momentum.v5_baselines import study


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sector-snapshot", type=Path, required=True)
    parser.add_argument("--cross-asset-snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("reports/generated/v5-reference"))
    args = parser.parse_args()
    sector = read_execution_snapshot(args.sector_snapshot)
    market = load_v3(args.cross_asset_snapshot).execution
    comparison, summaries, windows = study(sector, market)

    args.output.mkdir(parents=True, exist_ok=True)
    comparison.to_csv(args.output / "reference_metrics.csv", index=False)
    summaries.to_csv(args.output / "contest_reference_summary.csv", index=False)
    windows.to_csv(args.output / "contest_reference_windows.csv", index=False)
    metadata = {
        "preregistration": "545c3a1",
        "scope": "public_yahoo_frozen_etf_controls",
        "account_data_used": False,
        "equity_factor_results": "blocked_point_in_time_input",
        "public_snapshots_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                    for path in (args.sector_snapshot, args.cross_asset_snapshot)},
    }
    (args.output / "inputs.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(comparison)} reference metrics, {len(summaries)} window summaries and {len(windows)} paths.")


if __name__ == "__main__":
    main()
