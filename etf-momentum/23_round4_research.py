"""Run the registered competition scenarios or the fixed ETF-only neutral concept."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from etf_momentum.execution_data import read_execution_snapshot
from etf_momentum.round4_competition import competition_study
from etf_momentum.round4_neutral import evaluate_neutral
from etf_momentum.v3_config import B, COMMON
from etf_momentum.v3_data import load_v3
from etf_momentum.v3_execution import fractional
from etf_momentum.v3_momentum import build_signals, prepare
from etf_momentum.v3_study import v1_book


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--historical-v3", type=Path, default=Path("data_cache/v3/public_raw_2026-11-30.csv"))
    common.add_argument("--historical-sector", type=Path, default=Path("data_cache/sector_execution_2026-11-30_4e34e1e052d4.csv"))
    workflows = parser.add_subparsers(dest="task", required=True)
    comp = workflows.add_parser("competition", parents=[common])
    input_group = comp.add_mutually_exclusive_group(required=True)
    input_group.add_argument("--demo", action="store_true", help="Use a fully synthetic contest book")
    input_group.add_argument("--manual", type=Path, help="Local directory containing daily.csv and snapshot.json")
    comp.add_argument("--current-v3", type=Path, default=Path("data_cache/round4/cross_asset_2026-12-08.csv"))
    comp.add_argument("--current-sector", type=Path, default=Path("data_cache/round4/sector_2026-12-08.csv"))
    comp.add_argument("--output", type=Path, default=Path("reports/generated/round4-competition"))
    etf = workflows.add_parser("etf-concept", parents=[common])
    etf.add_argument("--output", type=Path, default=Path("reports/generated/round4-etf-concept"))
    args = parser.parse_args()
    history = load_v3(args.historical_v3).execution
    sector = read_execution_snapshot(args.historical_sector)
    if not sector.closes.index[-1] == history.closes.index[-1]:
        parser.error("Frozen historical sources must end on the same US close")
    args.output.mkdir(parents=True, exist_ok=True)
    public_paths = [args.historical_v3, args.historical_sector]
    if args.task == "competition":
        current_sector = read_execution_snapshot(args.current_sector)
        asof = str(current_sector.closes.index[-1].date())
        current = load_v3(args.current_v3, asof).execution
        competition_study(history, sector, current, current_sector, args.manual, args.output)
        public_paths.extend((args.current_v3, args.current_sector))
    else:
        model = prepare(history.signals.adjusted, history.signals.calendar)
        b = fractional(model.prices, model.calendar, build_signals(model, B).targets, pd.Timestamp(COMMON), .0005)
        v1 = v1_book(sector, pd.Timestamp(COMMON), .0005)
        spy = sector.signals.adjusted.SPY.pct_change().loc[COMMON:]
        if not b.daily.index.equals(v1.daily.index) or not spy.index.equals(v1.daily.index):
            raise ValueError("Both benchmarks and SPY must share identical US dates")
        reference = pd.DataFrame({"V1": v1.daily["return"], "V3_B": b.daily["return"], "SPY": spy})
        evaluate_neutral(sector.signals.adjusted, sector.signals.calendar, reference, args.output)
    (args.output / "public_inputs.json").write_text(json.dumps({
        "study": args.task, "model_baseline": "3251233", "preregistration": "ba82ade",
        "public_SHA256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in public_paths},
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Research output saved to {args.output.resolve()}")


if __name__ == "__main__":
    main()
