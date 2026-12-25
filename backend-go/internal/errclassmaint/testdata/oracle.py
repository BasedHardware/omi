"""Emit synthetic vectors from the checkout's Python sentinel and fingerprint code."""
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "backend"))
logging.disable(logging.CRITICAL)


def shim(name, **members):
    module = ModuleType(name)
    vars(module).update(members)
    sys.modules[name] = module


class Metric:
    def __init__(self):
        self.events = []

    def labels(self, **labels):
        self.key = labels
        return self

    def set(self, value):
        self.events.append((self.key, value))

    def inc(self):
        self.set(1)


sweep, gauge, fired_counter, last_fired = (Metric() for _ in range(4))
shim("google")
shim("google.auth")
shim("google.auth.transport")
shim("google.auth.transport.requests", AuthorizedSession=None)
shim("database.redis_connection", create_bounded_redis_client=None)
shim("utils.executors", db_executor=None, run_blocking=None)
shim(
    "utils.metrics",
    OMI_ERROR_CLASS_SWEEP_TOTAL=sweep,
    OMI_ERROR_CLASS_ALERT_FIRING=gauge,
    OMI_ERROR_CLASS_ALERT_FIRED_TOTAL=fired_counter,
    OMI_ERROR_CLASS_LAST_FIRED_TIMESTAMP=last_fired,
)

from database.error_class_baseline import ALERTED_KEY, BASELINE_KEY
from services import error_class_sentinel as sentinel
from utils.error_class_fingerprint import fingerprint_entry

NOW = datetime(2026, 12, 10, 21, 47, tzinfo=timezone.utc)
EPOCH = int(NOW.timestamp())
HOUR = EPOCH // 3600
START, END = sentinel.window_bounds(NOW)


class Redis:
    def __init__(self, records=None, alerted=()):
        self.records = {key: json.dumps(value) for key, value in (records or {}).items()}
        self.alerted = {f"{ALERTED_KEY}:{key}": "prior" for key in alerted}
        self.written = set()

    def hget(self, key, field):
        assert key == BASELINE_KEY
        return self.records.get(field)

    def hset(self, key, field, value):
        assert key == BASELINE_KEY
        self.records[field] = value
        self.written.add(field)

    def expire(self, key, ttl):
        assert key == BASELINE_KEY and ttl == 9 * 86400

    def exists(self, key):
        return key in self.alerted

    def set(self, key, value, *, ex):
        assert ex == 6 * 3600
        self.alerted[key] = value


def entry(text, service="backend-sync", stamp=END):
    data = {
        "textPayload": text,
        "resource": {"labels": {"service_name": service}},
        "logName": "projects/p/logs/run.googleapis.com%2Fstderr",
    }
    if stamp:
        data["timestamp"] = stamp if isinstance(stamp, str) else stamp.isoformat()
    return data


def record(buckets):
    return {"first_seen": EPOCH - 86400, "label": "old", "level": "ERROR", "buckets": buckets}


def window(name, entries, buckets=None, alerted=(), previous=()):
    records = {}
    if buckets is not None:
        records[fingerprint_entry(entries[0]).fingerprint] = record(buckets)
    client = Redis(records, alerted)
    sentinel._firing_labels = set(previous)
    for metric in (gauge, fired_counter, last_fired):
        metric.events.clear()
    result = sentinel.evaluate_window(entries, now_epoch=EPOCH, client=client)
    assert fired_counter.events == [(labels, 1) for labels, value in gauge.events if value == 1]
    assert [labels for labels, _ in last_fired.events] == [labels for labels, _ in fired_counter.events]
    return {
        "name": name,
        "entries": entries,
        "records": records,
        "alerted": list(alerted),
        "previous": [{"fingerprint": fp, "service": service} for fp, service in previous],
        "want": {"records": {key: json.loads(client.records[key]) for key in client.written}, "fired": result["fired"]},
        "metrics": {
            "outcome": "ok",
            "raise": [labels for labels, value in gauge.events if value == 1],
            "clear": [labels for labels, value in sorted(gauge.events, key=lambda event: sorted(event[0].items())) if value == 0],
        },
    }


