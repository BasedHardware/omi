"""Evaluate one Pusher stage against its concurrent incumbent control."""

from dataclasses import asdict, dataclass
import math

from scripts.canary_statistics import Population, difference_bounds, two_arm_upper_tail

STAGES = {10: 30 * 60, 25: 20 * 60, 50: 20 * 60, 75: 20 * 60, 90: 20 * 60}
MAX_STAGE_SECONDS = 120 * 60
OUTCOME_SETTLEMENT_SECONDS = 60
MIN_ATTEMPTS = 200
ALPHA = 0.01
MAX_INCUMBENT_FAILURE_RATE = 0.05
MAX_FAILURE_GAP = 0.05
POD_LIMITS = {'active_sockets': 75, 'storage_tasks': 256, 'memory_fraction': 0.75}
CUSTODY_COUNTERS = frozenset(
    {
        'omi_audio_custody_would_drop_total',
        'omi_audio_custody_failures_total',
        'pusher_queue_drops_total',
        'pusher_private_cloud_upload_drops_total',
        'omi_pusher_storage_pcm_refusals_total',
    }
)


@dataclass(frozen=True)
class PodMinute:
    uid: str
    # Age of the oldest required sample at this aligned minute.
    oldest_sample_seconds: float
    active_sockets: float
    storage_tasks: float
    memory_fraction: float
    custody_deltas: dict[str, float]


@dataclass(frozen=True)
class Minute:
    timestamp: int
    incumbent: tuple[PodMinute, ...]
    candidate: tuple[PodMinute, ...]
    headroom_healthy: bool


@dataclass(frozen=True)
class StageEvidence:
    share: int
    start: int
    end: int
    read_at: int
    incumbent_uids: frozenset[str]
    candidate_uids: frozenset[str]
    minutes: tuple[Minute, ...]
    incumbent: Population
    candidate: Population
    # The collector must validate acknowledgments, scrape completeness, counter
    # resets, and that both populations cover this exact settled stage cohort.
    gateway_evidence_complete: bool


@dataclass(frozen=True)
class Verdict:
    action: str
    reason: str
    upgrade_comparison: dict | None = None


def valid_measurement(value: float) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def safety_failure(evidence: StageEvidence) -> str | None:
    expected = (evidence.incumbent_uids, evidence.candidate_uids)
    if not all(expected) or expected[0] & expected[1]:
        return 'invalid slot membership'
    timestamps = range(evidence.start + 60, evidence.end + 1, 60)
    if tuple(minute.timestamp for minute in evidence.minutes) != tuple(timestamps):
        return 'missing or misaligned minute evidence'

    consecutive = {}
    for minute in evidence.minutes:
        if minute.headroom_healthy is not True:
            return 'required headroom unavailable'
        for samples, uids in zip((minute.incumbent, minute.candidate), expected):
            if len(samples) != len(uids) or {sample.uid for sample in samples} != uids:
                return 'slot membership changed'
            for sample in samples:
                if (
                    not valid_measurement(sample.oldest_sample_seconds)
                    or sample.oldest_sample_seconds > 60
                    or sample.custody_deltas.keys() != CUSTODY_COUNTERS
                    or not all(valid_measurement(delta) for delta in sample.custody_deltas.values())
                ):
                    return 'missing, invalid or stale pod telemetry'
                if any(sample.custody_deltas.values()):
                    return f'custody or queue drop on {sample.uid}'
                for name, limit in POD_LIMITS.items():
                    value = getattr(sample, name)
                    if not valid_measurement(value):
                        return 'invalid pod capacity telemetry'
                    key = (sample.uid, name)
                    consecutive[key] = consecutive.get(key, 0) + 1 if value > limit else 0
                    if consecutive[key] >= 5:
                        return f'{name} ceiling exceeded on {sample.uid}'
    return None


def evaluate(evidence: StageEvidence, *, attempts_floor: int = MIN_ATTEMPTS) -> Verdict:
    """Score the first window selected by sample counts alone.

    A WAIT is only for a bake or floor still open. At the deadline, incomplete
    evidence must restore the incumbent just as a failed comparison would.
    """
    if type(attempts_floor) is not int or attempts_floor < 1:
        return Verdict('RESTORE', 'invalid Pusher attempt floor')
    minimum = STAGES.get(evidence.share)
    elapsed = evidence.end - evidence.start
    deadline = evidence.start + MAX_STAGE_SECONDS
    if minimum is None or elapsed < 0 or elapsed % 60 or evidence.end > evidence.read_at or evidence.read_at > deadline:
        return Verdict('RESTORE', 'stage bounds outside reviewed plan')
    failure = safety_failure(evidence)
    if failure:
        return Verdict('RESTORE', failure)
    if evidence.gateway_evidence_complete is not True:
        return Verdict('RESTORE', 'incomplete gateway telemetry')

    candidate, incumbent = evidence.candidate, evidence.incumbent
    settled = evidence.read_at >= evidence.end + OUTCOME_SETTLEMENT_SECONDS
    counts_ready = min(candidate.total, incumbent.total) >= attempts_floor
    if elapsed < minimum or not settled or not counts_ready:
        if evidence.read_at >= deadline:
            return Verdict('RESTORE', 'settled sample floor missed by deadline')
        return Verdict('WAIT', 'waiting for minimum bake and settled attempts')

    # Test detectability at the worst acceptable control rate so the first
    # eligible window depends only on counts and timing, never actual outcomes.
    control_limit = Population(math.ceil(MAX_INCUMBENT_FAILURE_RATE * incumbent.total), incumbent.total)
    if two_arm_upper_tail(Population(candidate.total, candidate.total), control_limit) > ALPHA:
        if evidence.read_at >= deadline:
            return Verdict('RESTORE', 'total-loss detection floor missed by deadline')
        return Verdict('WAIT', 'waiting for total-loss detection floor')

    if incumbent.rate > MAX_INCUMBENT_FAILURE_RATE:
        return Verdict('RESTORE', 'incumbent upgrade failure ceiling exceeded')

    gap = min(MAX_FAILURE_GAP, (1 - incumbent.rate) / 2)
    delta = candidate.rate - incumbent.rate
    p_value = two_arm_upper_tail(candidate, incumbent)
    low, high = difference_bounds(candidate.rate, candidate.total, incumbent.rate, incumbent.total)
    comparison = {
        'candidate': {**asdict(candidate), 'rate': candidate.rate},
        'incumbent': {**asdict(incumbent), 'rate': incumbent.rate},
        'p_value': p_value,
        'lower_99': low,
        'upper_99': high,
        'trip_gap': gap,
    }
    significant = p_value <= ALPHA or math.isclose(p_value, ALPHA, rel_tol=1e-12)
    gap_met = delta >= gap or math.isclose(delta, gap, rel_tol=0, abs_tol=1e-15)
    if significant and gap_met:
        return Verdict('RESTORE', 'candidate upgrade failures exceeded the trip threshold', comparison)
    return Verdict('PASS', 'concurrent upgrade comparison passed', comparison)
