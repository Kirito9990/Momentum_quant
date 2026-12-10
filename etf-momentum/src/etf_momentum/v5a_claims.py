"""Reconcile evidence-backed terminal entitlements without altering formation signals."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

ZERO = Decimal("0")


@dataclass(frozen=True)
class TerminalClaim:
    source: str
    event_session: date
    recognized_cash: Decimal
    cash_available_on: date | None = None
    successor: str | None = None
    shares: Decimal = ZERO
    rights_min: Decimal = ZERO
    rights_max: Decimal | None = ZERO

    def __post_init__(self):
        finite = (self.recognized_cash, self.shares, self.rights_min)
        if (not self.source or any(not x.is_finite() or x < ZERO for x in finite)
                or bool(self.successor) != (self.shares > ZERO)):
            raise ValueError("Invalid economic evidence")
        if self.cash_available_on and self.cash_available_on < self.event_session:
            raise ValueError("Cash availability predates the event")
        if self.rights_max is not None and (not self.rights_max.is_finite()
                                            or self.rights_max < self.rights_min):
            raise ValueError("Inconsistent bounds for contingent rights")

    def evaluate(self, as_of, successor_mark=None):
        """Return value bounds and spendable cash for one eligible original share."""
        if as_of < self.event_session:
            return None
        if self.shares:
            if successor_mark is None or not successor_mark.is_finite() or successor_mark <= ZERO:
                return None
            equity = successor_mark * self.shares
        else:
            equity = ZERO
        verified_mark = self.recognized_cash + equity
        spendable = (
            ZERO if not self.recognized_cash else
            None if self.cash_available_on is None else
            self.recognized_cash if as_of >= self.cash_available_on else ZERO
        )
        return {
            "value_min": verified_mark + self.rights_min,
            "value_max": None if self.rights_max is None else verified_mark + self.rights_max,
            "spendable_cash": spendable,
        }
