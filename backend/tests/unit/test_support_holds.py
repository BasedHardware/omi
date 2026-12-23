"""Support operator hold commands and their audit trail (support_actions, hold events)."""

from __future__ import annotations

import argparse
import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import AlreadyExists, PreconditionFailed

from database import legal_holds, support_actions
from database.account_deletion_operational_holds import OperationalStorageHoldBlocked, assert_no_protected_object_hold
from scripts.support import ops
from utils.support import account, holds, hold_objects

UID = "uid-held"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)


class _Snapshot:
    def __init__(self, path, payload):
        self.id = path.rsplit("/", 1)[-1]
        self.exists = payload is not None
        self._payload = payload
        self.read_time = self.update_time = NOW

    def to_dict(self):
        return dict(self._payload) if self._payload is not None else None


class _Reference:
    def __init__(self, client, path):
        self.client, self.path = client, path

    def get(self, transaction=None, field_paths=None):
        del transaction, field_paths
        return _Snapshot(self.path, self.client.docs.get(self.path))

    def create(self, payload):
        if self.path in self.client.docs:
            raise AlreadyExists("occupied")
        self.set(payload)
        return SimpleNamespace(update_time=NOW)

    def update(self, fields, option):
        assert option._last_update_time == NOW
        self.set(fields, merge=True)
        return SimpleNamespace(update_time=NOW)

    def delete(self, option):
        assert option._last_update_time == NOW
        del self.client.docs[self.path]

    def set(self, payload, merge=False):
        if self.client.fail_writes_under and self.path.startswith(self.client.fail_writes_under):
            raise RuntimeError("write refused")
        current = dict(self.client.docs.get(self.path, {})) if merge else {}
        self.client.docs[self.path] = {**current, **payload}


class _Collection:
    def __init__(self, client, path, limit=None, after=None, descending=False):
        self.client, self.path, self._limit, self._after = client, path, limit, after
        self._descending = descending

    def document(self, document_id):
        return _Reference(self.client, f"{self.path}/{document_id}")

    def limit(self, count):
        return _Collection(self.client, self.path, count, self._after, self._descending)

    def order_by(self, field, direction="ASCENDING"):
        assert field == "__name__"  # rows are already in document-id order
        if direction == "DESCENDING":
            # Production has no composite index for a descending id order on these
            # subcollections and answers 400 FailedPrecondition (2026-11-21).
            raise AssertionError("descending __name__ order needs a composite index that does not exist")
        return self

    def start_after(self, snapshot):
        return _Collection(self.client, self.path, self._limit, snapshot.id)

    def stream(self):
        depth = self.path.count("/") + 1
        rows = [
            _Snapshot(path, payload)
            for path, payload in sorted(self.client.docs.items())
            if path.startswith(f"{self.path}/") and path.count("/") == depth
        ]
        if self._descending:
            rows.reverse()
        if self._after is not None:
            rows = [row for row in rows if row.id > self._after]
        return iter(rows[: self._limit] if self._limit is not None else rows)


class _Transaction:
    def __init__(self, client):
        self.client = client

    def set(self, reference, payload, merge=False):
        reference.set(payload, merge=merge)


class _Client:
    def __init__(self, docs=None):
        self.docs = dict(docs or {})
        self.fail_writes_under = None

    def document(self, path):
        return _Reference(self, path)

    def collection(self, path):
        return _Collection(self, path)

    def transaction(self):
        return _Transaction(self)


class _Blob:
    """GCS object metadata with PATCH semantics: changed fields only, a ``None`` metadata value deletes the key."""

    def __init__(self, storage, name, *, temporary_hold=False, metadata=None, size=10, custom_time=None, bucket=None):
        self.storage, self.name, self.size = storage, name, size
        self.bucket_name = bucket or holds.DEFAULT_STAGING_BUCKET
        self.bucket = SimpleNamespace(name=self.bucket_name)
        self.custom_time = custom_time
        self._stored = {"temporary_hold": temporary_hold, "metadata": dict(metadata or {})}
        self.generation = 123
        self.metageneration = 1
        self.temporary_hold = temporary_hold
        self.metadata = dict(metadata or {}) or None

    def patch(self, *, if_generation_match, if_metageneration_match, retry, timeout):
        assert retry is None and timeout == 30
        assert if_generation_match == self.generation
        if self.name in self.storage.fail_patch:
            raise PreconditionFailed("412 precondition failed")
        assert if_metageneration_match == self.metageneration
        merged = dict(self._stored["metadata"])
        for key, value in (self.metadata or {}).items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
        self._stored = {"temporary_hold": self.temporary_hold, "metadata": merged}
        self.metadata = dict(merged) or None
        self.metageneration += 1
        self.storage.patches.append(self.name)


class _PagedBlobs:
    """Mimic google.cloud.storage HTTPIterator with ``.pages``."""

    def __init__(self, rows, page_size):
        self._rows = rows
        self._page_size = page_size or max(len(rows), 1)

    @property
    def pages(self):
        for i in range(0, len(self._rows), self._page_size):
            yield self._rows[i : i + self._page_size]

    def __iter__(self):
        return iter(self._rows)


class _Storage:
    def __init__(self):
        self.blobs: dict[tuple[str, str], _Blob] = {}
        self.patches: list[str] = []
        self.fail_patch: set[str] = set()
        self.listed: list[tuple[str, str, int | None]] = []

    def add(self, name, *, bucket=None, **kwargs):
        bucket_name = bucket or holds.DEFAULT_STAGING_BUCKET
        blob = _Blob(self, name, bucket=bucket_name, **kwargs)
        self.blobs[(bucket_name, name)] = blob
        return blob

    def list_blobs(self, bucket, prefix, max_results=None, page_size=None, versions=False):
        assert versions is holds._exact(prefix)
        self.listed.append((bucket, prefix, page_size if page_size is not None else max_results))
        rows = [
            blob for (b_name, name), blob in sorted(self.blobs.items()) if b_name == bucket and name.startswith(prefix)
        ]
        for blob in rows:  # a fresh listing reflects what is stored, not unsaved local edits
            blob.temporary_hold = blob._stored["temporary_hold"]
            blob.metadata = dict(blob._stored["metadata"]) or None
        if max_results is not None:
            rows = rows[:max_results]
        return _PagedBlobs(rows, page_size)


OWNER_KEY = hashlib.sha256(UID.encode()).hexdigest()
STAGED = f"batch-pipeline/batch_pipeline_prod/owners/{OWNER_KEY}/seg-1/audio.enc"
SESSION = f"batch-pipeline/batch_pipeline_prod/session-staging/owners/{OWNER_KEY}/seg-2/part.bin"
OTHER = f"batch-pipeline/batch_pipeline_prod/owners/{hashlib.sha256(b'someone-else').hexdigest()}/seg/audio.enc"
SYNC_REGULAR = f"syncing/{UID}/audio_fs320_1000.wav"
SYNC_EXPIRING = f"syncing/{UID}/audio_fs320_2000.wav"
SYNC_INCIDENT = f"_incident-hold-1022/syncing/{UID}/audio_fs320_3000.wav"
SYNC_OTHER = "syncing/someone-else/audio_fs320_9999.wav"


