"""Run monthly momentum research and save equity and drawdown charts."""

import argparse
from pathlib import Path

from etf_momentum.backtest_engine import comparison, drawdowns, run_backtest
from etf_momentum.config import ABS_MOM_MODE, MonthlyConfig
from etf_momentum.data_loader import load_prices


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--abs-mom-mode", choices=("ZERO", "SHY"), default=ABS_MOM_MODE)
    parser.add_argument("--output", type=Path, default=Path("backtest_results.png"))
    args = parser.parse_args()
    config = MonthlyConfig(abs_mom_mode=args.abs_mom_mode)
    snapshot = load_prices(refresh=args.refresh)
    result = run_backtest(snapshot, config)
    print(f"{result.returns.index[0].date()} to {result.returns.index[-1].date()} | {config.abs_mom_mode}")
    print(comparison(result, config).to_string(float_format="{:.2f}".format))
    annual = ((1 + result.returns).groupby(result.returns.index.year).prod() - 1) * 100
    print("\nCalendar-year returns (%) | last year may be partial")
    print(annual.to_string(float_format="{:.2f}".format))
    print("\nHistorical simulation. Official competition eligibility not evaluated.")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure, axes = plt.subplots(2, 1, figsize=(11, 7), sharex=True, layout="constrained")
    result.equity.plot(ax=axes[0], title="Monthly dual momentum vs. SPY", ylabel="Equity (initial = 1)")
    (drawdowns(result.equity) * 100).plot(ax=axes[1], ylabel="Drawdown (%)", legend=False)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(args.output, dpi=150)
    plt.close(figure)
    print(f"Chart: {args.output.resolve()}")


if __name__ == "__main__":
    main()
