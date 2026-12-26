#!/usr/bin/env python3
"""Generate internal/api/telemetry/testdata/http.json by driving the real FastAPI routers.

Run:  backend/.venv/bin/python backend-go/internal/api/telemetry/rules/gen/gen_http_vectors.py
It mounts the six serving routers in a bare FastAPI app with the user-auth dependencies
replaced by a fixed test uid, and records the response of requests that are answered
before any store is touched (validation, auth shape, pure handlers). No Firestore, Redis or
network is used: a case whose handler would reach a store is not listed here, it belongs to
the parity corpus. The two store writers the unsubscribe and fleet routes call are replaced
by recorders. Environment values are synthetic test strings.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[6]
OUT = HERE.parents[2] / "testdata" / "http.json"
sys.path.insert(0, str(REPO / "backend"))

ADMIN = "test-admin-key-"
SIGNING = "test-signing-key"
os.environ["ENCRYPTION_SECRET"] = "synthetic-test-key-0123456789abcdef0123456789"
os.environ["ADMIN_KEY"] = ADMIN
os.environ["LIFECYCLE_EMAIL_SIGNING_SECRET"] = SIGNING

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import routers.announcements as announcements  # noqa: E402
import routers.client_telemetry as client_telemetry  # noqa: E402
import routers.csat as csat  # noqa: E402
import routers.email_preferences as email_preferences  # noqa: E402
import routers.fleet_telemetry as fleet_telemetry  # noqa: E402
import routers.mobile_feedback as mobile_feedback  # noqa: E402
from utils.email.lifecycle import mint_unsubscribe_token  # noqa: E402
from utils.other import endpoints as auth  # noqa: E402

UID = "uid-test-owner"
app = FastAPI()
for module in (client_telemetry, fleet_telemetry, mobile_feedback, csat, email_preferences, announcements):
    app.include_router(module.router)
app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
for route in mobile_feedback.router.routes:
    for dependency in route.dependant.dependencies:
        if dependency.call is not auth.get_current_user_uid:
            app.dependency_overrides[dependency.call] = lambda: UID
fleet_telemetry.enforce_limit = lambda uid: None
opt_outs: list = []
email_preferences.set_lifecycle_opted_out = lambda uid, opted_out: opt_outs.append([uid, opted_out])

client = TestClient(app, raise_server_exceptions=False)
TOKEN = mint_unsubscribe_token(UID)
OTHER = mint_unsubscribe_token("uid-test-other")
FB = {"feedback_id": "fb-1", "kind": "summary_helpfulness", "target_id": "conv-1", "value": 1}
ANN = {"id": "a-1", "type": "changelog", "content": {"title": "t"}}
KEY = {"secret-key": ADMIN}
XKEY = {"X-Admin-Key": ADMIN}


def case(name, method, path, *, query=None, headers=None, body=..., raw=None):
    return {"name": name, "method": method, "path": path, "query": query or {}, "headers": headers or {}, "body": body, "raw": raw}


CASES = [
    # client telemetry
    case("batch body not json", "POST", "/v1/telemetry/client/batches", raw="{nope"),
    case("batch invalid envelope", "POST", "/v1/telemetry/client/batches", body={"schema_version": 2}),
    case("batch body over 128 kib", "POST", "/v1/telemetry/client/batches", raw="x" * (128 * 1024 + 1)),
    case("home rows accepted", "POST", "/v1/telemetry/home-rows", body={"row_count": 12}),
    case("home rows out of range", "POST", "/v1/telemetry/home-rows", body={"row_count": 501}),
    case("home rows body not json", "POST", "/v1/telemetry/home-rows", raw="["),
    case("home rows body a list", "POST", "/v1/telemetry/home-rows", body=[1]),
    case("aggregates without a key", "GET", "/v1/telemetry/client/aggregates", query={"days": "3", "channel": "all"}),
    case("aggregates with a wrong key", "GET", "/v1/telemetry/client/aggregates", query={"days": "3", "channel": "all"}, headers={"X-Admin-Key": "nope"}),
    case("aggregates missing days and channel", "GET", "/v1/telemetry/client/aggregates", headers=XKEY),
    case("aggregates days zero", "GET", "/v1/telemetry/client/aggregates", query={"days": "0", "channel": "all"}, headers=XKEY),
    case("aggregates days ninety one", "GET", "/v1/telemetry/client/aggregates", query={"days": "91", "channel": "all"}, headers=XKEY),
    case("aggregates days not a number", "GET", "/v1/telemetry/client/aggregates", query={"days": "abc", "channel": "all"}, headers=XKEY),
    case("aggregates days a float", "GET", "/v1/telemetry/client/aggregates", query={"days": "3.5", "channel": "all"}, headers=XKEY),
    case("aggregates unknown channel", "GET", "/v1/telemetry/client/aggregates", query={"days": "3", "channel": "staging"}, headers=XKEY),
    case("aggregates malformed and unauthenticated", "GET", "/v1/telemetry/client/aggregates", query={"days": "0"}),
    case("seal without a key", "POST", "/v1/telemetry/client/ops/seal-day", body={"day": "2026-12-01"}),
    case("seal body without a day", "POST", "/v1/telemetry/client/ops/seal-day", headers=XKEY, body={}),
    case("seal body not json", "POST", "/v1/telemetry/client/ops/seal-day", headers=XKEY, raw="nope"),
    case("seal malformed day", "POST", "/v1/telemetry/client/ops/seal-day", headers=XKEY, body={"day": "2026-12-1"}),
    case("seal a future day", "POST", "/v1/telemetry/client/ops/seal-day", headers=XKEY, body={"day": "2999-01-01"}),
    case("purge without a key", "POST", "/v1/telemetry/client/ops/purge-expired"),
    case("enroll without a key", "POST", "/v1/telemetry/client/ops/enroll-channel", body={"owner": "u", "channel": "beta"}),
    case("enroll body without a channel", "POST", "/v1/telemetry/client/ops/enroll-channel", headers=XKEY, body={"owner": "u"}),
    case("enroll blank owner", "POST", "/v1/telemetry/client/ops/enroll-channel", headers=XKEY, body={"owner": " ", "channel": "beta"}),
    case("enroll unknown channel", "POST", "/v1/telemetry/client/ops/enroll-channel", headers=XKEY, body={"owner": "u", "channel": "all"}),
    # fleet
    case("fleet body not json", "POST", "/v1/telemetry/fleet", raw="{"),
    case("fleet body a list", "POST", "/v1/telemetry/fleet", body=[1]),
    case("fleet unknown event", "POST", "/v1/telemetry/fleet", body={"counters": [{"event": "Nope", "outcome": "observed", "count": 1}], "histograms": []}),
    case("fleet gzip encoding", "POST", "/v1/telemetry/fleet", headers={"Content-Encoding": "gzip"}, body={}),
    case("fleet body over 64 kib", "POST", "/v1/telemetry/fleet", raw="x" * (64 * 1024 + 1)),
    # mobile feedback
    case("feedback empty body", "POST", "/v1/mobile/feedback", body={}),
    case("feedback body not json", "POST", "/v1/mobile/feedback", raw="{"),
    case("feedback body a list", "POST", "/v1/mobile/feedback", body=[]),
    case("feedback value zero", "POST", "/v1/mobile/feedback", body={**FB, "value": 0}),
    case("feedback value a string", "POST", "/v1/mobile/feedback", body={**FB, "value": "1"}),
    case("feedback unknown kind", "POST", "/v1/mobile/feedback", body={**FB, "kind": "vibes"}),
    case("feedback unknown reason", "POST", "/v1/mobile/feedback", body={**FB, "reason": "meh"}),
    case("feedback unknown target kind", "POST", "/v1/mobile/feedback", body={**FB, "target_kind": "memory"}),
    case("feedback wrong schema version", "POST", "/v1/mobile/feedback", body={**FB, "schema_version": "mobile_feedback.v2"}),
    case("feedback blank id", "POST", "/v1/mobile/feedback", body={**FB, "feedback_id": "   "}),
    case("feedback empty id", "POST", "/v1/mobile/feedback", body={**FB, "feedback_id": ""}),
    case("feedback id too long", "POST", "/v1/mobile/feedback", body={**FB, "feedback_id": "f" * 129}),
    case("feedback id not a string", "POST", "/v1/mobile/feedback", body={**FB, "feedback_id": 5}),
    case("feedback comment too long", "POST", "/v1/mobile/feedback", body={**FB, "comment": "c" * 1001}),
    case("feedback several field errors", "POST", "/v1/mobile/feedback", body={"feedback_id": 5, "kind": "x", "target_id": "", "value": 2, "platform": "p" * 33}),
    case("feedback summary targeting a recording", "POST", "/v1/mobile/feedback", body={**FB, "target_kind": "recording"}),
    case("feedback reason of the other kind", "POST", "/v1/mobile/feedback", body={**FB, "reason": "recording_other"}),
    # csat
    case("csat rating empty body", "POST", "/v1/csat/ratings", body={}),
    case("csat rating score a numeric string", "POST", "/v1/csat/ratings", body={"platform": "linux", "score": "4"}),
    case("csat rating score a float", "POST", "/v1/csat/ratings", body={"platform": "macos", "score": 4.5}),
    case("csat rating score an integral float", "POST", "/v1/csat/ratings", body={"platform": "linux", "score": 4.0}),
    case("csat rating score a bool", "POST", "/v1/csat/ratings", body={"platform": "linux", "score": True}),
    case("csat rating score text", "POST", "/v1/csat/ratings", body={"platform": "macos", "score": "four"}),
    case("csat rating platform a number", "POST", "/v1/csat/ratings", body={"platform": 5, "score": 4}),
    case("csat rating comment a number", "POST", "/v1/csat/ratings", body={"platform": "macos", "score": 4, "comment": 5}),
    case("csat rating unknown platform", "POST", "/v1/csat/ratings", body={"platform": "linux", "score": 4}),
    case("csat rating score six", "POST", "/v1/csat/ratings", body={"platform": "macos", "score": 6}),
    case("csat rating negative revision", "POST", "/v1/csat/ratings", body={"platform": "macos", "score": 3, "revision": -1}),
    # email unsubscribe
    case("unsubscribe get without a token", "GET", "/email/unsubscribe"),
    case("unsubscribe get with a valid token", "GET", "/email/unsubscribe", query={"token": TOKEN}),
    case("unsubscribe get with a tampered signature", "GET", "/email/unsubscribe", query={"token": TOKEN[:-2] + ("AA" if not TOKEN.endswith("AA") else "BB")}),
    case("unsubscribe get with another uid on this signature", "GET", "/email/unsubscribe", query={"token": OTHER.split(".")[0] + "." + TOKEN.split(".")[1]}),
    case("unsubscribe get with no dot", "GET", "/email/unsubscribe", query={"token": "abc"}),
    case("unsubscribe get with an undecodable uid", "GET", "/email/unsubscribe", query={"token": "!!!." + TOKEN.split(".")[1]}),
    case("unsubscribe get with padding added", "GET", "/email/unsubscribe", query={"token": TOKEN + "="}),
    case("unsubscribe post without a token", "POST", "/email/unsubscribe"),
    case("unsubscribe post with a valid token", "POST", "/email/unsubscribe", query={"token": TOKEN}, raw="List-Unsubscribe=One-Click"),
    case("unsubscribe post with a tampered token", "POST", "/email/unsubscribe", query={"token": TOKEN + "x"}),
    # announcements
    case("changelogs limit zero", "GET", "/v1/announcements/changelogs", query={"limit": "0"}),
    case("changelogs limit not a number", "GET", "/v1/announcements/changelogs", query={"limit": "many"}),
    case("features missing parameters", "GET", "/v1/announcements/features"),
    case("pending missing parameters", "GET", "/v1/announcements/pending"),
    case("pending unknown platform", "GET", "/v1/announcements/pending", query={"app_version": "1.0.0", "platform": "macos", "trigger": "app_launch"}),
    case("pending unknown trigger", "GET", "/v1/announcements/pending", query={"app_version": "1.0.0", "platform": "ios", "trigger": "never"}),
    case("dismiss without a body", "POST", "/v1/announcements/a-1/dismiss"),
    case("dismiss flag not a bool", "POST", "/v1/announcements/a-1/dismiss", body={"cta_clicked": "maybe"}),
    case("admin list without the key header", "GET", "/v1/announcements/all"),
    case("admin list with a wrong key", "GET", "/v1/announcements/all", headers={"secret-key": "nope"}),
    case("admin list unknown type", "GET", "/v1/announcements/all", headers=KEY, query={"announcement_type": "banner"}),
    case("admin list active_only not a bool", "GET", "/v1/announcements/all", headers=KEY, query={"active_only": "perhaps"}),
    case("admin get with a wrong key", "GET", "/v1/announcements/a-1", headers={"secret-key": "nope"}),
    case("admin create with a wrong key", "POST", "/v1/announcements", headers={"secret-key": "nope"}, body=ANN),
    case("admin create malformed and unauthenticated", "POST", "/v1/announcements", headers={"secret-key": "nope"}, body={"id": "a"}),
    case("admin create empty body", "POST", "/v1/announcements", headers=KEY, body={}),
    case("admin create unknown type", "POST", "/v1/announcements", headers=KEY, body={**ANN, "type": "banner"}),
    case("admin create bad nested fields", "POST", "/v1/announcements", headers=KEY, body={**ANN, "targeting": {"trigger": "soon", "platforms": "ios"}, "display": {"priority": "high", "start_at": "tomorrow"}, "expires_at": 5.5, "device_models": [1], "content": []}),
    case("admin update with a wrong key", "PUT", "/v1/announcements/a-1", headers={"secret-key": "nope"}, body={"active": False}),
    case("admin update active not a bool", "PUT", "/v1/announcements/a-1", headers=KEY, body={"active": "sometimes"}),
    case("admin delete with a wrong key", "DELETE", "/v1/announcements/a-1", headers={"secret-key": "nope"}),
    case("admin delete soft_delete not a bool", "DELETE", "/v1/announcements/a-1", headers=KEY, query={"soft_delete": "kinda"}),
]


# Preserve recorded responses for graduated GETs that Python no longer serves.
FROZEN = (
    "changelogs limit zero",
    "changelogs limit not a number",
    "features missing parameters",
    "admin list without the key header",
    "admin list with a wrong key",
    "admin list unknown type",
    "admin list active_only not a bool",
    "admin get with a wrong key",
)


def strip(detail):
    """Keep what the oracle compares for a validation list: type and loc (and msg for reading)."""
    if isinstance(detail, list):
        return [{"type": item.get("type"), "loc": item.get("loc"), "msg": item.get("msg")} for item in detail]
    return detail


def run() -> dict:
    out = []
    frozen = {c["name"]: c for c in json.loads(OUT.read_text())["cases"] if c["name"] in FROZEN}
    for item in CASES:
        if item["name"] in FROZEN:
            out.append(frozen[item["name"]])
            continue
        kwargs = {"params": item["query"], "headers": dict(item["headers"])}
        if item["raw"] is not None:
            kwargs["content"] = item["raw"]
        elif item["body"] is not ...:
            kwargs["json"] = item["body"]
        response = client.request(item["method"], item["path"], **kwargs)
        content_type = response.headers.get("content-type", "")
        record = {**item, "status": response.status_code, "content_type": content_type.split(";")[0]}
        record["body"] = None if item["body"] is ... else item["body"]
        if content_type.startswith("application/json"):
            payload = response.json()
            if isinstance(payload, dict) and "detail" in payload:
                payload = {**payload, "detail": strip(payload["detail"])}
            record["response"] = payload
        else:
            record["text"] = response.text
        if "retry-after" in response.headers:
            record["retry_after"] = response.headers["retry-after"]
        out.append(record)
    return {"uid": UID, "admin_key": ADMIN, "signing_key": SIGNING, "valid_token": TOKEN, "opt_outs": opt_outs, "cases": out}


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(run(), indent=1, sort_keys=True) + "\n")
    print("wrote", OUT)
