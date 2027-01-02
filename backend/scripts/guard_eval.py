#!/usr/bin/env python3
"""Score Cloud Run 5xx in one settled window."""

import argparse
from collections import Counter, deque
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
from subprocess import TimeoutExpired
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from train_readback import Reader, Refused

CONFIG = Path(__file__).resolve().parents[1] / "cloud-run-guard.json"
EXIT = {"PASS": 0, "TRIP": 1, "NO_COMPARATOR": 3, "INSUFFICIENT_DATA": 4}
CLASSES = {"1xx", "2xx", "3xx", "4xx", "5xx"}
REQUEST_COUNT = "run.googleapis.com/request_count"
MONITORING_PAGE_BUDGET = 8
NAME = re.compile(r"[a-z][a-z0-9-]{0,62}")
LOG_PAGE_SIZE = 10_000
LOG_PAGE_BUDGET = 24
# Logs Viewer reads this view; _AllLogs needs a private-log grant (SCA-3589).
LOG_VIEW = "buckets/_Default/views/_Default"
# Like 2xx and 3xx, production 429 request logs are sampled at 10%.
SAMPLED_CLIENT_STATUSES = (429,)
# A designed-refusal record is written while its request is in flight. Its
# timestamp can sit this far from the request log's on either side.
REFUSAL_RECORD_SLACK_SECONDS = 120
RECORD_NAME = re.compile(r"[a-z][a-z0-9_]{0,62}")
TRACE_ID = re.compile(r"[0-9a-f]{32}")


class LogPageBudgetExceeded(ValueError):
    pass


