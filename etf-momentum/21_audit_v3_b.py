"""Reproduce the V3-B lead audit using the same frozen public price snapshots."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from etf_momentum.execution_data import read_execution_snapshot
from etf_momentum.v3_b_audit import study_b
from etf_momentum.v3_config import END
from etf_momentum.v3_data import load_v3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=Path("data_cache/v3/public_raw_2026-11-30.csv"))
    parser.add_argument("--execution-v1", type=Path, default=Path("data_cache/sector_execution_2026-11-30_4e34e1e052d4.csv"))
    parser.add_argument("--output", type=Path, default=Path("reports/generated/v3-b-audit"))
    args = parser.parse_args()
    cross = load_v3(args.snapshot).execution
    sector = read_execution_snapshot(args.execution_v1)
    if sector.closes.index[-1] != pd.Timestamp(END):
        parser.error("Sector historical cutoff must equal the frozen V3 cutoff")
    args.output.mkdir(parents=True, exist_ok=True)
    study_b(cross, sector, args.output)
    args.output.joinpath("inputs.json").write_text(json.dumps({
        "frozen_model_commit": "59f5ae5", "historical_cutoff": END,
        "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (args.snapshot, args.execution_v1)},
    }, indent=2) + "\n", encoding="utf-8")
    print(f"V3-B audit saved in {args.output.resolve()}")


if __name__ == "__main__":
    main()