@pytest.fixture
def client(monkeypatch):
    fake = _Client({f"users/{UID}": {"created_at": NOW, "language": "en", "email": "secret@example.com"}})
    fake.storage = _Storage()
    monkeypatch.setattr(holds, "_storage_client", lambda: fake.storage)
    monkeypatch.delenv("BUCKET_PRIVATE_CLOUD_SYNC", raising=False)
    monkeypatch.setenv("BUCKET_AUDIO_DERIVED", "omi-audio-derived-uc1")
    monkeypatch.delenv(holds.STAGING_BUCKET_ENV, raising=False)
    monkeypatch.delenv(holds.SYNCING_LOCAL_BUCKET_ENV, raising=False)
    monkeypatch.setattr(holds, "_firestore_client", lambda: fake)
    monkeypatch.setattr(account, "_firestore_client", lambda: fake)
    monkeypatch.setattr(holds, "_now", lambda: NOW)
    monkeypatch.setattr(support_actions, "account_deletion_firestore_client", lambda firestore_client=None: fake)
    monkeypatch.setattr(legal_holds, "account_deletion_firestore_client", lambda firestore_client=None: fake)
    # The real writer runs inside Firestore's retrying decorator; drive its body directly.
    monkeypatch.setattr(legal_holds, "_place_legal_hold_transaction", legal_holds._place_legal_hold_transaction.to_wrap)
    return fake


def _ctx(apply=False, ticket="ic-1"):
    return support_actions.ActionContext(
        ticket=ticket, actor="aryan", reason="litigation hold notice", agent="support-vm", apply=apply
    )


def _run(handler, ctx, **kwargs):
    args = argparse.Namespace(uid=UID, **kwargs)
    command = "hold release" if handler is holds.release else handler.__name__
    with support_actions.record_action(ctx, command, vars(args), now=lambda: NOW) as record:
        result = handler(args, ctx, record)
    return result, record


def _actions(client):
    return {path: row for path, row in client.docs.items() if path.startswith("support_actions/")}


def test_place_dry_run_writes_only_the_audit_record(client):
    result, record = _run(holds.place, _ctx(), review_by=None)
    assert result["dry_run"] is True
    assert f"legal_holds/{UID}" not in client.docs
    (audit,) = _actions(client).values()
    assert audit["outcome"] == "succeeded" and audit["apply"] is False and audit["ticket"] == "ic-1"
    assert audit["summary"] == {
        "already_active": False,
        "review_days": holds.DEFAULT_REVIEW_DAYS,
        "playback_objects": 0,
        "playback_already_held": 0,
        "playback_capped": False,
        "staging_objects": 0,
        "staging_already_held": 0,
        "staging_capped": False,
        "syncing_local_objects": 0,
        "syncing_local_already_held": 0,
        "syncing_local_custom_time": 0,
        "syncing_local_capped": False,
    }


def test_place_apply_records_ticket_actor_review_date_and_an_event_and_fences_deletion(client):
    result, record = _run(holds.place, _ctx(apply=True), review_by="2027-05-01")
    hold = client.docs[f"legal_holds/{UID}"]
    assert hold["active"] is True and hold["issuer"] == "admin"
    assert hold["ticket"] == "ic-1" and hold["placed_by"] == "aryan" and hold["reason"] == "litigation hold notice"
    assert hold["review_by"] == datetime(2027, 5, 1, tzinfo=timezone.utc)
    events = [row for path, row in client.docs.items() if path.startswith(f"legal_holds/{UID}/events/")]
    assert [event["action"] for event in events] == ["place"] and events[0]["agent"] == "support-vm"
    with pytest.raises(legal_holds.LegalHoldActive):
        legal_holds.assert_account_deletion_permitted(UID, firestore_client=client)
    assert record.summary["fence_verified"] is True
    assert record.before_digest != record.after_digest


def test_place_refreshes_audit_fields_on_a_legacy_hold(client):
    client.docs[f"legal_holds/{UID}"] = {"schema_version": "legal_hold.v1", "issuer": "admin", "active": True}
    result, record = _run(holds.place, _ctx(apply=True), review_by=None)
    assert record.summary["already_active"] is True
    assert client.docs[f"legal_holds/{UID}"]["ticket"] == "ic-1"


def test_place_cannot_overtake_a_running_deletion(client):
    client.docs[f"legal_hold_deletion_gates/{UID}"] = {
        "schema_version": "legal_hold_deletion_gate.v1",
        "uid": UID,
        "kind": "account_deletion",
        "token": "t",
        "state": "running",
        "started_at": NOW,
    }
    with pytest.raises(legal_holds.DestructiveOperationInProgress):
        _run(holds.place, _ctx(apply=True), review_by=None)
    assert f"legal_holds/{UID}" not in client.docs
    (audit,) = _actions(client).values()
    assert audit["outcome"] == "failed" and audit["error_type"] == "DestructiveOperationInProgress"


@pytest.mark.parametrize("value", ["2026-11-01", "2030-01-01", "May 1"])
def test_place_rejects_bad_review_dates(client, value):
    with pytest.raises(holds.HoldCommandError):
        _run(holds.place, _ctx(apply=True), review_by=value)


def test_release_requires_an_active_hold(client):
    with pytest.raises(holds.HoldCommandError):
        _run(holds.release, _ctx(apply=True))


def test_release_records_who_and_why_and_flags_held_deletes_without_erasure(client):
    _run(holds.place, _ctx(apply=True), review_by=None)
    client.docs[f"users/{UID}/deleted_conversations/c1"] = {"legal_hold_deferred": True, "erasure_armed": False}
    client.docs[f"users/{UID}/deleted_conversations/c2"] = {"legal_hold_deferred": True, "erasure_armed": True}
    client.docs[f"users/{UID}/deleted_conversations/c3"] = {"conversation_id": "c3"}

    result, record = _run(holds.release, _ctx(apply=True, ticket="ic-2"))

    hold = client.docs[f"legal_holds/{UID}"]
    assert hold["active"] is False and hold["released_by"] == "aryan" and hold["release_reason"]
    legal_holds.assert_account_deletion_permitted(UID, firestore_client=client)
    events = sorted(row["action"] for path, row in client.docs.items() if path.startswith(f"legal_holds/{UID}/events/"))
    assert events == ["place", "release"]
    assert result["held_deferred_deletes"]["count"] == 2
    assert record.summary["held_deferred_without_erasure"] == 1
    assert "1 conversation" in result["follow_up"]


def test_release_pages_past_the_first_page_and_warns_when_the_scan_is_capped(client, monkeypatch):
    monkeypatch.setattr(holds, "_TOMBSTONE_PAGE", 2)
    _run(holds.place, _ctx(apply=True), review_by=None)
    for index in range(5):
        client.docs[f"users/{UID}/deleted_conversations/c{index}"] = {"conversation_id": f"c{index}"}
    client.docs[f"users/{UID}/deleted_conversations/c9"] = {"legal_hold_deferred": True, "erasure_armed": False}

    result, _ = _run(holds.release, _ctx(apply=True, ticket="ic-3"))
    deferred = result["held_deferred_deletes"]
    assert deferred["tombstones_scanned"] == 6 and deferred["capped"] is False
    assert [row["conversation_id"] for row in deferred["conversations"]] == ["c9"]
    assert "do not erase by hand" in result["follow_up"]

    monkeypatch.setattr(holds, "_TOMBSTONE_SCAN_LIMIT", 4)
    status, _ = _run(holds.status, _ctx())
    assert status["held_deferred_deletes"]["capped"] is True
    assert status["held_deferred_deletes"]["count"] == 0


def test_status_shows_the_newest_events_in_time_order(client):
    for index in range(holds._EVENTS_SHOWN + 5):
        client.docs[f"legal_holds/{UID}/events/2026-11-{index:04d}"] = {"action": "place"}
    status, _ = _run(holds.status, _ctx())
    ids = [row["id"] for row in status["events"]]
    assert len(ids) == holds._EVENTS_SHOWN and ids == sorted(ids)
    assert ids[-1] == f"2026-11-{holds._EVENTS_SHOWN + 4:04d}" and ids[0] == "2026-11-0005"


