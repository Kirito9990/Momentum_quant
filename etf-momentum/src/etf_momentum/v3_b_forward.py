"""Local, append-only virtual journal for B and three fixed comparison books."""

import json
import os
from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd

from .backtest_engine import run_backtest
from .config import FROZEN_SECTOR_CONFIG
from .data_loader import latest_completed_session, trading_calendar
from .execution_data import read_execution_snapshot
from .strategy import compute_signals
from .v2_forward_archive import check_prior_market, digest, verify_package
from .v3_config import B, CANDIDATES, COSTS, END, TICKERS
from .v3_data import load_v3
from .v3_execution import fractional
from .v3_momentum import build_signals, prepare
from .v3_study import NO_MACRO, V1

FORWARD_MODELS = (V1, NO_MACRO, B.name, "SPY_SHY")
RULE_FILES = (
    "config.py", "data_loader.py", "execution_data.py", "strategy.py", "portfolio.py", "backtest_engine.py",
    "v3_config.py", "v3_data.py", "v3_risk.py", "v3_momentum.py", "v3_execution.py",
)
PRECISION = 2e-5


def seal_name(root: Path, session: pd.Timestamp) -> Path:
    return root / f"{session.date()}.zip"


def files_in(root: Path) -> list[Path]:
    return sorted(root.glob("????-??-??.zip"))


def archive_record(path: Path) -> dict:
    return {"file": path.name, "sha256": digest(path.read_bytes())}


def verify_chain(root: Path, *, mode: str = "live") -> list[dict]:
    files = files_in(root)
    if not files:
        return []
    sessions = [path.stem for path in files]
    calendar = trading_calendar(pd.Timestamp(sessions[-1]), sessions[0])
    expected = calendar[calendar <= pd.Timestamp(sessions[-1])].strftime("%Y-%m-%d").tolist()
    if sessions != expected:
        raise ValueError("Gap or out-of-order session in independent B journal")
    chain, previous, origin = [], None, None
    for path in files:
        index = verify_package(path)
        identity = {name: index[name] for name in ("cohort_session", "first_observed_at_utc", "first_execution_session",
                                                   "rule_files", "mode")}
        origin = identity if origin is None else origin
        if (index["previous"] != previous or identity != origin or index["mode"] != mode
                or index["cohort_session"] != sessions[0]):
            raise ValueError(f"B archive identity or SHA-256 link changed: {path.name}")
        previous = archive_record(path)
        chain.append({**previous, "session": index["session"], "first_observed_at_utc": index["first_observed_at_utc"],
                      "recorded_at_utc": index["recorded_at_utc"], "first_execution_session": index["first_execution_session"],
                      "phase": index["phase"]})
    return chain


def prior_for(root: Path, session: pd.Timestamp, calendar: pd.DatetimeIndex) -> Path | None:
    paths = files_in(root)
    if not paths:
        return None
    prior = paths[-1]
    if prior.stem == str(session.date()):
        return prior
    expected = calendar[calendar < session][-1]
    if prior.stem != str(expected.date()):
        raise ValueError("Prior observed close missing. Preserve the existing cohort and use a separate new root after review")
    return prior


def check_market_prefix(archive: ZipFile, current_cross, current_sector) -> None:
    frames = {"cross_asset.csv": current_cross, "sector.csv": current_sector}
    for filename, current in frames.items():
        raw = pd.read_csv(BytesIO(archive.read(filename)), header=[0, 1], index_col=0, parse_dates=True)
        prices = raw["Adj Close"].loc[current.index[0]:, current.columns]
        check_prior_market(prices, current)


def verify_ledger_prefix(archive: ZipFile, folder: Path, date: str) -> None:
    for name in archive.namelist():
        if not name.startswith("ledger/"):
            continue
        old = pd.read_csv(BytesIO(archive.read(name)), index_col="date")
        new = pd.read_csv(folder / name, index_col="date").loc[:date]
        try:
            pd.testing.assert_frame_equal(old, new, check_dtype=False, rtol=0, atol=PRECISION)
        except AssertionError as error:
            raise ValueError(f"Previously sealed virtual positions or returns changed in {name}") from error