class RefusalRecordsUnreconciled(ValueError):
    """Designed-refusal records cannot be matched to the request logs they claim."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def designed_refusals(route):
    """Return (record name, statuses) for a route that logs designed refusals, else None."""
    if "refusal_statuses" in route:
        # The blanket status exclusion hid real 503s; a stale config must not revive it.
        raise ValueError("refusal_statuses is retired; use designed_refusals")
    spec = route.get("designed_refusals")
    if spec is None:
        return None
    if not isinstance(spec, dict) or set(spec) != {"record", "statuses"}:
        raise ValueError("invalid designed_refusals")
    statuses = spec["statuses"]
    if (
        type(spec["record"]) is not str
        or not RECORD_NAME.fullmatch(spec["record"])
        or not isinstance(statuses, list)
        or not statuses
        or len(set(statuses)) != len(statuses)
        or any(type(status) is not int or not 500 <= status < 600 for status in statuses)
    ):
        raise ValueError("invalid designed_refusals")
    return spec["record"], tuple(statuses)


def policy_for(service, route_names=None):
    policy = json.loads(CONFIG.read_text(encoding="utf-8"))
    routes = policy.pop("services")[service]
    plugins_cap = policy.pop("plugins_maximum_5xx_rate", None)
    if service == "plugins":
        if type(plugins_cap) not in (int, float) or not 0 < plugins_cap < 1:
            raise ValueError("invalid plugins 5xx cap")
        policy["maximum_5xx_rate"] = plugins_cap
    budgets = policy.pop("log_page_budgets", {})
    if not isinstance(budgets, dict) or any(
        type(pages) is not int or not 0 < pages <= 200 for pages in budgets.values()
    ):
        raise ValueError("invalid log page budget")
    policy["log_page_budget"] = budgets.get(service, LOG_PAGE_BUDGET)
    integers = (
        "success_log_weight",
        "rate_limited_log_weight",
        "settle_seconds",
        "minimum_requests",
        "minimum_effective_requests",
        "minimum_candidate_errors",
    )
    if any(type(policy[key]) is not int or policy[key] <= 0 for key in integers):
        raise ValueError("invalid guard count or delay")
    if not (
        policy["settle_seconds"] % 60 == 0
        and policy["relative_increase"] > 0
        and math.isfinite(policy["relative_increase"])
        and 0 < policy["alpha"] < 0.5
    ):
        raise ValueError("invalid guard delay, relative margin or alpha")
    if policy["settle_seconds"] < REFUSAL_RECORD_SLACK_SECONDS:
        raise ValueError("settle delay shorter than refusal record slack")
    identities = set()
    for name, route in routes.items():
        method, path = route["method"], route["path"]
        identity = method, path
        if (
            not NAME.fullmatch(name)
            or name == "service"
            or method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
            or not re.fullmatch(r"/[a-z0-9/_-]+", path)
            or identity in identities
        ):
            raise ValueError("invalid or duplicate guard route")
        designed_refusals(route)
        identities.add(identity)
    if route_names is not None and not set(route_names) <= routes.keys():
        raise ValueError("unknown route")
    # Always read refusals so even a service-only score can subtract them.
    policy["routes"] = {
        name: route
        for name, route in routes.items()
        if route_names is None or name in route_names or designed_refusals(route)
    }
    policy["scored_routes"] = list(routes) if route_names is None else list(dict.fromkeys(route_names))
    policy["required_routes"] = [] if route_names is None else policy["scored_routes"]
    return policy


def stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value):
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.utcoffset() is None:
        raise ValueError("timestamp needs a timezone")
    return timestamp.timestamp()


def parse_window(value):
    start, end = map(parse_time, value.split("/"))
    if start % 60 or end % 60 or not 300 <= end - start <= 3600:
        raise ValueError("window must span 5 to 60 whole minutes on minute boundaries")
    return int(start), int(end)


def count(value):
    result = float(value)
    if type(value) is bool or not math.isfinite(result) or result < 0:
        raise ValueError("invalid count")
    return result


@dataclass(frozen=True)
class Population:
    requests: float
    errors: float
    clients: float
    excluded: float = 0
    weight: int = 1
    population_note: str | None = None

    @property
    def rate(self):
        return self.errors / self.requests if self.requests else None

    def report(self):
        result = {
            "requests": self.requests,
            "5xx": self.errors,
            "4xx": self.clients,
            "excluded_5xx": self.excluded,
            "5xx_rate": self.rate,
            "4xx_rate": self.clients / self.requests if self.requests else None,
        }
        if self.population_note is not None:
            result["population_note"] = self.population_note
        return result


def log_weights(policy):
    return policy["success_log_weight"], policy["rate_limited_log_weight"]


def service_population(side, weights):
    classes = side["service"]
    total = sum(count(value) for value in classes.values())
    if "service_logs" not in side:
        # Historical offline fixtures carry preaggregated status classes.
        return Population(total, count(classes.get("5xx", 0)), count(classes.get("4xx", 0)))
    logged = route_population(side["service_logs"], weights, {})
    if logged.errors > total:
        return replace(logged, population_note="log_total_used_logged_5xx_exceeds_gmp_total")
    return Population(total, logged.errors, logged.clients)


def route_population(statuses, weights, refusal_records):
    """Weight sampled log classes back to request counts. Unsampled 4xx/5xx count once.

    Only 5xx matched to a designed-refusal record are excluded. ``refusal_records``
    maps status to the number of designed-refusal records matched to this route,
    revision and window. More records than observed responses of that status
    cannot be reconciled and never clamp.
    """
    success_weight, limited_weight = weights
    successes = clients = errors = excluded = 0
    observed = Counter()
    for status, value in statuses.items():
        status, value = int(status), count(value)
        if 200 <= status < 400:
            successes += value
        elif status in SAMPLED_CLIENT_STATUSES:
            clients += limited_weight * value
        elif 400 <= status < 500:
            clients += value
        elif 500 <= status < 600:
            errors += value
            observed[status] += value
        else:
            raise ValueError("invalid route status")
    for status, records in refusal_records.items():
        status, records = int(status), count(records)
        if not 500 <= status < 600:
            raise RefusalRecordsUnreconciled("non_5xx_refusal_record")
        if records > observed[status]:
            raise RefusalRecordsUnreconciled("records_exceed_route_responses")
        excluded += records
    weight = max(success_weight, limited_weight)
    return Population(success_weight * successes + clients + errors, errors - excluded, clients, excluded, weight)


def compare(candidate, inverse, policy, alpha):
    row = {"candidate": candidate.report(), "inverse": inverse.report(), "p_value": None}
    if not inverse.requests:
        return dict(row, verdict="NO_COMPARATOR")
    # Bound the effective sample size by treating every request as weighted
    # at the maximum weight. Upweighted logs cannot become independent trials.
    nc, ni = (pop.requests / pop.weight for pop in (candidate, inverse))
    if (
        min(candidate.requests, inverse.requests) < policy["minimum_requests"]
        or min(nc, ni) < policy["minimum_effective_requests"]
    ):
        return dict(row, verdict="INSUFFICIENT_DATA")
    delta = candidate.rate - inverse.rate
    if delta <= inverse.rate * policy["relative_increase"]:
        return dict(row, verdict="PASS")
    if candidate.errors < policy["minimum_candidate_errors"]:
        return dict(row, verdict="PASS")
    pooled = (nc * candidate.rate + ni * inverse.rate) / (nc + ni)
    variance = pooled * (1 - pooled) * (1 / nc + 1 / ni)
    p_value = math.erfc(delta / math.sqrt(2 * variance)) / 2
    return dict(row, p_value=p_value, verdict="TRIP" if p_value <= alpha else "PASS")


def evaluate_plugins(policy, candidate, inverse=None):
    candidate = service_population({"service": candidate}, log_weights(policy))
    absolute = {"candidate": candidate.report(), "maximum_5xx_rate": policy["maximum_5xx_rate"]}
    if candidate.requests < policy["minimum_requests"]:
        absolute["verdict"] = "INSUFFICIENT_DATA"
    else:
        absolute["verdict"] = "TRIP" if candidate.rate > policy["maximum_5xx_rate"] else "PASS"
    checks = {"absolute": absolute}
    if inverse is not None:
        inverse = service_population({"service": inverse}, log_weights(policy))
        checks["service"] = compare(candidate, inverse, policy, policy["alpha"])
    # A sufficiently sampled candidate can trip its cap even with no donor.
    verdict = next(
        verdict
        for verdict in ("TRIP", "NO_COMPARATOR", "INSUFFICIENT_DATA", "PASS")
        if any(check["verdict"] == verdict for check in checks.values())
    )
    return {"verdict": verdict, "checks": checks}


def evaluate(policy, candidate, inverse, *, raw_routes=()):
    """Evaluate aggregate inputs in candidate/inverse order.

    Each input contains service response classes, service log statuses when
    available, per-route HTTP statuses from a single window and, for routes
    with designed refusals, ``refusal_records`` (route -> status -> records
    matched to that revision, route and window). Missing route buckets
    represent zero after a complete log read. Only matched designed refusals
    leave the 5xx numerator; they stay in the denominator as observed requests.
    Records that cannot be reconciled hold with INSUFFICIENT_DATA.
    """
    weights = log_weights(policy)
    service_pair = [service_population(side, weights) for side in (candidate, inverse)]
    if not service_pair[1].requests:
        # Report the service counts without a separate route read for refusals.
        row = compare(*service_pair, policy, policy["alpha"])
        return {"verdict": "NO_COMPARATOR", "checks": {"service": row}}
    routes = policy["routes"]
    try:
        route_pairs = {
            name: [
                route_population(side["routes"].get(name, {}), weights, refusal_records(side, name, route))
                for side in (candidate, inverse)
            ]
            for name, route in routes.items()
        }
    except RefusalRecordsUnreconciled as error:
        return {"verdict": "INSUFFICIENT_DATA", "reason": "refusal_records_" + error.reason, "checks": {}}
    for index, population in enumerate(service_pair):
        excluded = sum(pair[index].excluded for pair in route_pairs.values())
        if excluded > population.errors:
            return {"verdict": "INSUFFICIENT_DATA", "reason": "refusal_records_exceed_service_5xx", "checks": {}}
        # Validate even the matches we will not subtract on mixed pairs.
        excluded -= sum(route_pairs[name][index].excluded for name in raw_routes)
        service_pair[index] = replace(population, errors=population.errors - excluded, excluded=excluded)
    for name in raw_routes:
        route_pairs[name] = [replace(pop, errors=pop.errors + pop.excluded, excluded=0) for pop in route_pairs[name]]
    scored = policy["scored_routes"]
    alpha = policy["alpha"] / (1 + len(scored))
    checks = {"service": compare(*service_pair, policy, alpha)}
    for name in scored:
        checks[name] = compare(*route_pairs[name], policy, alpha)
    required = ["service", *policy["required_routes"]]
    if any(row["verdict"] == "TRIP" for row in checks.values()):
        verdict = "TRIP"
    elif any(checks[name]["verdict"] != "PASS" for name in required):
        verdict = "INSUFFICIENT_DATA"
    else:
        verdict = "PASS"
    return {"verdict": verdict, "checks": checks}


def refusal_records(side, name, route):
    spec = designed_refusals(route)
    if spec is None:
        return {}
    statuses = side["routes"].get(name, {})
    if "refusal_records" not in side:
        # A refusal route with refusal-status responses needs its record read.
        if any(int(status) in spec[1] and count(value) for status, value in statuses.items()):
            raise RefusalRecordsUnreconciled("unread")
        return {}
    records = side["refusal_records"].get(name, {})
    if any(int(status) not in spec[1] for status in records):
        raise RefusalRecordsUnreconciled("undeclared_status")
    return records


def log_time(value):
    """Parse a Cloud Logging RFC 3339 timestamp, which may carry nanoseconds."""
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z", value)
    if not match:
        raise ValueError("invalid Logging timestamp")
    whole = datetime.fromisoformat(match[1] + "+00:00").timestamp()
    return whole + (float(match[2]) if match[2] else 0)


def trace_id(value):
    """Return the 32-hex trace id from a request log trace or an X-Cloud-Trace-Context value."""
    if not isinstance(value, str):
        return None
    tail = value.rsplit("/traces/", 1)[-1]
    return tail if TRACE_ID.fullmatch(tail) else None


class Telemetry:
    def __init__(self, reader, project, region, log_page_budget=LOG_PAGE_BUDGET):
        self.reader = reader
        self.project = project
        self.region = region
        self.token = None
        self.log_pages_left = log_page_budget
        self.monitoring_pages_left = MONITORING_PAGE_BUDGET

    def request(self, url, params, body=None):
        if self.token is None:
            self.token = self.reader.run(["gcloud", "auth", "print-access-token"]).strip()
        if not self.token:
            raise ValueError("missing token")
        request = urllib.request.Request(
            url + "?" + urllib.parse.urlencode(params),
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=self.reader.remaining()) as response:
            return json.load(response)

    def service_counts(self, service, candidate, inverse, start, end):
        selector = (
            f'monitored_resource="cloud_run_revision",project_id="{self.project}",'
            f'location="{self.region}",service_name="{service}",'
            f'revision_name=~"{candidate}|{inverse}"'
        )
        query = (
            "sum by (revision_name, response_code_class) "
            f"(increase(run_googleapis_com:request_count{{{selector}}}[{end - start}s]))"
        )
        url = f"https://monitoring.googleapis.com/v1/projects/{self.project}/location/global/" "prometheus/api/v1/query"
        response = self.request(url, {"query": query, "time": end})
        data = response["data"]
        if response["status"] != "success" or response.get("warnings") or data["resultType"] != "vector":
            raise ValueError("incomplete GMP evidence")
        result = {candidate: {}, inverse: {}}
        for row in data["result"]:
            labels = row["metric"]
            revision, status = labels["revision_name"], labels["response_code_class"]
            sample_time, value = row["value"]
            if revision not in result or status not in CLASSES or status in result[revision] or sample_time != end:
                raise ValueError("unexpected GMP series")
            result[revision][status] = count(value)
        return result

    def plugins_counts(self, revision, start, end):
        """Read native DELTA counts, assigning each point by its end timestamp."""
        result = Counter()
        filter_parts = (
            f'metric.type = "{REQUEST_COUNT}"',
            'resource.type = "cloud_run_revision"',
            f'resource.labels.project_id = "{self.project}"',
            f'resource.labels.location = "{self.region}"',
            'resource.labels.service_name = "plugins"',
            f'resource.labels.revision_name = "{revision}"',
        )
        url = f"https://monitoring.googleapis.com/v3/projects/{self.project}/timeSeries"
        params = {
            "filter": " AND ".join(filter_parts),
            "interval.startTime": stamp(start),
            "interval.endTime": stamp(end),
            "view": "FULL",
            "pageSize": 10_000,
        }
        seen_tokens, seen_points = set(), set()
        while self.monitoring_pages_left:
            self.monitoring_pages_left -= 1
            response = self.request(url, params)
            if response.get("executionErrors") or response.get("unreachable"):
                raise ValueError("incomplete Monitoring response")
            for series in response.get("timeSeries", []):
                resource, metric = series["resource"], series["metric"]
                labels = resource["labels"]
                status = metric["labels"]["response_code_class"]
                if (
                    resource["type"] != "cloud_run_revision"
                    or (labels["project_id"], labels["location"], labels["service_name"])
                    != (self.project, self.region, "plugins")
                    or labels["revision_name"] != revision
                    or metric["type"] != REQUEST_COUNT
                    or status not in CLASSES
                ):
                    raise ValueError("unexpected Monitoring series")
                series_key = (tuple(sorted(labels.items())), tuple(sorted(metric["labels"].items())))
                for point in series["points"]:
                    interval = point["interval"]
                    point_start = parse_time(interval["startTime"])
                    point_end = parse_time(interval["endTime"])
                    key = (series_key, point_end)
                    value = int(point["value"]["int64Value"])
                    # The first point can start before the window by one sample period.
                    if not (start < point_end <= end and 0 < point_end - point_start <= 60) or value < 0:
                        raise ValueError("unexpected Monitoring point")
                    if key in seen_points:
                        raise ValueError("duplicate Monitoring point")
                    seen_points.add(key)
                    result[status] += value
            token = response.get("nextPageToken")
            if not token:
                return result
            if token in seen_tokens:
                raise ValueError("repeated Monitoring page")
            seen_tokens.add(token)
            params["pageToken"] = token
        raise ValueError("Monitoring page budget exhausted")

    def route_counts(self, service, candidate, inverse, start, end, route):
        return self.log_counts(service, (candidate, inverse), start, end, 200, 600, route=route)

    def log_counts(self, service, revisions, start, end, minimum_status, maximum_status, *, route=None):
        result = {revision: {} for revision in revisions}
        filters = self.request_filters(service, revisions, start, end, minimum_status, maximum_status, route)
        for row in self.entries(filters, "entries(resource/labels,httpRequest/status),nextPageToken"):
            revision = row["resource"]["labels"]["revision_name"]
            status = row["httpRequest"]["status"]
            if type(status) is not int or not (minimum_status <= status < maximum_status):
                raise ValueError("invalid Logging status")
            counts = result[revision]
            counts[status] = counts.get(status, 0) + 1
        return result

    def request_filters(self, service, revisions, start, end, minimum_status, maximum_status, route=None):
        # Project infrastructure labels and status. Apply any route predicate on the server.
        filters = [
            f'logName="projects/{self.project}/logs/run.googleapis.com%2Frequests"',
            *self.revision_filters(service, revisions, start, end),
            f'httpRequest.status>={minimum_status}',
            f'httpRequest.status<{maximum_status}',
        ]
        if route is not None:
            # Policy paths contain only literal RE2 characters. Cloud Logging can zero-match escaped hyphens.
            path = r"^https?://[^/?#]+" + route["path"] + r"/?(?:[?#]|$)"
            filters.extend(
                (f'httpRequest.requestMethod="{route["method"]}"', f'httpRequest.requestUrl =~ {json.dumps(path)}')
            )
        return filters

    def revision_filters(self, service, revisions, start, end):
        revisions_filter = " OR ".join(f'resource.labels.revision_name="{revision}"' for revision in revisions)
        return [
            'resource.type="cloud_run_revision"',
            f'resource.labels.project_id="{self.project}"',
            f'resource.labels.location="{self.region}"',
            f'resource.labels.service_name="{service}"',
            f'({revisions_filter})',
            f'timestamp>"{stamp(start)}"',
            f'timestamp<="{stamp(end)}"',
        ]

    def entries(self, filters, fields):
        """Yield every entry for the filter, spending the evaluator's shared page budget."""
        project = f"projects/{self.project}"
        body = {
            "resourceNames": [f"{project}/locations/global/{LOG_VIEW}"],
            "filter": " AND ".join(filters),
            "pageSize": LOG_PAGE_SIZE,
        }
        seen_tokens = set()
        while self.log_pages_left:
            self.log_pages_left -= 1
            response = self.request("https://logging.googleapis.com/v2/entries:list", {"fields": fields}, body)
            yield from response.get("entries", [])
            token = response.get("nextPageToken")
            if not token:
                return
            if token in seen_tokens:
                raise ValueError("repeated Logging page")
            seen_tokens.add(token)
            body["pageToken"] = token
        raise LogPageBudgetExceeded("Logging page budget exhausted")

    def refusal_counts(self, service, candidate, inverse, start, end, route):
        """Count designed-refusal records matched one-to-one to this route's request logs.

        A record matches when its trace id names a request log on the same
        revision and route, inside the window, with the record's status. The
        records are read with a slack on both sides of the window, because a
        record and its request log are stamped at different moments. An
        unmatched record inside the window's core, a record that names the
        other revision or a different status, a duplicate record and a record
        that does not parse cannot be reconciled and raise instead of clamping.
        """
        record, statuses = designed_refusals(route)
        revisions = (candidate, inverse)
        responses = {revision: {} for revision in revisions}
        status_filter = " OR ".join(f"httpRequest.status={status}" for status in statuses)
        filters = [*self.request_filters(service, revisions, start, end, 500, 600, route), f"({status_filter})"]
        for row in self.entries(filters, "entries(resource/labels,httpRequest/status,trace),nextPageToken"):
            revision, status = row["resource"]["labels"]["revision_name"], row["httpRequest"]["status"]
            if status not in statuses:
                raise ValueError("invalid Logging status")
            trace = trace_id(row.get("trace"))
            if trace is None:
                continue  # Unmatchable: the response stays an error.
            if trace in responses[revision]:
                raise RefusalRecordsUnreconciled("duplicate_request_trace")
            responses[revision][trace] = status

        slack = REFUSAL_RECORD_SLACK_SECONDS
        # Both historical text formats were subject to stdout sampling.
        prefix = rf"(?:^|[\s:]){re.escape(record)}"
        suffix = r"reason=[a-z0-9_]+ trace=([0-9a-f]{32})\s*$"
        designed_pattern = re.compile(prefix + r" status=(\d{3}) class=designed " + suffix)
        legacy_pattern = re.compile(prefix + r" uid=\S+ status=(\d{3}) " + suffix)
        text_status = " OR ".join(f'textPayload:"status={status}"' for status in statuses)
        filters = [
            f'logName="projects/{self.project}/logs/run.googleapis.com%2Fstdout"',
            *self.revision_filters(service, revisions, start - slack, end + slack),
            f'((textPayload:"{record} " AND ({text_status})) OR jsonPayload.event="{record}")',
        ]
        matched = {revision: Counter() for revision in revisions}
        claimed = set()
        structured = set()
        saw_text = False
        fields = "entries(resource/labels,textPayload,jsonPayload,timestamp),nextPageToken"
        for row in self.entries(filters, fields):
            revision = row["resource"]["labels"]["revision_name"]
            if revision not in responses:
                raise RefusalRecordsUnreconciled("unparseable_record")
            if "jsonPayload" in row:
                data = row["jsonPayload"]
                if (
                    not isinstance(data, dict)
                    or data.get("event") != record
                    or data.get("class") != "designed"
                    or type(data.get("status")) is not int
                    or not 100 <= data["status"] <= 599
                    or not isinstance(data.get("reason"), str)
                    or not re.fullmatch(r"[a-z0-9_]{1,64}", data["reason"])
                    or not isinstance(data.get("trace"), str)
                    or not re.fullmatch(r"[0-9a-f]{32}", data["trace"])
                ):
                    raise RefusalRecordsUnreconciled("unparseable_record")
                status, trace = data["status"], data["trace"]
                structured.add(revision)
            else:
                payload = row.get("textPayload") or ""
                match = designed_pattern.search(payload) or legacy_pattern.search(payload)
                if match is None:
                    raise RefusalRecordsUnreconciled("unparseable_record")
                status, trace = int(match[1]), match[2]
                saw_text = True
            if status not in statuses:
                continue  # A designed refusal of another status, outside this policy.
            if (revision, trace) in claimed:
                raise RefusalRecordsUnreconciled("duplicate_record")
            other = inverse if revision == candidate else candidate
            if trace in responses[revision]:
                if responses[revision][trace] != status:
                    raise RefusalRecordsUnreconciled("status_mismatch")
                claimed.add((revision, trace))
                matched[revision][status] += 1
            elif trace in responses[other]:
                raise RefusalRecordsUnreconciled("revision_mismatch")
            elif start + slack < log_time(row["timestamp"]) <= end - slack:
                # Its request must sit in this window on this route; it does not.
                raise RefusalRecordsUnreconciled("unmatched_record")
        # No surviving text also fits a sampled incumbent. Require positive
        # evidence on both revisions before trusting structured exclusions.
        mixed = bool(structured) and (saw_text or len(structured) != 2)
        return {revision: dict(counts) for revision, counts in matched.items()}, mixed