def test_list_flags_overdue_reviews_and_holds_missing_audit(client):
    client.docs["legal_holds/a"] = {"schema_version": "legal_hold.v1", "issuer": "admin", "active": True}
    client.docs["legal_holds/b"] = {
        "schema_version": "legal_hold.v1",
        "issuer": "admin",
        "active": True,
        "ticket": "ic-9",
        "review_by": NOW - timedelta(days=1),
    }
    client.docs["legal_holds/c"] = {"schema_version": "legal_hold.v1", "issuer": "admin", "active": False}
    result, record = _run(holds.list_holds, _ctx(), all=False)
    assert [hold["uid"] for hold in result["holds"]] == ["a", "b"]
    assert record.summary == {"holds": 2, "review_overdue": 1, "missing_audit": 1, "capped": False}
    assert result["capped"] is False and result["scanned"] == 3


def test_list_reports_a_scan_that_hit_its_bound(client, monkeypatch):
    monkeypatch.setattr(holds, "_HOLD_SCAN_LIMIT", 2)
    for uid in ("a", "b", "c"):
        client.docs[f"legal_holds/{uid}"] = {"schema_version": "legal_hold.v1", "issuer": "admin", "active": True}
    result, record = _run(holds.list_holds, _ctx(), all=False)
    assert result["capped"] is True and record.summary["capped"] is True


def test_audit_write_failure_stops_the_command_before_it_runs(client):
    client.fail_writes_under = "support_actions/"
    with pytest.raises(support_actions.SupportActionError):
        _run(holds.place, _ctx(apply=True), review_by=None)
    assert f"legal_holds/{UID}" not in client.docs


def test_audit_summary_never_stores_long_or_structured_values(client):
    ctx = _ctx()
    with support_actions.record_action(ctx, "x", {}, now=lambda: NOW) as record:
        record.summary = {"count": 3, "blob": {"transcript": "secret"}, "text": "x" * 500}
    (audit,) = _actions(client).values()
    assert audit["summary"]["count"] == 3
    assert set(audit["summary"]["blob"]) == {"digest"} and set(audit["summary"]["text"]) == {"digest"}


@pytest.mark.parametrize("missing", ["ticket", "actor", "reason", "agent"])
def test_action_context_requires_every_field(missing):
    fields = {"ticket": "t", "actor": "a", "reason": "r", "agent": "g", missing: " "}
    with pytest.raises(support_actions.SupportActionError):
        support_actions.ActionContext(**fields)


def test_account_summary_returns_allowlisted_fields_only(client):
    result, record = _run(account.summary, _ctx())
    assert result["exists"] is True and result["profile"] == {"created_at": NOW, "language": "en"}
    assert "email" not in str(result["profile"])
    assert record.summary == {"exists": True, "legal_hold_active": False}


def test_apply_is_accepted_after_the_subcommand_as_the_runbook_documents():
    for argv in (
        ["--ticket", "t", "--actor", "a", "--reason", "r", "hold", "place", UID, "--apply"],
        ["--ticket", "t", "--actor", "a", "--reason", "r", "--apply", "hold", "release", UID],
        ["--ticket", "t", "--actor", "a", "--reason", "r", "dsar", "export", UID, "--approval", "n1", "--apply"],
    ):
        assert ops.build_parser().parse_args(ops._hoist_apply(argv)).apply is True
    plain = ["--ticket", "t", "--actor", "a", "--reason", "r", "hold", "status", UID]
    assert ops.build_parser().parse_args(ops._hoist_apply(plain)).apply is False


def test_a_failed_fence_check_still_audits_the_committed_hold_write(client, monkeypatch):
    def fence_fails(*args, **kwargs):
        raise holds.HoldCommandError("fence not verified")

    monkeypatch.setattr(holds, "_assert_fence", fence_fails)
    with pytest.raises(holds.HoldCommandError):
        _run(holds.place, _ctx(apply=True), review_by=None)
    (audit,) = _actions(client).values()
    assert audit["outcome"] == "failed" and audit["summary"]["hold_written"] is True
    assert client.docs[f"legal_holds/{UID}"]["active"] is True


def test_released_hold_is_never_review_overdue(client):
    client.docs["legal_holds/r"] = {
        "schema_version": "legal_hold.v1",
        "issuer": "admin",
        "active": False,
        "review_by": NOW - timedelta(days=3),
    }
    result, record = _run(holds.list_holds, _ctx(), all=True)
    assert [hold["review_overdue"] for hold in result["holds"]] == [False]


def test_operator_cli_wires_every_group_and_audits_the_run(client, capsys, monkeypatch):
    parser = ops.build_parser()
    groups = {action.dest: action for action in parser._actions}["group"].choices
    assert set(groups) == {"hold", "retention", "dsar", "account", "transcription-credit"}
    with pytest.raises(SystemExit):
        parser.parse_args(["hold", "list"])  # --ticket/--actor/--reason are required

    monkeypatch.setattr(ops, "_adc_principal", lambda: "support-operator@example.iam.gserviceaccount.com")
    code = ops.main(
        ["--ticket", "ic-1", "--actor", "aryan", "--reason", "triage", "--agent", "vm", "hold", "status", UID]
    )

    assert code == 0
    assert '"action_id"' in capsys.readouterr().out
    (audit,) = _actions(client).values()
    assert audit["command"] == "hold status" and audit["outcome"] == "succeeded"
    assert audit["principal"] == "support-operator@example.iam.gserviceaccount.com"


@pytest.mark.parametrize(
    ("project", "database", "refused"),
    [
        ("based-hardware", None, True),  # operator ADC with no data-plane variables
        ("based-hardware", "(default)", True),
        ("based-hardware", "omi-uc1", False),
        ("based-hardware-dev", None, False),
    ],
)
def test_operator_cli_refuses_the_fenced_production_database_before_the_audit_write(
    client, monkeypatch, project, database, refused
):
    client.project, client._database = project, database
    monkeypatch.setattr(ops, "_adc_principal", lambda: "operator")
    argv = ["--ticket", "ic-1", "--actor", "aryan", "--reason", "triage", "--agent", "vm", "hold", "status", UID]
    if not refused:
        assert ops.main(argv) == 0
        assert len(_actions(client)) == 1
        return
    with pytest.raises(SystemExit) as stopped:
        ops.main(argv)
    assert "OMI_FIRESTORE_DATA_PLANE_PROJECT=based-hardware" in str(stopped.value)
    assert "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID=omi-uc1" in str(stopped.value)
    assert not _actions(client)


def test_hold_transaction_with_audit_and_event_reads_before_it_writes():
    # backend/AGENTS.md: transaction tests use StrictFirestore, which rejects any read after a write.
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    strict = StrictFirestore()
    audit = {
        "ticket": "ic-1",
        "reason": "preserve",
        "actor": "aryan",
        "agent": "vm",
        "review_by": NOW + timedelta(days=30),
    }
    legal_holds.place_legal_hold(UID, issuer="admin", active=True, firestore_client=strict, now=NOW, audit=audit)
    hold = strict.rows[("legal_holds", UID)]
    assert hold["active"] is True and hold["ticket"] == "ic-1" and hold["placed_by"] == "aryan"
    events = [key for key in strict.rows if key[:3] == ("legal_holds", UID, "events")]
    assert len(events) == 1
    legal_holds.place_legal_hold(UID, issuer="admin", active=False, firestore_client=strict, now=NOW, audit=audit)
    assert strict.rows[("legal_holds", UID)]["active"] is False
    assert len([key for key in strict.rows if key[:3] == ("legal_holds", UID, "events")]) == 2
    assert all(transaction.has_written for transaction in strict.transactions)


# --- GCS temporary holds on the batch staging bucket (60-day lifecycle Delete) ---


