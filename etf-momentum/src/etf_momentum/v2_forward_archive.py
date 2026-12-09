"""Seal a single observed close in an append-only, local research journal."""

import hashlib
import json
import os
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pandas as pd

from .config import (
    SECTOR_COMPARISON_ETFS, SECTOR_DATA_START_DATE, V2_COSTS, V2_FORWARD_LEDGER_TOLERANCE,
    V2_FORWARD_PRICE_TOLERANCE, V2_FORWARD_START,
)
from .data_loader import latest_completed_session, read_cached_snapshot, trading_calendar
from .multi_strategy import after_quarter_end
from .strategy import market_sma
from .v2_experiment import run_historical
from .v2_outputs import export_ledgers


PRICE_ARGS = {"tickers": SECTOR_COMPARISON_ETFS, "start_date": SECTOR_DATA_START_DATE}
RULE_FILES = ("config.py", "data_loader.py", "strategy.py", "backtest_engine.py", "portfolio.py", "mean_reversion.py",
              "multi_strategy.py", "v2_experiment.py")


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def verify_package(path: Path) -> dict:
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        members = archive.namelist()
        if len(members) != len(set(members)) or set(members) != {*manifest["members"], "manifest.json"}:
            raise ValueError(f"Unexpected archive members in {path.name}")
        for name, checksum in manifest["members"].items():
            if digest(archive.read(name)) != checksum:
                raise ValueError(f"Archive member failed SHA-256 in {path.name}: {name}")
    if manifest["session"] != path.stem:
        raise ValueError(f"Archive date does not match its filename: {path.name}")
    return manifest


def verify_journal(root: Path) -> list[Path]:
    files = sorted(root.glob("????-??-??.zip"))
    previous = None
    start = files[0].stem if files else None
    for path in files:
        manifest = verify_package(path)
        if manifest["previous"] != previous or manifest["cohort_start"] != start:
            raise ValueError(f"Archive chain mismatch in {path.name}")
        previous = {"file": path.name, "sha256": digest(path.read_bytes())}
    if files:
        calendar = trading_calendar(pd.Timestamp(files[-1].stem), start)
        if [p.stem for p in files] != list(calendar[calendar <= pd.Timestamp(files[-1].stem)].strftime("%Y-%m-%d")):
            raise ValueError("Archive chain does not cover every expected session")
    return files


def archive_status(root: Path, now: pd.Timestamp, cohort: str | None = None) -> tuple[pd.Timestamp, Path, Path | None]:
    session = latest_completed_session(now)
    start = pd.Timestamp(cohort or V2_FORWARD_START)
    if start < pd.Timestamp(V2_FORWARD_START):
        raise ValueError(f"Cohort cannot start before {V2_FORWARD_START}")
    name = root / f"{session.date()}.zip"
    if session < start:
        return session, name, None
    calendar = trading_calendar(session, start.date().isoformat())
    if start not in calendar:
        raise ValueError("Cohort start must be a US trading session")
    expected = calendar[(calendar >= start) & (calendar < session)]
    prior = sorted(root.glob("????-??-??.zip"))
    if prior and prior[-1] == name:
        prior = prior[:-1]
    if [p.stem for p in prior] != list(expected.strftime("%Y-%m-%d")):
        raise ValueError("A prior session is missing or out of sequence; the journal will not backdate observations")
    return session, name, prior[-1] if prior else None


def check_prior_market(prior_market: pd.DataFrame, current_market: pd.DataFrame) -> None:
    current = current_market.loc[prior_market.index, prior_market.columns]
    origin = prior_market.div(prior_market.shift()).iloc[1:]
    replay = current.div(current.shift()).iloc[1:]
    if np.max(abs(origin.to_numpy() - replay.to_numpy())) > V2_FORWARD_PRICE_TOLERANCE:
        raise ValueError("Market history changed beyond the permitted precision; preserve prior archives for review")


