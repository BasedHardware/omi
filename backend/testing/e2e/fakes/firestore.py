"""
Fake Firestore using fake-firestore (MockFirestore).

Provides a hermetic in-memory Firestore replacement that supports
the same API surface as google.cloud.firestore — collections,
subcollections, where filters, batch operations, get_all, etc.
"""

from copy import copy, deepcopy
from datetime import datetime, timezone
from functools import partial
from typing import Optional

from fake_firestore import MockFirestore
from fake_firestore import _transformations as fake_firestore_transformations
from fake_firestore.document import (
    FakeDocumentReference,
    FakeDocumentSnapshot,
    NotFound,
    apply_transformations,
    get_by_path,
    set_by_path,
)
from fake_firestore.query import FakeQuery
from google.api_core.exceptions import FailedPrecondition
from google.cloud.firestore_v1 import DELETE_FIELD, LastUpdateOption
from fake_firestore.transaction import FakeTransaction

# Module-level singleton — set by conftest.py before backend imports.
_mock_store: Optional[MockFirestore] = None
_original_document_set = None
_original_document_delete = None
_original_snapshot_to_dict = None
_delete_field_noop_patched = False
_document_update_patched = False


class _DocumentIdAwareDict(dict):
    """Expose Firestore's document-ID sentinel without persisting it."""

    def __init__(self, data: dict, document_id: str):
        super().__init__(data)
        self._document_id = document_id

    def __getitem__(self, key):
        if key == "__name__":
            return self._document_id
        return super().__getitem__(key)

    def get(self, key, default=None):
        if key == "__name__":
            return self._document_id
        return super().get(key, default)


def _patch_document_id_query_ordering():
    """Match Firestore ordering by the reserved document-ID field."""
    global _original_snapshot_to_dict
    if _original_snapshot_to_dict is not None:
        return

    _original_snapshot_to_dict = FakeDocumentSnapshot.to_dict

    def _to_dict(self):
        data = _original_snapshot_to_dict(self)
        if data is None:
            return None
        return _DocumentIdAwareDict(data, self.id)

    FakeDocumentSnapshot.to_dict = _to_dict

    # The fake filters via _get_by_field_path, not to_dict. The SDK
    # compares __name__ against references with the full document path.
    original_field = FakeDocumentSnapshot._get_by_field_path

    def _query_field(self, field_path):
        if field_path == '__name__':
            return self.reference
        return original_field(self, field_path)

    FakeDocumentSnapshot._get_by_field_path = _query_field

    # fake-firestore applies stable sorts in declaration order, making the LAST
    # field primary. Firestore's first order_by is primary. #20629's explicit
    # created_at/document-id cursor reproduced the reversal in the HTTP journey.
    # A cursor may name the document by reference, as the SDK takes it; snapshots answer __name__ with the ID. Unmatched,
    # the fake starts over, and a list longer than one page repeats its first page.
    original_cursor = FakeQuery._apply_cursor

    def _apply_cursor(self, fields, *args, **kwargs):
        if isinstance(fields, dict) and hasattr(fields.get('__name__'), 'id'):
            fields = {**fields, '__name__': fields['__name__'].id}
        return original_cursor(self, fields, *args, **kwargs)

    FakeQuery._apply_cursor = _apply_cursor

    # Firestore leaves a row with an empty field out of a range query; the fake compares None and raises.
    original_compare = FakeQuery._compare_func

    def _compare_func(self, op):
        compare = original_compare(self, op)
        return (lambda x, y: x is not None and compare(x, y)) if op in ('<', '<=', '>', '>=') else compare

    FakeQuery._compare_func = _compare_func

    original_query_stream = FakeQuery.stream
    original_get_all = MockFirestore.get_all

    def _single_attempt(kwargs):
        # The in-memory client never retries. Only accept the SDK policy
        # used by bounded reads, so real retry policies still fail loudly.
        from database.firestore_retry import FIRESTORE_NO_RETRY

        retry = kwargs.pop('retry', None)
        if retry is not None and retry is not FIRESTORE_NO_RETRY:
            raise NotImplementedError('hermetic Firestore reads do not model RPC retry policies')

    def _get_all(self, *args, **kwargs):
        _single_attempt(kwargs)
        return original_get_all(self, *args, **kwargs)

    MockFirestore.get_all = _get_all

    def _ordered_stream(self, *args, **kwargs):
        _single_attempt(kwargs)
        ordered = copy(self)
        ordered.orders = list(reversed(self.orders))
        return original_query_stream(ordered, *args, **kwargs)

    FakeQuery.stream = _ordered_stream