def tick(name, passes):
    class Session:
        def post(self, _url, *, json, timeout):
            index = len(requests)
            requests.append(json)
            status, entries = passes[index]
            return Response(status, entries)

    class Response:
        def __init__(self, status, entries):
            self.status_code = status
            self.entries = entries

        def json(self):
            return {"entries": self.entries}

    requests = []
    sweep.events.clear()
    sentinel._firing_labels = {("old", "backend")}
    gauge.events.clear()
    client = Redis()
    result = sentinel._tick(now=NOW, client_factory=lambda: client, session_factory=Session)
    assert sweep.events == [({"outcome": result["outcome"]}, 1)]
    return {
        "name": name,
        "requests": requests,
        "passes": passes,
        "summary": result,
        "metrics": {
            "outcome": result["outcome"],
            "raise": [labels for labels, value in gauge.events if value == 1],
            "clear": [labels for labels, value in gauge.events if value == 0],
        },
    }


def fingerprint_cases():
    uid = "aBcD" + "eF1g" + "H2iJ" + "3kLm" + "N5oP" + "6qRs" + "T8uV"
    doc = "Doc1" + "d2e" + "3f4g" + "5h6i" + "7j8kL"
    letters = "ab" + "cdefghij" + "klmnopqrst"
    uuid = "3f2a8b12-" + "9c4d-4e5f-" + "8a7b-1c2d" + "3e4f" + "5a6b"
    mail = "équipe" + "@example.com"
    hex_id = "deadbeef" + "cafe1234"

    return {
        "ids": entry(f"ERROR db.users: load failed for {uid} {doc} {letters} {uuid} {hex_id}"),
        "quotes-number-ip": entry("ERROR db: rejected 'text' and \"quoted\" 32 3.14 from 127.0.0.1"),
        "slug": entry("INFO job: retry log-shard-20261101-ghi and 8777"),
        "trailing-dash": entry("ERROR db: shard-20261210- failed"),
        "dash-before-unicode": entry("ERROR db: shard-20261210-é failed"),
        "unicode-mail": entry(f"ERROR api: mail to {mail} failed"),
        "unicode-space": entry("INFO api: a\u00a0b\u202fc १२३"),
        "long-template": entry("ERROR db: " + "猫 " * 123),
        "empty": {},
        "bare-text": entry("raw unstructured status 7"),
        "app-level-without-logger": entry("ERROR: invalid status"),
        "long-exception": entry('ERROR ssl: handshake\n  File "/app/ssl.py", line 9, in f\nSSLCertVerificationError: chain'),
        "last-exception": entry("RuntimeError: cause\nValueError: real one"),
        "wrapped-exception": entry("requests.exceptions.ConnectionError: failed"),
        "windows-frame": entry(f'ERROR w: failed\n  File "C:\\tmp\\{doc}.py", line 5, in f\nValueError: no'),
        "site-field": entry(f"ValueError: site=users/{uid}/jobs/{doc}"),
        "earliest-site": entry('ValueError: site=a.py:4\n  File "/tmp/b.py", line 5, in f'),
        "inline-location": entry("ValueError: failed at contracts.py:45 badly"),
        "inline-absolute-location": entry("ValueError: failed at /tmp/contracts.py:45 badly"),
        "json-site": {"jsonPayload": {"message": "ValueError: failed", "logger": doc, "site": f"workers/{doc}.py:9"}},
        "request-path": {"protoPayload": {"statusMessage": "Internal error", "requestUrl": f"https://example.invalid/v1/{uuid}/posts?x=1"}},
        "payload-logger-priority": {"jsonPayload": {"message": "failed", "logger": "jobs"}, "logName": "projects/p/logs/no"},
        "percent-log-name": {"logName": "projects/p/logs/run.googleapis.com%2Fstderr"},
    }


