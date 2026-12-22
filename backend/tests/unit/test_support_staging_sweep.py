"""Exercise the IAM-only HTTP boundary, real audit, recovery and the independent ticket command."""

from datetime import timedelta
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import support_api
from database import legal_holds
from scripts.support import monitor_staging_sweep as monitor
from tests.unit.test_support_holds import NOW, SESSION, STAGED, UID, _ctx, _run, client
from utils import support_api_auth
from utils.support import holds

PATH = "/v1/support/session-staging/sweep"
AUTHORITY = f"legal_holds/{UID}"
HEADERS = {"X-Support-Ticket": "daily", "X-Support-Actor": "owner", "X-Support-Reason": "daily preservation"}


@pytest.fixture
def api(client, monkeypatch):
    app = support_api.create_app()
    app.dependency_overrides[support_api_auth.get_support_caller] = lambda: support_api_auth.SupportCaller("operator")
    _run(holds.place, _ctx(apply=True), review_by="2027-01-01")
    client.storage.listed.clear()
    return TestClient(app)


def _post(api):
    return api.post(PATH, json={"apply": True}, headers=HEADERS)


def test_daily_coverage_and_release(api, client, monkeypatch):
    original = client.docs[AUTHORITY].copy()
    monkeypatch.setattr(holds, "_now", lambda: NOW + timedelta(days=1))
    monkeypatch.setattr(holds, "STAGING_PAGE_SIZE", 1)
    one = client.storage.add(SESSION, metadata={"existing": "keep"})
    two = client.storage.add(SESSION + "-2")
    three = client.storage.add(SESSION.replace("_prod", "_dev"))
    foreign = client.storage.add(SESSION + "-other", temporary_hold=True, metadata={"legal_hold_owner": "external"})
    operational = client.storage.add(SESSION + "-op", temporary_hold=True)
    other = client.storage.add(STAGED)
    assert api.post(PATH, json={}, headers=HEADERS).status_code == 422
    assert api.post(PATH, json={"apply": True}).status_code == 422
    assert not client.storage.patches
    with monkeypatch.context() as guard:
        guard.setattr(legal_holds, "place_legal_hold", lambda *a, **k: pytest.fail("must never refresh a hold"))
        assert _post(api).json() == {"held": 1, "newly_marked": 3, "failed": 0}
        assert _post(api).json() == {"held": 1, "newly_marked": 0, "failed": 0}
    assert all(b.temporary_hold and holds._ours(b, UID) for b in (one, two, three))
    assert one.metadata["legal_hold_ticket"] == "ic-1"
    assert client.docs[AUTHORITY] == original
    assert len(client.storage.patches) == 3
    assert not other.temporary_hold
    assert all("/session-staging/" in prefix for _, prefix, _ in client.storage.listed)
    _run(holds.release, _ctx(apply=True))
    assert not any(b.temporary_hold for b in (one, two, three))
    assert one.metadata == {"existing": "keep"}
    assert (
        operational.temporary_hold and foreign.temporary_hold and foreign.metadata == {"legal_hold_owner": "external"}
    )
    assert _post(api).json() == {"held": 0, "newly_marked": 0, "failed": 0}


def test_pages_past_operator_limit_and_continues_after_bad_authority(api, client):
    for i in range(2001):
        client.docs[f"legal_holds/0{i}"] = dict(client.docs[AUTHORITY], active=False)
    client.docs["legal_holds/invalid"] = {"active": True}
    blob = client.storage.add(SESSION)
    response = _post(api)
    assert response.status_code == 503 and response.json()["detail"] == {"held": 1, "newly_marked": 1, "failed": 1}
    assert blob.temporary_hold
    assert [doc["outcome"] for doc in client.docs.values() if doc.get("command") == "hold sweep"] == ["failed"]


def test_partial_patch_retries_only_missing_and_never_claims_foreign_mark(api, client):
    client.storage.add(SESSION)
    other = client.storage.add(SESSION + "-foreign", metadata={"legal_hold_uid": "elsewhere"})
    client.storage.add(SESSION + "-bad")
    client.storage.fail_patch.add(SESSION + "-bad")
    assert _post(api).json()["detail"] == {"held": 1, "newly_marked": 1, "failed": 2}
    assert other.metadata == {"legal_hold_uid": "elsewhere"} and not other.temporary_hold
    client.storage.fail_patch.clear()
    del client.storage.blobs[(other.bucket_name, other.name)]
    assert _post(api).json() == {"held": 1, "newly_marked": 1, "failed": 0}
    assert client.storage.patches.count(SESSION) == 1


