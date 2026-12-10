"""Build bounded Index One previews and summarize local aggregate research evidence."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from etf_momentum.v5_factor_screen import BLOCKS, block_mean_interval, holm

FIRST = "2024-01"
LAST = "2025-12"
MIC = ["XNYS", "XNAS"]
FACTORS = ("price_momentum", "low_volatility", "short_reversal", "volume_change")
HERE = Path(__file__).resolve().parent
SOURCES = HERE / "src" / "etf_momentum"


def op(id, operation, parameters, *deps):
    row = {"id": id, "operation": operation, "parameters": parameters}
    if deps:
        row["input"] = [{"$ref": name} for name in deps]
    return row


def ref(path):
    return {"$ref": path}


def get_windows(periods):
    cal = xcals.get_calendar("XNYS", start="2023-01-01", end="2027-03-01")
    days = cal.sessions
    def decision(period):
        return days[days <= period.end_time.normalize()][-1]

    for period in periods:
        signal = decision(period)
        entry = days[days > signal][0]
        exit_ = days[days > decision(period + 1)][0]
        yield {
            "signal": str(signal.date()), "entry": str(entry.date()), "exit_day": str(exit_.date()),
            "past_sessions": days[days <= signal][-127:].strftime("%Y-%m-%d").tolist(),
            "holding_sessions": days[(days >= entry) & (days <= exit_)].strftime("%Y-%m-%d").tolist(),
        }


def snapshot(day):
    cal = xcals.get_calendar("XNYS", start="2023-01-01", end="2027-03-01")
    date = pd.Timestamp(day)
    if date not in cal.sessions:
        raise ValueError("Snapshot day must be a trading session")
    return {"signal": day, "past_sessions": cal.sessions[cal.sessions <= date][-127:].strftime("%Y-%m-%d").tolist()}


def workflow(window):
    signal = window["signal"]
    cutoff = window.get("exit_day", signal)
    select = (SOURCES / "v5a_sample_select.py").read_text(encoding="utf-8").replace(
        'operation["parameters"]["audit_date"]', repr(signal)
    )
    compute = (SOURCES / "v5a_sample_compute.py").read_text(encoding="utf-8").replace(
        'operation["parameters"]["study"]', repr(window)
    )
    steps = [
        op("registry", "core_securities_reference", {"filters": [
            {"field": "mic", "operator": "in", "value": MIC},
            {"field": "exchange_country", "operator": "eq", "value": "US"},
            {"field": "domicile_country", "operator": "eq", "value": "US"},
            {"field": "security_type", "operator": "eq", "value": "Common Stock"},
        ], "is_active": False, "is_listed": False, "drop_duplicates": False,
           "attributes": ["id", "listed_at", "delisted_at", "figi_share_class", "cik", "lei", "symbol"]}),
        op("cap", "i1_core_quote", {"data": ref("registry.output#id"), "date": signal,
                                   "attributes": ["id", "date", "marketCap"]}, "registry"),
        op("shortlist", "code", {"code": select}, "registry", "cap"),
        op("history", "i1_core_eod", {"filters": [
            {"field": "id", "operator": "in", "value": ref("shortlist.output#id")},
            {"field": "date", "operator": "gte", "value": window["past_sessions"][0]},
            {"field": "date", "operator": "lte", "value": cutoff},
        ], "attributes": ["id", "date", "close", "adjClose", "volume"]}, "shortlist"),
    ]
    deps = ["shortlist", "history"]
    if "entry" in window:
        steps.append(op("events", "i1_core_events", {
            "data": ref("shortlist.output#id"), "start": signal, "end": cutoff,
        }, "shortlist"))
        deps.append("events")
    steps.append(op("research", "code", {"code": compute}, *deps))
    for section in ("audit", "groups", "factors") if "entry" in window else ("audit",):
        steps.append(op(section, "filter", {"data": ref("research.output"), "filters": [
            {"field": "section", "operator": "eq", "value": section},
        ]}, "research"))
    return {"tool": "run_workflow", "label": "probe_" + signal,
            "args": {"operations": json.dumps(steps), "time": cutoff}}


def summaries(directory, output):
    audits, groups, factors = [], [], []
    for path in sorted(directory.glob("probe_*.summary.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        day = result["signal"]
        sections = result["sections"]
        if set(sections) != {"audit", "groups", "factors"}:
            continue
        raw_audit = {row["key"]: json.loads(row["payload"]) for row in sections["audit"]}
        audits.append({"signal": day, **raw_audit["universe"], **raw_audit["counts"],
                       **raw_audit["exposures"], "snapshot_sha256": raw_audit["snapshot"]["sha256"],
                       "reasons_json": json.dumps(raw_audit["reasons"], sort_keys=True),
                       "cas_json": json.dumps(raw_audit["cas"], sort_keys=True)})
        for item in sections["factors"]:
            factors.append({"signal": day, "factor": item["key"], **json.loads(item["payload"])})
        for item in sections["groups"]:
            factor, group = item["key"].split("|")
            groups.append({"signal": day, "factor": factor, "quintile": int(group), **json.loads(item["payload"])})
    factor_frame = pd.DataFrame(factors)
    if factor_frame.empty:
        raise ValueError("No complete research previews to summarize")
    expected = pd.period_range(FIRST, LAST, freq="M")
    summary, year = [], []
    for name, rows in factor_frame.groupby("factor"):
        periods = pd.PeriodIndex(rows.signal, freq="M")
        ic = pd.Series(pd.to_numeric(rows.rank_ic).to_numpy(), index=periods).reindex(expected)
        kept = ic.dropna()
        sd = kept.std(ddof=1)
        out = {"factor": name, "months": len(kept), "mean_rank_ic": kept.mean(),
               "icir": kept.mean() / sd if sd and np.isfinite(sd) else np.nan,
               "positive_ic_fraction": kept.gt(0).mean(),
               "issuer_equal_mean_rank_ic": pd.to_numeric(rows.issuer_equal_rank_ic).mean()}
        for block in BLOCKS:
            a, b, p = block_mean_interval(ic.to_numpy(), block)
            out.update({f"lower_{block}m": a, f"upper_{block}m": b, f"p_{block}m": p})
        summary.append(out)
        for y, part in kept.groupby(kept.index.year):
            year.append({"year": y, "factor": name, "months": len(part),
                         "mean_rank_ic": part.mean(), "positive_ic_fraction": part.gt(0).mean()})
    statistics = pd.DataFrame(summary)
    statistics["holm_primary_p"] = holm(statistics["p_3m"].dropna())
    quintiles = pd.DataFrame(groups)
    quintile_summary = quintiles.groupby(["factor", "quintile"], as_index=False).agg(
        eligible=("eligible", "sum"), verified=("verified", "sum"), missing=("missing", "sum"),
        mean_monthly_complete_case=("complete_case", "mean"),
        mean_monthly_issuer_equal=("issuer_equal", "mean"),
        mean_monthly_long_loss_stress=("long_loss_stress", "mean"),
        mean_dollar_liquidity=("mean_liquidity", "mean"),
    )
    quintile_summary["missing_rate"] = quintile_summary.missing / quintile_summary.eligible
    output.mkdir(parents=True, exist_ok=True)
    for stem, table in (
        ("audit", pd.DataFrame(audits)), ("monthly_ic", factor_frame), ("quintile_monthly", pd.DataFrame(groups)),
        ("factor_statistics", statistics), ("yearly_ic", pd.DataFrame(year)),
        ("quintile_summary", quintile_summary),
    ):
        table.to_csv(output / (stem + ".csv"), index=False, float_format="%.10g")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="mode", required=True)
    build = cmd.add_parser("build")
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--part", type=int, choices=range(4), default=0)
    build.add_argument("--day")
    total = cmd.add_parser("summarize")
    total.add_argument("--input", type=Path, required=True)
    total.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "build":
        periods = pd.period_range(FIRST, LAST, freq="M")
        windows = [snapshot(args.day)] if args.day else list(get_windows(periods[args.part::4]))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps([workflow(window) for window in windows]), encoding="utf-8")
    else:
        summaries(args.input, args.output)


if __name__ == "__main__":
    main()
