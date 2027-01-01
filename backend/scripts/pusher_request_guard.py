"""Compare settled Managed Prometheus windows for production Pusher promotion."""

from dataclasses import asdict, dataclass
from datetime import datetime
import re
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
# Production GMP primary interval in charts/pusher/prod_omi_pusher_values.yaml.
# Allow one boundary sample for jitter and 15s of scheduling slack. The
# in-cluster Prometheus scrape has its own cadence and is not queried here.
SCRAPE_INTERVAL_SECONDS = 60
MIN_WINDOW_SAMPLES = WINDOW_SECONDS // SCRAPE_INTERVAL_SECONDS - 1
MAX_SAMPLE_AGE_SECONDS = SCRAPE_INTERVAL_SECONDS + 15


class PodCohortError(ValueError):
    """Kubernetes evidence cannot establish the Pusher template or window cohort."""


def rollout_template(identity):
    """Identify the Deployment's template and its serving ReplicaSet across HPA changes."""
    uid = identity.get("deployment_uid")
    template = identity.get("deployment_template_sha256")
    pod_hash = identity.get("pod_template_hash")
    if not all(isinstance(value, str) and value for value in (uid, template, pod_hash)):
        raise PodCohortError("Pusher serving pod template is missing or mixed")
    return uid, template, pod_hash


def pod_creation_times(identity):
    created = {}
    for pod in identity["pods"]:
        try:
            created_at = datetime.fromisoformat(identity["pod_created_at"][pod["name"]])
            if created_at.tzinfo is None:
                raise ValueError("Missing time zone")
        except (KeyError, TypeError, ValueError) as error:
            raise PodCohortError("Pusher serving pod creation time is unavailable") from error
        created[pod["name"]] = created_at.timestamp()
    return created


def window_pods(identity, start):
    """Require metrics from each serving pod that already existed at window start."""
    pods = {pod for pod, created in pod_creation_times(identity).items() if created <= start}
    if not pods:
        raise PodCohortError("No serving Pusher pods span the HTTP evidence window")
    return pods


def pod_matcher(pods, label="pod"):
    if not pods or any(not re.fullmatch("[a-z0-9-]+", pod) for pod in pods):
        raise ValueError("Invalid Pusher serving pod names")
    return f'{label}=~"{"|".join(sorted(pods))}"'


def selector_for(pods):
    return f"{SELECTOR},{pod_matcher(pods)}"


def covered_increase(metric, selector):
    target = f"{metric}{{{selector}}}"
    window = f"{target}[{WINDOW_MINUTES}m]"
    return (
        f"increase({window}) and (count_over_time({window}) >= {MIN_WINDOW_SAMPLES}) "
        f"and (time() - timestamp({target}) <= {MAX_SAMPLE_AGE_SECONDS})"
    )


def http_query(selector):
    return f"sum by (pod, status_class) ({covered_increase(METRIC, selector)})"


def scrape_query(selector):
    target = f"up{{{selector}}}"
    window = f"{target}[{WINDOW_MINUTES}m]"
    return (
        f"max by (pod) (time() - timestamp({target})) "
        f"and on (pod) (min by (pod) (min_over_time({window})) == 1) "
        f"and on (pod) (min by (pod) (count_over_time({window})) >= {MIN_WINDOW_SAMPLES})"
    )


def success_count_query(selector):
    return f"sum by (pod) ({covered_increase(f'{LATENCY}_count', selector)})"


def p95_query(selector):
    return f"histogram_quantile(0.95, sum by (le) (increase({LATENCY}_bucket{{{selector}}}[{WINDOW_MINUTES}m])))"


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


def query_rows(payload, result_type):
    data = payload["data"]
    if (
        payload["status"] != "success"
        or payload.get("warnings")
        or data["resultType"] != result_type
        or not isinstance(data["result"], list)
    ):
        raise ValueError("Incomplete Pusher Managed Prometheus response")
    return data["result"]


def vector(payload):
    return query_rows(payload, "vector")


class IncompletePodTelemetry(ValueError):
    """A serving pod is absent or has incomplete telemetry for the window."""


def pod_values(rows, pods):
    values = {}
    for row in rows:
        pod = row["metric"]["pod"]
        if pod in values:
            raise ValueError("Duplicate Pusher pod telemetry")
        values[pod] = count(row["value"][1])
    if values.keys() != pods:
        raise IncompletePodTelemetry("Pusher telemetry does not cover the serving pods")
    return values


def status_counts_by_pod(rows):
    by_pod = {}
    for row in rows:
        pod = row["metric"]["pod"]
        status_class = row["metric"]["status_class"]
        counts = by_pod.setdefault(pod, {})
        if status_class not in STATUS_CLASSES or status_class in counts:
            raise ValueError("Unexpected Pusher response status class")
        counts[status_class] = count(row["value"][1])
    return by_pod


def status_counts(rows, pods):
    by_pod = status_counts_by_pod(rows)
    if by_pod.keys() != pods or any(counts.keys() != STATUS_CLASSES for counts in by_pod.values()):
        raise IncompletePodTelemetry("Pusher HTTP counters do not cover the serving pods and status classes")
    return {status: sum(counts[status] for counts in by_pod.values()) for status in STATUS_CLASSES}


def scrape_age(query, selector, pods, max_age=MAX_SAMPLE_AGE_SECONDS):
    ages = pod_values(vector(query(scrape_query(selector))), pods)
    oldest = max(ages.values())
    if oldest > max_age:
        raise IncompletePodTelemetry("Pusher scrape telemetry is stale")
    return oldest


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


