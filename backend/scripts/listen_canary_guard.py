"""Evaluate an aligned Listen canary stage from a bounded evidence receipt.

This evaluator is read-only. A deployment controller must collect the evidence
from the two dispatch-pinned slots, then act on the resulting verdict.
Run from backend/ with python3 -m scripts.listen_canary_guard RECEIPT.json.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import lru_cache
import json
import math
from pathlib import Path
from statistics import NormalDist
from typing import Literal

STT_ALPHA = 0.01
STT_MAX_GAP = 0.10
Z_99 = NormalDist().inv_cdf(1 - STT_ALPHA)
CLOSE_SECONDS = 5 * 60
MIN_CLOSES = 25
CLOSE_RATE_MULTIPLIER = 3


@dataclass(frozen=True)
class PromotionPolicy:
    minimum_per_arm: int
    margin: float


# Provisional until Release calibrates each stage from SCA-6630 evidence.
STREAM_ERRORS = PromotionPolicy(1_000, 0.005)
RECONNECTS = PromotionPolicy(1_000, 0.01)


@dataclass(frozen=True)
class Stage:
    share: int
    bake_seconds: int
    stream_errors: PromotionPolicy = STREAM_ERRORS
    reconnects: PromotionPolicy = RECONNECTS


# One sample-gated 10% stage, then 100% of new sockets on the candidate (plan
# approved 2026-12-14, card s-prodsafety). The retired 25-90% steps took ~80
# minutes; the old slot's sockets now move by the jittered drain
# (utils/ws_drain.py) instead of by a slow weight ramp.
STAGES = (Stage(10, 10 * 60),)


@dataclass(frozen=True)
class Population:
    bad: int
    total: int

    def __post_init__(self):
        if type(self.bad) is not int or type(self.total) is not int or not 0 <= self.bad <= self.total:
            raise ValueError('invalid outcome population')

    @property
    def rate(self) -> float:
        return self.bad / self.total


@dataclass(frozen=True)
class SocketCloses:
    unplanned_closes: int
    socket_minutes: float

    def __post_init__(self):
        if (
            type(self.unplanned_closes) is not int
            or self.unplanned_closes < 0
            or type(self.socket_minutes) not in (int, float)
            or not math.isfinite(self.socket_minutes)
            or self.socket_minutes < 0
        ):
            raise ValueError('invalid socket-close population')

    @property
    def per_socket_hour(self) -> float:
        return 60 * self.unplanned_closes / self.socket_minutes


@dataclass(frozen=True)
class Arm:
    slot: str
    stt: Population
    closes: SocketCloses
    stream_errors: Population | None = None
    reconnects: Population | None = None


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime

    def __post_init__(self):
        if self.start.utcoffset() is None or self.end.utcoffset() is None or self.end <= self.start:
            raise ValueError('window must have timezone-aware, ordered bounds')

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


@dataclass(frozen=True)
class Evidence:
    stage: Stage
    stt_window: Window
    close_window: Window
    candidate: Arm
    incumbent: Arm
    capacity_healthy: bool
    telemetry_complete: bool

    def __post_init__(self):
        if type(self.capacity_healthy) is not bool or type(self.telemetry_complete) is not bool:
            raise ValueError('health and telemetry evidence must be boolean')
        if not self.candidate.slot or not self.incumbent.slot or self.candidate.slot == self.incumbent.slot:
            raise ValueError('candidate and incumbent must be distinct')
        if (
            self.close_window.seconds != CLOSE_SECONDS
            or self.close_window.end != self.stt_window.end
            or self.close_window.start < self.stt_window.start
        ):
            raise ValueError('close window must be the last five minutes of the STT window')


@dataclass(frozen=True)
class Verdict:
    action: Literal['PASS', 'HOLD', 'TRIP']
    reason: str
    stt: dict | None
    socket_closes: dict | None
    promotion: dict | None = None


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


@lru_cache(maxsize=512)
def stt_sample_floor(incumbent_rate: float, candidate_share: int) -> int | None:
    """Smallest smaller-arm sample where total candidate loss trips at the routed ratio."""
    if incumbent_rate == 1:
        return None
    divisor = math.gcd(candidate_share, 100 - candidate_share)
    candidate_units = candidate_share // divisor
    incumbent_units = (100 - candidate_share) // divisor
    smaller_arm_units = min(candidate_units, incumbent_units)
    candidate_units //= smaller_arm_units
    incumbent_units //= smaller_arm_units

    smaller_arm_total = 1
    while True:
        candidate_total = smaller_arm_total * candidate_units
        incumbent_total = smaller_arm_total * incumbent_units
        incumbent_bad = round(incumbent_rate * incumbent_total)
        observed_incumbent_rate = incumbent_bad / incumbent_total
        gap = min(STT_MAX_GAP, (1 - observed_incumbent_rate) / 2)
        if 1 - observed_incumbent_rate >= gap:
            candidate = Population(candidate_total, candidate_total)
            incumbent = Population(incumbent_bad, incumbent_total)
            if two_arm_upper_tail(candidate, incumbent) <= STT_ALPHA:
                return smaller_arm_total
        smaller_arm_total += 1


def stt_report(candidate: Population, incumbent: Population, stage: Stage) -> dict | None:
    if not candidate.total or not incumbent.total:
        return None
    low, high = difference_bounds(candidate.rate, candidate.total, incumbent.rate, incumbent.total)
    gap = min(STT_MAX_GAP, (1 - incumbent.rate) / 2)
    delta = candidate.rate - incumbent.rate
    tail = two_arm_upper_tail(candidate, incumbent)
    if math.isclose(tail, STT_ALPHA, rel_tol=1e-12):
        tail = STT_ALPHA
    return {
        'candidate': {**asdict(candidate), 'rate': candidate.rate},
        'incumbent': {**asdict(incumbent), 'rate': incumbent.rate},
        'lower_99': low,
        'upper_99': high,
        'two_arm_upper_tail': tail,
        'trip_alpha': STT_ALPHA,
        'stage_gap': gap,
        'gap_met': delta > 0 and (delta >= gap or math.isclose(delta, gap, rel_tol=0, abs_tol=1e-15)),
        'minimum_per_arm': stt_sample_floor(incumbent.rate, stage.share),
    }


def close_report(candidate: SocketCloses, incumbent: SocketCloses) -> dict | None:
    if not candidate.socket_minutes or not incumbent.socket_minutes:
        return None
    return {
        'candidate_per_socket_hour': candidate.per_socket_hour,
        'incumbent_per_socket_hour': incumbent.per_socket_hour,
        'candidate_count': candidate.unplanned_closes,
        'incumbent_count': incumbent.unplanned_closes,
        'minimum_per_arm': MIN_CLOSES,
        'trip_multiplier': CLOSE_RATE_MULTIPLIER,
    }


def promotion_report(stage: Stage, candidate: Arm, incumbent: Arm) -> dict:
    signals = (
        ('stream_errors', candidate.stream_errors, incumbent.stream_errors, stage.stream_errors),
        ('reconnects', candidate.reconnects, incumbent.reconnects, stage.reconnects),
    )
    report = {}
    for name, candidate_counts, incumbent_counts, policy in signals:
        upper = None
        if (
            candidate_counts is not None
            and incumbent_counts is not None
            and min(candidate_counts.total, incumbent_counts.total) >= policy.minimum_per_arm
        ):
            _, upper = difference_bounds(
                candidate_counts.rate, candidate_counts.total, incumbent_counts.rate, incumbent_counts.total
            )
        report[name] = {
            'candidate': asdict(candidate_counts) if candidate_counts is not None else None,
            'incumbent': asdict(incumbent_counts) if incumbent_counts is not None else None,
            'minimum_per_arm': policy.minimum_per_arm,
            'upper_99': upper,
            'margin': policy.margin,
        }
    return report


def evaluate(evidence: Evidence) -> Verdict:
    stage = evidence.stage
    candidate = evidence.candidate
    incumbent = evidence.incumbent
    stt = stt_report(candidate.stt, incumbent.stt, stage)
    closes = close_report(candidate.closes, incumbent.closes)

    if not evidence.capacity_healthy:
        return Verdict('TRIP', 'unhealthy capacity', stt, closes)
    if not evidence.telemetry_complete:
        return Verdict('HOLD', 'missing or incomplete telemetry', stt, closes)
    floor = stt['minimum_per_arm'] if stt is not None else None
    stt_trip_ready = floor is not None and min(candidate.stt.total, incumbent.stt.total) >= floor
    close_ready = (
        closes is not None and min(candidate.closes.unplanned_closes, incumbent.closes.unplanned_closes) >= MIN_CLOSES
    )
    if stt is not None and stt_trip_ready and stt['gap_met'] and stt['two_arm_upper_tail'] <= STT_ALPHA:
        return Verdict('TRIP', 'gross STT regression', stt, closes)
    if close_ready and candidate.closes.per_socket_hour > CLOSE_RATE_MULTIPLIER * incumbent.closes.per_socket_hour:
        return Verdict('TRIP', 'socket-close ceiling exceeded', stt, closes)
    if not stt_trip_ready or not close_ready:
        return Verdict('HOLD', 'insufficient eligible observations', stt, closes)
    if evidence.stt_window.seconds < stage.bake_seconds:
        return Verdict('HOLD', 'minimum bake has not elapsed', stt, closes)
    promotion = promotion_report(stage, candidate, incumbent)
    if any(signal['upper_99'] is None for signal in promotion.values()):
        return Verdict('HOLD', 'insufficient eligible observations for promotion', stt, closes, promotion)
    if any(signal['upper_99'] > signal['margin'] for signal in promotion.values()):
        return Verdict('HOLD', '99% upper bound exceeds promotion margin', stt, closes, promotion)
    return Verdict('PASS', 'minimum bake and promotion evidence met', stt, closes, promotion)


def parse_evidence(receipt: dict) -> Evidence:
    def window(name: str) -> Window:
        value = receipt[name]
        return Window(datetime.fromisoformat(value['start']), datetime.fromisoformat(value['end']))

    def arm(name: str) -> Arm:
        value = receipt[name]
        if type(value['slot']) is not str:
            raise ValueError('slot must be a string')
        stream_errors = value.get('stream_errors')
        reconnects = value.get('reconnects')
        return Arm(
            value['slot'],
            Population(**value['stt']),
            SocketCloses(**value['closes']),
            Population(**stream_errors) if stream_errors is not None else None,
            Population(**reconnects) if reconnects is not None else None,
        )

    share = receipt['share']
    stage = next((stage for stage in STAGES if type(share) is int and stage.share == share), None)
    if stage is None:
        raise ValueError('unknown stage share')
    return Evidence(
        stage,
        window('stt_window'),
        window('close_window'),
        arm('candidate'),
        arm('incumbent'),
        receipt['capacity_healthy'],
        receipt['telemetry_complete'],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt', type=Path)
    args = parser.parse_args()
    try:
        verdict = evaluate(parse_evidence(json.loads(args.receipt.read_text())))
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(asdict(verdict), indent=2))
    return {'PASS': 0, 'TRIP': 1, 'HOLD': 3}[verdict.action]


if __name__ == '__main__':
    raise SystemExit(main())