def test_place_dry_run_counts_staging_objects_and_writes_nothing(client):
    client.storage.add(STAGED, size=100)
    client.storage.add(SESSION, size=50)
    client.storage.add(OTHER)
    client.storage.add(SYNC_EXPIRING, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET, size=40, custom_time=NOW)
    client.storage.add(SYNC_OTHER, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET, size=99)
    result, record = _run(holds.place, _ctx(), review_by=None)
    staging = result["staging"]
    syncing = result["syncing_local"]
    assert staging["bucket"] == holds.DEFAULT_STAGING_BUCKET
    assert staging["objects"] == 2 and staging["bytes"] == 150 and staging["would_hold"] == 2
    assert syncing["bucket"] == holds.DEFAULT_SYNCING_LOCAL_BUCKET
    assert syncing["objects"] == 1 and syncing["bytes"] == 40 and syncing["custom_time_objects"] == 1
    assert syncing["would_hold"] == 1
    assert client.storage.patches == []
    staging_prefixes = [prefix for bucket, prefix, _ in client.storage.listed if bucket == holds.DEFAULT_STAGING_BUCKET]
    assert staging_prefixes == list(holds._staging_prefixes(UID))
    assert staging_prefixes[0].startswith("batch-pipeline/batch_pipeline_prod/session-staging/")
    assert all(page_size == holds.STAGING_PAGE_SIZE for _, _, page_size in client.storage.listed)


def test_place_apply_sets_temporary_hold_and_legal_markers(client):
    staged = client.storage.add(STAGED)
    session = client.storage.add(SESSION)
    other = client.storage.add(OTHER)
    result, record = _run(holds.place, _ctx(apply=True, ticket="ic-7"), review_by=None)
    for blob in (staged, session):
        assert blob._stored["temporary_hold"] is True
        metadata = blob._stored["metadata"]
        assert metadata["legal_hold_owner"] == "support_legal_hold"
        assert metadata["legal_hold_uid"] == UID and metadata["legal_hold_ticket"] == "ic-7"
        assert metadata["legal_hold_placed_at"] == NOW.isoformat()
        assert metadata["legal_hold_prior_temporary_hold"] == "False"
        # The account-wipe path treats these markers as a protected legal hold.
        with pytest.raises(OperationalStorageHoldBlocked):
            assert_no_protected_object_hold(SimpleNamespace(metadata=metadata))
    assert other._stored == {"temporary_hold": False, "metadata": {}}
    assert record.summary["staging_held"] == 2 and record.summary["staging_failed"] == 0
    assert client.docs[f"legal_holds/{UID}"]["active"] is True


def test_place_again_backfills_new_objects_and_skips_held_ones(client):
    client.storage.add(STAGED)
    _run(holds.place, _ctx(apply=True), review_by=None)
    client.storage.patches.clear()
    client.storage.add(SESSION)  # staged after the first placement
    result, record = _run(holds.place, _ctx(apply=True), review_by=None)
    assert client.storage.patches == [SESSION]
    assert record.summary["already_active"] is True
    assert record.summary["staging_already_held"] == 1 and record.summary["staging_held"] == 1


def test_place_on_an_operationally_held_object_records_the_prior_hold(client):
    blob = client.storage.add(STAGED, temporary_hold=True, metadata={"operational": "staging_custody"})
    _run(holds.place, _ctx(apply=True), review_by=None)
    assert blob._stored["metadata"]["legal_hold_prior_temporary_hold"] == "True"
    assert blob._stored["metadata"]["operational"] == "staging_custody"


def test_staging_patch_failure_is_reported_after_the_account_hold(client):
    client.storage.add(STAGED)
    client.storage.fail_patch.add(STAGED)
    with pytest.raises(holds.HoldCommandError, match="rerun hold place"):
        _run(holds.place, _ctx(apply=True), review_by=None)
    assert client.docs[f"legal_holds/{UID}"]["active"] is True
    (audit,) = _actions(client).values()
    assert audit["outcome"] == "failed" and audit["summary"]["staging_failed"] == 1


def test_capped_staging_scan_refuses_to_report_success(client, monkeypatch):
    monkeypatch.setattr(holds, "STAGING_SCAN_LIMIT", 1)
    client.storage.add(STAGED)
    client.storage.add(f"batch-pipeline/batch_pipeline_prod/owners/{OWNER_KEY}/seg-9/audio.enc")
    with pytest.raises(holds.HoldCommandError, match="cap"):
        _run(holds.place, _ctx(apply=True), review_by=None)


def test_release_clears_only_this_holds_markers_and_restores_operational_holds(client):
    plain = client.storage.add(STAGED)
    operational = client.storage.add(SESSION, temporary_hold=True, metadata={"operational": "staging_custody"})
    _run(holds.place, _ctx(apply=True), review_by=None)
    unrelated = client.storage.add(
        f"batch-pipeline/batch_pipeline_prod/owners/{OWNER_KEY}/seg-3/audio.enc",
        temporary_hold=True,
        metadata={"operational": "upload_pending"},
    )
    client.storage.patches.clear()

    dry, _ = _run(holds.release, _ctx())
    assert dry["staging"]["would_release"] == 2 and client.storage.patches == []

    result, record = _run(holds.release, _ctx(apply=True, ticket="ic-2"))
    assert plain._stored == {"temporary_hold": False, "metadata": {}}
    assert operational._stored == {"temporary_hold": True, "metadata": {"operational": "staging_custody"}}
    assert unrelated._stored["temporary_hold"] is True and unrelated.name not in client.storage.patches
    assert record.summary["staging_released"] == 2
    assert client.docs[f"legal_holds/{UID}"]["active"] is False


def test_release_can_finish_staging_cleanup_after_the_account_hold_is_released(client):
    blob = client.storage.add(STAGED)
    client.storage.add(SESSION)
    _run(holds.place, _ctx(apply=True), review_by=None)
    client.storage.fail_patch.add(SESSION)
    with pytest.raises(holds.HoldCommandError, match="rerun hold release"):
        _run(holds.release, _ctx(apply=True))
    assert client.docs[f"legal_holds/{UID}"]["active"] is False
    assert blob._stored["temporary_hold"] is False

    client.storage.fail_patch.clear()
    result, record = _run(holds.release, _ctx(apply=True))
    assert record.summary["was_active"] is False and record.summary["staging_released"] == 1
    with pytest.raises(holds.HoldCommandError, match="no active legal hold"):
        _run(holds.release, _ctx(apply=True))


def test_status_reports_staging_hold_coverage(client):
    client.storage.add(STAGED)
    _run(holds.place, _ctx(apply=True), review_by=None)
    client.storage.add(SESSION)
    status, record = _run(holds.status, _ctx())
    assert status["staging"]["objects"] == 2 and status["staging"]["legal_held"] == 1
    assert record.summary["staging_legal_held"] == 1


def test_staging_bucket_follows_the_runtime_binding(client, monkeypatch):
    monkeypatch.setenv(holds.STAGING_BUCKET_ENV, "based-hardware-dev-batch-pipeline-staging")
    monkeypatch.setenv(holds.SYNCING_LOCAL_BUCKET_ENV, "syncing-local-development")
    monkeypatch.setenv("BUCKET_PRIVATE_CLOUD_SYNC", "private-development")
    monkeypatch.setenv("BUCKET_AUDIO_DERIVED", "regional-development")
    _run(holds.status, _ctx())
    assert {bucket for bucket, _, _ in client.storage.listed} == {
        "based-hardware-dev-batch-pipeline-staging",
        "syncing-local-development",
        "private-development",
        "regional-development",
    }