# The public backend target is also used by the API edge monitoring policies.
BACKEND_EDGE = "custom-domains-api-omi-me-backend-49a4-be"
BACKEND_LATENCY = "run.googleapis.com/request_latency/e2e_latencies"
ACTIVE_INSTANCES = "run.googleapis.com/container/instance_count"
# The production backend deploy action registers a 100-instance revision cap.
BACKEND_INSTANCE_CAP = 100
BACKEND_ACTIVE_LIMIT = BACKEND_INSTANCE_CAP * 90 // 100
# Stage bars. Each was backtested on 45h of one production revision against
# itself (2026-12-10/11, 2,663 minutes, runs of 125 scored minutes) and against
# the regressions in test_cloud_run_holdback_scripts.py.
STAGE_BASELINE_MINUTES = 30  # pooled: one baseline minute at +25% failed 98% of runs
STAGE_READ_ATTEMPTS = 3
STAGE_READ_PAUSE_SECONDS = 20
# A run scores about 125 minutes, so each minute is tested at a hundredth of the
# policy alpha: at the full alpha the same-minute checks alone failed 3% of runs.
STAGE_ALPHA_DIVISOR = 100
# relative_increase handed to compare(). Arms split in the same minute differ by
# chance only, so 5xx keeps the service policy there and is not listed.
STAGE_BARS = {
    "same_minute_slow": 0.5,  # x1.5 of the donor arm
    "baseline_slow": 0.5,  # x1.5 of the pooled baseline
    "baseline_errors": 4.0,  # x5: x3 failed 29% of runs
    "baseline_edge": 5.0,  # x6: 0.5% of runs
}
# Shares no comparison can raise: about twice the worst production minute.
STAGE_CEILINGS = {"errors": 0.02, "slow": 0.20, "edge": 0.02}
# Edge 429s come in one-minute bursts (4.9% worst) that no baseline predicts, so
# they are held to a ceiling over five minutes (1.7% worst) instead.
STAGE_THROTTLE_MINUTES = 5
STAGE_THROTTLE_CEILING = 0.03


