"""Run the offline V2 multi-strategy experiment and export local evidence."""

import argparse
import hashlib
import json
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path

import pandas as pd

from etf_momentum.config import (
    FROZEN_SECTOR_CONFIG, REVERSION_CANDIDATES, SECTOR_CACHE, SECTOR_COMPARISON_ETFS, SECTOR_DATA_START_DATE,
    V2_ALLOCATIONS, V2_BOOTSTRAP, V2_CORRELATION_WINDOW, V2_COSTS, V2_FORWARD_START, V2_HISTORY_END, V2_OOS_START,
    V2_SHARPE_WINDOW, V2_WALK_MIN_TRADES, V2_WALK_START,
)
from etf_momentum.data_loader import load_prices, read_cached_snapshot
from etf_momentum.v2_experiment import common_start, run_historical, summarize
from etf_momentum.v2_plots import save_figures


def export_ledgers(run, output: Path) -> None:
    for name, book in run.books.items():
        stem = name.replace("/", "-").replace(" ", "_")
        book.daily.to_csv(output / f"{stem}-daily.csv", index_label="date")
        book.exposures.to_csv(output / f"{stem}-exposure.csv", index_label="date")
        run.episodes[name].to_csv(output / f"{stem}-episodes.csv", index=False)
        if not book.executions.empty:
            book.executions.to_csv(output / f"{stem}-portfolio-fills.csv", index=False)
        for sleeve, history in book.sleeves.items():
            sleeve_stem = sleeve.replace("/", "-").replace(" ", "_")
            history.to_csv(output / f"{stem}-{sleeve_stem}-sleeve.csv", index_label="date")
    for name, book in run.reversion.items():
        book.orders.to_csv(output / f"{name}-orders.csv", index=False)
    run.momentum.risk_events.to_csv(output / "momentum-risk.csv", index=False)
    run.no_macro.risk_events.to_csv(output / "momentum-no-daily-macro-risk.csv", index=False)
    run.momentum.schedule.join(run.momentum.targets).to_csv(output / "momentum-monthly-targets.csv")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--snapshot", type=Path, help="Validated, complete V1 sector price CSV")
    source.add_argument("--refresh", action="store_true", help="Download a separate V2 Yahoo snapshot")
    parser.add_argument("--output", type=Path, default=Path("reports/generated/v2"))
    parser.add_argument("--forward-start", help="Independent from-cash replay on or after this US date")
    args = parser.parse_args()
    path = args.snapshot or SECTOR_CACHE.with_name("sector_v2_prices.csv")
    kwargs = {"tickers": SECTOR_COMPARISON_ETFS, "start_date": SECTOR_DATA_START_DATE}
    snapshot = load_prices(path, refresh=True, **kwargs) if args.refresh else read_cached_snapshot(path, **kwargs)
    if args.forward_start:
        bound = pd.Timestamp(args.forward_start)
        if bound < pd.Timestamp(V2_FORWARD_START):
            parser.error(f"Prospective replay must start on/after {V2_FORWARD_START} (US date)")
        available = snapshot.adjusted.index[snapshot.adjusted.index >= bound]
        if available.empty:
            parser.error("Snapshot has no session on or after the prospective start")
        start = available[0]
    else:
        if pd.Timestamp(V2_HISTORY_END) not in snapshot.adjusted.index:
            parser.error("Snapshot does not include the preregistered historical cutoff")
        snapshot = replace(snapshot, adjusted=snapshot.adjusted.loc[:V2_HISTORY_END])
        start = common_start(snapshot)
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = {
        "mode": "prospective" if args.forward_start else "historical",
        "requested_forward_start": args.forward_start,
        "snapshot": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "snapshot_start": str(snapshot.adjusted.index[0].date()), "test_start": str(start.date()),
        "end": str(snapshot.adjusted.index[-1].date()), "oos_start": V2_OOS_START,
        "momentum": asdict(FROZEN_SECTOR_CONFIG), "reversion": [asdict(rule) for rule in REVERSION_CANDIDATES],
        "momentum_allocations": V2_ALLOCATIONS, "costs_bps": [round(cost * 10_000) for cost in V2_COSTS],
        "walk_start": V2_WALK_START, "walk_min_trades": V2_WALK_MIN_TRADES, "bootstrap": V2_BOOTSTRAP,
        "rolling_windows": {"correlation": V2_CORRELATION_WINDOW, "sharpe": V2_SHARPE_WINDOW},
        "software": {name: version(name) for name in ("numpy", "pandas", "matplotlib", "exchange-calendars", "yfinance")},
    }
    runs = {cost: run_historical(snapshot, start, cost) for cost in V2_COSTS}
    if args.forward_start:
        from etf_momentum.multi_strategy_metrics import evaluate

        table = pd.DataFrame([
            {"cost_bps": round(cost * 10_000), "strategy": name, **evaluate(book.daily, run.episodes[name])}
            for cost, run in runs.items() for name, book in run.books.items()
        ])
        table.to_csv(args.output / "forward_metrics.csv", index=False)
    else:
        tables = summarize(runs, snapshot)
        for name, frame in tables.items():
            frame.to_csv(args.output / f"{name}.csv", index=isinstance(frame.index, pd.DatetimeIndex),
                         index_label="date")
        save_figures(tables, args.output)
    for cost, run in runs.items():
        folder = args.output / f"ledger-{round(cost * 10000)}bps"
        folder.mkdir(exist_ok=True)
        export_ledgers(run, folder)
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"V2 {manifest['mode']} {manifest['test_start']} to {manifest['end']}. Results: {args.output.resolve()}")


if __name__ == "__main__":
    main()