def _patch_document_merge_preserves_subcollections():
    """
    Match Firestore's behavior when setting fields on a parent document that
    already has nested subcollection data. fake-firestore stores child
    collections inside the parent dict and can overwrite them on merge sets
    when the parent document was not explicitly written yet.
    """
    global _original_document_set
    if _original_document_set is not None:
        return

    _original_document_set = FakeDocumentReference.set

    def _set(self, data: dict, merge: bool = False, timeout: Optional[float] = None, *, retry=None) -> None:
        # Real bounded writers explicitly disable RPC retries. This in-memory
        # adapter performs no RPC, and the third-party fake has no retry keyword.
        if retry is not None:
            raise NotImplementedError('hermetic Firestore set does not model RPC retry policies')
        if not merge:
            return _original_document_set(self, data, merge=merge, timeout=timeout)

        payload = deepcopy(data)
        try:
            self.update(payload)
            return None
        except NotFound:
            try:
                document = get_by_path(self._data, self._path)
            except KeyError:
                # A new document has nothing to delete.
                present = {name: value for name, value in data.items() if value is not DELETE_FIELD}
                return _original_document_set(self, present, merge=False, timeout=timeout)

            if not isinstance(document, dict):
                return _original_document_set(self, data, merge=False, timeout=timeout)

            apply_transformations(document, payload)
            self._written_docs.add(tuple(self._path))
            return None

    FakeDocumentReference.set = _set


def _patch_delete_field_missing_key_noop():
    """Match real Firestore: DELETE_FIELD on an absent key is a no-op.

    fake-firestore raises KeyError instead, which turns first-time sync ledger
    claims (and other sparse merges) into hermetic E2E 500s.
    """
    global _delete_field_noop_patched
    if _delete_field_noop_patched:
        return

    def _apply_deletes(document: dict, data: list) -> None:
        for key in data:
            path = key.split(".")
            try:
                fake_firestore_transformations.delete_by_path(document, path)
            except KeyError:
                continue

    fake_firestore_transformations._apply_deletes = _apply_deletes
    _delete_field_noop_patched = True


def _patch_document_updates():
    """Handle dotted updates and fall back on unsupported revision preconditions.

    Proof: tests/integration/test_conversation_terminal_family_firestore.py.
    fake-firestore only creates absent parents and otherwise attempts to assign
    into None. Real Firestore replaces a non-map ancestor with a map.
    """
    global _document_update_patched
    if _document_update_patched:
        return

    def _apply_updates(document: dict, data: dict) -> None:
        for key, value in data.items():
            path = key.split('.')
            parent = document
            for part in path[:-1]:
                if not isinstance(parent.get(part), dict):
                    parent[part] = {}
                parent = parent[part]
            parent[path[-1]] = value

    original_update = FakeDocumentReference.update
    original_time = FakeDocumentSnapshot.update_time

    def _update_time(snapshot):
        stamp = original_time.__get__(snapshot)
        snapshot.reference.last_read = LastUpdateOption(stamp), deepcopy(snapshot.to_dict())
        return stamp

    FakeDocumentSnapshot.update_time = property(_update_time)

    def _update(self, data, timeout=None, *, option=None):
        if isinstance(option, LastUpdateOption):
            # The fake generates a fresh timestamp on every read. Only accept
            # the same reference's last full snapshot while its contents match.
            if getattr(self, 'last_read', None) != (option, self.get().to_dict()):
                raise FailedPrecondition('hermetic Firestore snapshot changed')
            self.last_read = None
            option = None
        if option is not None:
            raise NotImplementedError('unsupported hermetic Firestore update precondition')
        return original_update(self, data, timeout=timeout)

    FakeDocumentReference.update = _update
    fake_firestore_transformations._apply_updates = _apply_updates
    _document_update_patched = True


def _patch_document_delete_missing_doc_noop():
    """Match Firestore: root deletion preserves children; absent delete succeeds."""
    global _original_document_delete
    if _original_document_delete is not None:
        return

    _original_document_delete = FakeDocumentReference.delete

    def _delete(self, timeout: Optional[float] = None) -> None:
        # fake-firestore nests children in the parent's data dict. Real
        # Firestore deletes only the document's fields, never subcollections.
        children = {
            collection.id: deepcopy(get_by_path(self._data, self._path + [collection.id]))
            for collection in self.collections()
        }
        try:
            _original_document_delete(self, timeout=timeout)
        except KeyError:
            self._written_docs.discard(tuple(self._path))
        if children:
            set_by_path(self._data, self._path, children)

    FakeDocumentReference.delete = _delete