@dataclass(frozen=True)
class CandidateObservation(Observation):
    pod_template_hash: str
    cohort_pods: int


def observe(start, pods):
    """Read a settled production window from each full-window serving Pusher pod."""
    end = start + WINDOW_SECONDS
    prometheus = Prometheus()
    selector = selector_for(pods)
    rows = vector(prometheus.query(http_query(selector), end))
    if rows:
        scrape_age(lambda expression: prometheus.query(expression, end), selector, pods)
    return summarize(prometheus, start, selector, pods, rows, success_count_query(selector))


def candidate_selector(pod_hash):
    # PodMonitoring exports pod names, not the pod-template-hash label.
    if not re.fullmatch("[a-z0-9]+", pod_hash):
        raise PodCohortError("Invalid candidate ReplicaSet hash")
    return f'{SELECTOR},pod=~"{WORKLOAD}-{pod_hash}-[a-z0-9]+"'


def candidate_counters(prometheus, window, end):
    """Keep sample timestamps so a startup offset cannot hide an interior gap."""
    counters = {}
    buckets = {"+Inf"}
    for metric, label in ((METRIC, "status_class"), (f"{LATENCY}_count", None), (f"{LATENCY}_bucket", "le")):
        for row in query_rows(prometheus.query(metric + window, end), "matrix"):
            pod = row["metric"]["pod"]
            key = row["metric"][label] if label else None
            if label == "le":
                buckets.add(key)
            series = counters.setdefault(pod, {})
            if (label, key) in series:
                raise IncompletePodTelemetry("Duplicate candidate counter series")
            series[label, key] = [count(t) for t, _ in row["values"]]
    expected = {(None, None)} | {("status_class", status) for status in STATUS_CLASSES} | {("le", le) for le in buckets}
    for series in counters.values():
        if series.keys() != expected or any(ts != series[None, None] for ts in series.values()):
            raise IncompletePodTelemetry("Candidate status and histogram series do not align")
    return {pod: series[None, None] for pod, series in counters.items()}


def candidate_scrapes(rows, start, initial, survivors, counters):
    """Keep departed targets in the cohort, even when their last scrape is stale."""
    end = start + WINDOW_SECONDS
    stable = initial & survivors
    pods = set()
    times = set()
    for row in rows:
        pod = row["metric"]["pod"]
        successful = [count(t) for t, value in row["values"] if count(value) == 1]
        if not successful:
            continue
        if pod in pods:
            raise IncompletePodTelemetry("Duplicate candidate scrape series")
        if pod in stable and (
            len(successful) < MIN_WINDOW_SAMPLES
            or len(successful) != len(row["values"])
            or end - successful[-1] > MAX_SAMPLE_AGE_SECONDS
        ):
            raise IncompletePodTelemetry("Incomplete full-window candidate scrapes")
        # Managed Prometheus can emit up before the first counter sample on
        # a new target. Only that first successful scrape may be absent.
        measured = counters.get(pod, [])
        if len(measured) < 2:  # increase() would silently omit this pod.
            raise IncompletePodTelemetry("Insufficient candidate counter samples")
        if measured != successful and (pod in initial or measured != successful[1:]):
            raise IncompletePodTelemetry("Candidate counters do not cover successful scrapes")
        pods.add(pod)
        times.update(measured)
    boundaries = [start, *sorted(times), end]
    if not stable.issubset(pods) or any(b - a > MAX_SAMPLE_AGE_SECONDS for a, b in zip(boundaries, boundaries[1:])):
        raise IncompletePodTelemetry("Missing candidate cohort scrapes")
    return pods


def observe_candidate(start, pod_hash, initial, survivors):
    end = start + WINDOW_SECONDS
    prometheus = Prometheus()
    selector = candidate_selector(pod_hash)
    window = f"{{{selector}}}[{WINDOW_MINUTES}m]"
    # Range vectors include historical samples from targets no longer present.
    scrapes = query_rows(prometheus.query(f"up{window}", end), "matrix")
    if not scrapes:
        raise NoRequestRows("No candidate scrapes")
    counters = candidate_counters(prometheus, window, end)
    pods = candidate_scrapes(scrapes, start, initial, survivors, counters)
    http = f"sum by (pod, status_class) (increase({METRIC}{window}))"
    latency = f"sum by (pod) (increase({LATENCY}_count{window}))"
    observation = summarize(prometheus, start, selector, pods, vector(prometheus.query(http, end)), latency)
    return CandidateObservation(**asdict(observation), pod_template_hash=pod_hash, cohort_pods=len(pods))


def summarize(prometheus, start, selector, pods, rows, latency_query):
    end = start + WINDOW_SECONDS
    if not rows:
        raise NoRequestRows("No production Pusher request series in Managed Prometheus")
    by_class = status_counts(rows, pods)
    requests = sum(by_class.values())
    minimum = policy_for("backend")["minimum_requests"]
    if requests < minimum:
        raise ValueError("Insufficient production Pusher request telemetry")

    latency_samples = sum(pod_values(vector(prometheus.query(latency_query, end)), pods).values())
    if latency_samples < minimum:
        raise ValueError("Insufficient production Pusher latency telemetry")
    p95_ms = 1000 * scalar(vector(prometheus.query(p95_query(selector), end)))
    return Observation(start, end, requests, by_class["5xx"], by_class["4xx"], latency_samples, p95_ms)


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
