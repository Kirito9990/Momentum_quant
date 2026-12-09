"""Static, portable V3 research figures."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from .v3_config import B, C, D, E, F


def write_charts(tables, folder):
    primary = ["V1", "SPY_SHY", B.name, C.name, D.name, E.name, F.name]

    def save(fig, title, filename, caption):
        fig.suptitle(title, fontweight="bold")
        fig.text(.02, .015, caption, fontsize=8)
        fig.tight_layout(rect=(0, .04, 1, .96))
        fig.savefig(folder / (filename + ".png"), dpi=150)
        plt.close(fig)

    for scope, names in (("common", primary), ("long", primary[1:])):
        values = pd.DataFrame({name: pd.read_csv(folder / scope / f"{name}-daily.csv", index_col="date",
                                                parse_dates=True).equity for name in names})
        dates = f"{values.index[0].date()} to {values.index[-1].date()}"
        fig, axes = plt.subplots(2, 1, figsize=(11, 7), sharex=True)
        values.plot(ax=axes[0], linewidth=1)
        (100 * (values / values.cummax().clip(lower=1) - 1)).plot(ax=axes[1], linewidth=1, legend=False)
        axes[0].set(ylabel="NAV per unit of starting capital")
        axes[1].set(ylabel="Drawdown (%)", xlabel="US session date")
        axes[0].legend(ncols=3, fontsize=8)
        for ax in axes:
            ax.grid(alpha=.2)
        save(fig, f"V3 {scope} window | equity and drawdown", f"01-equity-{scope}",
             f"Yahoo Finance adjusted closes and XNYS calendar | {dates} | 5 bps per side")

    sample = tables["metrics"].query("sample == 'common' and segment == 'historical_holdout'")
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5))
    for axis, metric, label in zip(axes, ("CAGR (%)", "Sharpe Ratio"), ("Annualized net return (%)", "Annualized Sharpe")):
        sample.pivot(index="cost_bps", columns="strategy", values=metric)[primary].plot(ax=axis, marker="o", legend=False)
        axis.set(ylabel=label, xlabel="Trading cost (bps per side)", xticks=[5, 15, 30])
        axis.grid(alpha=.2)
    axes[1].legend(ncols=2, fontsize=7)
    save(fig, "Historical holdout | sensitivity to trading costs", "02-costs",
         "Common window | 2023-01-03 to 2026-11-30 | net of model costs")

    fig, ax = plt.subplots(figsize=(9, 5))
    sc = sample.query("cost_bps == 5").set_index("strategy")
    for label in [*primary, "static_equal", "static_inverse", "B_weekly", f"{F.name}_match_vol"]:
        row = sc.loc[label]
        ax.scatter(-row["Max Drawdown (%)"], row["CAGR (%)"], label=label)
    ax.set(xlabel="Maximum drawdown magnitude (%)", ylabel="Annualized net return (%)")
    ax.legend(ncols=2, fontsize=7)
    ax.grid(alpha=.2)
    save(fig, "Historical holdout | return and maximum drawdown", "03-ablation",
         "Yahoo Finance / XNYS | 2023-01-03 to 2026-11-30 | 5 bps per side")

    fig, axis = plt.subplots(figsize=(10, 4.6))
    targets = pd.read_csv(folder / "signals" / f"{F.name}-signals.csv", parse_dates=["signal_date"]).set_index("signal_date").loc["2019":]
    targets[["regime_multiplier", "vol_multiplier", "risky_weight"]].plot(ax=axis, linewidth=.9)
    axis.set(xlabel="Signal-date US close", ylabel="Multiplier or target weight (0 to 1)", ylim=(0, 1.05))
    axis.grid(alpha=.2)
    save(fig, "F | state and volatility sizing", "04-exposure",
         "V3 fully registered signals | 2019 to 2026 | risky_weight excludes SHY")

    fig, axis = plt.subplots(figsize=(10, 5))
    contest = tables["competition_summary"].query("sessions_per_window == 63 and window_type == 'overlapping'").set_index("strategy").loc[primary]
    med = 100 * contest.net_return_p50
    low, high = 100 * contest.net_return_p10, 100 * contest.net_return_p90
    axis.errorbar(med, range(len(med)), xerr=[med - low, high - med], fmt="o", color="#245577", capsize=3)
    axis.set(xlabel="63-session net return (%)", ylabel="Research strategy",
             yticks=range(len(med)), yticklabels=primary)
    axis.axvline(0, color="#687380", linewidth=.8)
    axis.grid(axis="x", alpha=.2)
    save(fig, "Competition-length rolling returns | median and 10–90% ranges", "05-competition",
         "Overlapping windows are dependent | 2019-07-01 to 2026-11-30 | 5 bps per side")
