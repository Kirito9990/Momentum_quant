"""Compare a fixed momentum grid across in-sample and out-of-sample windows."""

import argparse

from etf_momentum.backtest_engine import sensitivity
from etf_momentum.config import (
    ABS_MOM_MODE, OOS_START_DATE, SENSITIVITY_LOOKBACKS, SENSITIVITY_TOP_K, MonthlyConfig,
)
from etf_momentum.data_loader import load_prices


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--abs-mom-mode", choices=("ZERO", "SHY"), default=ABS_MOM_MODE)
    args = parser.parse_args()
    snapshot = load_prices(refresh=args.refresh)
    config = MonthlyConfig(abs_mom_mode=args.abs_mom_mode)
    table = sensitivity(snapshot, config, SENSITIVITY_LOOKBACKS, SENSITIVITY_TOP_K)
    print(f"IS through 2019 | OOS from {OOS_START_DATE} to {snapshot.adjusted.index[-1].date()}")
    print(f"Absolute filter: {config.abs_mom_mode}")
    print(table.to_string(index=False, float_format="{:.2f}".format))


if __name__ == "__main__":
    main()
