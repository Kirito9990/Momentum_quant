"""Shared fixed baseline and Markdown formatting for historical experiments."""

from unicodedata import east_asian_width

import pandas as pd

from .config import BENCHMARK, DEFENSIVE_ETF, MONTHLY_ETFS
from .data_loader import PriceSnapshot
from .strategy import completed_month_ends


def monthly_balanced_targets(snapshot: PriceSnapshot) -> pd.DataFrame:
    month_ends = completed_month_ends(snapshot.adjusted, snapshot.calendar)
    targets = pd.DataFrame(0.0, index=month_ends, columns=list(MONTHLY_ETFS))
    targets[[BENCHMARK, DEFENSIVE_ETF]] = .5
    return targets


def display_width(text: str) -> int:
    return sum(2 if east_asian_width(char) in {"F", "W"} else 1 for char in text)


def print_table(rows: list[tuple[str, str, str, str, str]]) -> None:
    headers = ("历史实验", "CAGR", "MaxDD", "Sharpe", "年化双边换手")
    widths = [max(map(display_width, column)) for column in zip(headers, *rows)]
    separator = ("-" * widths[0], *("-" * (width - 1) + ":" for width in widths[1:]))
    for row in (headers, separator, *rows):
        cells = [row[0] + " " * (widths[0] - display_width(row[0]))]
        cells.extend(" " * (width - display_width(cell)) + cell for cell, width in zip(row[1:], widths[1:]))
        print("| " + " | ".join(cells) + " |")
