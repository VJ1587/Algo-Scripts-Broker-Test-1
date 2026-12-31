"""All costs expressed in units of initial stop risk (R)."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Costs:
    spread_multiple: float = 1.0
    slippage_spreads: float = 0.0
    missed_fill_rate: float = 0.0

    def __post_init__(self):
        if not all(math.isfinite(x) for x in (
            self.spread_multiple, self.slippage_spreads, self.missed_fill_rate
        )) or self.spread_multiple < 1 or self.slippage_spreads < 0:
            raise ValueError("Invalid execution costs")
        if not 0 <= self.missed_fill_rate <= 1:
            raise ValueError("missed_fill_rate must be in [0, 1]")

    def charge(self, spread_r, commission_r=0.0, swap_r=0.0):
        # swap_r is signed: positive is an expense, negative is income.
        return (spread_r * (self.spread_multiple + 2 * self.slippage_spreads)
                + commission_r + swap_r)
