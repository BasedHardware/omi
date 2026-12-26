#!/usr/bin/env python3
"""Generate internal/api/telemetry/testdata/models.json from the serving pydantic models.

Run:  backend/.venv/bin/python backend-go/internal/api/telemetry/rules/gen/gen_model_vectors.py
For each request body it records what the model accepts (the normalized value) or the
validation issues (type and loc) FastAPI would answer with, and for stored announcement
documents the JSON the response model serializes. No store or network is used.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[6]
OUT = HERE.parents[2] / "testdata" / "models.json"
sys.path.insert(0, str(REPO / "backend"))
os.environ["ENCRYPTION_SECRET"] = "synthetic-test-key-0123456789abcdef0123456789"
os.environ["ADMIN_KEY"] = "test-admin-key-"

from pydantic import ValidationError  # noqa: E402

from models.announcement import Announcement  # noqa: E402
from models.feedback import MobileFeedbackRequest  # noqa: E402
from routers.announcements import (  # noqa: E402
    CreateAnnouncementRequest,
    DismissAnnouncementRequest,
    UpdateAnnouncementRequest,
)
from routers.csat import CsatRatingRequest  # noqa: E402

CREATED = datetime(2026, 12, 10, 12, 0, 30, 250000, tzinfo=timezone.utc)


def plain(value):
    if isinstance(value, datetime):
        return {"$ts": value.astimezone(timezone.utc).isoformat()}
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if hasattr(value, "value") and not isinstance(value, (str, int, float, bool)):
        return value.value
    return value


def attempt(model, body, accepted):
    try:
        parsed = model.model_validate(body)
    except ValidationError as error:
        return {"body": body, "issues": [{"type": e["type"], "loc": ["body", *e["loc"]]} for e in error.errors()]}
    return {"body": body, "issues": [], "accepted": accepted(parsed)}


FB = {"feedback_id": "fb-1", "kind": "summary_helpfulness", "target_id": "conv-1", "value": 1}
FEEDBACK = [
    FB, {**FB, "value": -1}, {**FB, "value": True}, {**FB, "value": 1.0}, {**FB, "value": -1.0}, {**FB, "value": "1"},
    {**FB, "value": 1.5}, {**FB, "value": None}, {**FB, "feedback_id": "  fb-2  ", "target_id": " c "},
    {**FB, "feedback_id": "x" * 128}, {**FB, "feedback_id": "é" * 128}, {**FB, "feedback_id": "é" * 129},
    {**FB, "feedback_id": " " + "x" * 128}, {**FB, "target_id": "t" * 257}, {**FB, "kind": "recording_quality"},
    {**FB, "kind": "recording_quality", "target_kind": "recording", "reason": "recording_other"},
    {**FB, "kind": "recording_quality", "target_kind": "conversation", "reason": "summary_other"},
    {**FB, "kind": "recording_quality", "target_kind": None}, {**FB, "target_kind": "conversation"},
    {**FB, "target_kind": "recording"}, {**FB, "target_kind": 5}, {**FB, "reason": "summary_other"},
    {**FB, "reason": None, "comment": None}, {**FB, "reason": 5}, {**FB, "comment": "c" * 1000}, {**FB, "comment": ""},
    {**FB, "comment": 5}, {**FB, "schema_version": "mobile_feedback.v1"}, {**FB, "schema_version": None},
    {**FB, "app_version": "1.2.3+45", "app_build": "45", "platform": "iOS", "client_app_namespace": "com.omi",
     "client_app_profile": "prod", "correlation_id": "corr-1"},
    {**FB, "app_version": "v" * 65, "app_build": "b" * 65, "client_app_namespace": "n" * 129,
     "client_app_profile": "p" * 33, "correlation_id": "c" * 129},
    {**FB, "unknown_field": 1}, {**FB, "kind": 5, "value": [1]}, {"feedback_id": None, "kind": None, "target_id": None, "value": 1},
    [], "text", None, 5,
]

CSAT = [
    {"platform": "macos", "score": 4}, {"platform": "macos", "score": "4"}, {"platform": "macos", "score": " 4 "},
    {"platform": "macos", "score": 4.0}, {"platform": "macos", "score": True}, {"platform": "macos", "score": "4.0"},
    {"platform": "macos", "score": "4.5"}, {"platform": "macos", "score": 1e30}, {"platform": "macos", "score": None},
    {"platform": "macos", "score": 4, "app_version": None}, {"platform": "macos", "score": 4, "app_version": 5},
    {"platform": "macos", "score": 4, "comment": None, "revision": "2"}, {"platform": "macos", "score": 4, "revision": None},
    {"platform": "macos", "score": 4, "revision": 2.5}, {"platform": "macos", "score": [4]}, {"platform": None, "score": 4},
    {"platform": "macos", "score": 99999999999999999999}, {"platform": "macos", "score": "1_0"}, [], None,
]

DISMISS = [
    {}, {"cta_clicked": True}, {"cta_clicked": "true"}, {"cta_clicked": "yes"}, {"cta_clicked": "ON"}, {"cta_clicked": 1},
    {"cta_clicked": 0}, {"cta_clicked": 2}, {"cta_clicked": 1.0}, {"cta_clicked": 0.5}, {"cta_clicked": None},
    {"cta_clicked": "maybe"}, {"cta_clicked": []}, {"other": 1}, [], None, "x",
]

ANN = {"id": "a-1", "type": "changelog", "content": {"title": "t"}}
CREATE = [
    ANN, {**ANN, "active": False}, {**ANN, "active": "no"}, {**ANN, "active": None}, {**ANN, "id": 5}, {**ANN, "id": ""},
    {**ANN, "type": "feature", "app_version": "1.0.5", "firmware_version": "2.1.0", "device_models": ["Omi", "Omi 2"]},
    {**ANN, "device_models": []}, {**ANN, "device_models": "Omi"}, {**ANN, "device_models": [None]},
    {**ANN, "app_version": 5}, {**ANN, "expires_at": "2027-01-01T00:00:00Z"}, {**ANN, "expires_at": "2027-01-01T00:00:00"},
    {**ANN, "expires_at": "2027-01-01T07:00:00+07:00"}, {**ANN, "expires_at": "2027-01-01 00:00:00.123456789Z"},
    {**ANN, "expires_at": "2027-01-01"}, {**ANN, "expires_at": 1800000000}, {**ANN, "expires_at": 1800000000.5},
    {**ANN, "expires_at": "1800000000"}, {**ANN, "expires_at": True}, {**ANN, "expires_at": "soon"}, {**ANN, "expires_at": []},
    {**ANN, "targeting": {}}, {**ANN, "targeting": None, "display": None},
    {**ANN, "targeting": {"app_version_min": "1.0.0", "app_version_max": "2.0.0", "platforms": ["ios"],
                           "trigger": "immediate", "test_uids": ["uid-test-a"], "device_models": ["Omi"], "extra": 1}},
    {**ANN, "targeting": {"trigger": "soon"}}, {**ANN, "targeting": {"trigger": None}}, {**ANN, "targeting": []},
    {**ANN, "targeting": {"app_version_min": 5, "platforms": [1, "ios"], "test_uids": "uid"}},
    {**ANN, "display": {}}, {**ANN, "display": {"priority": 5, "start_at": "2026-12-01T00:00:00Z",
                                                  "expires_at": "2027-01-01T00:00:00", "dismissible": False, "show_once": "false"}},
    {**ANN, "display": {"priority": "7"}}, {**ANN, "display": {"priority": 7.0}}, {**ANN, "display": {"priority": 7.5}},
    {**ANN, "display": {"priority": True}}, {**ANN, "display": {"priority": None}}, {**ANN, "display": {"dismissible": None}},
    {**ANN, "display": {"start_at": None, "expires_at": 1800000000}}, {**ANN, "display": "x"},
    {**ANN, "content": {}}, {**ANN, "content": {"title": "t", "changes": [{"title": "a", "description": "b", "icon": None}]}},
    {**ANN, "content": None}, {**ANN, "content": "x"}, {"id": "a"}, {}, [], None,
]

UPDATE = [
    {}, {"active": False}, {"active": None}, {"active": "off"}, {"app_version": "1.0.6", "firmware_version": None},
    {"device_models": []}, {"device_models": ["Omi"]}, {"expires_at": "2027-02-02T00:00:00Z"}, {"expires_at": None},
    {"targeting": {"trigger": "firmware_upgrade", "firmware_version_min": "2.0.0"}}, {"targeting": {}},
    {"display": {"priority": 3, "show_once": False}}, {"display": {"start_at": "2026-12-01T00:00:00+02:00"}},
    {"content": {}}, {"content": {"title": "n"}}, {"content": []}, {"targeting": "x"}, {"active": 5, "device_models": [5]},
    {"unknown": 1}, [], None,
]


def created(parsed):
    announcement = Announcement(
        id=parsed.id, type=parsed.type, created_at=CREATED, active=parsed.active, app_version=parsed.app_version,
        firmware_version=parsed.firmware_version, device_models=parsed.device_models, expires_at=parsed.expires_at,
        targeting=parsed.targeting, display=parsed.display, content=parsed.content,
    )
    return {"wire": announcement.model_dump(mode="json"), "stored": plain(announcement.to_dict())}


def updates(data):
    out = {}
    for name in ("active", "app_version", "firmware_version", "device_models", "expires_at", "content"):
        if getattr(data, name) is not None:
            out[name] = getattr(data, name)
    if data.targeting is not None:
        out["targeting"] = data.targeting.to_dict()
    if data.display is not None:
        out["display"] = data.display.to_dict()
    return plain(out)


TS = {"$ts": "2026-11-01T08:30:00.123456+00:00"}
DOCS = [
    {"id": "a-1", "type": "changelog", "created_at": TS, "active": True, "app_version": "1.0.5", "content": {"title": "t"}},
    {"type": "feature", "created_at": "2026-11-01T08:30:00Z", "firmware_version": 2, "device_models": ["Omi", None, 3]},
    {"id": "", "type": "banner", "created_at": "not a date", "active": "yes", "content": "x"},
    {"id": 7, "created_at": None, "expires_at": "2027-01-01T00:00:00", "app_version": 1.5, "device_models": "Omi"},
    {"id": "a-2", "type": "announcement", "created_at": TS, "expires_at": TS,
     "targeting": {"app_version_min": "1.0.0", "platforms": ["ios"], "trigger": "immediate", "test_uids": [" uid-test-a "]},
     "display": {"priority": 9, "start_at": TS, "expires_at": None, "dismissible": False, "show_once": True},
     "content": {"title": "t", "body": "b", "cta": {"text": "go", "action": "url:https://example.com"}}},
    {"id": "a-3", "created_at": TS, "targeting": {"trigger": "soon"}, "display": {"priority": "high"}},
    {"id": "a-4", "created_at": TS, "targeting": {}, "display": {}},
    {"id": "a-5", "created_at": TS, "targeting": {"platforms": "ios"}, "display": {"priority": "4", "dismissible": "no"}},
    {"id": "a-6", "created_at": TS, "targeting": "x", "display": 5, "content": None, "active": None},
    {"id": "a-7", "created_at": "2026-11-01 08:30:00+02:00", "display": {"start_at": "2026-12-01", "priority": 2.0}},
    {"id": "a-8", "created_at": TS, "display": {"start_at": 1800000000, "show_once": 0, "priority": True}},
    {"id": "a-9", "created_at": TS, "targeting": {"app_version_min": 5}},
    {"id": "a-10", "created_at": TS, "targeting": {"device_models": [1]}, "display": {"expires_at": "soon"}},
]


def revive(value):
    if isinstance(value, dict):
        if set(value) == {"$ts"}:
            return datetime.fromisoformat(value["$ts"])
        return {key: revive(item) for key, item in value.items()}
    if isinstance(value, list):
        return [revive(item) for item in value]
    return value


def stored_doc(doc, index):
    data = revive(doc)
    if not data.get("id"):
        data["id"] = f"doc-{index}"
    try:
        return {"doc": doc, "doc_id": f"doc-{index}", "wire": Announcement.from_dict(data).model_dump(mode="json")}
    except Exception:  # the serving code skips a document it cannot parse
        return {"doc": doc, "doc_id": f"doc-{index}", "wire": None}


def run():
    return {
        "created_at": CREATED.isoformat(),
        "feedback": [attempt(MobileFeedbackRequest, body, lambda p: plain(p.model_dump())) for body in FEEDBACK],
        "csat": [attempt(CsatRatingRequest, body, lambda p: p.model_dump()) for body in CSAT],
        "dismiss": [attempt(DismissAnnouncementRequest, body, lambda p: p.model_dump()) for body in DISMISS],
        "create": [attempt(CreateAnnouncementRequest, body, created) for body in CREATE],
        "update": [attempt(UpdateAnnouncementRequest, body, updates) for body in UPDATE],
        "documents": [stored_doc(doc, index) for index, doc in enumerate(DOCS)],
    }


if __name__ == "__main__":
    OUT.write_text(json.dumps(run(), indent=1, sort_keys=True) + "\n")
    print("wrote", OUT)
