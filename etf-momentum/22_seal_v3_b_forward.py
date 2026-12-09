"""Seal the latest actual public close in B's independent local virtual ledger."""

import argparse
import json
from pathlib import Path

import pandas as pd

from etf_momentum.data_loader import latest_completed_session
from etf_momentum.execution_data import download_execution_snapshot
from etf_momentum.v3_b_forward import archive_record, seal_day, seal_name, verify_chain
from etf_momentum.v3_data import fetch_v3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("reports/generated/v3-b-forward"))
    parser.add_argument("--cache", type=Path, default=Path("data_cache/v3-b-forward"))
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--verify", action="store_true")
    action.add_argument("--prepared", action="store_true", help="Use today's public files and this run's acquisition receipt")
    args = parser.parse_args()
    if args.verify:
        print(json.dumps(verify_chain(args.root), indent=2))
        return
    now = pd.Timestamp.now(tz="UTC")
    session = latest_completed_session(now)
    target = seal_name(args.root, session)
    if target.exists():
        chain = verify_chain(args.root)
        print(json.dumps({"status": "already_observed", **chain[-1]}, indent=2))
        return
    date = str(session.date())
    cross = args.cache / f"cross_asset_{date}.csv"
    sector = args.cache / f"sector_{date}.csv"
    receipt = args.cache / f"download_{date}.json"
    if args.prepared:
        ready = json.loads(receipt.read_text(encoding="utf-8"))
        if ready["recorded_market_session"] != date:
            raise ValueError("Prepared snapshot does not belong to the latest observed session")
        received = pd.Timestamp(ready["acquired_at_utc"])
    else:
        fetch_v3(cross, date)
        download_execution_snapshot(sector, session)
        received = pd.Timestamp.now(tz="UTC")
        receipt.write_text(json.dumps({"recorded_market_session": date, "acquired_at_utc": received.isoformat()}),
                           encoding="utf-8")
    path, new = seal_day(args.root, cross, sector, observed=pd.Timestamp.now(tz="UTC"), received=received)
    print(json.dumps({"status": "new_observation" if new else "already_observed", **archive_record(path)}, indent=2))


if __name__ == "__main__":
    main()
