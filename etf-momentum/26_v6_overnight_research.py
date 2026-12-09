"""Run the preregistered V6 daily study on complete Yahoo snapshots."""

import argparse
import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd

from etf_momentum.data_loader import trading_calendar
from etf_momentum.intraday_overnight import (
    COSTS, END, REQUIRED, START, SYMBOLS, WINDOWS, break_even_bps,
    complete_common_history, decompose, gap_summary, holm, metrics,
    overnight_net, paired_inference, prediction_panel,
)

BENCHMARKS = {"V1": "V1", "V1_no_daily_macro": "V1_no_daily_macro", "V3-B": "B_dual"}


def refresh_yahoo(cache):
    import yfinance as yf

    cache.mkdir(parents=True, exist_ok=True)
    yf.set_tz_cache_location(str(cache / "ticker-cache"))
    data = yf.download(
        list(SYMBOLS), start=START, end="2026-12-01", actions=True,
        auto_adjust=False, repair=False, ignore_tz=True, keepna=True, threads=False,
        progress=False, group_by="ticker", timeout=30,
    )
    frames = {
        symbol: data[symbol].dropna(how="all").loc[:, list(REQUIRED)].rename_axis("date")
        for symbol in SYMBOLS
    }
    complete_common_history(frames, expected_sessions())
    for symbol, frame in frames.items():
        staged = cache / f"{symbol}.pending"
        frame.to_csv(staged)
        staged.replace(cache / f"{symbol}.csv")


def expected_sessions():
    sessions = trading_calendar(pd.Timestamp(END), start_date=START)
    return sessions[sessions <= pd.Timestamp(END)]


def output_frame(output, name, rows):
    pd.DataFrame(rows).to_csv(output / f"{name}.csv", index=False, float_format="%.10g")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evaluate(symbol, window, frame, results):
    info = {"symbol": symbol, "window": window}
    for label in ("A", "B", "C"):
        results["metrics"].append(info | {"candidate": label, "fee_bps": 0} | metrics(frame[label]))
    for label, chosen in (("D", frame["eligible"]), ("B_cost_control", pd.Series(True, index=frame.index))):
        for fee in COSTS:
            net = overnight_net(frame, fee, chosen)
            results["metrics"].append(
                info | {"candidate": label, "fee_bps": fee} | metrics(net, chosen.to_numpy())
            )
        results["break_even"].append(
            info | {"candidate": label, "break_even_one_way_bps": break_even_bps(frame, chosen)}
        )
    panel = prediction_panel(frame)
    for response in ("same_day", "next_day"):
        results["gap_diagnostics"].append(info | {"response": response} | gap_summary(panel, response))

    total = frame["A"].to_numpy()
    components = frame[["gap", "overnight_distribution", "intraday_close_base"]]
    for component in components:
        values = components[component].to_numpy()
        results["attribution"].append(info | {
            "component": component, "annualized_mean": values.mean() * 252,
            "variance_share": np.cov(values, total)[0, 1] / total.var(ddof=1),
        })
    if window == "holdout":
        for block in (5, 20, 60):
            for comparison in ("D_vs_B", "E_same_day"):
                results["bootstrap"].append(info | {"block": block, "comparison": comparison}
                                            | paired_inference(frame, block, comparison))


def add_correlations(symbol, frame, benchmarks, results):
    v6 = frame[["A", "B", "C"]].assign(D2=overnight_net(frame, 2, frame["eligible"]))
    for benchmark, archive in benchmarks.items():
        pair = v6.join(archive.rename("existing"), how="inner").dropna()
        if pair.empty:
            raise ValueError(f"No common archived dates for {symbol} and {benchmark}")
        for candidate in v6:
            results.append({
                "symbol": symbol, "candidate": candidate, "benchmark": benchmark,
                "observations": len(pair), "first": pair.index.min().date(), "last": pair.index.max().date(),
                "pearson": pair[candidate].corr(pair["existing"]),
            })


