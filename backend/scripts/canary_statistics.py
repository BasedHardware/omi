"""Two-arm score bounds and Fisher tail from the Listen canary (PR 26702)."""

from dataclasses import dataclass
import math
from statistics import NormalDist

Z_99 = NormalDist().inv_cdf(0.99)


@dataclass(frozen=True)
class Population:
    bad: int
    total: int

    def __post_init__(self):
        if type(self.bad) is not int or type(self.total) is not int or not 0 <= self.bad <= self.total:
            raise ValueError('invalid two-arm population')

    @property
    def rate(self) -> float:
        return self.bad / self.total


def wilson(rate: float, total: int) -> tuple[float, float]:
    correction = Z_99**2 / total
    adjusted = (rate + correction / 2) / (1 + correction)
    radius = Z_99 * math.sqrt((rate * (1 - rate) + correction / 4) / total) / (1 + correction)
    return max(0.0, adjusted - radius), min(1.0, adjusted + radius)


def difference_bounds(
    candidate_rate: float, candidate_total: int, incumbent_rate: float, incumbent_total: int
) -> tuple[float, float]:
    """One-sided 99% Newcombe score bounds for the difference of proportions."""
    candidate_low, candidate_high = wilson(candidate_rate, candidate_total)
    incumbent_low, incumbent_high = wilson(incumbent_rate, incumbent_total)
    delta = candidate_rate - incumbent_rate
    low = delta - math.hypot(candidate_rate - candidate_low, incumbent_high - incumbent_rate)
    high = delta + math.hypot(candidate_high - candidate_rate, incumbent_rate - incumbent_low)
    return low, high


def _log_choose(total: int, selected: int) -> float:
    if selected < 0 or selected > total:
        return -math.inf
    return math.lgamma(total + 1) - math.lgamma(selected + 1) - math.lgamma(total - selected + 1)


def two_arm_upper_tail(candidate: Population, incumbent: Population) -> float:
    """One-sided Fisher exact p-value for a higher candidate failure rate."""
    if not candidate.total or not incumbent.total:
        return 1.0
    failures = candidate.bad + incumbent.bad
    successes = candidate.total + incumbent.total - failures
    lowest = max(0, candidate.total - successes)
    highest = min(failures, candidate.total)
    if candidate.bad <= lowest:
        return 1.0
    denominator = _log_choose(candidate.total + incumbent.total, candidate.total)
    return min(
        1.0,
        math.fsum(
            math.exp(
                _log_choose(failures, candidate_bad)
                + _log_choose(successes, candidate.total - candidate_bad)
                - denominator
            )
            for candidate_bad in range(candidate.bad, highest + 1)
        ),
    )
