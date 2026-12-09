"""Download public closes and seal today's independent virtual research archive."""

import argparse
from pathlib import Path

import pandas as pd

from etf_momentum.config import SECTOR_CACHE, V2_FORWARD_START
from etf_momentum.data_loader import load_prices
from etf_momentum.v2_forward_archive import PRICE_ARGS, archive_status, seal_archive, verify_journal, verify_package


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("reports/generated/v2-forward-sealed"))
    parser.add_argument("--cohort-start", default=V2_FORWARD_START,
                        help="Optional later US start for a separate journal after a missed or revised session")
    parser.add_argument("--verify", action="store_true", help="Read-only verification of the entire local archive chain")
    args = parser.parse_args()
    if args.verify:
        print(f"Verified {len(verify_journal(args.root))} sealed sessions")
        return
    now = pd.Timestamp.now(tz="UTC")
    session, target, _ = archive_status(args.root, now, args.cohort_start)
    if session < pd.Timestamp(args.cohort_start):
        print(f"Waiting for the first prospective close, US {args.cohort_start}")
        return
    if target.exists():
        verify_package(target)
        print(f"Already sealed: {target}")
        return
    snapshot_path = SECTOR_CACHE.with_name("sector_v2_forward_prices.csv")
    load_prices(snapshot_path, refresh=True, now=now, **PRICE_ARGS)
    path, created = seal_archive(args.root, snapshot_path, now=now, cohort=args.cohort_start)
    print(f"{'Sealed' if created else 'Already sealed'}: {path}")


if __name__ == "__main__":
    main()