def test_release_after_partial_listing_and_lost_patch_reply(api, client, monkeypatch):
    old = client.storage.add(SESSION + "-old")
    assert _post(api).status_code == 200
    blob = client.storage.add(SESSION)
    original = blob.patch
    listing = client.storage.list_blobs

    def patch(**kwargs):
        original(**kwargs)
        if blob.temporary_hold:
            client.docs[AUTHORITY]["active"] = False
            raise TimeoutError("response lost")

    def list_blobs(*args, **kwargs):
        if "_dev/" in kwargs["prefix"]:
            monkeypatch.setattr(client.storage, "list_blobs", listing)
            raise TimeoutError("listing failed")
        return listing(*args, **kwargs)

    monkeypatch.setattr(blob, "patch", patch)
    monkeypatch.setattr(client.storage, "list_blobs", list_blobs)
    assert _post(api).status_code == 503
    assert old.temporary_hold
    assert not blob.temporary_hold and not blob.metadata


@pytest.mark.parametrize("failed_read", [True, False])
def test_recover_after_failed_reread_or_rollback_even_if_released(api, client, monkeypatch, failed_read):
    blob = client.storage.add(SESSION)
    original = legal_holds.read_legal_hold

    def release(*args, **kwargs):
        client.docs[AUTHORITY]["active"] = False
        if failed_read:
            raise TimeoutError("authority unavailable")
        client.storage.fail_patch.add(SESSION)
        return original(*args, **kwargs)

    with monkeypatch.context() as ctx:
        ctx.setattr(legal_holds, "read_legal_hold", release)
        assert _post(api).status_code == 503
    assert blob._stored["temporary_hold"]
    client.storage.fail_patch.clear()
    assert _post(api).json() == {"held": 0, "newly_marked": 0, "failed": 0}
    assert not blob.temporary_hold and not blob.metadata
    assert not any(k.startswith("support_staging_pending/") for k in client.docs)


def test_audit_unavailable_prevents_storage_access(api, client):
    client.fail_writes_under = "support_actions/"
    assert _post(api).status_code == 503
    assert not client.storage.listed


def test_replaced_generation_is_never_rolled_back(api, client, monkeypatch):
    blob = client.storage.add(SESSION)
    original = blob.patch

    def replace(**kwargs):
        original(**kwargs)
        blob.generation += 1
        client.docs[AUTHORITY]["active"] = False

    monkeypatch.setattr(blob, "patch", replace)
    assert _post(api).status_code == 503
    assert blob.temporary_hold and client.storage.patches == [SESSION]


@pytest.mark.parametrize(
    "hours,code,expected", [(1, 200, []), (24, 200, ["missed"]), (1, 503, ["failed"]), (None, None, ["missed"])]
)
def test_independent_monitor_tickets(monkeypatch, capsys, hours, code, expected):
    tickets = []
    at = (NOW - timedelta(hours=hours)).isoformat() if hours else None

    def run(command, **kwargs):
        if command[0] == "gcloud":
            assert PATH in command[3]
            return SimpleNamespace(
                stdout=json.dumps([{"timestamp": at, "httpRequest": {"status": code}}] if at else [])
            )
        assert command[:3] == ["/fake/multica", "issue", "create"]
        assert command[command.index("--client-key") + 1].startswith("sha256:")
        tickets.append(command[command.index("--title") + 1].split()[4])

    monkeypatch.setenv("MULTICA_CLI_PATH", "/fake/multica")
    monkeypatch.setenv("SUPPORT_PROJECT_ID", "project")
    monkeypatch.setenv("SUPPORT_OWNER_ID", "owner")
    monkeypatch.setattr(monitor.subprocess, "run", run)
    monitor.monitor(NOW)
    assert tickets == expected
    assert json.loads(capsys.readouterr().out) == {"last_success": at if code == 200 else None, "current": not expected}


def test_monitor_read_and_ticket_failures_are_visible(monkeypatch):
    def unavailable():
        raise TimeoutError

    tickets = []
    monkeypatch.setattr(monitor, "_receipts", unavailable)
    monkeypatch.setattr(monitor, "_ticket", lambda reason, day: tickets.append(reason))
    with pytest.raises(SystemExit):
        monitor.monitor(NOW)
    assert tickets == ["monitor unavailable"]
    monkeypatch.setattr(monitor, "_receipts", lambda: [])
    monkeypatch.setattr(monitor, "_ticket", lambda reason, day: unavailable())
    with pytest.raises(TimeoutError):
        monitor.monitor(NOW)