def backend_points(telemetry, metric, resource, labels, start, end, *, delta=True):
    filters = [f'metric.type = "{metric}"', f'resource.type = "{resource}"']
    filters += [f'{key} = "{value}"' for key, value in labels.items()]
    params = {
        "filter": " AND ".join(filters),
        "interval.startTime": stamp(start),
        "interval.endTime": stamp(end),
        "view": "FULL",
        "pageSize": 10000,
    }
    url = f"https://monitoring.googleapis.com/v3/projects/{telemetry.project}/timeSeries"
    seen_tokens, seen_points = set(), set()
    while telemetry.monitoring_pages_left:
        telemetry.monitoring_pages_left -= 1
        response = telemetry.request(url, params)
        if response.get("executionErrors") or response.get("unreachable"):
            raise ValueError("incomplete_backend_stage_metrics")
        for series in response.get("timeSeries", []):
            resource_labels = series["resource"]["labels"]
            metric_labels = series["metric"]["labels"]
            if (
                series["resource"]["type"] != resource
                or series["metric"]["type"] != metric
                or any(
                    (resource_labels if key.startswith("resource.") else metric_labels).get(key.rsplit(".", 1)[1])
                    != value
                    for key, value in labels.items()
                )
            ):
                raise ValueError("unexpected_backend_stage_series")
            series_key = tuple(sorted(resource_labels.items())), tuple(sorted(metric_labels.items()))
            for point in series["points"]:
                interval = point["interval"]
                minute = parse_time(interval["endTime"])
                key = series_key, minute
                if not start < minute <= end or minute % 60 or key in seen_points:
                    raise ValueError("unexpected_backend_stage_point")
                seen_points.add(key)
                # Monitoring starts a delta point just after the previous one ends (21:13:00.001Z).
                if delta and not minute - 60 <= parse_time(interval["startTime"]) < minute - 59:
                    raise ValueError("unexpected_backend_stage_interval")
                yield minute, resource_labels, metric_labels, point["value"]
        token = response.get("nextPageToken")
        if not token:
            return
        if token in seen_tokens:
            raise ValueError("backend_stage_pagination_loop")
        seen_tokens.add(token)
        params["pageToken"] = token
    raise ValueError("backend_stage_page_budget")


