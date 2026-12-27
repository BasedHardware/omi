#!/usr/bin/env python3
"""Generate rules/testdata/*.json by running the Python contract on fixed inputs.

Run:  backend/.venv/bin/python backend-go/internal/api/telemetry/rules/gen/gen_vectors.py
The Go table tests replay these vectors, so the rules are compared with the serving
Python functions rather than with a second hand-written expectation. It needs the backend
virtualenv (database.client_telemetry imports the Firestore client) and no credentials:
nothing here opens a connection.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[6]
OUT = HERE.parents[1] / "testdata"
sys.path.insert(0, str(REPO / "backend"))

import config.client_telemetry as ct  # noqa: E402
from database.device_signals import _bucket_start, _signals  # noqa: E402

NOW = datetime(2026, 12, 10, 12, 0, 30, 250000, tzinfo=timezone.utc)
SOURCE_SHA = hashlib.sha256((REPO / "backend" / "config" / "client_telemetry.py").read_bytes()).hexdigest()


def uid(n: int) -> str:
    return "00000000-0000-4000-8000-%012d" % n


def obs(n: int, family: str, attributes: dict, **over) -> dict:
    base = {
        "event_id": uid(n),
        "occurred_at": "2026-12-10T11:59:00Z",
        "platform": "ios",
        "channel": "production",
        "family": family,
        "attributes": attributes,
    }
    base.update(over)
    return base


def batch(*observations) -> dict:
    return {"schema_version": 1, "batch_id": uid(900), "observations": list(observations)}


SCREEN = {
    "operation_id": uid(50), "schema_version": 2, "pipeline": "screen_task_v2", "gate_outcome": "passed",
    "audit_sample": False, "extractor": "gemini_3_8", "outcome": "completed", "error_class": "none",
    "fallback_reason": "none", "eligible_frames": 1, "feature_enabled_at_start": True, "client_bypass": False,
    "invalid_items": 0, "gate_attempts": 1, "extraction_attempts": 1, "legacy_attempts": 0, "policy_rejected": 0,
    "outbox_saved": 2, "coalesced": 0, "pending_delivered": 1, "failed": 0, "ocr_ms": 120, "gate_ms": 0,
    "capture_to_terminal_ms": 4500,
}
INGRESS = {
    "operation_id": uid(51), "phase": "actionRequired", "reason": "no_audio", "subscription_confirmed": True,
    "recovery_outcome": "attempted", "recovery_spent": False, "reconnect_spent": True, "unverified_duration_ms": 1500,
}
GOOD = {
    "upload_started": obs(1, "upload", {"attempt_id": uid(60), "phase": "started", "source": "pendant"}),
    "upload_accepted": obs(2, "upload", {"attempt_id": uid(60), "phase": "accepted", "source": "pendant", "http_status": 202, "latency_ms": 800, "operation_id": uid(61)}),
    "upload_failed": obs(3, "upload", {"attempt_id": uid(62), "phase": "failed", "source": "phone", "failure_class": "timeout", "http_status": 504}),
    "conversation": obs(4, "conversation_processing", {"operation_id": uid(63), "outcome": "completed", "latency_ms": 60000, "latency_basis": "request_started"}),
    "ingress_alias": obs(5, "capture_ingress", INGRESS),
    "ingress_unknown_bucket": obs(6, "capture_ingress", {**INGRESS, "phase": "martian", "reason": 7, "recovery_outcome": None}),
    "wedge_alias": obs(7, "capture_wedge", {"operation_id": uid(64), "phase": "detected", "trigger": "rapid_reconnects", "outcome": "pending", "latency_ms": 0}),
    "device_session": obs(8, "device_session", {"operation_id": uid(65), "vendor": "omi", "disconnect_class": "link_loss", "recovery_outcome": "recovered", "duration_ms": 604800000, "intentional": False, "hci_reason_code": 8}),
    "screen": obs(9, "screen_task", SCREEN, platform="macos"),
    "screen_float_version": obs(10, "screen_task", {**SCREEN, "schema_version": 2.0}, platform="macos"),
    "voice_started": obs(11, "voice_turn", {"operation_id": uid(66), "phase": "started", "population": "physical_shortcut", "route": "hub", "intent": "hold"}, platform="macos"),
    "voice_success": obs(12, "voice_turn", {"operation_id": uid(66), "phase": "terminal", "population": "physical_shortcut", "route": "hub", "intent": "hold", "reason": "success", "latency_ms": 1234}, platform="macos"),
    "voice_excluded": obs(13, "voice_turn", {"operation_id": uid(67), "phase": "terminal", "population": "floating_voice", "route": "zzz", "intent": "locked", "reason": "too_short", "latency_ms": 5}, platform="macos"),
    "voice_terminal_no_reason": obs(14, "voice_turn", {"operation_id": uid(68), "phase": "terminal", "population": "floating_voice", "route": "none", "intent": "unknown"}, platform="macos"),
    "voice_provided_outcome": obs(15, "voice_turn", {"operation_id": uid(69), "phase": "terminal", "population": "floating_voice", "route": "none", "intent": "unknown", "reason": "weird", "outcome": "failure"}, platform="macos"),
    "fallback": obs(16, "fallback", {"operation_id": uid(70), "area": "nowhere", "from": "hub", "to": "nope", "reason": "timeout", "outcome": "recovered", "latency_ms": 10}),
    "signal_heartbeat": obs(17, "device_signal", {"event": "heartbeat"}),
    "signal_wal": obs(18, "device_signal", {"event": "local_wal_stuck", "over_age": True, "over_count": False}),
    "signal_wedge_default": obs(19, "device_signal", {"event": "capture_wedge_detected"}),
    "signal_wedge_cap": obs(20, "device_signal", {"event": "capture_wedge_detected", "block_reason": "count_cap"}),
    "offset_timestamp": obs(21, "device_signal", {"event": "heartbeat"}, occurred_at="2026-12-10T18:59:00.123456789+07:00"),
    "uuid_forms": obs(22, "device_signal", {"event": "heartbeat"}, event_id="{0000000000004000800000000000ABCD}"),
    "urn_uuid": obs(23, "device_signal", {"event": "heartbeat"}, event_id="urn:uuid:00000000-0000-4000-8000-0000000000ef"),
    "space_separator": obs(24, "device_signal", {"event": "heartbeat"}, occurred_at="2026-12-10 11:00:00+00:00"),
    "basic_time": obs(25, "device_signal", {"event": "heartbeat"}, occurred_at="20261210T115900Z"),
}


def bad(name: str, payload):
    return {"name": name, "payload": payload}


def mutate(_base: dict, /, **changes) -> dict:
    out = copy.deepcopy(_base)
    for key, value in changes.items():
        if value is ...:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def attr(_base: dict, /, **changes) -> dict:
    out = copy.deepcopy(_base)
    for key, value in changes.items():
        if value is ...:
            out["attributes"].pop(key, None)
        else:
            out["attributes"][key] = value
    return out


G = GOOD
BAD = [
    bad("batch not an object", [1, 2]),
    bad("batch unknown keys", {**batch(G["signal_heartbeat"]), "zeta": 1, "alpha": 2}),
    bad("schema version two", {**batch(G["signal_heartbeat"]), "schema_version": 2}),
    bad("schema version missing", {"batch_id": uid(900), "observations": [G["signal_heartbeat"]]}),
    bad("batch id not a uuid", {**batch(G["signal_heartbeat"]), "batch_id": "nope"}),
    bad("batch id not a string", {**batch(G["signal_heartbeat"]), "batch_id": 12}),
    bad("observations empty", batch()),
    bad("observations not a list", {**batch(), "observations": {"a": 1}}),
    bad("observations over one hundred", batch(*[obs(1000 + i, "device_signal", {"event": "heartbeat"}) for i in range(101)])),
    bad("observation not an object", batch("text")),
    bad("observation over four kib", batch(attr(G["signal_heartbeat"], pad="x" * 4100))),
    bad("observation unknown keys", batch(mutate(G["signal_heartbeat"], extra=1))),
    bad("occurred_at not a string", batch(mutate(G["signal_heartbeat"], occurred_at=5))),
    bad("occurred_at naive", batch(mutate(G["signal_heartbeat"], occurred_at="2026-12-10T11:59:00"))),
    bad("occurred_at garbage", batch(mutate(G["signal_heartbeat"], occurred_at="yesterday"))),
    bad("occurred_at impossible date", batch(mutate(G["signal_heartbeat"], occurred_at="2026-02-30T11:59:00Z"))),
    bad("occurred_at too far ahead", batch(mutate(G["signal_heartbeat"], occurred_at="2026-12-10T12:05:31Z"))),
    bad("occurred_at older than a day", batch(mutate(G["signal_heartbeat"], occurred_at="2026-12-09T12:00:29Z"))),
    bad("platform not allowed", batch(mutate(G["signal_heartbeat"], platform="windows"))),
    bad("channel not allowed", batch(mutate(G["signal_heartbeat"], channel="all"))),
    bad("family not allowed", batch(mutate(G["signal_heartbeat"], family="mystery"))),
    bad("attributes not an object", batch(mutate(G["signal_heartbeat"], attributes=[]))),
    bad("event id not a uuid", batch(mutate(G["signal_heartbeat"], event_id="123"))),
    bad("repeated event id different payload", batch(G["signal_heartbeat"], mutate(G["signal_wal"], event_id=uid(17)))),
    bad("upload unknown attribute", batch(attr(G["upload_started"], zzz=1, aaa=2))),
    bad("upload missing attributes", batch(attr(G["upload_started"], phase=..., source=...))),
    bad("upload phase not allowed", batch(attr(G["upload_started"], phase="done"))),
    bad("upload http status float", batch(attr(G["upload_accepted"], http_status=202.0))),
    bad("upload http status out of range", batch(attr(G["upload_accepted"], http_status=600))),
    bad("upload http status bool", batch(attr(G["upload_accepted"], http_status=True))),
    bad("upload latency negative", batch(attr(G["upload_accepted"], latency_ms=-1))),
    bad("upload latency above a day", batch(attr(G["upload_accepted"], latency_ms=86400001))),
    bad("upload latency huge integer", batch(attr(G["upload_accepted"], latency_ms=10**30))),
    bad("upload attempt id not a uuid", batch(attr(G["upload_started"], attempt_id="x"))),
    bad("upload failure class null", batch(attr(G["upload_failed"], failure_class=None))),
    bad("conversation outcome not allowed", batch(attr(G["conversation"], outcome="ok"))),
    bad("ingress flag not a boolean", batch(attr(G["ingress_alias"], recovery_spent="no"))),
    bad("wedge phase not allowed", batch(attr(G["wedge_alias"], phase="pending"))),
    bad("device duration above a week", batch(attr(G["device_session"], duration_ms=604800001))),
    bad("device hci above a byte", batch(attr(G["device_session"], hci_reason_code=256))),
    bad("screen schema version one", batch(attr(G["screen"], schema_version=1))),
    bad("screen eligible frames above one", batch(attr(G["screen"], eligible_frames=2))),
    bad("screen invalid items above eight", batch(attr(G["screen"], invalid_items=9))),
    bad("screen missing counters", batch(attr(G["screen"], failed=..., coalesced=...))),
    bad("voice population not allowed", batch(attr(G["voice_started"], population="keyboard"))),
    bad("voice outcome not allowed", batch(attr(G["voice_provided_outcome"], outcome="great"))),
    bad("fallback outcome not allowed", batch(attr(G["fallback"], outcome="unknown"))),
    bad("signal event not allowed", batch(attr(G["signal_heartbeat"], event="boom"))),
    bad("signal flag on the wrong event", batch(attr(G["signal_heartbeat"], over_age=True))),
    bad("signal flag not a boolean", batch(attr(G["signal_wal"], over_age="yes"))),
    bad("signal block reason not allowed", batch(attr(G["signal_wedge_cap"], block_reason="nope"))),
]


def expect_validation(payload) -> dict:
    try:
        batch_id, observations = ct.validate_batch(copy.deepcopy(payload), NOW)
    except ct.TelemetryContractError as error:
        return {"error": {"status": error.status, "code": error.code, "message": error.message}}
    out = []
    for item in observations:
        out.append({**item, "shard_id": ct.observation_shard_id("uid-test-owner", item)})
    return {"batch_id": batch_id, "observations": out}


def validation_vectors() -> dict:
    cases = [{"name": name.replace("_", " "), "payload": batch(item)} for name, item in GOOD.items()]
    cases.append({"name": "all good families together", "payload": batch(*GOOD.values())})
    cases.extend(BAD)
    for case in cases:
        case["expect"] = expect_validation(case["payload"])
    return {"source_sha256": SOURCE_SHA, "now": ct.iso_z(NOW), "owner": "uid-test-owner", "cases": cases}


def run_sequence(steps: list[dict], keep: dict | None = None) -> list[dict]:
    """Apply batches in order through plan_batch with an in-memory store, as _accept does."""
    store = {"rate": {}, "dedup": {}, "attempts": {}, "days": {}, "shards": {}, "observations": {}}
    out = []
    for step in steps:
        owner, now = step["owner"], NOW + timedelta(seconds=step.get("at", 0))
        result: dict = {"owner": owner, "now": ct.iso_z(now), "payload": step["payload"]}
        try:
            _, observations = ct.validate_batch(copy.deepcopy(step["payload"]), now)
            rate = store["rate"].get(owner)
            dedup = {o["event_id"]: store["dedup"][(owner, o["event_id"])] for o in observations if (owner, o["event_id"]) in store["dedup"]}
            attempts = {}
            for o in observations:
                if o["family"] == "upload":
                    key = (owner, o["attributes"]["attempt_id"])
                    if key in store["attempts"]:
                        attempts[o["attributes"]["attempt_id"]] = copy.deepcopy(store["attempts"][key])
            day_ids = {o["day"] for o in observations} | {a["accepted_day"] for a in attempts.values() if isinstance(a.get("accepted_day"), str)}
            shard_ids = {ct.observation_shard_id(owner, o) for o in observations}
            for a in attempts.values():
                if isinstance(a.get("accepted_day"), str) and isinstance(a.get("accepted_series_key"), str):
                    shard_ids.add(ct.day_shard_id(a["accepted_day"], owner, a["accepted_series_key"]))
            days = {d: copy.deepcopy(store["days"][d]) for d in day_ids if d in store["days"]}
            shards = {s: copy.deepcopy(store["shards"][s]) for s in shard_ids if s in store["shards"]}
            plan = ct.plan_batch(owner, observations, now, rate, dedup, attempts, days, shards)
        except ct.TelemetryContractError as error:
            result["error"] = {"status": error.status, "code": error.code, "message": error.message, "retry_after": error.retry_after}
            out.append(result)
            continue
        store["rate"][owner] = plan["rate"]
        written = {"rate": plan["rate"], "dedup": {}, "observations": {}, "attempts": {}, "days": {}, "shards": {}}
        if plan["status"] == 200:
            for event_id, document in plan["dedup"].items():
                store["dedup"][(owner, event_id)] = document
                store["observations"][(owner, event_id)] = plan["observations"][event_id]
                written["dedup"][event_id] = document
                written["observations"][event_id] = plan["observations"][event_id]
            for attempt_id, document in plan["attempts"].items():
                store["attempts"][(owner, attempt_id)] = document
                written["attempts"][attempt_id] = document
            for day, document in plan["days"].items():
                if days.get(day) != document:
                    store["days"][day] = document
                    written["days"][day] = document
            for shard_id, document in plan["shards"].items():
                if not (shards and shards.get(shard_id) == document):
                    store["shards"][shard_id] = document
                    written["shards"][shard_id] = document
        hours = {}
        for observation in plan["observations"].values():
            if observation["family"] not in {"device_signal", "fallback"}:
                continue
            hour = _bucket_start(datetime.fromisoformat(observation["occurred_at"]))
            signals = _signals(observation["attributes"]) if observation["family"] == "device_signal" else {"fallback_triggered"}
            hours.setdefault(str(int(hour.timestamp())), set()).update(signals)
        result["plan"] = {
            "status": plan["status"], "accepted_count": plan["accepted_count"], "duplicate_count": plan["duplicate_count"],
            "written": written, "signal_hours": {hour: sorted(values) for hour, values in sorted(hours.items())},
        }
        out.append(result)
    if keep is not None:
        keep.update(store)
    return out


def plan_vectors() -> dict:
    owner, other = "uid-test-owner", "uid-test-other"
    completed = obs(30, "upload", {"attempt_id": uid(60), "phase": "completed", "source": "pendant", "latency_ms": 2500})
    orphan_completed = obs(31, "upload", {"attempt_id": uid(71), "phase": "completed", "source": "sdcard"})
    late_failed = obs(32, "upload", {"attempt_id": uid(60), "phase": "failed", "source": "pendant", "failure_class": "network"})
    yesterday = mutate(G["conversation"], event_id=uid(33), occurred_at="2026-12-09T23:59:59.5Z")
    sequences = {
        "every family then an exact retry": [
            {"owner": owner, "payload": batch(*[G[k] for k in ("upload_started", "upload_accepted", "upload_failed", "conversation", "ingress_alias", "wedge_alias", "device_session", "screen", "voice_started", "voice_success", "voice_excluded", "voice_terminal_no_reason", "fallback", "signal_heartbeat", "signal_wal", "signal_wedge_default", "signal_wedge_cap")])},
            {"owner": owner, "at": 1, "payload": batch(*[G[k] for k in ("upload_started", "upload_accepted", "screen", "voice_success", "signal_wal")])},
        ],
        "upload accepted then completed in a later batch": [
            {"owner": owner, "payload": batch(G["upload_started"], G["upload_accepted"])},
            {"owner": owner, "at": 2, "payload": batch(completed)},
            {"owner": owner, "at": 3, "payload": batch(late_failed, orphan_completed)},
        ],
        "same event id with a different payload conflicts and writes only the rate": [
            {"owner": owner, "payload": batch(G["signal_heartbeat"])},
            {"owner": owner, "at": 1, "payload": batch(mutate(G["signal_wal"], event_id=uid(17)), G["conversation"])},
            {"owner": other, "at": 2, "payload": batch(mutate(G["signal_wal"], event_id=uid(17)))},
        ],
        "duplicate inside one batch counts once": [
            {"owner": owner, "payload": batch(G["conversation"], G["conversation"], G["fallback"])},
        ],
        "eleventh batch in a window is limited and the next window admits": [
            *[{"owner": owner, "at": i, "payload": batch(obs(200 + i, "device_signal", {"event": "heartbeat"}))} for i in range(11)],
            {"owner": owner, "at": 31, "payload": batch(obs(299, "device_signal", {"event": "heartbeat"}))},
        ],
        "two owners share a day and two days": [
            {"owner": owner, "payload": batch(G["voice_success"], yesterday)},
            {"owner": other, "at": 1, "payload": batch(G["voice_success"], G["screen"])},
        ],
        "an expired dedup claim no longer conflicts": [
            {"owner": owner, "payload": batch(G["signal_heartbeat"])},
            {"owner": owner, "at": 49 * 3600, "payload": batch(mutate(G["signal_wal"], event_id=uid(17), occurred_at="2026-12-12T12:59:00Z"))},
        ],
    }
    return {"source_sha256": SOURCE_SHA, "sequences": [{"name": name, "steps": run_sequence(steps)} for name, steps in sequences.items()]}


def query_vectors() -> dict:
    from database.client_telemetry import merge_day_for_query

    owner, other = "uid-test-owner", "uid-test-other"
    store: dict = {}
    two_days_ago = [mutate(G[k], event_id=uid(400 + i), occurred_at="2026-12-08T10:00:00Z") for i, k in enumerate(("voice_success", "conversation"))]
    yesterday = [mutate(G[k], event_id=uid(410 + i), occurred_at="2026-12-09T10:00:00Z") for i, k in enumerate(("voice_success", "voice_excluded", "device_session", "screen"))]
    beta = mutate(G["voice_success"], event_id=uid(420), channel="beta", attributes={**G["voice_success"]["attributes"], "operation_id": uid(421)})
    run_sequence(
        [
            {"owner": owner, "at": -2 * 86400 + 60, "payload": batch(*two_days_ago)},
            {"owner": owner, "at": -86400 + 60, "payload": batch(*yesterday)},
            {"owner": other, "at": -86400 + 120, "payload": batch(*[mutate(o, event_id=uid(430 + i)) for i, o in enumerate(yesterday)])},
            {"owner": owner, "at": -1200, "payload": batch(*[mutate(o, occurred_at="2026-12-10T11:30:00Z") for o in (G["voice_success"], G["upload_accepted"], G["fallback"], beta)])},
        ],
        keep=store,
    )
    legacy_day = {
        "schema_version": 1, "day": "2026-12-07", "rollup_sealed": True, "sealed_at": "2026-12-08T00:20:00Z",
        "accepted_observations": 1, "accepted_batches": 1, "last_accepted_at": "2026-12-07T10:00:00Z",
        "series": copy.deepcopy(next(iter(store["shards"].values()))["series"]), "voice": {},
    }
    days = {**copy.deepcopy(store["days"]), "2026-12-07": legacy_day}
    shards = copy.deepcopy(store["shards"])

    def sealed(*which: str) -> dict:
        out = copy.deepcopy(days)
        for day in which:
            out[day]["rollup_sealed"] = True
            out[day]["sealed_at"] = "2026-12-10T00:30:00Z"
        return out

    queries = [
        ("nothing sealed is partial and unavailable", days, 3, "all", None),
        ("production only", days, 3, "production", None),
        ("beta only", days, 1, "beta", None),
        ("roster classifies one actor and drops the other", days, 3, "all", {owner: "production"}),
        ("roster with a mismatched channel drops the row", days, 3, "all", {owner: "beta", other: "production"}),
        ("empty seeded roster drops every voice row", days, 3, "all", {}),
        ("sealed run from the first sealed day", sealed("2026-12-08", "2026-12-09"), 4, "all", {owner: "production", other: "production"}),
        ("gap in the sealed run stops complete_through", sealed("2026-12-08", "2026-12-10"), 4, "all", None),
        ("whole window sealed and classified is complete", sealed("2026-12-08", "2026-12-09", "2026-12-10"), 3, "production", {owner: "production", other: "production"}),
        ("pre-sharding day keeps its inline series", days, 4, "all", None),
        ("window longer than the data", days, 30, "all", None),
    ]
    cases = []
    for name, day_docs, window, channel, roster in queries:
        loaded = {}
        for day in ct.window_days(NOW, window):
            summary = day_docs.get(day)
            if summary is None or not ct.aggregate_visible(day, NOW):
                loaded[day] = None
                continue
            manifest = summary.get("shards")
            day_shards = {sid: shards[sid] for sid in manifest if sid in shards} if isinstance(manifest, dict) and manifest else {day: summary}
            loaded[day] = merge_day_for_query(summary, day_shards)
        try:
            expect = ct.project_query(copy.deepcopy(loaded), NOW, window, channel, roster)
        except ct.TelemetryContractError as error:
            expect = {"error": {"status": error.status, "code": error.code, "message": error.message}}
        cases.append({"name": name, "days": window, "channel": channel, "roster": roster, "day_docs": {d: day_docs[d] for d in ct.window_days(NOW, window) if d in day_docs}, "expect": expect})
    return {"source_sha256": SOURCE_SHA, "now": ct.iso_z(NOW), "shards": shards, "cases": cases}


def fleet_vectors() -> dict:
    import config.fleet_telemetry as fleet

    spec = fleet.registry()
    hist_name = "mobile_render_duration_seconds"
    hist_event = spec["histograms"][hist_name]["event"]
    edges = spec["histograms"][hist_name]["buckets"]
    multi = next(event for event, outcomes in spec["events"].items() if len(outcomes) > 1)

    def base(**over) -> dict:
        out = {
            "schema_version": 1, "platform": "ios", "build_channel": "stable", "app_version": "1.0.522+240",
            "window_start": "2026-12-10T11:00:00Z", "window_end": "2026-12-10T12:00:00Z",
            "counters": [{"event": multi, "outcome": spec["events"][multi][0], "count": 3}], "histograms": [],
        }
        for key, value in over.items():
            if value is ...:
                out.pop(key, None)
            else:
                out[key] = value
        return out

    def hist(counts=None, name=hist_name) -> dict:
        counts = counts or list(range(1, len(edges) + 1))
        return {"name": name, "buckets": [{"le": le, "count": c} for le, c in zip(edges, counts)]}

    render = {"event": hist_event, "outcome": "observed", "count": 10}
    ring = {"drain_cohort": "on", "fw_band": "ge_3_0_20", "fill_ratio": 0.5, "full_observed": 0, "read_share_ratio": 1, "passes": {"started": 2, "completed": 1}}
    cases = [
        ("minimal summary", base()),
        ("histogram with its event counter", base(counters=[render], histograms=[hist()])),
        ("counts above the cap are clamped", base(counters=[{**render, "count": 20000}], histograms=[hist([1, 2, 3, 4, 5, 6, 7, 8, 9, 15000])])),
        ("lowercase t and z and an offset", base(window_start="2026-12-10t18:00:00.5+07:00", window_end="2026-12-10T12:00:00z")),
        ("backlog snapshot on an aligned hour", base(sync_backlog={"on_phone_audio_seconds": 120.5, "phone_peak_rss_mib": 300})),
        ("backlog snapshot with a ring", base(sync_backlog={"on_device_audio_seconds": 30, "on_device_bytes": 5000, "ring": ring})),
        ("payload not an object", [1]),
        ("counters not a list", base(counters={})),
        ("counter without an event", base(counters=[{"outcome": "observed", "count": 1}])),
        ("unknown event", base(counters=[{"event": "Nope", "outcome": "observed", "count": 1}])),
        ("unknown outcome", base(counters=[{"event": multi, "outcome": "exploded", "count": 1}])),
        ("outcome not a string", base(counters=[{"event": multi, "outcome": 1, "count": 1}])),
        ("unknown histogram", base(histograms=[hist(name="made_up_seconds")])),
        ("histogram without its event counter", base(histograms=[hist()])),
        ("extra top-level key", base(extra=1)),
        ("platform outside the registry", base(platform="beos")),
        ("schema version two", base(schema_version=2)),
        ("app version empty", base(app_version="")),
        ("missing window end", base(window_end=...)),
        ("count as a float literal", base(counters=[{**render, "count": 5.0}])),
        ("count negative", base(counters=[{**render, "count": -1}])),
        ("count a boolean", base(counters=[{**render, "count": True}])),
        ("count above the schema maximum", base(counters=[{**render, "count": 1000001}])),
        ("duplicate counter", base(counters=[render, render])),
        ("histogram counts decrease", base(counters=[render], histograms=[hist([5, 4, 6, 7, 8, 9, 10, 11, 12, 13])])),
        ("histogram with a missing bucket", base(counters=[render], histograms=[{"name": hist_name, "buckets": hist()["buckets"][:-1]}])),
        ("duplicate histogram", base(counters=[render], histograms=[hist(), hist()])),
        ("total above the absurd count", base(counters=[{"event": e, "outcome": o[0], "count": 400000} for e, o in list(spec["events"].items())[:3]])),
        ("window without an offset", base(window_start="2026-12-10T11:00:00")),
        ("window with a space separator", base(window_start="2026-12-10 11:00:00Z")),
        ("window longer than an hour", base(window_start="2026-12-10T10:59:59Z")),
        ("window of zero length", base(window_start="2026-12-10T12:00:00Z")),
        ("window started over a day ago", base(window_start="2026-12-09T11:30:00Z", window_end="2026-12-09T12:00:00Z")),
        ("window ends too far ahead", base(window_start="2026-12-10T11:30:00Z", window_end="2026-12-10T12:06:00Z")),
        ("backlog on an unaligned hour", base(window_start="2026-12-10T11:00:01Z", sync_backlog={"on_phone_audio_seconds": 1})),
        ("backlog from a desktop platform", base(platform="macos", sync_backlog={"on_phone_audio_seconds": 1})),
        ("backlog device amount without a ring", base(sync_backlog={"on_device_bytes": 5})),
        ("backlog ring missing a required field", base(sync_backlog={"ring": {"drain_cohort": "on"}})),
        ("backlog ring flag a boolean", base(sync_backlog={"ring": {**ring, "full_observed": True}})),
        ("backlog amount negative", base(sync_backlog={"on_phone_audio_seconds": -1})),
        ("backlog upload files", base(sync_backlog={"upload_files": {"stopped_unknown": 3, "refused_409": 1}})),
        ("backlog upload files empty", base(sync_backlog={"upload_files": {}})),
        ("backlog upload files unknown state", base(sync_backlog={"upload_files": {"file_key": 1}})),
        ("backlog upload files above the maximum", base(sync_backlog={"upload_files": {"daily_retry": 100_001}})),
    ]
    out = []
    for name, payload in cases:
        try:
            summary, clamped = fleet.validate_summary(copy.deepcopy(payload), now=NOW)
            expect = {"clamped": clamped, "summary": summary}
        except (fleet.FleetValidationError, ValueError, OverflowError) as error:
            expect = {"reason": error.reason if isinstance(error, fleet.FleetValidationError) else "invalid_schema"}
        out.append({"name": name, "payload": payload, "expect": expect})
    return {"now": ct.iso_z(NOW), "max_series": fleet.max_series(), "reasons": list(fleet.REASONS), "cases": out}


def misc_vectors() -> dict:
    from database import announcements as ann
    from database.csat import normalize_config
    from utils import maintenance_notice as notice
    from utils.product_metrics import sanitize_app_build

    versions = ["", "1.0.10", "1.0.10+240", "1.0.10+241", "v2.1.5", "vv3", "1.2", "1", "1.0.9+999", "1.0.x", "1..2", "1.0.10+abc", "1.0.10+", " 1.0.10", "1.0.10.7", "10.0.0", "1.0.10+ 5 ", "-1.0.0", "1_0.2.3"]
    pairs = [{"a": a, "b": b, "compare": ann.compare_versions(a, b), "tuple_a": list(ann._version_tuple(a))} for a in versions for b in versions]
    configs = [
        None, {}, {"enabled": False}, {"enabled": 0}, {"enabled": "no"}, {"title": "  Rate us  ", "body": " ", "thank_you_text": 5},
        {"question_threshold": 0, "comment_max_score": 9, "revision": -4}, {"question_threshold": "7", "comment_max_score": 2.9, "revision": True},
        {"question_threshold": "x", "comment_max_score": None, "revision": 2_000_000_000}, {"question_threshold": 99.5, "revision": " 12 "},
    ]
    payloads = [
        None, "", "not json", "[1]", "null", json.dumps({"id": "m1", "title": "T", "body": "B", "show_until": "2026-12-20T10:00:00Z"}),
        json.dumps({"id": " m2 ", "title": "T", "body": "B", "show_until": "2026-12-20T10:00:00+07:00", "cta_text": "Go", "cta_url": "https://x.example"}),
        json.dumps({"id": "m3", "title": "T", "body": "B"}), json.dumps({"id": "m4", "title": "T", "body": "B", "show_until": "2026-12-20T10:00:00"}),
        json.dumps({"id": "m5", "title": "T", "body": "B", "show_until": "2026-12-20T10:00:00Z", "cta_url": "http://x.example"}),
        json.dumps({"id": "m6", "title": " ", "body": "B", "show_until": "2026-12-20T10:00:00Z"}),
        json.dumps({"id": 7, "title": "T", "body": "B", "show_until": "2026-12-20T10:00:00Z"}),
        json.dumps({"id": "m8", "title": "T", "body": "B", "show_until": "soon"}),
        json.dumps({"id": "m9", "title": "T", "body": "B", "show_until": "2026-12-20T10:00:00Z"}) + " trailing",
    ]
    notices = []
    for payload in payloads:
        try:
            parsed = notice.parse_notice(payload)
            notices.append({"payload": payload, "notice": {"id": parsed.id, "title": parsed.title, "body": parsed.body, "show_until": ct.iso_z(parsed.show_until), "cta_text": parsed.cta_text, "cta_url": parsed.cta_url}})
        except notice.InvalidNoticePayload:
            notices.append({"payload": payload, "notice": None})
    default_announcement = notice.as_announcement(notice.DEFAULT_NOTICE).model_dump(mode="json")
    builds = [["", "", "", ""], ["240", "", "", ""], ["", "", "1.0.522+240", ""], ["", "", "0.12.365", ""], ["", "", "", "1.0.522+240"], ["x y", "17", "", ""], ["", "", "Mozilla/5.0", ""], ["-5", "", "1.2.3", ""], ["", "", "1.2.3.4", "9.9.9"], ["007", "", "", ""], ["", "", "1.0.0+", ""], ["", "", "v" * 40, "2.0.1"], [" 12 ", "", "", ""]]
    import utils.product_metrics as pm
    build_cases = []
    for values in builds:
        pm._builds.clear()
        build_cases.append({"values": values, "build": sanitize_app_build(*values)})
    canon = ["plain", "quote\"back\\slash", "tab\tnewline\ncr\r", "bell\x07 del\x7f", "é ü 日本 \U0001F600", 0, -0.0, 1.0, 1e16, 1.5e-05, 123456789.125, 1e22, 0.1, 1e-7, 5e-324, True, None, [1, [2.0, "x"]], {"b": 1, "a": {"z": [], "é": 2}}]
    return {
        "versions": pairs,
        "csat_configs": [{"raw": raw, "normalized": normalize_config(raw)} for raw in configs],
        "notices": notices,
        "default_notice_announcement": default_announcement,
        "app_builds": build_cases,
        "canonical": [{"value": value, "text": ct.canonical_json(value)} for value in canon],
    }


def write(name: str, data: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(data, sort_keys=True, separators=(",", ":"), default=lambda o: sorted(o)) + "\n")
    print("wrote", OUT / name)


if __name__ == "__main__":
    write("batch_validation.json", validation_vectors())
    write("batch_plans.json", plan_vectors())
    write("aggregates.json", query_vectors())
    write("fleet.json", fleet_vectors())
    write("misc.json", misc_vectors())