def test_crash_after_patch_leaves_recoverable_intent(api, client, monkeypatch):
    blob = client.storage.add(SESSION)
    assert _post(api).status_code == 200
    token = blob.metadata[holds.STAGING_SWEEP_KEY].split(":")[0]
    client.docs[AUTHORITY]["active"] = False
    client.docs["support_actions/interrupted"] = {"outcome": "started"}
    client.docs[f"support_staging_pending/{token}"] = {"action": "interrupted", "started_at": NOW, "uid": UID}
    assert _post(api).status_code == 503
    assert blob.temporary_hold
    monkeypatch.setattr(holds, "_now", lambda: NOW + timedelta(hours=3))
    assert _post(api).status_code == 200
    assert not blob.temporary_hold and not blob.metadata


def test_concurrent_release_rolls_back_this_run_only(api, client, monkeypatch):
    old = client.storage.add(SESSION + "-previous")
    assert _post(api).status_code == 200
    new = client.storage.add(SESSION, metadata={"keep": "value"})
    original = new.patch

    def race(**kwargs):
        original(**kwargs)
        client.docs[AUTHORITY]["active"] = False

    monkeypatch.setattr(new, "patch", race)
    assert _post(api).status_code == 200
    assert not new.temporary_hold and new.metadata == {"keep": "value"}
    assert old.temporary_hold


def test_missing_authority_fails_closed(api, client, monkeypatch):
    blob = client.storage.add(SESSION)
    monkeypatch.setattr(legal_holds, "read_legal_hold", lambda *a, **k: None)
    assert _post(api).status_code == 503
    assert blob.temporary_hold


@pytest.mark.parametrize("cleanup", ["sweep", "release"])
def test_placement_cannot_skip_a_mark_about_to_be_cleared(api, client, monkeypatch, cleanup):
    blob = client.storage.add(SESSION)
    clear = holds._patch_release_blob
    attempts = []

    def place_before_clear(target):
        # The old mark is still visible to placement at the last possible moment.
        try:
            _run(holds.place, _ctx(apply=True, ticket="new"), review_by="2027-01-01")
        except legal_holds.DestructiveOperationInProgress:
            attempts.append("blocked")
        else:
            attempts.append("placed")
        return clear(target)

    monkeypatch.setattr(holds, "_patch_release_blob", place_before_clear)
    if cleanup == "sweep":
        patch = blob.patch

        def release_during_mark(**kwargs):
            if blob.temporary_hold:
                client.docs[AUTHORITY]["active"] = False
            patch(**kwargs)

        with monkeypatch.context() as race:
            race.setattr(blob, "patch", release_during_mark)
            assert _post(api).status_code == 200
    else:
        assert _post(api).status_code == 200
        _run(holds.release, _ctx(apply=True))

    assert attempts == ["blocked"]
    assert not client.docs[AUTHORITY]["active"] and not blob.temporary_hold
    _run(holds.place, _ctx(apply=True, ticket="new"), review_by="2027-01-01")
    assert client.docs[AUTHORITY]["active"] and blob.temporary_hold
    assert blob.metadata["legal_hold_ticket"] == "new"


@pytest.mark.parametrize("cleanup", ["sweep", "release"])
def test_placement_winning_gate_keeps_sweep_mark(api, client, monkeypatch, cleanup):
    blob = client.storage.add(SESSION)
    patch = blob.patch
    acquire = legal_holds.acquire_destructive_operation

    def release_during_mark(**kwargs):
        client.docs[AUTHORITY]["active"] = False
        patch(**kwargs)

    def place_before_rollback(*args, **kwargs):
        _run(holds.place, _ctx(apply=True, ticket="new"), review_by="2027-01-01")
        acquire(*args, **kwargs)

    monkeypatch.setattr(legal_holds, "acquire_destructive_operation", place_before_rollback)
    if cleanup == "sweep":
        monkeypatch.setattr(blob, "patch", release_during_mark)
        assert _post(api).json() == {"held": 1, "newly_marked": 1, "failed": 0}
    else:
        assert _post(api).status_code == 200
        with pytest.raises(holds.HoldCommandError, match="new hold is active"):
            _run(holds.release, _ctx(apply=True))
    assert client.docs[AUTHORITY]["ticket"] == "new"
    assert client.docs[AUTHORITY]["active"] and blob.temporary_hold
    assert client.storage.patches == [SESSION]
    assert not any(k.startswith("support_staging_pending/") for k in client.docs)