def latency_buckets(distribution):
    """Count only buckets whose upper bound proves every request took under 5s."""
    options = distribution["bucketOptions"]
    # Monitoring omits zero-valued fields: a minute with no samples has neither key.
    counts = [int(value) for value in distribution.get("bucketCounts", [])]
    total = int(distribution.get("count", 0))
    if "explicitBuckets" in options:
        bounds = options["explicitBuckets"]["bounds"]
    elif "exponentialBuckets" in options:
        buckets = options["exponentialBuckets"]
        bounds = [buckets["scale"] * buckets["growthFactor"] ** i for i in range(buckets["numFiniteBuckets"] + 1)]
    else:
        buckets = options["linearBuckets"]
        bounds = [buckets["offset"] + buckets["width"] * i for i in range(buckets["numFiniteBuckets"] + 1)]
    if (
        len(counts) > len(bounds) + 1
        or sum(counts) != total
        or any(value < 0 for value in counts)
        or any(not math.isfinite(bound) for bound in bounds)
        or any(b <= a for a, b in zip(bounds, bounds[1:]))
    ):
        raise ValueError("invalid_backend_latency_histogram")
    return total, sum(value for value, upper in zip(counts, bounds) if upper <= 5000)


def backend_stage_metrics(telemetry, revisions, start, end):
    project = {"resource.labels.project_id": telemetry.project}
    backend = {
        **project,
        "resource.labels.location": telemetry.region,
        "resource.labels.service_name": "backend",
    }
    latency = {}
    for revision in revisions:
        labels = {**backend, "resource.labels.revision_name": revision}
        requests, fast, errors = Counter(), Counter(), Counter()
        for minute, _, metric, point in backend_points(
            telemetry, BACKEND_LATENCY, "cloud_run_revision", labels, start, end
        ):
            total, below = latency_buckets(point["distributionValue"])
            requests[minute] += total
            fast[minute] += below
            if 500 <= int(metric["response_code"]) < 600:
                errors[minute] += total
        latency[revision] = (requests, fast, errors)

    active, observed_revisions = Counter(), {}
    for minute, resource, _, point in backend_points(
        telemetry,
        ACTIVE_INSTANCES,
        "cloud_run_revision",
        {**backend, "metric.labels.state": "active"},
        start,
        end,
        delta=False,
    ):
        instances = int(point["int64Value"])
        if instances < 0:
            raise ValueError("invalid_backend_instance_count")
        active[minute] += instances
        observed_revisions.setdefault(minute, set()).add(resource["revision_name"])

    edge_requests, edge_errors, edge_throttled = Counter(), Counter(), Counter()
    for minute, _, metric, point in backend_points(
        telemetry,
        "loadbalancing.googleapis.com/https/request_count",
        "https_lb_rule",
        {**project, "resource.labels.backend_target_name": BACKEND_EDGE},
        start,
        end,
    ):
        requests = int(point["int64Value"])
        if requests < 0:
            raise ValueError("invalid_backend_edge_count")
        edge_requests[minute] += requests
        status = int(metric["response_code"])
        if status == 429:
            edge_throttled[minute] += requests
        elif 500 <= status < 600:
            edge_errors[minute] += requests

    return [
        (
            {
                revision: (counts[minute], fast[minute], errors[minute])
                for revision, (counts, fast, errors) in latency.items()
            },
            active[minute],
            observed_revisions.get(minute, set()),
            Population(edge_requests[minute], edge_errors[minute], 0),
            edge_throttled[minute],
        )
        for minute in range(start + 60, end + 1, 60)
    ]