def verify_prior_signals(previous: dict, replay: dict) -> None:
    for name in FORWARD_MODELS:
        old, new = previous[name], replay[name]
        a, b = old["virtual_target_weights"], new["virtual_target_weights"]
        if (sorted(old["risk_exit_symbols_to_SHY"]) != sorted(new["risk_exit_symbols_to_SHY"])
                or old["seed"] != new["seed"] or set(a) != set(b)
                or any(abs(a[ticker] - b[ticker]) > PRECISION for ticker in a)):
            raise ValueError(f"Previously sealed decision changed in {name}")


def signal_prefix(execution, end: pd.Timestamp):
    return replace(execution, signals=replace(execution.signals, adjusted=execution.signals.adjusted.loc[:end]))


def build_books(cross, sector, date: pd.Timestamp, first_fill: pd.Timestamp, folder: Path) -> dict:
    inputs = prepare(cross.signals.adjusted, cross.signals.calendar)
    first = date < first_fill
    asof = {}
    ledger = folder / "ledger"
    ledger.mkdir()
    calendar = inputs.calendar
    for name in FORWARD_MODELS:
        risk = []
        if name in (V1, NO_MACRO):
            config = replace(FROZEN_SECTOR_CONFIG, daily_macro_stop=name == V1)
            targets = compute_signals(sector.signals.adjusted, sector.signals.calendar, config).targets
            holdings = targets.columns
            if not first:
                model = run_backtest(sector.signals, config, start_date=first_fill, targets=targets)
                nav = model.equity["Strategy"]
                values = model.position_values.div(nav, axis=0)
                results = pd.DataFrame({"NAV": nav, "cash_weight": model.cash / nav, "net_return": model.returns["Strategy"],
                                        "external_turnover": model.turnover["Strategy"], "fee": model.fees})
                risk = model.risk_events.loc[model.risk_events.signal_date.eq(date), "symbol"].tolist()
        else:
            rule = B if name == B.name else next(candidate for candidate in CANDIDATES if candidate.name == name)
            targets = build_signals(inputs, rule).targets
            holdings = TICKERS
            if not first:
                model = fractional(inputs.prices, calendar, targets, first_fill, COSTS[0])
                values = model.weights
                results = model.daily.rename(columns={"equity": "NAV", "return": "net_return",
                                                      "turnover": "external_turnover", "fees": "fee"})
        if first:
            index = pd.DatetimeIndex([date])
            results = pd.DataFrame({"NAV": 1., "cash_weight": 1., "net_return": 0., "external_turnover": 0., "fee": 0.},
                                   index=index)
            values = pd.DataFrame(0., index=index, columns=holdings)
        else:
            # Keep the actual first observation and then the observed virtual execution sessions.
            origin = calendar[calendar < first_fill][-1]
            results = pd.concat([pd.DataFrame({"NAV": 1., "cash_weight": 1., "net_return": 0., "external_turnover": 0.,
                                              "fee": 0.}, index=[origin]), results])
            values = pd.concat([pd.DataFrame(0., index=[origin], columns=holdings), values])
        daily = results.join(values.add_prefix("weight_"))
        daily.to_csv(ledger / f"{name}-daily.csv", index_label="date")
        target = (targets.loc[:date].iloc[-1] if first else targets.loc[date]
                  if date in targets.index and not risk else pd.Series(dtype=float))
        asof[name] = {"NAV": float(daily.loc[date, "NAV"]), "cash_weight": float(daily.loc[date, "cash_weight"]),
                      "virtual_target_weights": {k: v for k, v in target.items() if v > 0},
                      "risk_exit_symbols_to_SHY": risk, "seed": first}
    return asof