def run(cache, output, archive):
    paths = {symbol: cache / f"{symbol}.csv" for symbol in SYMBOLS}
    snapshots = {symbol: pd.read_csv(path, index_col="date", parse_dates=True)
                 for symbol, path in paths.items()}
    sessions = expected_sessions()
    common, missing = complete_common_history(snapshots, sessions)
    output.mkdir(parents=True, exist_ok=True)
    names = ("metrics", "attribution", "quality", "break_even", "gap_diagnostics",
             "correlations", "bootstrap", "annual_returns")
    results = {name: [] for name in names}
    reference_paths = {name: archive / f"{file}-daily.csv" for name, file in BENCHMARKS.items()}
    benchmarks = {name: pd.read_csv(path, index_col="date", parse_dates=True)["return"]
                  for name, path in reference_paths.items()}
    for symbol, snapshot in snapshots.items():
        frame = decompose(snapshot.loc[common])
        # Verify prefix invariance independently of reconstruction of pre-split nominal units.
        first_half = decompose(snapshot.loc[common[:len(common) // 2]])
        cols = ["A", "B", "C", "gap", "eligible"]
        pd.testing.assert_frame_equal(first_half[cols], frame.loc[first_half.index, cols], atol=1e-12, rtol=0)
        exact = frame["A"] - frame["B"] - frame["intraday_close_base"]
        if exact.abs().max() > 1e-12:
            raise ValueError(f"{symbol}: attribution does not reconcile")
        delta = (frame["A"] - frame["yahoo_adjusted"]).abs()
        results["quality"].append({
            "symbol": symbol, "observed_first": snapshot.index.min().date(),
            "observed_last": snapshot.index.max().date(), "common_first": common[0].date(),
            "common_last": common[-1].date(), "common_sessions": len(common),
            "own_missing_sessions": int((~np.isfinite(snapshot.reindex(sessions)[list(REQUIRED)]).all(axis=1)).sum()),
            "split_dates": "|".join(frame.index[frame["split"].ne(1)].strftime("%Y-%m-%d")),
            "ex_distribution_dates": int(frame["ex_distribution"].ne(0).sum()),
            "largest_adjusted_close_delta_date": delta.idxmax().date(),
            "max_abs_vendor_adjusted_return_delta_bps": delta.max() * 10_000,
            "mean_abs_vendor_adjusted_return_delta_bps": delta.mean() * 10_000,
            "max_abs_attribution_error": exact.abs().max(),
        })
        # First actual candidate signal needs t-2 close and 20 close observations.
        frame = frame.iloc[21:]
        for window, (start, end) in WINDOWS.items():
            evaluate(symbol, window, frame.loc[start:end], results)
        for year, part in frame.groupby(frame.index.year):
            for label, values in {"A": part["A"], "B": part["B"], "C": part["C"],
                                  "D2": overnight_net(part, 2, part["eligible"])}.items():
                results["annual_returns"].append({
                    "symbol": symbol, "year": year, "candidate": label, "sessions": len(values),
                    "cumulative_return": np.expm1(np.log1p(values).sum()),
                })
        add_correlations(symbol, frame, benchmarks, results["correlations"])

    boot = pd.DataFrame(results.pop("bootstrap"))
    primary = boot["block"].eq(20)
    boot.loc[primary, "p_holm_primary"] = holm(boot.loc[primary, "p_raw"])
    boot.to_csv(output / "bootstrap.csv", index=False, float_format="%.10g")
    for name, rows in results.items():
        output_frame(output, name, rows)
    manifest = {
        "source": "Yahoo Finance via yfinance, unadjusted request with actions and no repair",
        "window_request_inclusive": [START, END],
        "common_snapshot_inclusive": [str(common[0].date()), str(common[-1].date())],
        "evaluation_first": str(common[21].date()),
        "missing_common_sessions_before_evaluation": missing.strftime("%Y-%m-%d").tolist(),
        "raw_sha256": {key: sha(path) for key, path in paths.items()},
        "public_return_archive_sha256": {key: sha(path) for key, path in reference_paths.items()},
        "environment": {"python": platform.python_version()} | {
            name: version(name) for name in ("pandas", "numpy", "yfinance", "exchange-calendars")
        },
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--archive", required=True, type=Path, help="V3 common public return archives")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--refresh", action="store_true", help="Replace all three Yahoo snapshots")
    args = parser.parse_args()
    if args.refresh:
        refresh_yahoo(args.cache)
    run(args.cache, args.output, args.archive)


if __name__ == "__main__":
    main()