class BackendStageGuard:
    """Score exact post-convergence minutes using the saved pre-move baseline."""

    def __init__(self, telemetry_factory, candidate, donor, inverse, sleep=time.sleep):
        self.telemetry_factory = telemetry_factory
        self.sleep = sleep
        self.candidate = candidate
        self.donor = donor
        self.inverse = set(inverse)
        self.policy = policy_for("backend")
        self.baseline = None
        self.throttle = deque(maxlen=STAGE_THROTTLE_MINUTES)

    def read(self, revisions, start, end):
        # An incomplete answer says nothing about the candidate. Monitoring gave one
        # 4.5 minutes after a minute closed and a whole one on the next read.
        for attempt in range(1, STAGE_READ_ATTEMPTS + 1):
            try:
                return backend_stage_metrics(
                    self.telemetry_factory(), revisions, int(start.timestamp()), int(end.timestamp())
                )
            except ValueError as error:
                if str(error) != "incomplete_backend_stage_metrics" or attempt == STAGE_READ_ATTEMPTS:
                    raise
                self.sleep(STAGE_READ_PAUSE_SECONDS)

    def capture(self, start, end):
        minutes = self.read((self.donor,), start, end)
        if end - start != timedelta(minutes=STAGE_BASELINE_MINUTES) or any(
            not self.inverse <= observed
            or not 0 < active < BACKEND_ACTIVE_LIMIT
            or min(arms[self.donor][0], edge.requests) < self.policy["minimum_requests"]
            for arms, active, observed, edge, _ in minutes
        ):
            raise RuntimeError("backend_stage_baseline_unproved")
        donor = tuple(sum(arms[self.donor][index] for arms, *_ in minutes) for index in range(3))
        edge = Population(sum(row[3].requests for row in minutes), sum(row[3].errors for row in minutes), 0)
        self.baseline = donor, minutes[-1][1], edge
        self.throttle.clear()
        self.throttle.extend((row[3].requests, row[4]) for row in minutes)

    def exceeds(self, candidate, comparator, bar=None):
        policy = self.policy if bar is None else dict(self.policy, relative_increase=STAGE_BARS[bar])
        alpha = policy["alpha"] / STAGE_ALPHA_DIVISOR
        return compare(Population(*candidate, 0), Population(*comparator, 0), policy, alpha)["verdict"] != "PASS"

    def score(self, traffic, start, end):
        revisions = (self.candidate, self.donor) if self.donor in traffic else (self.candidate,)
        (base_total, base_fast, base_errors), baseline_active, baseline_edge = self.baseline
        for offset, (arms, active, observed, edge, throttled) in enumerate(self.read(revisions, start, end), 1):
            total, fast, errors = arms[self.candidate]
            other_total, other_fast, other_errors = arms.get(self.donor, self.baseline[0])
            self.throttle.append((edge.requests, throttled))
            window_requests, window_throttled = map(sum, zip(*self.throttle))
            report = {
                "share": traffic[self.candidate],
                "minute": int(start.timestamp()) + offset * 60,
                "requests": total,
                "requests_under_5s": fast,
                "errors": errors,
                "comparator_requests": other_total,
                "comparator_under_5s": other_fast,
                "comparator_errors": other_errors,
                "edge_requests": edge.requests,
                "edge_errors": edge.errors,
                "edge_throttled": throttled,
                "active_instances": active,
                "extra_active_instance_minutes": max(0, active - baseline_active),
            }
            print("BACKEND_STAGE " + json.dumps(report, sort_keys=True), file=sys.stderr)
            if (
                not set(traffic) <= observed
                or not 0 < active < BACKEND_ACTIVE_LIMIT
                or min(total, edge.requests) < self.policy["minimum_requests"]
                or errors > total * STAGE_CEILINGS["errors"]
                or total - fast > total * STAGE_CEILINGS["slow"]
                or edge.errors > edge.requests * STAGE_CEILINGS["edge"]
                or window_throttled > window_requests * STAGE_THROTTLE_CEILING
                # Against the donor arm of the same minute, while it has traffic.
                or self.donor in arms
                and (
                    self.exceeds((total, errors), (other_total, other_errors))
                    or self.exceeds((total, total - fast), (other_total, other_total - other_fast), "same_minute_slow")
                )
                # Against the pooled baseline, at every stage.
                or self.exceeds((total, errors), (base_total, base_errors), "baseline_errors")
                or self.exceeds((total, total - fast), (base_total, base_total - base_fast), "baseline_slow")
                or self.exceeds(
                    (edge.requests, edge.errors), (baseline_edge.requests, baseline_edge.errors), "baseline_edge"
                )
            ):
                raise RuntimeError("backend_stage_gate_failed")