def check_prior_ledger(previous: ZipFile, stage: Path, previous_session: str) -> None:
    """Allow immaterial marking precision while checking all prior decisions and balances."""
    try:
        for name in previous.namelist():
            if name.endswith(("-daily.csv", "-exposure.csv", "-sleeve.csv")):
                old = pd.read_csv(BytesIO(previous.read(name)), index_col="date")
                new = pd.read_csv(stage / name, index_col="date").loc[:previous_session]
                pd.testing.assert_frame_equal(old, new, rtol=0, atol=V2_FORWARD_LEDGER_TOLERANCE)
            elif name.endswith(("-orders.csv", "-risk.csv", "-monthly-targets.csv")):
                date_dtypes = {"signal_date": "string", "execution_date": "string"}
                old = pd.read_csv(BytesIO(previous.read(name)), dtype=date_dtypes)
                new = pd.read_csv(stage / name, dtype=date_dtypes)
                new = new[new.signal_date.le(previous_session)].reset_index(drop=True)
                if name.endswith("-orders.csv"):
                    # Yesterday's pending notional and fill date were deliberately unknown.
                    pending = old.execution_date.isna()
                    new.loc[pending, "execution_date"] = None
                    new.loc[pending, ["value", "fee"]] = 0.0
                pd.testing.assert_frame_equal(old, new, check_dtype=False, rtol=0, atol=V2_FORWARD_LEDGER_TOLERANCE)
            elif name.endswith("-portfolio-fills.csv"):
                old = pd.read_csv(BytesIO(previous.read(name)))
                new = pd.read_csv(stage / name)
                pd.testing.assert_frame_equal(old, new[new.date.le(previous_session)].reset_index(drop=True),
                                              rtol=0, atol=V2_FORWARD_LEDGER_TOLERANCE)
    except (AssertionError, KeyError, FileNotFoundError) as error:
        raise ValueError(f"Prior ledger or signal revision in {name}; the journal was not extended") from error


def seal_archive(root: Path, snapshot_path: Path, *, now: pd.Timestamp, cohort: str | None = None) -> tuple[Path, bool]:
    session, target, prior = archive_status(root, now, cohort)
    start = pd.Timestamp(cohort or V2_FORWARD_START).date().isoformat()
    if session < pd.Timestamp(start):
        raise ValueError(f"First possible observation is the US close of {start}")
    if target.exists():
        verify_package(target)
        return target, False
    root.mkdir(parents=True, exist_ok=True)
    source = {name: digest(Path(__file__).with_name(name).read_bytes().replace(b"\r\n", b"\n"))
              for name in RULE_FILES}
    with TemporaryDirectory(dir=root, prefix="seal-") as directory:
        stage = Path(directory)
        image = stage / "snapshot.csv"
        image.write_bytes(snapshot_path.read_bytes())
        snapshot = read_cached_snapshot(image, session, **PRICE_ARGS)
        prior_info = None
        if prior:
            old = verify_package(prior)
            if old["rule_files"] != source:
                raise ValueError("Research code changed after the journal began")
            prior_info = {"file": prior.name, "sha256": digest(prior.read_bytes())}
            with ZipFile(prior) as archive:
                prior_prices = pd.read_csv(BytesIO(archive.read("snapshot.csv")), index_col="date", parse_dates=True)
            check_prior_market(prior_prices.loc[:, list(SECTOR_COMPARISON_ETFS)], snapshot.adjusted)
        dates = snapshot.adjusted.loc[start:].index
        next_session = snapshot.calendar[snapshot.calendar > session][0]
        signals = {"session": str(session.date()), "next_session": str(next_session.date()),
                   "quarterly_reset_next_session": next_session in after_quarter_end(snapshot.calendar),
                   "spy_adjusted": snapshot.adjusted.at[session, "SPY"], "spy_sma200": market_sma(snapshot.adjusted).at[session],
                   "by_cost_bps": {}}
        for cost in V2_COSTS:
            run = run_historical(snapshot, dates[0], cost)
            bps = str(round(cost * 10_000))
            ledger_dir = stage / f"ledger-{bps}bps"
            ledger_dir.mkdir()
            export_ledgers(run, ledger_dir)
            pending = {name: book.orders.loc[book.orders.execution_date.isna(), ["symbol", "side", "reason"]]
                       .to_dict("records") for name, book in run.reversion.items()}
            for name, momentum in (("Momentum", run.momentum), ("Momentum no_daily_macro", run.no_macro)):
                stopped = momentum.risk_events.loc[momentum.risk_events.signal_date.eq(session), "symbol"].tolist()
                pending[name] = {"risk_exits_to_SHY": stopped,
                                 "monthly_targets": momentum.targets.loc[session].to_dict()
                                 if session in momentum.targets.index and not stopped else {}}
            signals["by_cost_bps"][bps] = pending
        if prior:
            with ZipFile(prior) as archive:
                check_prior_ledger(archive, stage, prior.stem)
        (stage / "signals.json").write_text(json.dumps(signals, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        files = sorted(path for path in stage.rglob("*") if path.is_file())
        manifest = {"session": target.stem, "cohort_start": start, "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
                    "previous": prior_info, "rule_files": source,
                    "members": {path.relative_to(stage).as_posix(): digest(path.read_bytes()) for path in files}}
        pending_zip = stage / "pending.zip"
        with ZipFile(pending_zip, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for path in files:
                archive.write(path, path.relative_to(stage).as_posix())
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        try:
            if os.name == "nt":
                # Windows rename within this volume fails when the destination exists.
                os.rename(pending_zip, target)
            else:
                os.link(pending_zip, target)
        except FileExistsError:
            verify_package(target)
            return target, False
    return target, True