def seal_day(root: Path, cross_path: Path, sector_path: Path, *, observed: pd.Timestamp,
             received: pd.Timestamp, mode: str = "live") -> tuple[Path, bool]:
    if mode not in ("live", "historical_rehearsal"):
        raise ValueError("Invalid archive mode")
    session = latest_completed_session(observed)
    if mode == "live" and (session <= pd.Timestamp(END) or received > observed
                           or latest_completed_session(received) != session
                           or observed - received > pd.Timedelta(days=1)):
        raise ValueError("Live observation must use freshly acquired public data for the latest completed session")
    target = seal_name(root, session)
    if target.exists():
        existing = verify_package(target)
        if existing["mode"] != mode:
            raise ValueError("Rehearsal and live journals must have separate roots")
        return target, False
    source = {name: digest(Path(__file__).with_name(name).read_bytes().replace(b"\r\n", b"\n")) for name in RULE_FILES}
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix="v3-b-seal-") as temporary:
        stage = Path(temporary)
        (stage / "cross_asset.csv").write_bytes(cross_path.read_bytes())
        (stage / "sector.csv").write_bytes(sector_path.read_bytes())
        public_cross = load_v3(stage / "cross_asset.csv", str(session.date())).execution
        public_sector = read_execution_snapshot(stage / "sector.csv")
        if public_sector.closes.index[-1] != session:
            raise ValueError("Both public snapshots must close on the same observed session")
        calendar = public_cross.signals.calendar
        prior = prior_for(root, session, calendar)
        if prior == target:
            verify_package(target)
            return target, False
        cohort, first_observed = session, observed.isoformat()
        first_fill = calendar[calendar > session][0]
        if prior:
            previous = verify_package(prior)
            if previous["mode"] != mode or previous["rule_files"] != source:
                raise ValueError("Journal mode or frozen strategy source changed")
            cohort = pd.Timestamp(previous["cohort_session"])
            first_fill = pd.Timestamp(previous["first_execution_session"])
            first_observed = previous["first_observed_at_utc"]
            end = pd.Timestamp(prior.stem)
            with ZipFile(prior) as archive, TemporaryDirectory(dir=stage, prefix="prior-signals-") as check:
                check_market_prefix(archive, public_cross.signals.adjusted, public_sector.signals.adjusted)
                previous_signals = json.loads(archive.read("signals.json"))["models"]
                replay = build_books(signal_prefix(public_cross, end), signal_prefix(public_sector, end),
                                     end, first_fill, Path(check))
                verify_prior_signals(previous_signals, replay)
        signals = build_books(public_cross, public_sector, session, first_fill, stage)
        if prior:
            with ZipFile(prior) as archive:
                verify_ledger_prefix(archive, stage, prior.stem)
        next_session = calendar[calendar > session][0]
        phase = "observed_cash_awaiting_first_execution" if session < first_fill else "daily_virtual_ledger"
        (stage / "signals.json").write_text(json.dumps({"models": signals, "next_close": str(next_session.date()),
                                                       "phase": phase}, indent=2, allow_nan=False), encoding="utf-8")
        files = sorted(p for p in stage.rglob("*") if p.is_file())
        manifest = {"session": target.stem, "mode": mode, "phase": phase, "cohort_session": str(cohort.date()),
                    "first_execution_session": str(first_fill.date()), "first_observed_at_utc": first_observed,
                    "recorded_at_utc": observed.isoformat(), "public_snapshots_received_at_utc": received.isoformat(),
                    "published_at_utc": datetime.now(timezone.utc).isoformat(), "one_way_cost": COSTS[0],
                    "rule_files": source, "previous": archive_record(prior) if prior else None,
                    "members": {p.relative_to(stage).as_posix(): digest(p.read_bytes()) for p in files}}
        pending = stage / "pending.zip"
        with ZipFile(pending, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for p in files:
                archive.write(p, p.relative_to(stage).as_posix())
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        try:
            if os.name == "nt":
                os.rename(pending, target)
            else:
                os.link(pending, target)
        except FileExistsError:
            verify_package(target)
            return target, False
    return target, True