def test_paginated_staging_scan_place_and_release_exceeds_single_page(client, monkeypatch):
    # Default STAGING_SCAN_LIMIT is None (unlimited pagination across multiple pages).
    assert holds.STAGING_SCAN_LIMIT is None
    monkeypatch.setattr(holds, "STAGING_PAGE_SIZE", 2)
    monkeypatch.setattr(holds, "STAGING_PATCH_WORKERS", 4)
    blobs = [
        client.storage.add(f"batch-pipeline/batch_pipeline_prod/owners/{OWNER_KEY}/seg-{i:02d}/audio.enc", size=10)
        for i in range(7)
    ]
    result, record = _run(holds.place, _ctx(apply=True, ticket="ic-page"), review_by=None)
    assert result["staging"]["objects"] == 7
    assert result["staging"]["held"] == 7
    assert result["staging"]["capped"] is False
    assert all(b._stored["temporary_hold"] is True for b in blobs)
    assert support_actions._content_free_summary(record.summary) == record.summary

    status, _ = _run(holds.status, _ctx())
    assert status["staging"]["objects"] == 7 and status["staging"]["legal_held"] == 7
    assert status["staging"]["capped"] is False

    released, rel_record = _run(holds.release, _ctx(apply=True, ticket="ic-page-rel"))
    assert released["staging"]["released"] == 7 and released["staging"]["capped"] is False
    assert all(b._stored == {"temporary_hold": False, "metadata": {}} for b in blobs)
    assert support_actions._content_free_summary(rel_record.summary) == rel_record.summary


def test_syncing_local_prioritizes_custom_time_and_preserves_operational_holds(client, monkeypatch):
    monkeypatch.setattr(holds, "STAGING_PAGE_SIZE", 1)
    monkeypatch.setattr(holds, "STAGING_PATCH_WORKERS", 1)
    # SYNC_REGULAR sorts alphabetically BEFORE SYNC_EXPIRING, across separate pages.
    regular = client.storage.add(SYNC_REGULAR, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET, size=20)
    expiring = client.storage.add(SYNC_EXPIRING, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET, size=30, custom_time=NOW)
    incident = client.storage.add(
        SYNC_INCIDENT,
        bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET,
        size=40,
        temporary_hold=True,
        metadata={"operational": "incident_1022"},
    )
    other = client.storage.add(SYNC_OTHER, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET, size=50)
    staged = client.storage.add(STAGED, size=60)

    result, record = _run(holds.place, _ctx(apply=True, ticket="ic-sync"), review_by=None)
    assert result["syncing_local"]["objects"] == 3
    assert result["syncing_local"]["held"] == 3
    assert result["syncing_local"]["custom_time_objects"] == 1
    assert result["staging"]["held"] == 1
    # Expiring custom_time object must be patched BEFORE non-custom_time regular syncing-local and staging objects.
    assert client.storage.patches.index(SYNC_EXPIRING) < client.storage.patches.index(SYNC_REGULAR)
    assert client.storage.patches.index(SYNC_EXPIRING) < client.storage.patches.index(STAGED)
    assert expiring._stored["temporary_hold"] is True
    assert regular._stored["temporary_hold"] is True
    assert incident._stored["metadata"]["legal_hold_prior_temporary_hold"] == "True"
    assert incident._stored["metadata"]["operational"] == "incident_1022"
    assert other._stored == {"temporary_hold": False, "metadata": {}}
    assert support_actions._content_free_summary(record.summary) == record.summary

    # Release restores operational hold on incident object and clears our holds everywhere.
    rel, _ = _run(holds.release, _ctx(apply=True, ticket="ic-sync-rel"))
    assert rel["syncing_local"]["released"] == 3
    assert rel["staging"]["released"] == 1
    assert regular._stored == {"temporary_hold": False, "metadata": {}}
    assert expiring._stored == {"temporary_hold": False, "metadata": {}}
    assert incident._stored == {"temporary_hold": True, "metadata": {"operational": "incident_1022"}}
    assert staged._stored == {"temporary_hold": False, "metadata": {}}


def test_release_can_finish_syncing_local_cleanup_after_hold_is_released(client):
    sync_blob = client.storage.add(SYNC_EXPIRING, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET, custom_time=NOW)
    _run(holds.place, _ctx(apply=True), review_by=None)
    client.storage.fail_patch.add(SYNC_EXPIRING)
    with pytest.raises(holds.HoldCommandError, match="rerun hold release"):
        _run(holds.release, _ctx(apply=True))
    assert client.docs[f"legal_holds/{UID}"]["active"] is False
    assert sync_blob._stored["temporary_hold"] is True

    client.storage.fail_patch.clear()
    res, rec = _run(holds.release, _ctx(apply=True))
    assert rec.summary["was_active"] is False and rec.summary["syncing_local_released"] == 1
    assert sync_blob._stored == {"temporary_hold": False, "metadata": {}}
    with pytest.raises(holds.HoldCommandError, match="no active legal hold"):
        _run(holds.release, _ctx(apply=True))


def test_staging_prefixes_put_all_session_staging_before_owners():
    prefixes = holds._staging_prefixes(UID)
    assert prefixes[0].startswith("batch-pipeline/batch_pipeline_prod/session-staging/")
    assert prefixes[1].startswith("batch-pipeline/batch_pipeline_dev/session-staging/")
    assert prefixes[2].startswith("batch-pipeline/batch_pipeline_prod/owners/")
    assert prefixes[3].startswith("batch-pipeline/batch_pipeline_dev/owners/")


def test_place_urgency_order_and_tmp_prefix_owner_boundary(client, monkeypatch):
    monkeypatch.setattr(holds, "STAGING_PAGE_SIZE", 1)
    monkeypatch.setattr(holds, "STAGING_PATCH_WORKERS", 1)
    regular = client.storage.add(SYNC_REGULAR, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET)
    expiring = client.storage.add(SYNC_EXPIRING, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET, custom_time=NOW)
    tmp_mine = client.storage.add(
        f"/tmp/{UID}_11111111-2222-3333-4444-555555555555.wav",
        bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET,
        custom_time=NOW,
    )
    # Must NOT match: another UID sharing our UID as an underscore prefix.
    tmp_other = client.storage.add(
        f"/tmp/{UID}_other_11111111-2222-3333-4444-555555555555.wav",
        bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET,
        custom_time=NOW,
    )
    session = client.storage.add(SESSION)
    owners = client.storage.add(STAGED)

    result, _ = _run(holds.place, _ctx(apply=True, ticket="ic-order"), review_by=None)
    assert result["syncing_local"]["held"] == 3
    assert tmp_mine._stored["temporary_hold"] is True
    assert tmp_other._stored["temporary_hold"] is False
    # Exact urgency order: custom_time syncing-local -> session-staging -> regular syncing-local -> owners.
    patches = client.storage.patches
    assert patches.index(SYNC_EXPIRING) < patches.index(SESSION)
    assert patches.index(tmp_mine.name) < patches.index(SESSION)
    assert patches.index(SESSION) < patches.index(SYNC_REGULAR)
    assert patches.index(SYNC_REGULAR) < patches.index(STAGED)
    assert regular._stored["temporary_hold"] is True
    assert expiring._stored["temporary_hold"] is True
    assert session._stored["temporary_hold"] is True
    assert owners._stored["temporary_hold"] is True


def test_pass1_urgent_patch_failure_is_not_retried_or_double_counted_in_pass2(client, monkeypatch):
    monkeypatch.setattr(holds, "STAGING_PATCH_WORKERS", 1)
    client.storage.add(SYNC_REGULAR, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET)
    client.storage.add(SYNC_EXPIRING, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET, custom_time=NOW)
    client.storage.fail_patch.add(SYNC_EXPIRING)
    with pytest.raises(holds.HoldCommandError, match="rerun hold place"):
        _run(holds.place, _ctx(apply=True, ticket="ic-p1fail"), review_by=None)
    (audit,) = _actions(client).values()
    assert audit["summary"]["syncing_local_objects"] == 2
    assert audit["summary"]["syncing_local_held"] == 1
    assert audit["summary"]["syncing_local_failed"] == 1
    assert client.storage.patches == [SYNC_REGULAR]