def get_mock_firestore() -> MockFirestore:
    """Return the shared MockFirestore instance. Raises if not initialized."""
    if _mock_store is None:
        raise RuntimeError("MockFirestore not initialized — call setup_fake_firestore() first")
    return _mock_store


def _patch_transaction_create():
    """Stage real create semantics; fake-firestore's implementation is a no-op."""

    def _create(self, reference, document_data):
        self._add_write_op(partial(reference.create, deepcopy(document_data)))

    FakeTransaction.create = _create


def setup_fake_firestore() -> MockFirestore:
    """Create and register the global MockFirestore singleton."""
    global _mock_store
    _patch_document_merge_preserves_subcollections()
    _patch_delete_field_missing_key_noop()
    _patch_document_updates()
    _patch_document_delete_missing_doc_noop()
    _patch_document_id_query_ordering()
    _patch_transaction_create()
    _mock_store = MockFirestore()
    return _mock_store


def teardown_fake_firestore():
    """Clear the singleton so a fresh one can be created."""
    global _mock_store
    _mock_store = None


def patch_google_firestore():
    """
    Monkeypatch google.cloud.firestore.Client so that ``firestore.Client()```
    (as used in database/_client.py) returns our MockFirestore instance.

    Must be called BEFORE any omi backend module is imported.
    Note: google.auth.default is already patched at conftest import time
    to prevent DefaultCredentialsError during Client() construction.
    """
    from google.cloud import firestore

    original_init = firestore.Client.__init__

    def _fake_client_init(self, *args, **kwargs):
        # Call original init with fake creds (it won't hit network thanks
        # to our google.auth.default patch)
        try:
            original_init(self, *args, **kwargs)
        except Exception:
            pass  # Init may fail with anonymous creds — that's ok
        # Replace internal state with mock store methods. Delegate the fake
        # client surface broadly so new backend routes do not accidentally
        # fall through to an uninitialized real Firestore client.
        mock = get_mock_firestore()
        for attr in dir(mock):
            if attr.startswith("_"):
                continue
            value = getattr(mock, attr, None)
            if callable(value):
                setattr(self, attr, value)
        if not hasattr(mock, "document"):

            def _unsupported_document(*args, **kwargs):
                raise NotImplementedError("E2E fake Firestore does not support document() yet")

            self.document = _unsupported_document
        if not hasattr(mock, "collection_group"):

            def _unsupported_collection_group(*args, **kwargs):
                raise NotImplementedError("E2E fake Firestore does not support collection_group() yet")

            self.collection_group = _unsupported_collection_group
        self._mock = mock

    firestore.Client.__init__ = _fake_client_init


def seed_conversation(uid: str, conversation_data: dict):
    """Seed a conversation document into fake Firestore for testing."""
    db = get_mock_firestore()
    data = dict(conversation_data)
    for timestamp_field in (
        "created_at",
        "updated_at",
        "started_at",
        "finished_at",
        "discarded_at",
        "deleted_at",
        "structured_started_at",
        "structured_finished_at",
    ):
        value = data.get(timestamp_field)
        if isinstance(value, str):
            data[timestamp_field] = datetime.fromisoformat(value.replace("Z", "+00:00"))
    for segment in data.get("transcript_segments") or []:
        if not isinstance(segment, dict):
            continue
        for timestamp_field in ("created_at", "updated_at"):
            value = segment.get(timestamp_field)
            if isinstance(value, str):
                segment[timestamp_field] = datetime.fromisoformat(value.replace("Z", "+00:00"))
    conv_id = data["id"]
    db.collection("users").document(uid).collection("conversations").document(conv_id).set(data)


