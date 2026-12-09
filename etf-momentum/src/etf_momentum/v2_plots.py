"""Export local research figures with portable labels and complete experiment tables alongside."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .backtest_engine import drawdowns
from .config import RF_ANNUAL, TRADING_DAYS, V2_SHARPE_WINDOW
from .v2_experiment import A, B, BALANCED, MIXES, NO_MACRO, SPY


def save_figures(tables: dict[str, pd.DataFrame], output: Path) -> None:
    returns = tables["returns"][[A, B, *MIXES, NO_MACRO, SPY, BALANCED]]
    equity = (1 + returns).cumprod()
    stamp = f"Yahoo Finance adjusted closes / XNYS · {returns.index[0].date()} to {returns.index[-1].date()} · 5 bps"

    def save(fig, title, name, source=stamp):
        fig.suptitle(title, fontweight="bold")
        fig.text(.015, .015, source, fontsize=8, color="#516274")
        fig.tight_layout(rect=(0, .035, 1, .96))
        fig.savefig(output / f"{name}.png", dpi=150)
        plt.close(fig)

    def plot_lines(data, title, ylabel, name, source=stamp):
        fig, ax = plt.subplots(figsize=(11, 5.3))
        data.plot(ax=ax, linewidth=1.1)
        ax.set(xlabel="US trading date", ylabel=ylabel)
        ax.legend(loc="best", fontsize=7, ncols=2)
        ax.grid(alpha=.2)
        save(fig, title, name, source)

    plot_lines(equity, "Net asset value", "NAV (initial capital = 1)", "01-equity")
    plot_lines(drawdowns(equity) * 100, "Drawdown from previous NAV peak", "Drawdown (%)", "02-drawdown")

    monthly = ((1 + returns).groupby(returns.index.to_period("M")).prod() - 1) * 100
    shown = [A, B, *MIXES]
    fig, axes = plt.subplots(3, 2, figsize=(12, 10), sharex=True, sharey=True)
    bound = float(monthly[shown].abs().max().max())
    for ax, name in zip(axes.flat, shown):
        matrix = monthly[name].to_frame("return").assign(year=monthly.index.year, month=monthly.index.month)
        matrix = matrix.pivot(index="year", columns="month", values="return").reindex(columns=range(1, 13))
        heat = ax.imshow(matrix, aspect="auto", cmap="RdBu", vmin=-bound, vmax=bound)
        ax.set(title=name, xlabel="Calendar month", ylabel="Year",
               xticks=range(12), xticklabels=range(1, 13), yticks=range(len(matrix)), yticklabels=matrix.index)
    for ax in axes[:, 1]:
        fig.colorbar(heat, ax=ax, label="Monthly net return (%)", shrink=.75)
    save(fig, "Calendar-month net returns", "03-monthly-heatmap")

    window = returns.rolling(V2_SHARPE_WINDOW)
    sharpe = (window.mean() - RF_ANNUAL / TRADING_DAYS) / window.std() * np.sqrt(TRADING_DAYS)
    plot_lines(sharpe, f"{V2_SHARPE_WINDOW}-session rolling Sharpe", "Annualized Sharpe (ratio)", "04-rolling-sharpe")
    plot_lines(tables["rolling_correlation"], "63-session Pearson correlation",
               "Correlation (−1 to +1)", "05-rolling-correlation")

    selected = tables["metrics"].query("cost_bps == 5 and segment == 'historical_OOS'").set_index("strategy")
    oos_dates = returns.loc["2023":].index
    oos_stamp = f"Yahoo Finance adjusted closes / XNYS · {oos_dates[0].date()} to {oos_dates[-1].date()} · 5 bps"
    fig, ax = plt.subplots(figsize=(10, 5))
    fig.subplots_adjust(right=.72)
    for name, row in selected.iterrows():
        ax.scatter(-row["Max Drawdown (%)"], row["CAGR (%)"], label=name, s=35)
    ax.set(xlabel="Maximum drawdown magnitude (%)", ylabel="Annualized net return (%)")
    ax.legend(bbox_to_anchor=(1.02, 1), loc="upper left", fontsize=8, ncols=2)
    ax.grid(alpha=.2)
    save(fig, "Return versus drawdown | historical holdout", "06-return-and-drawdown", oos_stamp)

    fig, axes = plt.subplots(1, 3, figsize=(12, 4.7))
    for ax, column, label, color in zip(
        axes, ["CAGR (%)", "Sharpe Ratio", "Max Drawdown (%)"],
        ["Annualized net return (%)", "Annualized Sharpe (ratio)", "Maximum drawdown (%)"],
        ["#24557b", "#377c83", "#485770"],
    ):
        order = [A, *MIXES, B]
        ax.bar(["100/0", *MIXES, "0/100"], selected.loc[order, column], color=color)
        ax.set(xlabel="Momentum / MR (% capital)", ylabel=label)
        ax.tick_params(axis="x", labelrotation=45)
    save(fig, "Fixed sleeve allocation | historical holdout", "07-allocations", oos_stamp)
