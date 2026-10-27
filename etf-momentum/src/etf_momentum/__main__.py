"""离线数据检查入口，不运行策略，不连接任何账户。"""

import argparse

from .config import load_data_config
from .data import load_prices_csv


def main() -> None:
    parser = argparse.ArgumentParser(description="校验本地每日价格 CSV（不执行回测）")
    parser.add_argument("csv_path")
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    try:
        loaded = load_prices_csv(args.csv_path, load_data_config(args.config))
    except (OSError, ValueError) as error:
        parser.exit(2, f"数据检查失败：{error}\n")
    prices = loaded.prices
    print(f"数据检查通过：{len(prices)} 行，{len(prices.columns)} 个资产")
    print(f"日期：{prices.index[0].date()} 至 {prices.index[-1].date()}")
    print(f"资产：{', '.join(prices.columns)}")
    print(f"需人工复核的大幅变动：{len(loaded.large_moves)} 条")
    if not loaded.large_moves.empty:
        print(loaded.large_moves.to_string(index=False))
    print("仅完成数据检查；数据来源和复权质量需另行核实。未评估策略收益或比赛约束。")


if __name__ == "__main__":
    main()