def windows():
    error = entry("ERROR db: timed out")
    warn = entry("WARNING db: delayed")
    info = entry("INFO db: queued")
    debug = entry("DEBUG db: waiting")
    old = (("previous", "backend"),)
    yield window("empty-clears-gauge", [], previous=old)
    for name, row, amount in (
        ("new-below", error, 19), ("new-at", error, 20), ("warning-below", warn, 39),
        ("warning-at", warn, 40), ("info-never", info, 110), ("debug-never", debug, 110),
    ):
        yield window(name, [row] * amount, previous=old)
    for name, row, amount, buckets in (
        ("surge-count-below", error, 49, {HOUR-2: 3}),
        ("surge-factor-below", error, 50, {HOUR-2: 11}),
        ("surge-both-boundaries", error, 50, {HOUR-2: 10}),
        ("warning-surge-below", warn, 99, {HOUR-2: 10}),
        ("warning-surge-at", warn, 100, {HOUR-2: 20}),
        ("smooth-gap", error, 50, {HOUR-11: 30, HOUR-2: 10}),
        ("mean-rounded", error, 50, {HOUR-4: 4}),
        ("trim-and-expire", error, 20, {HOUR-168: 90}),
        ("retains-age-boundary", error, 20, {HOUR-167: 90}),
        ("overlap-max", error, 20, {HOUR: 32, HOUR-1: 51}),
        ("same-bucket-under-threshold", error, 20, {HOUR: 17}),
    ):
        yield window(name, [row] * amount, buckets)
    yield window("dedupe", [error] * 20, alerted=(fingerprint_entry(error).fingerprint,))
    yield window("no-gauge-reset-for-current-label", [error] * 20, previous=((fingerprint_entry(error).fingerprint, "backend-sync"),))
    yield window("first-service", [error] + [entry(error["textPayload"], service="backend")] * 19)
    yield window("equal-counts-stream-order", [warn, error, entry("ERROR q: timeout")] * 40)
    yield window("bucket-fallback", [entry("ERROR q: timeout", stamp=stamp) for stamp in (None, "oops", END)] * 10)
    marker = "Traceback (most recent call last):"
    frame = '  File "/app/widgets.py", line 7, in build'
    warning_trace = [entry(line) for line in ("WARNING q: bad widget", marker, frame, "ValueError: nope")]
    yield window("warning-traceback", warning_trace * 40)
    interleaved = [entry(marker), entry(marker, "backend"), entry(frame), entry("TypeError: bad", "backend"), entry("ValueError: bad")]
    yield window("interleaved-tracebacks", interleaved * 20)
    yield window("unfinished", [entry(marker), entry(frame), entry("WARNING q: unrelated")])
    yield window("unfinished-eof", [entry(marker), entry(frame)])


def split_warning_traceback():
    main_pass, warnings = [], []
    for i in range(40):
        start = END - timedelta(seconds=4 * (40 - i))
        warnings.append(entry("WARNING q: bad widget", stamp=start))
        for offset, line in enumerate((
            "Traceback (most recent call last):",
            '  File "/app/widgets.py", line 7, in build',
            "ValueError: nope",
        ), start=1):
            main_pass.append(entry(line, stamp=start + timedelta(seconds=offset)))
    return [(200, main_pass), (200, warnings)]


def main():
    fingerprint = []
    for name, row in fingerprint_cases().items():
        value = fingerprint_entry(row)
        fingerprint.append({"name": name, "entry": row, "want": vars(value)})
    vectors = {
        "now": NOW.isoformat(), "window_start": START.isoformat(), "window_end": END.isoformat(),
        "windows": list(windows()), "fingerprints": fingerprint,
        "ticks": [
            tick("healthy", [(200, [entry("ERROR db: timeout")] * 20), (200, [])]),
            tick("denied", [(500, []), (403, [])]),
            tick("read-error", [(500, []), (200, [])]),
            tick("denied-first", [(403, []), (503, [])]),
            tick("unauthorized", [(401, []), (200, [])]),
            tick("rate-limited", [(200, [entry("ERROR db: timeout")] * 20), (429, [])]),
            tick("quiet", [(200, []), (200, [])]),
            tick("warning-traceback-split-passes", split_warning_traceback()),
        ],
    }
    print(json.dumps(vectors, sort_keys=True))


if __name__ == "__main__":
    main()