def seed_memory(uid: str, memory_data: dict):
    """Seed a memory document into fake Firestore for testing."""
    db = get_mock_firestore()
    data = dict(memory_data)
    # The real Firestore query in database/memories.py orders by scoring and created_at.
    # Firestore tolerates sparse legacy docs, but fake-firestore sorts by direct key lookup.
    # Add defaults in the fake seeder so legacy-shape tests exercise backend validation
    # instead of fake-firestore's stricter implementation detail.
    data.setdefault("uid", uid)
    data.setdefault("reviewed", False)
    data.setdefault("manually_added", False)
    data.setdefault("edited", False)
    data.setdefault("is_locked", False)
    data.setdefault("scoring", "00_999_0000000000")
    data.setdefault("visibility", "public")
    data.setdefault("user_review", True)
    for timestamp_field in ("created_at", "updated_at"):
        value = data.get(timestamp_field)
        if isinstance(value, str):
            data[timestamp_field] = datetime.fromisoformat(value.replace("Z", "+00:00"))
    data.setdefault("created_at", datetime.now(timezone.utc))
    data.setdefault("updated_at", data["created_at"])
    mem_id = data["id"]
    db.collection("users").document(uid).collection("memories").document(mem_id).set(data)


def seed_action_item(uid: str, action_item_data: dict):
    """Seed an action item document into fake Firestore for testing."""
    db = get_mock_firestore()
    data = dict(action_item_data)
    for timestamp_field in ("created_at", "updated_at", "due_at", "completed_at"):
        value = data.get(timestamp_field)
        if isinstance(value, str):
            data[timestamp_field] = datetime.fromisoformat(value.replace("Z", "+00:00"))
    ai_id = data["id"]
    db.collection("users").document(uid).collection("action_items").document(ai_id).set(data)


def read_conversation(uid: str, conversation_id: str) -> Optional[dict]:
    """Read a conversation directly from fake Firestore (bypassing API)."""
    db = get_mock_firestore()
    doc = db.collection("users").document(uid).collection("conversations").document(conversation_id).get()
    if doc.exists:
        return doc.to_dict()
    return None


def read_memories(uid: str) -> list:
    """Read all memories for a user from fake Firestore."""
    db = get_mock_firestore()
    docs = db.collection("users").document(uid).collection("memories").stream()
    return [d.to_dict() for d in docs]


def read_action_items(uid: str) -> list:
    """Read all action items for a user from fake Firestore."""
    db = get_mock_firestore()
    docs = db.collection("users").document(uid).collection("action_items").stream()
    return [d.to_dict() for d in docs]


def clear_partition_routes():
    """Reset all hermetic routing authorities, including orphan operation documents."""
    db = get_mock_firestore()
    collection = 'pinecone_partition_routes'
    # Deleting only parent snapshots preserves operation descendants in Firestore.
    # Reset the fake's data and existence indexes together, including missing parents.
    db._data.pop(collection, None)
    db._written_docs.difference_update({path for path in db._written_docs if path[0] == collection})


def clear_user_data(uid: str):
    """Remove all data for a user from fake Firestore."""
    db = get_mock_firestore()
    user_ref = db.collection("users").document(uid)
    for coll_name in [
        "conversations",
        "memories",
        "action_items",
        "people",
        "task_integrations",
        "chat_sessions",
        "folders",
        "hourly_usage",
        "monthly_usage_totals",
        "sync_content_ledger",
        # Universal memory authority. The E2E store is session-scoped, so
        # omitting these collections leaks apply state and canonical rows from
        # an earlier test into later legacy-compatibility scenarios.
        "memory_items",
        "memory_operations",
        "memory_source_replacements",
        "memory_ledger_reopens",
        "memory_outbox",
        "memory_control",
        "memory_state",
        "memory_lineage",
        "memory_historical_overrides",
        "memory_evidence",
        "memory_graph_assertions",
        "memory_review_queue",
        "memory_runs",
        "memory_import_runs",
        "memory_import_artifacts",
        "memory_import_candidates",
        "non_active_memory_routes",
        "short_term_lifecycle_transitions",
        "memory_legacy_fallback",
        "memory_commits",
    ]:
        docs = list(user_ref.collection(coll_name).stream())
        for d in docs:
            d.reference.delete()
    try:
        user_ref.delete()
    except Exception:
        pass
    # fake-firestore deletes the nested data dict with the root but leaves
    # descendant existence entries behind. Clear those ghost snapshots too,
    # including when an erasure test already removed the root before teardown.
    user_path = ('users', uid)
    db._written_docs.difference_update({path for path in db._written_docs if path[:2] == user_path})
    # Account erasure and memory deletion leave authorities outside the user
    # tree. Neither may leak into the next live-account scenario.
    for collection in ("account_deletions", "legal_hold_deletion_gates"):
        db.collection(collection).document(uid).delete()
    # The maintenance inventory is deliberately outside the user document so
    # account cleanup must remove its content-free marker separately.
    try:
        db.collection("canonical_memory_maintenance_registry").document(uid).delete()
    except Exception:
        pass