def read_window(
    service,
    candidate,
    inverse,
    start,
    end,
    *,
    project="based-hardware",
    region="us-central1",
    route_names=None,
    reader=None,
    absolute=False,
):
    policy = policy_for(service, route_names)
    if (
        not all(NAME.fullmatch(name) for name in (project, region, candidate, inverse))
        or not all(name.startswith(service + "-") for name in (candidate, inverse))
        or candidate == inverse
    ):
        raise ValueError("invalid project, region or revision pair")
    if start % 60 or end % 60 or not 300 <= end - start <= 3600:
        raise ValueError("invalid window")
    if absolute and (service != "plugins" or end - start != 1800):
        raise ValueError("absolute mode needs a 30-minute plugins window")
    identity = {
        "service": service,
        "project": project,
        "region": region,
        "candidate": candidate,
        "inverse": inverse,
        "window": f"{stamp(start)}/{stamp(end)}",
    }
    if service == "plugins":
        identity["mode"] = "absolute" if absolute else "comparative"
        identity["metric"] = REQUEST_COUNT
    unavailable = dict(identity, verdict="INSUFFICIENT_DATA", checks={})
    if end + policy["settle_seconds"] > time.time():
        return dict(unavailable, reason="window_not_settled")
    telemetry = Telemetry(
        reader or Reader("/dev/null", "", time.monotonic() + 120), project, region, policy["log_page_budget"]
    )
    try:
        if service == "plugins":
            candidate_counts = telemetry.plugins_counts(candidate, start, end)
            inverse_counts = None if absolute else telemetry.plugins_counts(inverse, start, end)
            return dict(identity, **evaluate_plugins(policy, candidate_counts, inverse_counts))
        counts = telemetry.service_counts(service, candidate, inverse, start, end)
        logs = telemetry.log_counts(service, (candidate, inverse), start, end, 400, 600)
        needs_log_total = tuple(
            revision
            for revision, classes in counts.items()
            if sum(value for status, value in logs[revision].items() if status >= 500) > sum(classes.values())
        )
        if needs_log_total:
            successes = telemetry.log_counts(service, needs_log_total, start, end, 200, 400)
            for revision, statuses in successes.items():
                logs[revision].update(statuses)
        inputs = {
            name: {"service": series, "service_logs": logs[name], "routes": {}, "refusal_records": {}}
            for name, series in counts.items()
        }
        raw_routes = set()
        if service_population(inputs[inverse], log_weights(policy)).requests:
            for name, route in policy["routes"].items():
                statuses = telemetry.route_counts(service, candidate, inverse, start, end, route)
                for revision, aggregate in statuses.items():
                    inputs[revision]["routes"][name] = aggregate
                if designed_refusals(route):
                    records, mixed = telemetry.refusal_counts(service, candidate, inverse, start, end, route)
                    if mixed:
                        raw_routes.add(name)
                    for revision, aggregate in records.items():
                        inputs[revision]["refusal_records"][name] = aggregate
        return dict(identity, **evaluate(policy, inputs[candidate], inputs[inverse], raw_routes=raw_routes))
    except (TimeoutExpired, TimeoutError):
        return dict(unavailable, reason="telemetry_timeout")
    except (OSError, Refused, TypeError, ValueError, KeyError, AttributeError, OverflowError) as error:
        reason = "telemetry_unreadable"
        if isinstance(error, urllib.error.HTTPError):
            reason = f"telemetry_http_{error.code}"
            endpoint = urllib.parse.urlsplit(error.url or "")
            unavailable["endpoint"] = endpoint.netloc + endpoint.path
        elif isinstance(error, urllib.error.URLError) and isinstance(error.reason, TimeoutError):
            reason = "telemetry_timeout"
        elif isinstance(error, LogPageBudgetExceeded):
            reason = "telemetry_log_page_budget"
        elif isinstance(error, RefusalRecordsUnreconciled):
            reason = "refusal_records_" + error.reason
        return dict(unavailable, reason=reason)


