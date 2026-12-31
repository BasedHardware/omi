from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from google.api_core.exceptions import NotFound

from database import frame_requests


class _Snapshot:
    def __init__(self, document):
        self.id = document.id
        self.reference = document

    def to_dict(self):
        return dict(self.reference.data)


class _Document:
    def __init__(self, document_id):
        self.id = document_id
        self.data = {}
        self.children = {}

    def collection(self, name):
        return self.children.setdefault(name, _Collection())

    def set(self, data, merge=False):
        self.data = {**self.data, **data} if merge else dict(data)

    def update(self, data):
        self.data.update(data)

    def delete(self, option=None):
        if not self.data and getattr(option, '_exists', None):
            raise NotFound('missing')
        self.data.clear()


class _Collection:
    def __init__(self):
        self.documents = {}
        self.maximum = 1000

    def document(self, document_id):
        return self.documents.setdefault(document_id, _Document(document_id))

    def where(self, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def limit(self, maximum):
        self.maximum = maximum
        return self

    def stream(self):
        rows = [document for document in self.documents.values() if document.data]
        return iter(_Snapshot(document) for document in rows[: self.maximum])


class _Client:
    def __init__(self):
        self.collections = {}

    def collection(self, name):
        return self.collections.setdefault(name, _Collection())


def test_conversation_deletion_outbox_retries_storage_failures_until_acknowledged():
    client = _Client()
    now = datetime(2026, 8, 24, tzinfo=timezone.utc)
    frame_requests.persist_conversation_frame_deletion_outbox(
        "uid-1", "conversation-1", ["permanent-a", "permanent-b"], now=now, firestore_client=client
    )
    failures = {"permanent-a"}
    deleted = []

    def delete_storage(storage_id):
        if storage_id in failures:
            raise RuntimeError("storage outage")
        deleted.append(storage_id)

    assert (
        frame_requests.cleanup_conversation_frame_deletion_outbox(
            "uid-1", delete_storage=delete_storage, now=now, firestore_client=client
        )
        == 1
    )
    assert deleted == ["permanent-b"]

    failures.clear()
    assert (
        frame_requests.cleanup_conversation_frame_deletion_outbox(
            "uid-1", delete_storage=delete_storage, now=now + timedelta(seconds=2), firestore_client=client
        )
        == 1
    )
    assert deleted == ["permanent-b", "permanent-a"]
    outbox = client.collection("users").document("uid-1").collection(frame_requests.FRAME_DELETION_OUTBOX_COLLECTION)
    assert not any(document.data for document in outbox.documents.values())


def test_duplicate_frame_ack_emits_only_one_drain(monkeypatch):
    seen = []
    monkeypatch.setattr(frame_requests, 'record_queue_rows', lambda queue, event: seen.append((queue, event)))
    client = _Client()
    frame_requests.persist_conversation_frame_deletion_outbox('u', 'c', ['s'], firestore_client=client)
    for _ in range(2):
        frame_requests.acknowledge_conversation_frame_deletion('u', 'c', 's', firestore_client=client)
    assert seen == [('frame_deletion_outbox', 'done')]


def test_conversation_delete_ack_preserves_in_flight_promotion_receipt(monkeypatch):
    receipt = MagicMock()
    snapshot = MagicMock(exists=True)
    snapshot.to_dict.return_value = {'kind': 'promotion_copy'}
    receipt.get.return_value = snapshot
    collection = MagicMock()
    collection.document.return_value = receipt
    monkeypatch.setattr(frame_requests, '_orphan_collection', lambda *_args, **_kwargs: collection)
    monkeypatch.setattr(frame_requests.firestore, 'transactional', lambda function: function)
    client = MagicMock()
    transaction = MagicMock()
    client.transaction.return_value = transaction

    frame_requests.acknowledge_conversation_frame_storage_cleanup('u', 'permanent-abc', firestore_client=client)

    receipt.get.assert_called_once_with(transaction=transaction)
    transaction.delete.assert_not_called()


def test_conversation_delete_ack_removes_ordinary_storage_receipt(monkeypatch):
    receipt = MagicMock()
    snapshot = MagicMock(exists=True)
    snapshot.to_dict.return_value = {'kind': 'conversation_delete'}
    receipt.get.return_value = snapshot
    collection = MagicMock()
    collection.document.return_value = receipt
    monkeypatch.setattr(frame_requests, '_orphan_collection', lambda *_args, **_kwargs: collection)
    monkeypatch.setattr(frame_requests.firestore, 'transactional', lambda function: function)
    client = MagicMock()
    transaction = MagicMock()
    client.transaction.return_value = transaction

    frame_requests.acknowledge_conversation_frame_storage_cleanup('u', 'permanent-abc', firestore_client=client)

    receipt.get.assert_called_once_with(transaction=transaction)
    transaction.delete.assert_called_once_with(receipt)


def test_conversation_delete_ack_preserves_legacy_promotion_receipt(monkeypatch):
    receipt = MagicMock()
    snapshot = MagicMock(exists=True)
    snapshot.to_dict.return_value = {
        'kind': 'conversation_delete',
        'request_id': 'frame-abc',
        'temporary_storage_id': 'temporary-abc',
    }
    receipt.get.return_value = snapshot
    collection = MagicMock()
    collection.document.return_value = receipt
    monkeypatch.setattr(frame_requests, '_orphan_collection', lambda *_args, **_kwargs: collection)
    monkeypatch.setattr(frame_requests.firestore, 'transactional', lambda function: function)
    client = MagicMock()
    transaction = MagicMock()
    client.transaction.return_value = transaction

    frame_requests.acknowledge_conversation_frame_storage_cleanup('u', 'permanent-abc', firestore_client=client)

    receipt.get.assert_called_once_with(transaction=transaction)
    transaction.delete.assert_not_called()


def test_conversation_frame_inventory_includes_uncommitted_promotion_destination():
    client = _Client()
    requests = client.collection('users').document('u').collection('frame_requests')
    requests.document('frame-abc').set({'state': 'uploaded', 'storage_id': 'temporary-abc'})

    assert frame_requests.list_all_frame_request_storage_ids('u', conversation_id='c', firestore_client=client) == [
        'temporary-abc',
        'permanent-abc',
    ]
    assert frame_requests.list_all_frame_request_storage_ids('u', firestore_client=client) == ['temporary-abc']


def test_delete_frame_request_metadata_keeps_row_while_promotion_receipt_is_pending(monkeypatch):
    monkeypatch.setattr(frame_requests.firestore, 'transactional', lambda function: function)
    client = MagicMock()
    transaction = MagicMock()
    client.transaction.return_value = transaction

    snapshot = MagicMock()
    snapshot.id = 'frame-abc'
    snapshot.exists = True
    snapshot.to_dict.return_value = {'state': 'uploaded', 'storage_id': 'temporary-abc'}
    snapshot.reference.get.return_value = snapshot

    query = MagicMock()
    query.where.return_value = query
    query.order_by.return_value = query
    query.limit.return_value = query
    query.stream.return_value = [snapshot]
    monkeypatch.setattr(frame_requests, '_collection', lambda *_args, **_kwargs: query)

    receipt = MagicMock()
    receipt.exists = True
    orphan_collection = MagicMock()
    orphan_collection.document.return_value.get.return_value = receipt
    monkeypatch.setattr(frame_requests, '_orphan_collection', lambda *_args, **_kwargs: orphan_collection)

    deleted = frame_requests.delete_frame_requests_for_conversation('u', 'c', firestore_client=client)

    assert deleted == 0
    transaction.delete.assert_not_called()
