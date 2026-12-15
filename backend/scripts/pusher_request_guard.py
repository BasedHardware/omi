"""Compare settled Managed Prometheus windows for production Pusher promotion."""

from dataclasses import asdict, dataclass
import subprocess
import time

from guard_eval import Population, Telemetry, compare, count, policy_for

PROJECT = "based-hardware"
REGION = "us-central1"
CLUSTER = "prod-omi-gke"
NAMESPACE = "prod-omi-backend"
WORKLOAD = "prod-omi-pusher"
METRIC = "omi_pusher_http_requests_total"
LATENCY = "omi_pusher_http_response_seconds"
SELECTOR = f'project_id="{PROJECT}",cluster="{CLUSTER}",namespace="{NAMESPACE}",job="{WORKLOAD}"'
STATUS_CLASSES = frozenset({"1xx", "2xx", "3xx", "4xx", "5xx"})
WINDOW_MINUTES = 15
WINDOW_SECONDS = WINDOW_MINUTES * 60
SETTLE_SECONDS = 120
MAX_5XX_PER_SECOND = 1  # Existing production Pusher 5xx alert limit.
P95_RELATIVE_INCREASE = 0.25
P95_ABSOLUTE_INCREASE_MS = 50
HTTP_QUERY = f"sum by (status_class) (increase({METRIC}{{{SELECTOR}}}[{WINDOW_MINUTES}m]))"
P95_QUERY = f"histogram_quantile(0.95, sum by (le) (increase({LATENCY}_bucket{{{SELECTOR}}}[{WINDOW_MINUTES}m])))"
SUCCESS_COUNT_QUERY = f"sum(increase({LATENCY}_count{{{SELECTOR}}}[{WINDOW_MINUTES}m]))"


class NoRequestRows(ValueError):
    """The query succeeded and returned no rows for the measured surface."""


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


class Prometheus:
    def __init__(self, project=PROJECT):
        self.telemetry = Telemetry(MonitoringReader(), project, REGION)
        self.url = f"https://monitoring.googleapis.com/v1/projects/{project}/location/global/prometheus/api/v1/query"

    def query(self, expression, end):
        return self.telemetry.request(self.url, {"query": expression, "time": end})


def vector(payload):
    data = payload["data"]
    if (
        payload["status"] != "success"
        or payload.get("warnings")
        or data["resultType"] != "vector"
        or not isinstance(data["result"], list)
    ):
        raise ValueError("Incomplete Pusher Managed Prometheus response")
    return data["result"]


def status_counts(rows):
    by_class = {}
    for row in rows:
        status_class = row["metric"]["status_class"]
        if status_class not in STATUS_CLASSES or status_class in by_class:
            raise ValueError("Unexpected Pusher response status class")
        by_class[status_class] = count(row["value"][1])
    return by_class


def scalar(rows):
    if len(rows) != 1:
        raise ValueError("Missing Pusher Managed Prometheus sample")
    return count(rows[0]["value"][1])


@dataclass(frozen=True)
class Observation:
    start: int
    end: int
    requests: float
    errors: float
    client_errors: float
    latency_samples: float
    p95_ms: float


def observe(start):
    """Read a settled production window from the primary Pusher scrape job."""
    end = start + WINDOW_SECONDS
    prometheus = Prometheus()
    rows = vector(prometheus.query(HTTP_QUERY, end))
    if not rows:
        raise NoRequestRows("No production Pusher request series in Managed Prometheus")
    by_class = status_counts(rows)
    requests = sum(by_class.values())
    minimum = policy_for("backend")["minimum_requests"]
    if requests < minimum or "5xx" not in by_class:
        raise ValueError("Insufficient production Pusher request telemetry")
    latency_samples = scalar(vector(prometheus.query(SUCCESS_COUNT_QUERY, end)))
    if latency_samples < minimum:
        raise ValueError("Insufficient production Pusher latency telemetry")
    p95_ms = 1000 * scalar(vector(prometheus.query(P95_QUERY, end)))
    return Observation(start, end, requests, by_class["5xx"], by_class.get("4xx", 0), latency_samples, p95_ms)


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