def test_bucket_exception_preserves_committed_audit_counts_and_protects_other_bucket(client, monkeypatch):
    staged = client.storage.add(STAGED)
    session = client.storage.add(SESSION)
    orig_list = client.storage.list_blobs

    def flaky_list(bucket, prefix, **kwargs):
        if bucket == holds.DEFAULT_SYNCING_LOCAL_BUCKET:
            raise PermissionError("403 syncing-local")
        return orig_list(bucket, prefix, **kwargs)

    monkeypatch.setattr(client.storage, "list_blobs", flaky_list)
    with pytest.raises(holds.HoldCommandError, match="syncing-local"):
        _run(holds.place, _ctx(apply=True, ticket="ic-err"), review_by=None)
    assert staged._stored["temporary_hold"] is True
    assert session._stored["temporary_hold"] is True
    (audit,) = _actions(client).values()
    assert audit["outcome"] == "failed"
    assert audit["summary"]["hold_written"] is True
    assert audit["summary"]["staging_held"] == 2
    assert audit["summary"]["syncing_local_error"] == "PermissionError"


def test_capped_release_cleanup_retry_does_not_claim_no_active_hold(client, monkeypatch):
    b1 = client.storage.add(f"batch-pipeline/batch_pipeline_prod/owners/{OWNER_KEY}/seg-1/audio.enc")
    b2 = client.storage.add(f"batch-pipeline/batch_pipeline_prod/owners/{OWNER_KEY}/seg-2/audio.enc")
    _run(holds.place, _ctx(apply=True, ticket="ic-cap"), review_by=None)
    assert b1._stored["temporary_hold"] is True and b2._stored["temporary_hold"] is True

    monkeypatch.setattr(holds, "STAGING_SCAN_LIMIT", 1)
    with pytest.raises(holds.HoldCommandError, match="cap"):
        _run(holds.release, _ctx(apply=True, ticket="ic-cap-r1"))
    # A partial plan cannot authorize lifting the account fence or clearing either object.
    assert client.docs[f"legal_holds/{UID}"]["active"] is True
    assert b1._stored["temporary_hold"] is True and b2._stored["temporary_hold"] is True
    with pytest.raises(holds.HoldCommandError, match="cap"):
        _run(holds.release, _ctx(apply=True, ticket="ic-cap-r2"))
    # Dry run also reports the cap.
    dry, _ = _run(holds.release, _ctx(apply=False, ticket="ic-cap-dry"))
    assert dry["staging"]["capped"] is True


def test_iter_blob_pages_fallback_for_plain_iterators_and_pass2_concurrent_arrival(client, monkeypatch):
    monkeypatch.setattr(holds, "STAGING_PAGE_SIZE", 2)
    monkeypatch.setattr(holds, "STAGING_PATCH_WORKERS", 1)
    items = [SimpleNamespace(name=f"obj-{i}") for i in range(5)]
    plain_client = SimpleNamespace(list_blobs=lambda bucket, prefix, page_size=None: iter(items))
    pages = list(holds._iter_blob_pages(plain_client, "b", "p/", page_size=2))
    assert [len(p) for p in pages] == [2, 2, 1]

    # Brand-new blob arriving between Pass 1 and Pass 2 stays coherent (held <= objects).
    client.storage.add(SYNC_REGULAR, bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET)
    orig_list = client.storage.list_blobs
    sync_calls = {"n": 0}

    def arriving_list(bucket, prefix, **kwargs):
        if bucket == holds.DEFAULT_SYNCING_LOCAL_BUCKET and prefix == f"syncing/{UID}/":
            sync_calls["n"] += 1
            if sync_calls["n"] == 2:
                client.storage.add(f"syncing/{UID}/audio_arrived.wav", bucket=holds.DEFAULT_SYNCING_LOCAL_BUCKET)
        return orig_list(bucket, prefix, **kwargs)

    monkeypatch.setattr(client.storage, "list_blobs", arriving_list)
    res, rec = _run(holds.place, _ctx(apply=True, ticket="ic-arrive"), review_by=None)
    assert res["syncing_local"]["held"] == 2
    assert res["syncing_local"]["objects"] >= res["syncing_local"]["held"]
    assert support_actions._content_free_summary(rec.summary) == rec.summary


PLAYBACK = f"playback/{UID}/conversation/artifact.mp3"
PRIVATE = "omi-private-cloud-sync"
MANIFESTS = f"legal_holds/{UID}/object_manifests/"


def test_playback_versions_are_scoped_by_owner_and_bucket_and_preserve_prior_holds(client, monkeypatch):
    monkeypatch.setenv("BUCKET_AUDIO_DERIVED", "omi-audio-derived-uc1")
    monkeypatch.setattr(holds, "STAGING_PAGE_SIZE", 1)
    first = client.storage.add(PLAYBACK, bucket=PRIVATE, temporary_hold=True, metadata={"other": "keep"})
    second = client.storage.add(PLAYBACK, bucket="omi-audio-derived-uc1")
    untouched = [
        client.storage.add(name, bucket=PRIVATE)
        for name in (f"playback/{UID}2/object", f"merged/{UID}/object", f"chunks/{UID}/object")
    ]
    dry, _ = _run(holds.place, _ctx(), review_by=None)
    assert dry["playback"]["would_hold"] == 2
    assert not client.storage.patches and not any(path.startswith(MANIFESTS) for path in client.docs)
    placed, _ = _run(holds.place, _ctx(True), review_by=None)
    assert placed["playback"]["held"] == 2
    assert first._stored["metadata"][holds.STAGING_PRIOR_HOLD_KEY] == "True"
    again, _ = _run(holds.place, _ctx(True, "refresh"), review_by=None)
    assert again["playback"]["already_held"] == 2 and len(client.storage.patches) == 2
    status, _ = _run(holds.status, _ctx())
    assert status["playback"]["legal_held"] == 2
    dry, _ = _run(holds.release, _ctx())
    assert dry["playback"]["would_release"] == 2 and len(client.storage.patches) == 2
    released, _ = _run(holds.release, _ctx(True, "release"))
    assert released["playback"]["released"] == 2
    assert first._stored == {"metadata": {"other": "keep"}, "temporary_hold": True}
    assert second._stored == {"metadata": {}, "temporary_hold": False}
    assert all(not blob._stored["temporary_hold"] for blob in untouched)


@pytest.mark.parametrize("name,bucket", [(PLAYBACK, PRIVATE), (SESSION, holds.DEFAULT_STAGING_BUCKET)])
def test_exact_manifests_precede_every_generation_patch(client, monkeypatch, name, bucket):
    live = client.storage.add(name, bucket=bucket)
    old = _Blob(client.storage, name, bucket=bucket)
    old.generation = 99
    listing = client.storage.list_blobs

    def versions(bucket, prefix, **kwargs):
        result = listing(bucket, prefix, **kwargs)
        if live in result._rows:
            assert kwargs["versions"] is True
            result._rows.append(old)
        return result

    patch = _Blob.patch

    def observed(self, **kwargs):
        assert kwargs == {
            "if_generation_match": self.generation,
            "if_metageneration_match": self.metageneration,
            "timeout": 30,
            "retry": None,
        }
        proofs = [r for k, r in client.docs.items() if k.startswith(MANIFESTS) and "identity" in r]
        (proof,) = [r for r in proofs if r["identity"]["generation"] == self.generation]
        assert proof["identity"]["before_metageneration"] == 1 and name not in str(proof)
        assert _actions(client)["support_actions/" + proof["action_id"]]["apply"]
        assert client.docs[f"legal_holds/{UID}"]["active"] is self.temporary_hold
        patch(self, **kwargs)

    monkeypatch.setattr(client.storage, "list_blobs", versions)
    monkeypatch.setattr(_Blob, "patch", observed)
    _run(holds.place, _ctx(True), review_by=None)
    assert live._stored["temporary_hold"] and old._stored["temporary_hold"]
    _run(holds.release, _ctx(True))
    assert not live._stored["temporary_hold"] and not old._stored["temporary_hold"]


