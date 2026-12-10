from datetime import date
from decimal import Decimal

import pytest

from etf_momentum.v5a_claims import TerminalClaim
from etf_momentum.v5a_sample_compute import economic_label, grouping, rank_ic, scores


def test_ranks_keep_unknown_label_in_existing_bucket():
    rows = [{"stable_id": str(i), "factor": i, "label": (None if i == 0 else float(i))}
            for i in range(10)]
    groups = grouping(rows, "factor")
    assert groups[0] == rows[:2]
    assert groups[-1] == rows[-2:]
    assert rank_ic(rows, "factor") == pytest.approx(1)


def test_diagnostics_never_use_a_future_bar_for_the_formation_score():
    dates = [str(i) for i in range(127)]
    history = {day: {"close": i + 100.0, "adjClose": i + 100.0, "volume": 100_000}
               for i, day in enumerate(dates)}
    baseline = scores(history, dates)
    assert baseline["m126"] == pytest.approx(1.26)
    history["future"] = {"close": 99999, "adjClose": 99999, "volume": 1}
    assert scores(history, dates) == baseline


def test_labels_fail_for_suspension_and_terminal_events_but_keep_ordinary_dividends():
    sessions = ["2025-04-01", "2025-04-02", "2025-04-03"]
    quotes = {day: {"adjClose": 100 + i, "volume": 10} for i, day in enumerate(sessions)}
    dividend = {"date": sessions[1], "kind": "dividend", "status": "approved"}
    args = (sessions[0], sessions[-1], sessions)
    assert economic_label(quotes, [dividend], *args, None)[0] == pytest.approx(0.02)
    assert economic_label(quotes, [], *args, sessions[1]) == (None, "reference_delisting")
    assert economic_label(quotes, [dividend | {"kind": "merger"}], *args, None)[0] is None
    quotes.pop(sessions[1])
    assert economic_label(quotes, [], *args, None) == (None, "interior_missing_or_suspension")


def test_cash_and_stock_remain_separate_from_spendable_cash_and_rights():
    event = date(2025, 8, 28)
    bank = date(2025, 9, 2)
    claim = TerminalClaim("public", event, Decimal("11.45"), bank, "replacement",
                          Decimal("1.25"), Decimal("0"), Decimal("3"))
    assert claim.evaluate(date(2025, 8, 27), Decimal("20")) is None
    assert claim.evaluate(event) is None
    start = claim.evaluate(event, Decimal("20"))
    assert start == {"value_min": Decimal("36.45"), "value_max": Decimal("39.45"),
                     "spendable_cash": Decimal("0")}
    assert claim.evaluate(bank, Decimal("20"))["spendable_cash"] == Decimal("11.45")
    uncertain = TerminalClaim("public", event, Decimal("11.45"), rights_max=None)
    assert uncertain.evaluate(event) == {"value_min": Decimal("11.45"), "value_max": None, "spendable_cash": None}


def test_verified_no_distribution_is_an_explicit_result():
    day = date(2024, 11, 7)
    claim = TerminalClaim("FINRA common shares cancellation", day, Decimal("0"))
    assert claim.evaluate(day)["value_min"] == Decimal("0")
