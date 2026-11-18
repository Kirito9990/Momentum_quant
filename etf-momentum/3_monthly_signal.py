"""Show the latest completed month-end allocation and a manual sizing worksheet."""

import argparse
from decimal import Decimal, InvalidOperation

from etf_momentum.config import ABS_MOM_MODE, DEFENSIVE_ETF, MonthlyConfig
from etf_momentum.data_loader import load_prices
from etf_momentum.order_sheet import build_order_sheet, parse_holdings
from etf_momentum.strategy import compute_signals


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--abs-mom-mode", choices=("ZERO", "SHY"), default=ABS_MOM_MODE)
    parser.add_argument("--capital", help="Total portfolio equity in USD, including current holdings")
    parser.add_argument("--holdings", help="Whole shares, e.g. SPY:100,SHY:200. Unlisted ETFs are zero.")
    args = parser.parse_args()
    try:
        value = args.capital if args.capital is not None else input("Total portfolio equity in USD: ")
        capital = Decimal(value)
        if not capital.is_finite() or capital <= 0:
            raise ValueError("Capital must be a finite positive USD amount")
        holdings = parse_holdings(args.holdings) if args.holdings is not None else None
    except (ValueError, InvalidOperation, EOFError) as error:
        parser.error(f"Invalid sizing inputs: {error}")

    snapshot = load_prices(refresh=args.refresh)
    config = MonthlyConfig(abs_mom_mode=args.abs_mom_mode)
    signals = compute_signals(snapshot.adjusted, snapshot.calendar, config)
    if signals.targets.empty:
        parser.error("No completed month-end signal with sufficient history")
    date = signals.targets.index[-1]
    target = signals.targets.loc[date]
    regime = "DEFENSIVE / SHY FALLBACK" if target[DEFENSIVE_ETF] == 1 else "RISK-ON"
    quote_date = snapshot.adjusted.index[-1].date()
    sheet = build_order_sheet(target, snapshot.latest_close, capital, config.cash_buffer, holdings)
    sheet.insert(0, "Trailing return (%)", 100 * signals.momentum.loc[date])
    sheet.insert(1, "Ann. volatility (%)", 100 * signals.volatility.loc[date])
    next_session = snapshot.calendar[snapshot.calendar > date]
    print("Monthly Rebalancing Dashboard")
    print(f"Signal: {date.date()} | Planned rebalance session: {next_session[0].date()} | Sizing closes: {quote_date}")
    print(f"{regime} | Absolute filter: {config.abs_mom_mode} | Cash reserve: {config.cash_buffer:.2%}")
    print(sheet.to_string(float_format="{:.2f}".format))
    if holdings is None:
        print("Target shares shown. Supply --holdings to see buy/sell deltas.")
    print("Manual worksheet. Closing prices and the reserve do not guarantee order affordability or fills.")


if __name__ == "__main__":
    main()