@pytest.mark.parametrize("change", ["generation", "metageneration", "ticket", "prior", "missing", "unheld"])
def test_release_requires_exact_version_and_a_matching_manifest_even_on_retry(client, change):
    blob = client.storage.add(PLAYBACK, bucket=PRIVATE)
    _run(holds.place, _ctx(True), review_by=None)
    if change in ("generation", "metageneration"):
        setattr(blob, change, getattr(blob, change) + 1)
    elif change == "ticket":
        blob._stored["metadata"]["legal_hold_ticket"] = "other"
    elif change == "prior":
        blob._stored["metadata"][holds.STAGING_PRIOR_HOLD_KEY] = "True"
    elif change == "unheld":
        blob._stored["temporary_hold"] = False
    else:
        del client.docs[next(path for path in client.docs if path.startswith(MANIFESTS))]
    for _ in range(2):
        with pytest.raises(holds.HoldCommandError, match="1 playback"):
            _run(holds.release, _ctx(True))
    assert client.storage.patches == [PLAYBACK]
    assert blob._stored["metadata"][holds.STAGING_MARKER_KEY] == holds.STAGING_MARKER


def test_manifest_failure_preserves_account_hold_and_never_patches_exact_objects(client, monkeypatch):
    client.storage.add(PLAYBACK, bucket=PRIVATE)
    client.storage.add(SESSION)
    client.storage.add(STAGED)
    original = _Reference.create

    def unavailable(self, payload):
        if "identity" in payload:
            raise PermissionError("unavailable")
        return original(self, payload)

    monkeypatch.setattr(_Reference, "create", unavailable)
    with pytest.raises(holds.HoldCommandError, match="1 playback, 1 staging"):
        _run(holds.place, _ctx(True), review_by=None)
    assert client.storage.patches == [STAGED]
    assert client.docs[f"legal_holds/{UID}"]["active"]
    assert next(iter(_actions(client).values()))["summary"]["playback_failed"] == 1


def test_concurrent_apply_is_excluded_before_changing_the_firestore_fence(client, monkeypatch):
    blob = client.storage.add(PLAYBACK, bucket=PRIVATE)
    observed = []
    patch = blob.patch

    def overlapping(**kwargs):
        with pytest.raises(holds.HoldCommandError, match="in progress"):
            if blob.temporary_hold:
                _run(holds.release, _ctx(True))
            else:
                _run(holds.place, _ctx(True), review_by=None)
        observed.append(client.docs[f"legal_holds/{UID}"]["active"])
        patch(**kwargs)

    monkeypatch.setattr(blob, "patch", overlapping)
    _run(holds.place, _ctx(True), review_by=None)
    _run(holds.release, _ctx(True))
    assert observed == [True, False]


def test_release_failure_retries_only_remaining_version_after_fence_lifted(client):
    blob = client.storage.add(PLAYBACK, bucket=PRIVATE)
    client.storage.add(SESSION)
    _run(holds.place, _ctx(True), review_by=None)
    client.storage.fail_patch.add(PLAYBACK)
    with pytest.raises(holds.HoldCommandError, match="1 playback"):
        _run(holds.release, _ctx(True))
    assert blob._stored["temporary_hold"] and not client.docs[f"legal_holds/{UID}"]["active"]
    client.storage.fail_patch.clear()
    result, _ = _run(holds.release, _ctx(True))
    assert result["playback"]["released"] == 1 and result["staging"]["released"] == 0
    assert not blob._stored["temporary_hold"]


def test_foreign_marker_is_never_overwritten_or_released(client):
    foreign = {"legal_hold_owner": "unrelated", "legal_hold_uid": UID}
    blob = client.storage.add(PLAYBACK, bucket=PRIVATE, metadata=foreign, temporary_hold=True)
    with pytest.raises(holds.HoldCommandError, match="1 playback"):
        _run(holds.place, _ctx(True), review_by=None)
    _run(holds.release, _ctx(True))
    assert blob._stored == {"metadata": foreign, "temporary_hold": True}
    assert not client.storage.patches


def test_crash_takeover_and_renewal_are_conditional_on_the_last_lease_version(client, monkeypatch):
    clock = [1.0]
    monkeypatch.setattr(hold_objects, "monotonic", lambda: clock[0])
    abandoned = hold_objects.Guard(client, UID, "interrupted")
    clock[0] += 301
    with pytest.raises(holds.HoldCommandError, match="expired"):
        abandoned.check()
    stored = [NOW]
    previous = _Reference.get

    def get(self, *args, **kwargs):
        snapshot = previous(self, *args, **kwargs)
        snapshot.read_time = NOW + timedelta(seconds=301)
        return snapshot

    def update(self, fields, option):
        assert option._last_update_time == stored[0]
        stored[0] += timedelta(seconds=1)
        self.set(fields, merge=True)
        return SimpleNamespace(update_time=stored[0])

    def delete(self, option):
        assert option._last_update_time == stored[0]
        del self.client.docs[self.path]

    monkeypatch.setattr(_Reference, "get", get)
    monkeypatch.setattr(_Reference, "update", update, raising=False)
    monkeypatch.setattr(_Reference, "delete", delete)
    with hold_objects.serialize(client, UID, "retry") as current:
        assert client.docs[MANIFESTS + "operation"]["action_id"] == "retry"
        clock[0] += 151
        current.check()
        assert stored[0] == NOW + timedelta(seconds=2)
        with pytest.raises(AssertionError):
            abandoned.close()
        assert MANIFESTS + "operation" in client.docs
    assert MANIFESTS + "operation" not in client.docs


def test_ambiguous_patch_is_proven_by_exact_reload_for_place_and_release(client, monkeypatch):
    blob = client.storage.add(PLAYBACK, bucket=PRIVATE)
    patch = blob.patch

    def lost(**kwargs):
        patch(**kwargs)
        blob.metadata = {}
        raise TimeoutError()

    def reload(**kwargs):
        assert kwargs["if_generation_match"] == blob.generation
        assert kwargs["if_metageneration_match"] == blob.metageneration
        blob.metadata = dict(blob._stored["metadata"])

    monkeypatch.setattr(blob, "patch", lost)
    monkeypatch.setattr(blob, "reload", reload, raising=False)
    _run(holds.place, _ctx(True), review_by=None)
    _run(holds.release, _ctx(True))
    assert client.storage.patches == [PLAYBACK, PLAYBACK]
    assert not blob._stored["temporary_hold"]


def test_wrong_generation_after_commit_is_reported_and_never_retried_blindly(client, monkeypatch):
    blob = client.storage.add(PLAYBACK, bucket=PRIVATE)
    patch = blob.patch

    def changed(**kwargs):
        patch(**kwargs)
        blob.generation += 1

    monkeypatch.setattr(blob, "patch", changed)
    with pytest.raises(holds.HoldCommandError, match="uncertain"):
        _run(holds.place, _ctx(True), review_by=None)
    assert client.storage.patches == [PLAYBACK]


def test_wrong_release_audit_refuses_before_lifting_fence(client):
    blob = client.storage.add(PLAYBACK, bucket=PRIVATE)
    _run(holds.place, _ctx(True), review_by=None)
    with pytest.raises(holds.HoldCommandError, match="audited release"):
        with support_actions.record_action(_ctx(True), "hold release", {"uid": "other"}) as record:
            holds.release(argparse.Namespace(uid=UID), _ctx(True), record)
    assert client.docs[f"legal_holds/{UID}"]["active"] and blob._stored["temporary_hold"]
    args = ops.build_parser().parse_args(
        ["--ticket", "t", "--actor", "a", "--reason", "r", "--apply", "hold", "release", UID]
    )
    with support_actions.record_action(_ctx(True), "hold release", ops._command_args(args)) as record:
        assert holds.release(args, _ctx(True), record)["playback"]["released"] == 1


