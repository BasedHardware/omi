"""First-party conversation Typesense projection — payload, gating, fail-open.

Covers the contract from SCA-452 (round 2):
- upsert payload shape matches the `conversations` collection schema the
  Firebase extension created and `utils.conversations.search` queries;
- ``transcript_segments`` / speaker fields can never reach Typesense;
- e2ee accounts are skipped by deleting any previously indexed document —
  and the kill switch disables upserts, never these privacy deletes;
- the Firestore document path is the index key (a stale stored ``id`` loses);
- a required purge fails loudly when Typesense is unconfigured;
- Typesense being down never raises out of any conversation write path;
- every durable write/delete choke point converges the index, including the
  AlreadyExists branch, the absent-owner processor result, failed-finalization
  discard, dead-letter bypasses, and empty-recording deletion.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
from unittest.mock import DEFAULT, MagicMock, patch
import json
import re

from fastapi import BackgroundTasks
import pytest

import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
# No module-scope TYPESENSE env on purpose: it leaks process-wide and flips
# other suites' account-deletion wipes into real Typesense network attempts
# (round-2 regression). Each test sets the env it needs via `index_env`.

from config import stt_cap_dispatch
from database import conversations as conversations_db
from database import go_conversation_purge, proactivity
from database import helpers as database_helpers
from routers import conversations as routes
from utils.conversations import lifecycle as conversations_lifecycle
from utils.conversations import typesense_index
from utils.conversations.typesense_index import (
    build_conversation_index_document,
    conversation_index_writes_enabled,
    delete_conversation_index_doc,
    purge_user_conversation_index,
    sync_conversation_index_after_write,
)

UID = "uid-conv-typesense"
CONVERSATION_ID = "conv-1"

ALLOWED_FIELDS = frozenset(
    {"id", "userId", "created_at", "discarded", "started_at", "finished_at", "structured", "geolocation"}
)


def _conversation_data() -> dict:
    return {
        "id": CONVERSATION_ID,
        "created_at": datetime(2026, 9, 5, 12, 0, 0, tzinfo=timezone.utc),
        "started_at": datetime(2026, 9, 5, 11, 58, 30, tzinfo=timezone.utc),
        "finished_at": datetime(2026, 9, 5, 12, 4, 0, tzinfo=timezone.utc),
        "discarded": False,
        "structured": {"title": "Standup", "overview": "Daily sync", "events": [], "action_items": []},
        "geolocation": {"latitude": 37.7749, "longitude": -122.4194, "google_place_id": "place-x"},
        # Fields that must never reach Typesense.
        "transcript_segments": [
            {"text": "hello", "is_user": True, "person_id": "speaker-1"},
            {"text": "world", "is_user": False, "person_id": "speaker-2"},
        ],
        "photos": [{"base64": "zzz"}],
        "apps_results": [{"app_id": "a1", "content": "app output"}],
    }


def _fake_typesense() -> tuple[MagicMock, dict]:
    docs_store: dict = {}
    typesense_client = MagicMock()

    def _upsert(doc):
        docs_store[doc["id"]] = doc
        return doc

    def _delete_filter(params):
        wanted = dict(
            re.fullmatch(r"(\w+):=`([^`]*)`", clause).groups() for clause in params["filter_by"].split(" && ")
        )
        to_delete = [
            doc_id for doc_id, doc in docs_store.items() if all(doc.get(key) == value for key, value in wanted.items())
        ]
        for doc_id in to_delete:
            docs_store.pop(doc_id, None)
        return {"num_deleted": len(to_delete)}

    documents = MagicMock()
    documents.upsert.side_effect = _upsert
    documents.delete.side_effect = _delete_filter
    documents.__getitem__.side_effect = lambda doc_id: MagicMock(delete=lambda: docs_store.pop(doc_id, None))

    collection = MagicMock()
    collection.documents = documents
    typesense_client.collections.__getitem__.return_value = collection
    return typesense_client, docs_store


def _policy_db(level: str = "enhanced") -> MagicMock:
    user_doc = MagicMock(exists=True, to_dict=lambda: {"data_protection_level": level})
    db_client = MagicMock()
    db_client.document.return_value = MagicMock(get=lambda: user_doc)
    return db_client


def _firestore_with_doc(doc: dict | None) -> MagicMock:
    snapshot = MagicMock()
    snapshot.exists = doc is not None
    snapshot.to_dict = lambda: dict(doc) if doc is not None else None
    client = MagicMock()
    client.collection.return_value.document.return_value.collection.return_value.document.return_value.get.return_value = (
        snapshot
    )
    user = client.collection.return_value.document.return_value
    documents = user.collection.return_value
    markers = MagicMock()
    markers.document.return_value.get.return_value.exists = False
    user.collection.side_effect = lambda name: markers if name == 'deleted_conversations' else documents
    return client


class _Snapshot:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return self._data


@pytest.fixture
def index_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TYPESENSE_HOST", "localhost")
    monkeypatch.setenv("TYPESENSE_API_KEY", "test-key-not-real")
    monkeypatch.delenv(typesense_index.CONVERSATION_INDEX_WRITES_ENV, raising=False)


@pytest.fixture
def mock_typesense(index_env):
    typesense_client, docs_store = _fake_typesense()
    with (
        patch.object(typesense_index, "_typesense_client", return_value=typesense_client),
        patch.object(typesense_index, "_resolve_default_db_client", return_value=_policy_db()),
    ):
        yield typesense_client, docs_store


class _Ref:
    def __init__(self, snapshot):
        self._snapshot = snapshot
        self.written = None

    def get(self, transaction=None, field_paths=None):
        return self._snapshot

    def update(self, data=None, **kwargs):
        self.written = data

    def create(self, data):
        if self.written == "EXISTS":
            from google.api_core.exceptions import AlreadyExists

            raise AlreadyExists("conflict")
        self.written = data

    def delete(self):
        self.written = "DELETED"

    def collections(self):
        return []


class _Transaction:
    def set(self, ref, data, merge=False):
        ref.written = data

    def update(self, ref, data):
        ref.written = data

    def create(self, ref, data):
        ref.create(data)

    def delete(self, ref):
        ref.delete()


class TestDocumentShape:
    def test_payload_carries_exactly_the_schema_fields(self):
        document = build_conversation_index_document(UID, _conversation_data())

        assert document is not None
        assert set(document) == ALLOWED_FIELDS
        assert document["id"] == CONVERSATION_ID
        assert document["userId"] == UID
        assert document["created_at"] == 1788609600  # 2026-09-05T12:00:00Z in unix seconds
        assert document["started_at"] == 1788609510
        assert document["finished_at"] == 1788609840
        assert document["discarded"] is False
        assert document["structured"]["title"] == "Standup"
        assert document["geolocation"] == [37.7749, -122.4194]

    def test_transcript_segments_and_speaker_fields_never_leave(self):
        document = build_conversation_index_document(UID, _conversation_data())

        dumped = str(document)
        assert "transcript_segments" not in dumped
        assert "speaker-1" not in dumped
        assert "speaker-2" not in dumped
        assert "is_user" not in dumped
        assert "zzz" not in dumped

    def test_epoch_numbers_pass_through(self):
        document = build_conversation_index_document(
            UID,
            {
                "id": "c2",
                "created_at": 1788609600,
                "started_at": 1788609510.25,
                "discarded": True,
            },
        )

        assert document is not None
        assert document["created_at"] == 1788609600
        assert document["started_at"] == 1788609510
        assert document["discarded"] is True

    def test_naive_datetime_is_treated_as_utc(self):
        document = build_conversation_index_document(UID, {"id": "c3", "created_at": datetime(2026, 9, 5, 12, 0, 0)})

        assert document is not None
        assert document["created_at"] == 1788609600

    def test_unparseable_geolocation_is_omitted_not_fatal(self):
        document = build_conversation_index_document(
            UID,
            {
                "id": "c4",
                "created_at": 1788609600,
                "geolocation": {"latitude": "north", "longitude": None},
            },
        )

        assert document is not None
        assert "geolocation" not in document

    def test_geopoint_object_maps_to_typesense_point(self):
        geopoint = MagicMock(latitude=52.52, longitude=13.405)

        document = build_conversation_index_document(
            UID, {"id": "c5", "created_at": 1788609600, "geolocation": geopoint}
        )

        assert document is not None
        assert document["geolocation"] == [52.52, 13.405]

    def test_structured_firestore_datetime_is_json_serializable(self):
        class DatetimeWithNanoseconds(datetime):
            """Stand-in for google.api_core.datetime_helpers.DatetimeWithNanoseconds."""

        event_at = DatetimeWithNanoseconds(2026, 9, 21, 3, 42, 22, tzinfo=timezone.utc)
        document = build_conversation_index_document(
            UID,
            {
                "id": "c-json",
                "created_at": 1788609600,
                "structured": {
                    "title": "Call",
                    "overview": "Follow-up",
                    "events": [{"created_at": event_at, "title": "ping"}],
                },
            },
        )

        assert document is not None
        json.dumps(document)
        assert document["structured"]["events"][0]["created_at"] == int(event_at.timestamp())

    @pytest.mark.parametrize(
        "structured", [None, {}, {"title": "Call"}, {"title": "Call", "category": None}, {"category": " "}]
    )
    def test_a_missing_category_is_sent_as_other(self, structured):
        """The collection requires `structured.category`; without one Typesense refuses the document."""
        row = {"id": "c7", "created_at": 1788609600, "structured": structured}

        document = build_conversation_index_document(UID, row)

        assert document is not None
        assert document["structured"] == {**(structured or {}), "category": "other"}
        assert row["structured"] == structured

    def test_a_stored_category_is_kept(self):
        row = {"id": "c8", "created_at": 1788609600, "structured": {"category": "work"}}

        document = build_conversation_index_document(UID, row)

        assert document is not None and document["structured"]["category"] == "work"

    def test_missing_created_at_is_unindexable(self):
        assert build_conversation_index_document(UID, {"id": "c6"}) is None
        assert build_conversation_index_document(UID, {"id": "", "created_at": 1788609600}) is None


class TestWriteFlag:
    def test_default_on_when_typesense_env_present(self, index_env, monkeypatch):
        assert conversation_index_writes_enabled() is True

    @pytest.mark.parametrize("value", ["0", "false", "off", "no", "OFF"])
    def test_kill_switch_disables(self, index_env, monkeypatch, value):
        monkeypatch.setenv(typesense_index.CONVERSATION_INDEX_WRITES_ENV, value)
        assert conversation_index_writes_enabled() is False

    def test_missing_typesense_env_disables(self, monkeypatch):
        monkeypatch.delenv("TYPESENSE_HOST", raising=False)
        monkeypatch.delenv("TYPESENSE_API_KEY", raising=False)
        assert conversation_index_writes_enabled() is False


class TestSync:
    def test_sync_upserts_projected_document(self, index_env, mock_typesense):
        typesense_client, docs_store = mock_typesense
        firestore = _firestore_with_doc(_conversation_data())

        assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is True

        assert set(docs_store) == {CONVERSATION_ID}
        assert set(docs_store[CONVERSATION_ID]) == ALLOWED_FIELDS
        typesense_client.collections.__getitem__.assert_called_with("conversations")

    def test_firestore_path_is_the_index_key_not_a_stale_stored_id(self, index_env, mock_typesense):
        _, docs_store = mock_typesense
        stale = _conversation_data()
        stale["id"] = "wrong-stale-id"
        firestore = _firestore_with_doc(stale)

        assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is True

        assert set(docs_store) == {CONVERSATION_ID}
        assert docs_store[CONVERSATION_ID]["id"] == CONVERSATION_ID

    def test_unconfigured_typesense_skips_without_any_io(self, monkeypatch):
        """No shared Typesense env means no index exists: skip before any
        Firestore policy read or Typesense client construction (hermetic
        harnesses depend on this being zero-I/O)."""
        monkeypatch.delenv("TYPESENSE_HOST", raising=False)
        monkeypatch.delenv("TYPESENSE_API_KEY", raising=False)

        with (
            patch.object(typesense_index, "_resolve_default_db_client", side_effect=AssertionError("policy read")),
            patch.object(typesense_index, "_typesense_client", side_effect=AssertionError("client")),
        ):
            assert sync_conversation_index_after_write(UID, CONVERSATION_ID) is False

    def test_sync_skips_upserts_when_disabled(self, index_env, monkeypatch, mock_typesense):
        typesense_client, _ = mock_typesense
        monkeypatch.setenv(typesense_index.CONVERSATION_INDEX_WRITES_ENV, "0")
        firestore = _firestore_with_doc(_conversation_data())

        assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is False

        typesense_client.collections.__getitem__.return_value.documents.upsert.assert_not_called()

    def test_kill_switch_still_runs_e2ee_delete(self, index_env, monkeypatch, mock_typesense):
        """Disabling upserts must not disable privacy cleanup (cubic P1)."""
        typesense_client, docs_store = mock_typesense
        monkeypatch.setenv(typesense_index.CONVERSATION_INDEX_WRITES_ENV, "0")
        docs_store[CONVERSATION_ID] = {"id": CONVERSATION_ID, "userId": UID}
        firestore = _firestore_with_doc(_conversation_data())

        with patch.object(typesense_index, "_resolve_default_db_client", return_value=_policy_db(level="e2ee")):
            assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is True

        assert docs_store == {}
        typesense_client.collections.__getitem__.return_value.documents.upsert.assert_not_called()

    def test_e2ee_user_deletes_instead_of_upserting(self, index_env, mock_typesense):
        typesense_client, docs_store = mock_typesense
        docs_store[CONVERSATION_ID] = {"id": CONVERSATION_ID, "userId": UID}
        firestore = _firestore_with_doc(_conversation_data())

        with patch.object(typesense_index, "_resolve_default_db_client", return_value=_policy_db(level="e2ee")):
            assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is True

        assert docs_store == {}
        typesense_client.collections.__getitem__.return_value.documents.upsert.assert_not_called()

    def test_a_conversation_that_became_a_recording_leaves_the_index(self, index_env, mock_typesense):
        """Why recordings keep their delete call: the v3 backfill marks an indexed conversation as one."""
        _, docs_store = mock_typesense
        indexed = _conversation_data()
        assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=_firestore_with_doc(indexed))
        assert set(docs_store) == {CONVERSATION_ID}

        converted = _firestore_with_doc({**indexed, "recording": True})
        assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=converted) is True

        assert docs_store == {}

    def test_missing_firestore_doc_converges_to_delete(self, index_env, mock_typesense):
        _, docs_store = mock_typesense
        docs_store[CONVERSATION_ID] = {"id": CONVERSATION_ID, "userId": UID}
        firestore = _firestore_with_doc(None)

        assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is True

        assert docs_store == {}

    def test_deleted_tombstone_converges_to_delete(self, index_env, mock_typesense):
        _, docs_store = mock_typesense
        docs_store[CONVERSATION_ID] = {"id": CONVERSATION_ID, "userId": UID}
        payload = _conversation_data()
        payload["deleted"] = True
        payload["sync_merged_into"] = "survivor"
        firestore = _firestore_with_doc(payload)

        assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is True

        assert docs_store == {}

    def test_typesense_down_does_not_raise(self, index_env, mock_typesense):
        typesense_client, _ = mock_typesense
        typesense_client.collections.__getitem__.return_value.documents.upsert.side_effect = Exception(
            "connection refused"
        )
        firestore = _firestore_with_doc(_conversation_data())

        assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is False

    def test_projection_read_failure_does_not_raise(self, index_env, mock_typesense):
        firestore = _firestore_with_doc(_conversation_data())
        firestore.collection.return_value.document.return_value.collection.return_value.document.return_value.get.side_effect = Exception(
            "firestore unavailable"
        )

        assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is False

    def test_internal_never_raise_contract(self, index_env, mock_typesense):
        firestore = _firestore_with_doc(_conversation_data())

        with patch.object(
            typesense_index,
            "_sync_conversation_index_after_write",
            side_effect=Exception("unexpected bug"),
        ):
            assert sync_conversation_index_after_write(UID, CONVERSATION_ID, firestore_client=firestore) is False


class TestDefaultFirestoreResolution:
    """The projection read's default Firestore client seam.

    Regression: the resolver once returned ``get_firestore_client`` (the
    factory function itself) instead of calling it, so every default-path
    dual-write died at ``client.collection(...)`` and the fail-open contract
    swallowed the ``AttributeError`` — only the Firebase extension wrote the
    conversations index.
    """

    def test_resolver_calls_the_factory_and_returns_its_client(self, monkeypatch: pytest.MonkeyPatch):
        sentinel = object()
        calls: list[bool] = []

        def _fake_factory() -> object:
            calls.append(True)
            return sentinel

        monkeypatch.setattr("database._client.get_firestore_client", _fake_factory)

        assert typesense_index._resolve_firestore_client() is sentinel
        assert calls == [True]

    def test_default_path_sync_reads_firestore_through_the_factory(self, index_env, mock_typesense, monkeypatch):
        _, docs_store = mock_typesense
        monkeypatch.setattr("database._client.get_firestore_client", lambda: _firestore_with_doc(_conversation_data()))

        assert sync_conversation_index_after_write(UID, CONVERSATION_ID) is True

        assert set(docs_store) == {CONVERSATION_ID}


class TestDelete:
    def test_delete_removes_by_conversation_id(self, mock_typesense):
        _, docs_store = mock_typesense
        docs_store[CONVERSATION_ID] = {"id": CONVERSATION_ID, "userId": UID}

        assert delete_conversation_index_doc(UID, CONVERSATION_ID) is True
        assert docs_store == {}

    def test_delete_matches_the_owner_as_well_as_the_id(self, mock_typesense):
        _, docs_store = mock_typesense
        docs_store[CONVERSATION_ID] = {"id": CONVERSATION_ID, "userId": "other-owner"}

        # Nothing to remove for this owner is still a success: released clients retry.
        assert delete_conversation_index_doc(UID, CONVERSATION_ID) is True
        assert set(docs_store) == {CONVERSATION_ID}

    def test_an_id_that_cannot_be_quoted_is_not_sent(self, mock_typesense):
        typesense_client, docs_store = mock_typesense
        docs_store[CONVERSATION_ID] = {"id": CONVERSATION_ID, "userId": UID}

        assert delete_conversation_index_doc(UID, f"{CONVERSATION_ID}` || id:=") is False
        typesense_client.collections.__getitem__.return_value.documents.delete.assert_not_called()
        assert set(docs_store) == {CONVERSATION_ID}

    def test_delete_route_keeps_204_for_an_unknown_id(self, monkeypatch, mock_typesense):
        _, docs_store = mock_typesense
        docs_store[CONVERSATION_ID] = {"id": CONVERSATION_ID, "userId": "other-owner"}
        db = MagicMock()
        db.collection.return_value.document.return_value.get.return_value = _Snapshot({})
        db.collection.return_value.document.return_value.collection.return_value.document.return_value = _Ref(
            _Snapshot(None)
        )
        db.transaction.return_value = _Transaction()
        monkeypatch.setattr(conversations_db, "db", db)
        for name in (
            "delete_pipeline_ledger_row",
            "invalidate_people_stats_cache",
            "stop_quiet_check_for_conversation",
        ):
            monkeypatch.setattr(conversations_db, name, MagicMock())
        monkeypatch.setattr(conversations_db, "bump_conversation_epoch", lambda *a, **k: nullcontext())
        monkeypatch.setattr(conversations_db.speaker_auto_enroll, "retract_conversation", MagicMock())
        monkeypatch.setattr(conversations_db, "leave_capture_group", MagicMock())
        monkeypatch.setattr(go_conversation_purge, "delete_document", MagicMock())
        monkeypatch.setattr(proactivity, "purge_source_items", MagicMock())
        monkeypatch.setattr(stt_cap_dispatch, "any_execution_admission_enabled", lambda uid: False)
        monkeypatch.setattr(routes.conversation_tombstones, "is_deleted", lambda uid, cid: False)
        monkeypatch.setattr(routes.conversation_tombstones, "record_deletion", MagicMock())
        monkeypatch.setattr(conversations_db, "get_conversation_raw_snapshot", lambda *a, **k: None)
        monkeypatch.setattr(routes, "has_voice_samples_taught_from", lambda uid, cid: False)
        monkeypatch.setattr(routes, "_legal_hold_defers_delete", lambda uid: False)
        monkeypatch.setattr(routes, "destructive_operation_gate", lambda *a, **k: nullcontext())
        monkeypatch.setattr(routes, "deferred_batch_purges", lambda uid: nullcontext())
        monkeypatch.setattr(routes.action_items_db, "get_action_items", lambda *a, **k: [])
        for name in (
            "delete_owner_prompt_embedding_cache",
            "delete_privacy_conversation_audio",
            "delete_conversation_screen_frames",
            "delete_vector",
            "delete_transcript_chunk_vectors",
            "record_product_event",
        ):
            monkeypatch.setattr(routes, name, MagicMock())
        monkeypatch.setattr(routes, "delete_conversation_and_frame_evidence", conversations_db.delete_conversation)

        response = routes.delete_conversation(
            CONVERSATION_ID, BackgroundTasks(), cascade=False, http_request=None, uid=UID
        )

        assert response.status_code == 204
        assert set(docs_store) == {CONVERSATION_ID}

    def test_delete_ignores_the_kill_switch(self, mock_typesense, monkeypatch):
        monkeypatch.setenv(typesense_index.CONVERSATION_INDEX_WRITES_ENV, "0")
        _, docs_store = mock_typesense
        docs_store[CONVERSATION_ID] = {"id": CONVERSATION_ID, "userId": UID}

        assert delete_conversation_index_doc(UID, CONVERSATION_ID) is True
        assert docs_store == {}

    def test_object_not_found_is_success(self, mock_typesense):
        typesense_client, _ = mock_typesense

        class ObjectNotFound(Exception):
            pass

        ObjectNotFound.__module__ = "typesense.exceptions"
        typesense_client.collections.__getitem__.return_value.documents.delete.side_effect = ObjectNotFound("not found")

        assert delete_conversation_index_doc(UID, "missing-conv") is True

    def test_typesense_down_does_not_raise_on_delete(self, mock_typesense):
        typesense_client, _ = mock_typesense
        typesense_client.collections.__getitem__.return_value.documents.delete.side_effect = Exception("timeout")

        assert delete_conversation_index_doc(UID, CONVERSATION_ID) is False

    def test_unconfigured_typesense_is_a_silent_noop(self, monkeypatch):
        monkeypatch.delenv("TYPESENSE_HOST", raising=False)
        monkeypatch.delenv("TYPESENSE_API_KEY", raising=False)

        with patch.object(typesense_index, "_typesense_client", side_effect=AssertionError("client constructed")):
            assert delete_conversation_index_doc(UID, CONVERSATION_ID) is False


class TestPurge:
    def test_purge_deletes_all_user_documents(self, mock_typesense):
        _, docs_store = mock_typesense
        docs_store.update(
            {
                "c1": {"id": "c1", "userId": UID},
                "c2": {"id": "c2", "userId": UID},
                "other": {"id": "other", "userId": "someone-else"},
            }
        )

        assert purge_user_conversation_index(UID) == 2
        assert set(docs_store) == {"other"}

    def test_purge_raises_when_required(self, mock_typesense):
        typesense_client, _ = mock_typesense
        typesense_client.collections.__getitem__.return_value.documents.delete.side_effect = Exception("typesense down")

        with pytest.raises(Exception, match="typesense down"):
            purge_user_conversation_index(UID, raise_on_failure=True)

    def test_required_purge_raises_when_typesense_unconfigured(self, monkeypatch):
        """A required purge must not report silent success (cubic P1)."""
        monkeypatch.delenv("TYPESENSE_HOST", raising=False)
        monkeypatch.delenv("TYPESENSE_API_KEY", raising=False)

        with pytest.raises(RuntimeError, match="not configured"):
            purge_user_conversation_index(UID, raise_on_failure=True)

    def test_purge_is_silent_noop_when_unconfigured(self, monkeypatch):
        monkeypatch.delenv("TYPESENSE_HOST", raising=False)
        monkeypatch.delenv("TYPESENSE_API_KEY", raising=False)

        assert purge_user_conversation_index(UID) == 0


class TestConversationWriteWiring:
    """Every durable write path must converge the index and must never leak a
    Typesense failure into the caller (SCA-452 fail-open requirement)."""

    @pytest.fixture
    def wired(self, monkeypatch: pytest.MonkeyPatch):
        """Patch the hook seam: the DB layer lazy-imports these functions from
        ``utils.conversations.typesense_index`` at call time, so patching the
        module attributes intercepts every hook."""
        # conversations_db is imported at module scope on purpose: binding the
        # real module object at collection time keeps this suite independent of
        # import-order games other test modules play with sys.modules.
        sync = MagicMock()
        delete = MagicMock()
        monkeypatch.setattr(typesense_index, "sync_conversation_index_after_write", sync)
        monkeypatch.setattr(typesense_index, "delete_conversation_index_doc", delete)

        # ``create_conversation_if_absent_with_lifecycle`` is wrapped by
        # ``set_data_protection_level``.  Its policy lookup belongs to the
        # helpers module, rather than the conversations DB client patched
        # below; leaving it live makes this hermetic wiring test reach Redis
        # and then the user-profile/Firestore path.  Return the same
        # deterministic policy used by the fake Firestore record while
        # retaining the real decorator and write path under test.
        monkeypatch.setattr(database_helpers.redis_db, "get_user_data_protection_level", lambda uid: "standard")

        conversation_ref = _Ref(_Snapshot({"data_protection_level": "standard"}))
        db = MagicMock()
        db.document.return_value.get.return_value = _Snapshot(None)
        db.collection.return_value.document.return_value.get.return_value = _Snapshot({})
        db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
            conversation_ref
        )
        # The conversation was not deleted: persisting reads an absent deletion marker.
        absent = MagicMock()
        absent.document.return_value.get.return_value = _Snapshot(None)
        db.collection.return_value.document.return_value.collection.side_effect = lambda name: (
            absent if name == "deleted_conversations" else DEFAULT
        )
        db.transaction.return_value = _Transaction()
        users, open_account = db.collection.return_value, MagicMock()
        open_account.document.return_value.get.return_value = _Snapshot(None)
        db.collection.side_effect = lambda name: open_account if name == "account_deletions" else users
        monkeypatch.setattr(conversations_db, "db", db)
        monkeypatch.setattr(conversations_db.firestore, "transactional", lambda fn: fn)
        monkeypatch.setattr(conversations_db, "get_firestore_client", lambda: db)
        conversation_ref._snapshot.update_time = None
        return sync, delete, conversation_ref

    def test_discard_marks_and_syncs(self, wired):
        sync, _, _ = wired

        conversations_db.set_conversation_as_discarded(UID, CONVERSATION_ID)

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_restore_marks_and_syncs(self, wired):
        sync, _, _ = wired

        conversations_db.restore_conversation_from_discarded(UID, CONVERSATION_ID)

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_title_edit_syncs(self, wired):
        sync, _, _ = wired

        conversations_db.update_conversation_title(UID, CONVERSATION_ID, "Renamed")

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_summary_overview_edit_syncs(self, wired):
        sync, _, _ = wired

        assert conversations_db.update_conversation_summary(UID, CONVERSATION_ID, None, "New overview") == "ok"

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_summary_app_result_edit_does_not_sync(self, wired):
        sync, _, _ = wired

        result = conversations_db.update_conversation_summary(UID, CONVERSATION_ID, "missing-app", "content")

        assert result == "app_result_not_found"
        sync.assert_not_called()

    def test_finished_at_update_syncs(self, wired):
        sync, _, _ = wired

        conversations_db.update_conversation_finished_at(
            UID, CONVERSATION_ID, datetime(2026, 9, 5, 12, 5, 0, tzinfo=timezone.utc)
        )

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_delete_removes_from_index(self, wired):
        _, delete, _ = wired

        conversations_db.delete_conversation(UID, CONVERSATION_ID)

        delete.assert_called_once_with(UID, CONVERSATION_ID)

    def test_structured_update_syncs(self, wired):
        sync, _, _ = wired

        assert conversations_db.update_conversation(UID, CONVERSATION_ID, {"structured.title": "New"}) is True

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_non_search_update_does_not_sync(self, wired):
        sync, _, _ = wired

        assert conversations_db.update_conversation(UID, CONVERSATION_ID, {"starred": True}) is True

        sync.assert_not_called()

    def test_upsert_with_lifecycle_syncs(self, wired):
        sync, _, _ = wired

        conversations_db.upsert_conversation_with_lifecycle(UID, {"id": CONVERSATION_ID, "status": "in_progress"})

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    @pytest.mark.parametrize(
        "exists,payload,expect_hooks",
        [
            pytest.param(False, {"status": "in_progress", "recording": True}, False, id="fresh-in-progress-recording"),
            pytest.param(True, {"status": "in_progress", "recording": True}, True, id="existing-in-progress-recording"),
            pytest.param(False, {"status": "in_progress", "recording": False}, True, id="fresh-non-recording"),
            pytest.param(False, {"status": "completed", "recording": True}, True, id="fresh-completed-recording"),
        ],
    )
    def test_upsert_with_lifecycle_fresh_recording_hook_guard(self, wired, monkeypatch, exists, payload, expect_hooks):
        sync, _, ref = wired
        ref._snapshot = _Snapshot({"data_protection_level": "standard"} if exists else None)
        ref._snapshot.update_time = None
        stop_quiet = MagicMock()
        invalidate_stats = MagicMock()
        emit = MagicMock()
        monkeypatch.setattr(conversations_db, "stop_quiet_check_for_conversation", stop_quiet)
        monkeypatch.setattr(conversations_db, "invalidate_people_stats_cache", invalidate_stats)
        monkeypatch.setattr(conversations_db.summary_delivery, "emit_result", emit)

        conversations_db.upsert_conversation_with_lifecycle(UID, {"id": CONVERSATION_ID, **payload})

        emit.assert_called_once()
        if expect_hooks:
            stop_quiet.assert_called_once()
            invalidate_stats.assert_called_once_with(UID)
            sync.assert_called_once_with(UID, CONVERSATION_ID)
        else:
            stop_quiet.assert_not_called()
            invalidate_stats.assert_not_called()
            sync.assert_not_called()

    def test_upsert_with_lifecycle_resets_fresh_recording_on_transaction_retry(self, wired, monkeypatch):
        sync, _, ref = wired
        stop_quiet = MagicMock()
        invalidate_stats = MagicMock()
        monkeypatch.setattr(conversations_db, "stop_quiet_check_for_conversation", stop_quiet)
        monkeypatch.setattr(conversations_db, "invalidate_people_stats_cache", invalidate_stats)

        attempts = {"count": 0}

        def retry_once(fn):
            def run(tx):
                attempts["count"] += 1
                ref._snapshot = _Snapshot(None)
                ref._snapshot.update_time = None
                fn(tx)
                # Simulate a contention retry where the row now exists on attempt 2.
                attempts["count"] += 1
                ref._snapshot = _Snapshot({"data_protection_level": "standard"})
                ref._snapshot.update_time = None
                return fn(tx)

            return run

        monkeypatch.setattr(conversations_db.firestore, "transactional", retry_once)

        conversations_db.upsert_conversation_with_lifecycle(
            UID, {"id": CONVERSATION_ID, "status": "in_progress", "recording": True}
        )

        assert attempts["count"] == 2
        stop_quiet.assert_called_once()
        invalidate_stats.assert_called_once_with(UID)
        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_create_if_absent_syncs_on_create(self, wired):
        sync, _, ref = wired
        ref._snapshot = _Snapshot(None)

        assert conversations_db.create_conversation_if_absent_with_lifecycle(UID, {"id": CONVERSATION_ID}) is True

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    @pytest.mark.parametrize(
        "payload,expect_hooks",
        [
            pytest.param({"status": "in_progress", "recording": True}, False, id="fresh-in-progress-recording"),
            pytest.param({"status": "in_progress", "recording": False}, True, id="fresh-non-recording"),
            pytest.param({"status": "completed", "recording": True}, True, id="fresh-completed-recording"),
        ],
    )
    def test_create_if_absent_fresh_recording_hook_guard(self, wired, monkeypatch, payload, expect_hooks):
        sync, _, ref = wired
        ref._snapshot = _Snapshot(None)
        invalidate_stats = MagicMock()
        emit = MagicMock()
        monkeypatch.setattr(conversations_db, "invalidate_people_stats_cache", invalidate_stats)
        monkeypatch.setattr(conversations_db.summary_delivery, "emit_result", emit)

        assert (
            conversations_db.create_conversation_if_absent_with_lifecycle(UID, {"id": CONVERSATION_ID, **payload})
            is True
        )

        emit.assert_called_once()
        if expect_hooks:
            invalidate_stats.assert_called_once_with(UID)
            sync.assert_called_once_with(UID, CONVERSATION_ID)
        else:
            invalidate_stats.assert_not_called()
            sync.assert_not_called()

    def test_create_if_absent_syncs_on_already_exists_even_for_recording(self, wired):
        sync, _, ref = wired
        ref.written = "EXISTS"

        assert (
            conversations_db.create_conversation_if_absent_with_lifecycle(
                UID, {"id": CONVERSATION_ID, "status": "in_progress", "recording": True}
            )
            is False
        )

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_create_if_absent_syncs_on_already_exists(self, wired):
        sync, _, ref = wired
        ref.written = "EXISTS"  # _Ref.create raises AlreadyExists

        assert conversations_db.create_conversation_if_absent_with_lifecycle(UID, {"id": CONVERSATION_ID}) is False

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_persist_processing_result_syncs_for_present_owner(self, wired):
        sync, _, _ = wired

        assert conversations_db.persist_processing_result_with_lifecycle(UID, {"id": CONVERSATION_ID}) is True

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    @pytest.mark.parametrize(
        "row,reason",
        [
            pytest.param(None, "missing", id="missing"),
            pytest.param({"deleted": True}, "deleted", id="deleted"),
            pytest.param(
                {"is_locked": True, "transcript_segments": {"format": conversations_db.transcript_multipart.FORMAT}},
                "unknown",
                id="locked",
            ),
            pytest.param({}, "unknown", id="fenced"),
        ],
    )
    def test_persist_processing_result_delete_reason(self, wired, mock_typesense, monkeypatch, row, reason):
        from database import conversations_v3_fence

        sync, delete, ref = wired
        ref._snapshot = _Snapshot(row)
        if row == {}:
            monkeypatch.setattr(conversations_v3_fence, "permits", lambda *args, **kwargs: False)
        delete.side_effect = delete_conversation_index_doc
        counter = typesense_index.CONVERSATION_TYPESENSE_DELETE.labels(reason=reason, result="zero")
        before = next(iter(counter.collect())).samples[0].value

        assert conversations_db.persist_processing_result_with_lifecycle(UID, {"id": CONVERSATION_ID}) is False

        sync.assert_not_called()
        delete.assert_called_once_with(UID, CONVERSATION_ID)
        assert next(iter(counter.collect())).samples[0].value == before + 1


class TestLifecycleWiring:
    """Paths that mutate conversations outside the conversations_db hooks."""

    @pytest.fixture
    def wired_lifecycle(self, monkeypatch: pytest.MonkeyPatch):
        sync = MagicMock()
        delete = MagicMock()
        monkeypatch.setattr(typesense_index, "sync_conversation_index_after_write", sync)
        monkeypatch.setattr(typesense_index, "delete_conversation_index_doc", delete)
        return sync, delete

    def test_fail_and_discard_processing_syncs_when_claimed(self, wired_lifecycle, monkeypatch):
        sync, _ = wired_lifecycle
        monkeypatch.setattr(
            conversations_lifecycle.conversations_db, "claim_conversation_status", MagicMock(return_value=True)
        )

        assert conversations_lifecycle.fail_and_discard_processing(UID, CONVERSATION_ID) is True

        sync.assert_called_once_with(UID, CONVERSATION_ID)

    def test_fail_and_discard_processing_skips_sync_when_fence_rejects(self, wired_lifecycle, monkeypatch):
        sync, _ = wired_lifecycle
        monkeypatch.setattr(
            conversations_lifecycle.conversations_db, "claim_conversation_status", MagicMock(return_value=False)
        )

        assert conversations_lifecycle.fail_and_discard_processing(UID, CONVERSATION_ID) is False

        sync.assert_not_called()

    def test_delete_empty_recording_conversation_deletes_index_before_photo_cleanup(self, wired_lifecycle, monkeypatch):
        _, delete = wired_lifecycle
        order: list[str] = []
        delete.side_effect = lambda uid, cid: order.append("index_delete")
        monkeypatch.setattr(
            conversations_lifecycle.recording_sessions_db,
            "tombstone_and_delete_empty_conversation",
            MagicMock(return_value=True),
        )
        photos = MagicMock(side_effect=lambda *a: order.append("photos"))
        monkeypatch.setattr(conversations_lifecycle.conversations_db, "delete_conversation_photos", photos)
        monkeypatch.setattr(
            conversations_lifecycle,
            "_log_retained_empty_recording_audio",
            MagicMock(side_effect=lambda *a: order.append("audio")),
        )

        assert conversations_lifecycle.delete_empty_recording_conversation(UID, CONVERSATION_ID, "session-1") is True

        delete.assert_called_once_with(UID, CONVERSATION_ID)
        assert order == ["index_delete", "photos", "audio"]

    def test_delete_empty_recording_conversation_noop_when_not_deleted(self, wired_lifecycle, monkeypatch):
        _, delete = wired_lifecycle
        monkeypatch.setattr(
            conversations_lifecycle.recording_sessions_db,
            "tombstone_and_delete_empty_conversation",
            MagicMock(return_value=False),
        )

        assert conversations_lifecycle.delete_empty_recording_conversation(UID, CONVERSATION_ID, "session-1") is False

        delete.assert_not_called()


class TestFailOpenWiring:
    def test_typesense_outage_does_not_raise_out_of_write_paths(self, monkeypatch: pytest.MonkeyPatch):
        """The real fail-open path: every Typesense call fails, and neither the
        discard update nor the delete may raise or skip its Firestore write."""
        conversation_ref = _Ref(_Snapshot({"data_protection_level": "standard"}))
        db = MagicMock()
        db.document.return_value.get.return_value = _Snapshot(None)
        db.collection.return_value.document.return_value.get.return_value = _Snapshot({})
        db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
            conversation_ref
        )
        monkeypatch.setattr(conversations_db, "db", db)
        monkeypatch.setenv("TYPESENSE_HOST", "localhost")
        monkeypatch.setenv("TYPESENSE_API_KEY", "test-key-not-real")
        monkeypatch.delenv(typesense_index.CONVERSATION_INDEX_WRITES_ENV, raising=False)

        broken_client = MagicMock()
        broken_client.collections.__getitem__.return_value.documents.upsert.side_effect = Exception("typesense down")
        broken_client.collections.__getitem__.return_value.documents.delete.side_effect = Exception("typesense down")
        monkeypatch.setattr(typesense_index, "_typesense_client", lambda: broken_client)
        monkeypatch.setattr(typesense_index, "_resolve_default_db_client", lambda: _policy_db())
        # The projection read must be faked like the other I/O seams: against
        # the once-broken default resolver this sync died before ever reaching
        # the Typesense outage below, silently narrowing this test's coverage.
        monkeypatch.setattr(
            typesense_index, "_resolve_firestore_client", lambda: _firestore_with_doc(_conversation_data())
        )

        conversations_db.set_conversation_as_discarded(UID, CONVERSATION_ID)
        conversations_db.delete_conversation(UID, CONVERSATION_ID)

        # The Firestore writes themselves still landed.
        assert conversation_ref.written == "DELETED"

    def test_lazy_import_failure_does_not_raise_out_of_write_paths(self, monkeypatch: pytest.MonkeyPatch):
        """The round-one CI regression: a harness where utils.conversations is
        unavailable must not break the durable write paths."""
        import builtins

        conversation_ref = _Ref(_Snapshot({"data_protection_level": "standard"}))
        db = MagicMock()
        db.document.return_value.get.return_value = _Snapshot(None)
        db.collection.return_value.document.return_value.get.return_value = _Snapshot({})
        db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
            conversation_ref
        )
        monkeypatch.setattr(conversations_db, "db", db)

        real_import = builtins.__import__

        def _blocked_import(name, *args, **kwargs):
            if name == "utils.conversations.typesense_index":
                raise ImportError("cannot import name 'typesense_index' from 'utils.conversations'")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _blocked_import)

        conversations_db.set_conversation_as_discarded(UID, CONVERSATION_ID)
        conversations_db.delete_conversation(UID, CONVERSATION_ID)

        assert conversation_ref.written == "DELETED"


class TestRepairRace:
    def test_refused_upsert_is_deferred(self, index_env, mock_typesense):
        typesense_client, _ = mock_typesense
        documents = typesense_client.collections["conversations"].documents
        documents.upsert.side_effect = type("ObjectUnprocessable", (Exception,), {})()

        with pytest.raises(typesense_index.IndexRepairDeferred):
            typesense_index.repair_conversation_index(
                UID, CONVERSATION_ID, firestore_client=_firestore_with_doc(_conversation_data())
            )

        documents.delete.assert_not_called()

    def test_delete_landing_during_upsert_is_applied_at_once(self, index_env, mock_typesense):
        typesense_client, docs_store = mock_typesense
        documents = typesense_client.collections["conversations"].documents
        live = _conversation_data()
        with patch.object(typesense_index, "_fetch_index_projection", side_effect=[live, {**live, "deleted": True}]):
            typesense_index.repair_conversation_index(UID, CONVERSATION_ID)

        assert documents.method_calls[-1][0] == "delete"
        assert docs_store == {}

    @pytest.mark.parametrize("settles", [True, False])
    def test_edit_landing_during_upsert_is_applied_at_once(self, index_env, mock_typesense, settles):
        _, docs_store = mock_typesense
        first = _conversation_data()
        second = {**first, "structured": {"title": "Edited"}}
        third = second if settles else {**first, "structured": {"title": "Edited again"}}
        expected = nullcontext() if settles else pytest.raises(typesense_index.ConversationChanged)
        with patch.object(typesense_index, "_fetch_index_projection", side_effect=[first, second, third]):
            with expected:
                typesense_index.repair_conversation_index(UID, CONVERSATION_ID)

        assert docs_store[CONVERSATION_ID]["structured"]["title"] == "Edited"