def print_summary(result, stream):
    def rate(value):
        return "-" if value is None else f"{value:.3%}"

    print(f'{result["service"]} {result["window"]} {result["verdict"]}', file=stream)
    if result.get("reason"):
        endpoint = f' from {result["endpoint"]}' if result.get("endpoint") else ""
        print(result["reason"] + endpoint, file=stream)
    if result["verdict"] == "NO_COMPARATOR" and result["service"] != "plugins":
        print("Service counts before refusal adjustment", file=stream)
    checks = result["checks"]
    if "absolute" in checks:
        cap = checks["absolute"]
        c = cap["candidate"]
        print(
            f'Absolute 5xx {rate(c["5xx_rate"])} / cap {rate(cap["maximum_5xx_rate"])} '
            f'({c["5xx"]:.0f}/{c["requests"]:.0f}) {cap["verdict"]}',
            file=stream,
        )
    if any("inverse" in row for row in checks.values()):
        print("Scope                 Cand req   Inv req  Cand 5xx   Inv 5xx  Cand 4xx   Inv 4xx  Verdict", file=stream)
    for name, row in checks.items():
        if "inverse" not in row:
            continue
        c, i = row["candidate"], row["inverse"]
        print(
            f'{name:21} {c["requests"]:8.0f} {i["requests"]:9.0f} '
            f'{rate(c["5xx_rate"]):>9} {rate(i["5xx_rate"]):>9} '
            f'{rate(c["4xx_rate"]):>9} {rate(i["4xx_rate"]):>9}  {row["verdict"]}',
            file=stream,
        )
        for side, population in (("candidate", c), ("inverse", i)):
            if note := population.get("population_note"):
                print(f"  {name} {side}: {note}", file=stream)


def main(argv=None, *, reader=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--inverse", required=True)
    parser.add_argument("--window", required=True, metavar="START/END")
    parser.add_argument("--routes", nargs="*", help="required route names from cloud-run-guard.json")
    parser.add_argument(
        "--absolute", action="store_true", help="score the plugins 100%% readback in a 30-minute window"
    )
    parser.add_argument("--project", default="based-hardware")
    parser.add_argument("--region", default="us-central1")
    args = parser.parse_args(argv)
    try:
        start, end = parse_window(args.window)
        result = read_window(
            args.service,
            args.candidate,
            args.inverse,
            start,
            end,
            project=args.project,
            region=args.region,
            route_names=args.routes,
            reader=reader,
            absolute=args.absolute,
        )
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        parser.error("invalid service, revision pair, routes, window or policy")
    print(json.dumps(result, sort_keys=True))
    print_summary(result, sys.stderr)
    return EXIT[result["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
