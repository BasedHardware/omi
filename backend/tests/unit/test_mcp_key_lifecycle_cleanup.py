"""Unit tests for server-side superseded app-key retirement and unclaimed link-key TTL."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import database.api_key_cache as api_key_cache
import database.lead_agent as lead_agent_db
import database.mcp_api_key as mcp_api_key_db
import database.redis_db as redis_db
from database.api_key_metadata import ApiKeyValidationError
from routers import api_key_management as routes
from tests.unit.fixtures.api_key_revocation_fakes import RedisStore
from tests.unit.test_api_key_listability_contract import _Firestore, _mcp_grant_keys
from utils import mcp_key_telemetry as telemetry
from utils import voice_inbox as voice_inbox_utils


@pytest.fixture
def env(monkeypatch):
    """Hermetic Firestore + Redis + Lead Agent environment with minimal monkeypatching."""
    store = RedisStore()
    db = _Firestore()
    state = {
        "user_row": {},
        "lead_read_error": None,
        "lead_write_error": None,
        "events": [],
        "scheduled_expired": [],
        "queued": [],
        "wakes": [],
        "deliveries": [],
    }

    def read_pointer(uid, _client=None):
        if state["lead_read_error"] is not None:
            raise state["lead_read_error"]
        return dict(state["user_row"])

    def save_agreed(uid, change, _client):
        if state["lead_write_error"] is not None:
            raise state["lead_write_error"]
        patch = change(dict(state["user_row"]))
        if patch:
            state["user_row"].update(patch)
            state["events"].append(("rotate_lead", uid, patch.get("lead_agent_key_id"), patch.get("lead_agent_chosen")))

    def move_sync(uid, old_id, new_id):
        state["events"].append(("move_pending_sync", uid, old_id, new_id))

    monkeypatch.setattr(redis_db, "r", store)
    monkeypatch.setattr(api_key_cache, "_redis", lambda: redis_db.r)
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(lead_agent_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(lead_agent_db, "_read_pointer", read_pointer)
    monkeypatch.setattr(lead_agent_db, "_save_agreed", save_agreed)
    monkeypatch.setattr(voice_inbox_utils, "move_pending_prompts_sync", move_sync)
    monkeypatch.setattr(telemetry, "submit_with_context", lambda _exec, fn, **kw: state["queued"].append((fn, kw)))
    monkeypatch.setattr(
        telemetry,
        "schedule_expired_mcp_key_cleanup",
        lambda uid, ids: state["scheduled_expired"].append((uid, list(ids))),
    )
    monkeypatch.setattr(
        routes,
        "schedule_expired_mcp_key_cleanup",
        lambda uid, ids: state["scheduled_expired"].append((uid, list(ids))),
    )
    return db, state


def _seed_mcp_key(
    db: _Firestore,
    *,
    key_id: str,
    user_id: str = "user-1",
    name: str = "OpenClaw (Omi app)",
    raw_hex: str,
    created_at: datetime,
    last_used_at: datetime | None = None,
    unclaimed_expires_at: datetime | None = None,
    voice_inbox: dict | None = None,
) -> str:
    raw = f"omi_mcp_{raw_hex}"
    hashed = mcp_api_key_db.hash_api_key(raw_hex)
    doc = {
        "id": key_id,
        "user_id": user_id,
        "name": name,
        "hashed_key": hashed,
        "key_prefix": f"omi_mcp_{raw_hex[:4]}...{raw_hex[-4:]}",
        "created_at": created_at,
        "last_used_at": last_used_at,
        "app_id": mcp_api_key_db.MCP_DEFAULT_APP_ID,
        "scopes": ["memories.read", "conversations.read", "action_items.read", "goals.read"],
    }
    if unclaimed_expires_at is not None:
        doc["unclaimed_expires_at"] = unclaimed_expires_at
    if voice_inbox is not None:
        doc["voice_inbox"] = voice_inbox
    db.seed("mcp_api_keys", key_id, doc)
    mcp_api_key_db._seed_mcp_memory_grant(user_id, key_id, firestore_client=db)
    return raw


# ---------------------------------------------------------------------------
# Gap 1: Server-side retirement on first use of a newer app key
# ---------------------------------------------------------------------------


def test_first_use_schedules_retirement_only_for_app_agent_keys(env):
    _db, state = env

    telemetry.schedule_mcp_key_first_used({"first_use": True, "agent": "grok_bot", "user_id": "u1", "key_id": "k-new"})
    telemetry.schedule_mcp_key_first_used({"first_use": True, "agent": "custom", "user_id": "u1", "key_id": "k-custom"})
    telemetry.schedule_mcp_key_first_used(
        {"first_use": True, "agent": "manual_key", "user_id": "u1", "key_id": "k-manual"}
    )
    telemetry.schedule_mcp_key_first_used(
        {"first_use": True, "agent": "unknown", "user_id": "u1", "key_id": "k-unknown"}
    )
    telemetry.schedule_mcp_key_first_used({"first_use": False, "agent": "grok_bot", "user_id": "u1", "key_id": "k-old"})

    retire_calls = [(fn, kw) for fn, kw in state["queued"] if fn is telemetry._retire_superseded_app_keys]
    assert retire_calls == [
        (telemetry._retire_superseded_app_keys, {"uid": "u1", "key_id": "k-new"}),
        (telemetry._retire_superseded_app_keys, {"uid": "u1", "key_id": "k-custom"}),
    ]


def test_retire_superseded_app_keys_revokes_older_same_agent_keys_only(env):
    db, _state = env
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    _seed_mcp_key(db, key_id="k-oldest-unused", name="My Bot (Omi app)", raw_hex="1" * 32, created_at=t0)
    raw_old = _seed_mcp_key(
        db,
        key_id="k-old-used",
        name="my bot (Omi app)",
        raw_hex="2" * 32,
        created_at=t0 + timedelta(hours=1),
        last_used_at=t0 + timedelta(hours=2),
    )
    raw_new = _seed_mcp_key(
        db,
        key_id="k-new-used",
        name="My Bot (Omi app)",
        raw_hex="3" * 32,
        created_at=t0 + timedelta(hours=3),
        last_used_at=t0 + timedelta(hours=4),
    )
    _seed_mcp_key(
        db,
        key_id="k-newer-pending",
        name="My Bot (Omi app)",
        raw_hex="4" * 32,
        created_at=t0 + timedelta(hours=5),
    )
    _seed_mcp_key(
        db,
        key_id="k-other-agent",
        name="Hermes (Omi app)",
        raw_hex="5" * 32,
        created_at=t0,
        last_used_at=t0 + timedelta(minutes=5),
    )
    _seed_mcp_key(
        db,
        key_id="k-manual-same-base",
        name="My Bot",
        raw_hex="6" * 32,
        created_at=t0,
        last_used_at=t0 + timedelta(minutes=5),
    )

    deleted = mcp_api_key_db.retire_superseded_app_keys("user-1", "k-new-used")

    assert sorted(deleted) == ["k-old-used", "k-oldest-unused"]
    remaining_ids = sorted(k.id for k in mcp_api_key_db.get_mcp_keys_for_user("user-1"))
    assert remaining_ids == ["k-manual-same-base", "k-new-used", "k-newer-pending", "k-other-agent"]
    assert mcp_api_key_db.get_user_and_scopes_by_api_key(raw_old) is None
    assert mcp_api_key_db.get_user_and_scopes_by_api_key(raw_new)["key_id"] == "k-new-used"
    assert "k-old-used" not in _mcp_grant_keys(db, "user-1")


def test_retire_superseded_app_keys_out_of_order_never_revokes_newer_used_key(env):
    db, _state = env
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    _seed_mcp_key(db, key_id="k1", name="OpenClaw (Omi app)", raw_hex="1" * 32, created_at=t0, last_used_at=t0)
    _seed_mcp_key(
        db,
        key_id="k2",
        name="OpenClaw (Omi app)",
        raw_hex="2" * 32,
        created_at=t0 + timedelta(hours=1),
        last_used_at=t0 + timedelta(hours=3),
    )
    _seed_mcp_key(
        db,
        key_id="k3",
        name="OpenClaw (Omi app)",
        raw_hex="3" * 32,
        created_at=t0 + timedelta(hours=2),
        last_used_at=t0 + timedelta(hours=2, minutes=1),
    )

    deleted = mcp_api_key_db.retire_superseded_app_keys("user-1", "k2")

    assert sorted(deleted) == ["k1", "k2"]
    assert [k.id for k in mcp_api_key_db.get_mcp_keys_for_user("user-1")] == ["k3"]


def test_retire_superseded_app_keys_rotates_lead_agent_and_hands_off_prompts_before_delete(env, monkeypatch):
    db, state = env
    state["user_row"] = {"lead_agent_key_id": "k-old-lead", "lead_agent_chosen": True}
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    _seed_mcp_key(
        db,
        key_id="k-old-lead",
        name="OpenClaw (Omi app)",
        raw_hex="1" * 32,
        created_at=t0,
        last_used_at=t0 + timedelta(minutes=5),
    )
    _seed_mcp_key(
        db,
        key_id="k-new",
        name="OpenClaw (Omi app)",
        raw_hex="2" * 32,
        created_at=t0 + timedelta(hours=1),
        last_used_at=t0 + timedelta(hours=1, minutes=1),
    )
    real_delete = mcp_api_key_db.delete_mcp_key

    def tracked_delete(uid, key_id, **kwargs):
        state["events"].append(("delete", uid, key_id))
        return real_delete(uid, key_id, **kwargs)

    monkeypatch.setattr(mcp_api_key_db, "delete_mcp_key", tracked_delete)

    deleted = mcp_api_key_db.retire_superseded_app_keys("user-1", "k-new")

    assert deleted == ["k-old-lead"]
    assert state["user_row"]["lead_agent_key_id"] == "k-new"
    assert state["user_row"]["lead_agent_chosen"] is True
    assert state["events"] == [
        ("rotate_lead", "user-1", "k-new", True),
        ("move_pending_sync", "user-1", "k-old-lead", "k-new"),
        ("delete", "user-1", "k-old-lead"),
    ]


def test_rotate_lead_agent_key_preserves_legacy_missing_consent_and_rejects_stale_or_deleted_target(env):
    db, state = env
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    _seed_mcp_key(db, key_id="k1", name="OpenClaw (Omi app)", raw_hex="1" * 32, created_at=t0, last_used_at=t0)
    _seed_mcp_key(
        db,
        key_id="k2",
        name="OpenClaw (Omi app)",
        raw_hex="2" * 32,
        created_at=t0 + timedelta(hours=1),
        last_used_at=t0 + timedelta(hours=1),
    )

    # F2 (privacy): legacy row without lead_agent_chosen must not become lead_agent_chosen=True.
    state["user_row"] = {"lead_agent_key_id": "k1"}
    assert lead_agent_db.rotate_lead_agent_key("user-1", "k1", "k2") is True
    assert state["user_row"]["lead_agent_key_id"] == "k2"
    assert "lead_agent_chosen" not in state["user_row"]
    assert lead_agent_db.read_request_consent("user-1").lead_chosen is False

    # F1: stale task trying to rotate k1 -> deleted key (or after pointer already moved to k2) is a no-op.
    assert lead_agent_db.rotate_lead_agent_key("user-1", "k1", "k-deleted") is False
    assert lead_agent_db.rotate_lead_agent_key("user-1", "k1", "k2") is False
    assert state["user_row"]["lead_agent_key_id"] == "k2"

    # F1: pointer still at k2, but target k-deleted does not exist -> returns False and leaves k2 intact.
    assert lead_agent_db.rotate_lead_agent_key("user-1", "k2", "k-deleted") is False
    assert state["user_row"]["lead_agent_key_id"] == "k2"


def test_retire_superseded_app_keys_keeps_old_lead_key_if_migration_fails(env):
    db, state = env
    state["user_row"] = {"lead_agent_key_id": "k-old-lead", "lead_agent_chosen": True}
    state["lead_write_error"] = RuntimeError("firestore down")
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    _seed_mcp_key(db, key_id="k-oldest", name="OpenClaw (Omi app)", raw_hex="1" * 32, created_at=t0)
    _seed_mcp_key(
        db,
        key_id="k-old-lead",
        name="OpenClaw (Omi app)",
        raw_hex="2" * 32,
        created_at=t0 + timedelta(hours=1),
        last_used_at=t0 + timedelta(hours=1, minutes=5),
    )
    _seed_mcp_key(
        db,
        key_id="k-new",
        name="OpenClaw (Omi app)",
        raw_hex="3" * 32,
        created_at=t0 + timedelta(hours=2),
        last_used_at=t0 + timedelta(hours=2, minutes=1),
    )

    deleted = mcp_api_key_db.retire_superseded_app_keys("user-1", "k-new")

    assert deleted == ["k-oldest"]
    remaining_ids = sorted(k.id for k in mcp_api_key_db.get_mcp_keys_for_user("user-1"))
    assert remaining_ids == ["k-new", "k-old-lead"]


def test_retire_superseded_app_keys_skips_all_deletes_if_lead_agent_unreadable(env):
    db, state = env
    state["lead_read_error"] = RuntimeError("firestore down")
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    _seed_mcp_key(db, key_id="k-old", name="OpenClaw (Omi app)", raw_hex="1" * 32, created_at=t0, last_used_at=t0)
    _seed_mcp_key(
        db,
        key_id="k-new",
        name="OpenClaw (Omi app)",
        raw_hex="2" * 32,
        created_at=t0 + timedelta(hours=1),
        last_used_at=t0 + timedelta(hours=1),
    )

    deleted = mcp_api_key_db.retire_superseded_app_keys("user-1", "k-new")

    assert deleted == []
    assert sorted(k.id for k in mcp_api_key_db.get_mcp_keys_for_user("user-1")) == ["k-new", "k-old"]


def test_first_use_claim_not_consumed_when_auth_batch_commit_fails(env, monkeypatch):
    # F5: a transient batch.commit failure must not burn the 7-day Redis first-use claim.
    db, _state = env
    now = datetime.now(timezone.utc)
    raw = _seed_mcp_key(
        db,
        key_id="k-retry",
        raw_hex="9" * 32,
        created_at=now - timedelta(minutes=5),
        last_used_at=None,
    )
    real_batch = db.batch
    should_fail = {"commit": True}

    def flaky_batch():
        batch = real_batch()
        real_commit = batch.commit

        def maybe_fail(**kwargs):
            if should_fail["commit"]:
                raise RuntimeError("transient firestore error")
            return real_commit(**kwargs)

        batch.commit = maybe_fail
        return batch

    monkeypatch.setattr(db, "batch", flaky_batch)

    with pytest.raises(RuntimeError, match="transient firestore error"):
        mcp_api_key_db.get_api_key_auth_result(raw)

    should_fail["commit"] = False
    retry = mcp_api_key_db.get_api_key_auth_result(raw)

    assert retry.context is not None
    assert retry.context["first_use"] is True


# ---------------------------------------------------------------------------
# Gap 2: Unclaimed TTL for link-backed keys
# ---------------------------------------------------------------------------


def test_create_mcp_key_persists_unclaimed_expires_at_only_when_ttl_provided(env):
    db, _state = env

    _, link_key = mcp_api_key_db.create_mcp_key("user-1", "Hermes (Omi app)", unclaimed_ttl_seconds=7200)
    _, raw_key = mcp_api_key_db.create_mcp_key("user-1", "Hermes (Omi app)")

    link_doc = db.collection("mcp_api_keys").document(link_key.id).get().to_dict()
    raw_doc = db.collection("mcp_api_keys").document(raw_key.id).get().to_dict()

    assert link_doc["unclaimed_expires_at"] == link_doc["created_at"] + timedelta(seconds=7200)
    assert "unclaimed_expires_at" not in raw_doc


@pytest.mark.parametrize("bad_ttl", [0, -60, 299, 86401, True, False])
def test_create_mcp_key_rejects_out_of_range_unclaimed_ttl(env, bad_ttl):
    db, _state = env

    with pytest.raises(ApiKeyValidationError, match="unclaimed_ttl_seconds"):
        mcp_api_key_db.create_mcp_key("user-1", "Hermes (Omi app)", unclaimed_ttl_seconds=bad_ttl)

    assert db.collection("mcp_api_keys")._records == {}


def test_auth_denies_expired_unclaimed_key_and_schedules_cleanup(env):
    db, state = env
    now = datetime.now(timezone.utc)
    raw_expired = _seed_mcp_key(
        db,
        key_id="k-expired",
        raw_hex="a" * 32,
        created_at=now - timedelta(hours=3),
        last_used_at=None,
        unclaimed_expires_at=now - timedelta(minutes=1),
    )

    result = mcp_api_key_db.get_api_key_auth_result(raw_expired)

    assert result.context is None
    assert state["scheduled_expired"] == [("user-1", ["k-expired"])]


def test_auth_before_expiry_claims_key_and_clears_unclaimed_expires_at(env):
    db, _state = env
    now = datetime.now(timezone.utc)
    raw_live = _seed_mcp_key(
        db,
        key_id="k-claimed",
        raw_hex="b" * 32,
        created_at=now - timedelta(minutes=30),
        last_used_at=None,
        unclaimed_expires_at=now + timedelta(minutes=90),
    )

    result = mcp_api_key_db.get_api_key_auth_result(raw_live)

    assert result.context is not None
    assert result.context["key_id"] == "k-claimed"
    assert result.context["first_use"] is True
    stored = db.collection("mcp_api_keys").document("k-claimed").get().to_dict()
    assert stored["last_used_at"] is not None
    assert "unclaimed_expires_at" not in stored


def test_get_mcp_keys_route_omits_expired_unclaimed_keys_and_schedules_cleanup(env):
    db, state = env
    now = datetime.now(timezone.utc)
    _seed_mcp_key(
        db,
        key_id="k-expired",
        raw_hex="c" * 32,
        created_at=now - timedelta(hours=3),
        last_used_at=None,
        unclaimed_expires_at=now - timedelta(minutes=1),
    )
    _seed_mcp_key(
        db,
        key_id="k-active-pending",
        raw_hex="d" * 32,
        created_at=now - timedelta(minutes=10),
        last_used_at=None,
        unclaimed_expires_at=now + timedelta(minutes=110),
    )
    _seed_mcp_key(
        db,
        key_id="k-raw-unused",
        raw_hex="e" * 32,
        created_at=now - timedelta(days=5),
        last_used_at=None,
    )
    _seed_mcp_key(
        db,
        key_id="k-used-with-stale-field",
        raw_hex="f" * 32,
        created_at=now - timedelta(days=2),
        last_used_at=now - timedelta(days=2),
        unclaimed_expires_at=now - timedelta(days=1),
    )

    listed = routes.get_mcp_keys(uid="user-1")

    assert sorted(k.id for k in listed) == ["k-active-pending", "k-raw-unused", "k-used-with-stale-field"]
    assert state["scheduled_expired"] == [("user-1", ["k-expired"])]
    all_keys = mcp_api_key_db.get_mcp_keys_for_user("user-1")
    assert sorted(k.id for k in all_keys) == [
        "k-active-pending",
        "k-expired",
        "k-raw-unused",
        "k-used-with-stale-field",
    ]


def test_cleanup_expired_unclaimed_mcp_keys_skips_claimed_and_lead_agent_keys(env):
    db, state = env
    state["user_row"] = {"lead_agent_key_id": "k-lead", "lead_agent_chosen": True}
    now = datetime.now(timezone.utc)
    _seed_mcp_key(
        db,
        key_id="k-still-expired",
        raw_hex="1" * 32,
        created_at=now - timedelta(hours=3),
        last_used_at=None,
        unclaimed_expires_at=now - timedelta(minutes=1),
    )
    _seed_mcp_key(
        db,
        key_id="k-claimed-race",
        raw_hex="2" * 32,
        created_at=now - timedelta(hours=3),
        last_used_at=now - timedelta(seconds=1),
        unclaimed_expires_at=now - timedelta(minutes=1),
    )
    _seed_mcp_key(
        db,
        key_id="k-lead",
        raw_hex="3" * 32,
        created_at=now - timedelta(hours=3),
        last_used_at=None,
        unclaimed_expires_at=now - timedelta(minutes=1),
    )

    deleted = mcp_api_key_db.cleanup_expired_unclaimed_mcp_keys(
        "user-1", ["k-still-expired", "k-claimed-race", "k-lead"]
    )

    assert deleted == ["k-still-expired"]
    assert not db.collection("mcp_api_keys").document("k-still-expired").get().exists
    assert db.collection("mcp_api_keys").document("k-claimed-race").get().exists
    assert db.collection("mcp_api_keys").document("k-lead").get().exists
    assert "k-still-expired" not in _mcp_grant_keys(db, "user-1")
    assert "k-claimed-race" in _mcp_grant_keys(db, "user-1")


def test_create_mcp_key_route_forwards_unclaimed_ttl_seconds(monkeypatch):
    created = routes.McpApiKey(
        id="key-1",
        name="Hermes (Omi app)",
        key_prefix="omi_mcp_abcd...1234",
        created_at=datetime.now(timezone.utc),
        scopes=["memories.read"],
    )
    create = MagicMock(return_value=("raw-key", created))
    monkeypatch.setattr(routes.mcp_api_key_db, "create_mcp_key", create)

    response = routes.create_mcp_key(
        routes.McpApiKeyCreate(name="Hermes (Omi app)", scopes=["memories.read"], unclaimed_ttl_seconds=7200),
        uid="user-1",
    )

    assert response.key == "raw-key"
    create.assert_called_once_with(
        "user-1",
        "Hermes (Omi app)",
        scopes=["memories.read"],
        unclaimed_ttl_seconds=7200,
    )