@pytest.mark.parametrize("derived", [None, "", PRIVATE, "wrong-bucket"])
def test_missing_or_invalid_derived_binding_cannot_change_fence(client, monkeypatch, derived):
    regional = client.storage.add(PLAYBACK, bucket="omi-audio-derived-uc1")
    _run(holds.place, _ctx(True), review_by=None)
    before = client.docs[f"legal_holds/{UID}"].copy()
    if derived is None:
        monkeypatch.delenv("BUCKET_AUDIO_DERIVED")
    else:
        monkeypatch.setenv("BUCKET_AUDIO_DERIVED", derived)
    with pytest.raises(holds.HoldCommandError):
        _run(holds.release, _ctx(True))
    with pytest.raises(holds.HoldCommandError):
        _run(holds.place, _ctx(True, "different"), review_by=None)
    assert regional._stored["temporary_hold"] and client.docs[f"legal_holds/{UID}"] == before


@pytest.mark.parametrize(
    "drift", [None, "legal_hold_uid", "legal_hold_owner", "legal_hold_placed_at", "legal_hold_ticket"]
)
def test_legacy_or_damaged_session_marker_blocks_release_before_any_write(client, drift):
    session = client.storage.add(SESSION)
    other = client.storage.add(PLAYBACK, bucket=PRIVATE)
    _run(holds.place, _ctx(True), review_by=None)
    if drift is None:
        (path,) = [
            k
            for k, v in client.docs.items()
            if k.startswith(MANIFESTS) and v["identity"]["bucket"] == holds.DEFAULT_STAGING_BUCKET
        ]
        del client.docs[path]
    elif drift == "legal_hold_ticket":
        del session._stored["metadata"][drift]
    else:
        session._stored["metadata"][drift] = "changed"
    prior = {k: v for k, v in client.docs.items() if k.startswith(MANIFESTS)}
    assert _run(holds.status, _ctx())[0]["staging"]["unverified"] == 1
    assert _run(holds.place, _ctx(), review_by=None)[0]["staging"]["unverified"] == 1
    with pytest.raises(holds.HoldCommandError):
        _run(holds.place, _ctx(True), review_by=None)
    before = client.docs[f"legal_holds/{UID}"].copy()
    with pytest.raises(holds.HoldCommandError, match="unverified"):
        _run(holds.release, _ctx(True))
    assert client.docs[f"legal_holds/{UID}"] == before and before["active"]
    assert prior == {k: v for k, v in client.docs.items() if k.startswith(MANIFESTS)}
    assert session._stored["temporary_hold"] and other._stored["temporary_hold"]
    assert len(client.storage.patches) == 2


@pytest.mark.parametrize("release", [False, True])
def test_uncertain_gcs_prevents_opposite_operation_even_after_stale_timeout(client, monkeypatch, release):
    blob = client.storage.add(PLAYBACK, bucket=PRIVATE)
    if release:
        _run(holds.place, _ctx(True), review_by=None)
    delayed = []
    original = blob.patch

    def timeout(**kwargs):
        delayed.append(lambda: original(**kwargs))
        raise TimeoutError()

    monkeypatch.setattr(blob, "patch", timeout)
    with pytest.raises(holds.HoldCommandError, match="uncertain"):
        if release:
            _run(holds.release, _ctx(True))
        else:
            _run(holds.place, _ctx(True), review_by=None)
    assert client.docs[MANIFESTS + "operation"]["writing"] is True
    get = _Reference.get

    def stale(self, *args, **kwargs):
        row = get(self, *args, **kwargs)
        row.read_time += timedelta(hours=2)
        return row

    monkeypatch.setattr(_Reference, "get", stale)
    with pytest.raises(holds.HoldCommandError, match="reconcile"):
        if release:
            _run(holds.place, _ctx(True), review_by=None)
        else:
            _run(holds.release, _ctx(True))
    delayed[0]()
    assert client.docs[f"legal_holds/{UID}"]["active"] is blob._stored["temporary_hold"] is (not release)


def test_uncertain_account_write_pins_operation_until_reconciliation(client, monkeypatch):
    _run(holds.place, _ctx(True), review_by=None)

    def timeout(*args, **kwargs):
        assert client.docs[MANIFESTS + "operation"]["writing"] is True
        raise TimeoutError()

    monkeypatch.setattr(legal_holds, "place_legal_hold", timeout)
    with pytest.raises(TimeoutError):
        _run(holds.release, _ctx(True))
    with pytest.raises(holds.HoldCommandError, match="reconcile"):
        _run(holds.place, _ctx(True), review_by=None)


def test_release_paused_during_audit_cannot_overtake_new_owner(client, monkeypatch):
    _run(holds.place, _ctx(True), review_by=None)
    original = hold_objects.Guard.authorize_release

    def interrupted(self):
        original(self)
        client.docs[MANIFESTS + "operation"] = {"action_id": "successor"}
        client.docs[f"legal_holds/{UID}"]["ticket"] = "new hold"

    def reject_stale(self, *args, **kwargs):
        raise PreconditionFailed("version changed")

    monkeypatch.setattr(hold_objects.Guard, "authorize_release", interrupted)
    monkeypatch.setattr(_Reference, "update", reject_stale)
    monkeypatch.setattr(_Reference, "delete", reject_stale)
    with pytest.raises(PreconditionFailed):
        _run(holds.release, _ctx(True))
    assert client.docs[f"legal_holds/{UID}"]["active"]
    assert client.docs[f"legal_holds/{UID}"]["ticket"] == "new hold"
    assert client.docs[MANIFESTS + "operation"]["action_id"] == "successor"


def test_unreadable_regional_listing_blocks_release_before_lifting_owner_fence(client, monkeypatch):
    blob = client.storage.add(SESSION)
    _run(holds.place, _ctx(True), review_by=None)
    listing = client.storage.list_blobs

    def unavailable(bucket, **kwargs):
        if bucket == "omi-audio-derived-uc1":
            raise PermissionError()
        return listing(bucket, **kwargs)

    monkeypatch.setattr(client.storage, "list_blobs", unavailable)
    with pytest.raises(holds.HoldCommandError, match="precheck incomplete"):
        _run(holds.release, _ctx(True))
    assert blob._stored["temporary_hold"] and client.docs[f"legal_holds/{UID}"]["active"]


def test_wrong_private_binding_cannot_strand_existing_hold(client, monkeypatch):
    blob = client.storage.add(PLAYBACK, bucket=PRIVATE)
    _run(holds.place, _ctx(True), review_by=None)
    monkeypatch.setenv("BUCKET_PRIVATE_CLOUD_SYNC", "wrong-bucket")
    with pytest.raises(holds.HoldCommandError, match="production playback"):
        _run(holds.release, _ctx(True))
    assert blob._stored["temporary_hold"] and client.docs[f"legal_holds/{UID}"]["active"]


@pytest.mark.parametrize("name,field", [(SESSION, "legal_hold_uid"), (STAGED, "legal_hold_prior_temporary_hold")])
def test_marker_drift_between_release_passes_is_reported(client, monkeypatch, name, field):
    blob = client.storage.add(name)
    _run(holds.place, _ctx(True), review_by=None)
    original = holds._write_fence

    def mutate_after_precheck(*args, **kwargs):
        original(*args, **kwargs)
        blob._stored["metadata"][field] = "changed"

    monkeypatch.setattr(holds, "_write_fence", mutate_after_precheck)
    with pytest.raises(holds.HoldCommandError, match="1 staging"):
        _run(holds.release, _ctx(True))
    assert blob._stored["temporary_hold"] and len(client.storage.patches) == 1
