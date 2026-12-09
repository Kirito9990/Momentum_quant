"""Produce the pre-registered factor ETF study from frozen Yahoo snapshots."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from etf_momentum.factor_etf import load_prices, study


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", required=True, type=Path)
    parser.add_argument("--frozen-references", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("reports/generated/v5b"))
    args = parser.parse_args()
    prices, volume_ok, quality = load_prices(args.prices)
    keys = ("V1", "V1_no_daily_macro", "B_dual")
    paths = {name: args.frozen_references / (name + "-daily.csv") for name in keys}
    refs = {k: pd.read_csv(v, index_col=0, parse_dates=True, float_precision="round_trip")["return"]
            for k,v in paths.items()}
    archive = pd.DataFrame(refs)
    if any(not values.index.equals(archive.index) for values in refs.values()):
        raise ValueError("All frozen return references require the same dates")
    tables = study(prices, archive, volume_ok)
    args.output.mkdir(parents=True, exist_ok=True)
    for key, frame in {**tables,"data_quality":quality}.items():
        frame.to_csv(args.output/(key+".csv"), index=False)
    (args.output/"manifest.json").write_text(json.dumps({
        "protocol_commit":"675338c", "data_source":"Yahoo Finance market total return",
        "correlations_reference_cost_bps":5, "reference_books_replayed":False,
        "account_used":False, "public_sha256":{p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                                                 for p in [args.prices,*paths.values()]},
    },indent=2)+"\n",encoding="utf-8")
    print("Completed",len(tables["metrics"]),"metrics,",len(tables["contest_windows"]),"windows.")


if __name__ == "__main__":
    main()
