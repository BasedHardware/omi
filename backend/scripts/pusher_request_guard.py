"""Compare settled production Pusher load-balancer windows for image promotion."""

from collections import Counter
from dataclasses import asdict, dataclass
import math
import subprocess
import time

from guard_eval import Population, Telemetry, backend_points, compare, policy_for

PROJECT = "based-hardware"
REGION = "us-central1"
RESOURCE = "internal_http_lb_rule"
METRIC = "loadbalancing.googleapis.com/https/internal/backend_latencies"
WINDOW_SECONDS = 300
# The metric is sampled every 60s and can arrive 90s after sampling.
SETTLE_SECONDS = 120
MAX_5XX_PER_SECOND = 1  # Existing production Pusher 5xx alert limit.
P95_RELATIVE_INCREASE = 0.25
P95_ABSOLUTE_INCREASE_MS = 50


class MonitoringReader:
    """Use the workflow's existing WIF identity with a bounded read budget."""

    def __init__(self):
        self.deadline = time.monotonic() + 30

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Pusher monitoring read deadline expired")
        return remaining

    def run(self, command):
        return subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=self.remaining(),
        ).stdout


@dataclass(frozen=True)
class Observation:
    start: int
    end: int
    requests: int
    errors: int
    client_errors: int
    latency_samples: int
    p95_ms: float


def histogram(distribution):
    """Decode Cloud Monitoring buckets, keeping the overflow bucket explicit."""
    options = distribution["bucketOptions"]
    if "explicitBuckets" in options:
        bounds = options["explicitBuckets"]["bounds"]
    elif "exponentialBuckets" in options:
        shape = options["exponentialBuckets"]
        bounds = [shape["scale"] * shape["growthFactor"] ** i for i in range(shape["numFiniteBuckets"] + 1)]
    elif "linearBuckets" in options:
        shape = options["linearBuckets"]
        bounds = [shape["offset"] + shape["width"] * i for i in range(shape["numFiniteBuckets"] + 1)]
    else:
        raise ValueError("Unknown Pusher latency histogram buckets")
    counts = tuple(int(value) for value in distribution["bucketCounts"])
    total = int(distribution["count"])
    if (
        not bounds
        or len(counts) > len(bounds) + 1
        or sum(counts) != total
        or any(count < 0 for count in counts)
        or any(not math.isfinite(bound) or bound < 0 for bound in bounds)
        or any(right <= left for left, right in zip(bounds, bounds[1:]))
    ):
        raise ValueError("Invalid Pusher latency histogram")
    return tuple(bounds), counts, total


def percentile_95(bounds, counts, total):
    rank = total * 0.95
    seen, lower = 0, 0
    for index, upper in enumerate(bounds):
        count = counts[index]
        if count and seen + count >= rank:
            return round(lower + (upper - lower) * (rank - seen) / count, 3)
        seen += count
        lower = upper
    raise ValueError("Pusher p95 latency falls outside the finite buckets")


def observe(backend_target, start):
    """Read five full metric intervals for one production Pusher backend."""
    end = start + WINDOW_SECONDS
    labels = {
        "resource.labels.project_id": PROJECT,
        "resource.labels.region": REGION,
        "resource.labels.backend_target_name": backend_target,
        "resource.labels.backend_target_type": "BACKEND_SERVICE",
    }
    telemetry = Telemetry(MonitoringReader(), PROJECT, REGION)
    by_code = Counter()
    latency_counts = Counter()
    covered_minutes = set()
    latency_bounds = None
    for minute, _, metric, point in backend_points(telemetry, METRIC, RESOURCE, labels, start, end):
        code = metric["response_code_class"]
        if code not in {"0", "100", "200", "300", "400", "500"}:
            raise ValueError("Unknown Pusher response-code class")
        bounds, counts, total = histogram(point["distributionValue"])
        by_code[code] += total
        if total:
            covered_minutes.add(minute)
        if code in {"100", "200", "300"}:
            if latency_bounds is not None and latency_bounds != bounds:
                raise ValueError("Inconsistent Pusher latency histogram buckets")
            latency_bounds = bounds
            latency_counts.update(dict(enumerate(counts)))

    requests, latency_samples = sum(by_code.values()), sum(latency_counts.values())
    minimum = policy_for("backend")["minimum_requests"]
    if (
        covered_minutes != set(range(start + 60, end + 1, 60))
        or requests < minimum
        or latency_samples < minimum
        or latency_bounds is None
    ):
        raise ValueError("Insufficient production Pusher request telemetry")
    return Observation(
        start,
        end,
        requests,
        by_code["500"],
        by_code["400"],
        latency_samples,
        percentile_95(latency_bounds, latency_counts, latency_samples),
    )


def score(incumbent, candidate):
    policy = policy_for("backend")
    error_comparison = compare(
        Population(candidate.requests, candidate.errors, candidate.client_errors),
        Population(incumbent.requests, incumbent.errors, incumbent.client_errors),
        policy,
        policy["alpha"],
    )
    if error_comparison["verdict"] not in {"PASS", "TRIP"}:
        raise ValueError("Production Pusher error-rate comparison is unproven")
    error_trip = error_comparison["verdict"] == "TRIP" or candidate.errors > WINDOW_SECONDS * MAX_5XX_PER_SECOND
    latency_trip = candidate.p95_ms > max(
        incumbent.p95_ms * (1 + P95_RELATIVE_INCREASE),
        incumbent.p95_ms + P95_ABSOLUTE_INCREASE_MS,
    )
    return {
        "incumbent": asdict(incumbent),
        "candidate": asdict(candidate),
        "request_errors": "TRIP" if error_trip else "PASS",
        "request_error_p_value": error_comparison["p_value"],
        "p95_latency": "TRIP" if latency_trip else "PASS",
        "verdict": "TRIP" if error_trip or latency_trip else "PASS",
    }
