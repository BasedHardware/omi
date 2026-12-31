"""An expired Firestore transaction must not drop a conversation persist.

Firestore retires transaction ids under load. The commit then dies with
``InvalidArgument: 400 The referenced transaction has expired or is no longer
valid``, and ``@firestore.transactional`` does not retry that error. Nothing was
written, so ``run_transactional`` restarts the persist on a fresh transaction.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import InvalidArgument
from google.cloud.firestore_v1._helpers import DocumentExtractorForUpdate

from database import conversations as conversations_db

EXPIRED_MESSAGE = '400 The referenced transaction has expired or is no longer valid.'


class _FakeSnapshot:
    def __init__(self, data: Dict[str, Any] | None):
        self._data = data
        self.exists = data is not None

    def to_dict(self) -> Dict[str, Any] | None:
        return dict(self._data) if self._data is not None else None


class _FakeDocumentReference:
    def __init__(self, client: '_FakeFirestoreClient', document_id: str):
        self._client = client
        self.id = document_id

    def get(self, transaction=None) -> _FakeSnapshot:
        # Every reference reads through the shared doc_ref, so tests that patch
        # store.doc_ref.get still control reads made via document(<id>).
        if self is not self._client.doc_ref:
            return self._client.doc_ref.get(transaction=transaction)
        return _FakeSnapshot(self._client.document)

    def collection(self, collection_id: str) -> Any:
        # The conversation was not deleted: persisting reads an absent deletion marker.
        return (
            _AbsentCollection() if collection_id == 'deleted_conversations' else _FakeCollectionReference(self._client)
        )


class _FakeCollectionReference:
    def __init__(self, client: '_FakeFirestoreClient'):
        self._client = client

    def document(self, document_id: str) -> Any:
        return _FakeDocumentReference(self._client, document_id)

    def collection(self, _collection_id: str) -> '_FakeCollectionReference':
        return self


class _AbsentCollection:
    def document(self, _document_id: str) -> Any:
        return self

    def get(self, transaction=None) -> _FakeSnapshot:
        return _FakeSnapshot(None)


class _FakeTransaction:
    """Surface ``_Transactional.__call__`` drives on a real transaction."""

    _max_attempts = 5
    _read_only = False

    def __init__(self, client: '_FakeFirestoreClient', index: int):
        self._client = client
        self._id = f'txn-{index}'.encode()
        self.payload: Dict[str, Any] | None = None
        self.rolled_back = False
        self.facts = []

    def _clean_up(self) -> None:
        pass

    def _begin(self, retry_id=None) -> None:
        pass

    def _rollback(self) -> None:
        self.rolled_back = True

    def set(self, _doc_ref: Any, payload: Dict[str, Any], merge: bool = False) -> None:
        self.payload = payload

    def update(self, _doc_ref: Any, payload: Dict[str, Any]) -> None:
        # Use the real SDK's field-path parser for the atomic persist update.
        self.payload = DocumentExtractorForUpdate(payload).set_fields

    def create(self, ref, data):
        assert data['engine'] == 'python' and data['state'] in ('visible', 'silent')
        self.facts.append((ref.id, data))

    def _commit(self) -> None:
        if self._client.commit_errors:
            raise self._client.commit_errors.pop(0)
        # The in-flight ledger writes in its own transaction after the real
        # commit; keep it out of the real-transition commit assertions.
        if isinstance(self.payload, dict) and self.payload.get('schema_version') == 1 and 'owner_key' in self.payload:
            self._client.ledger_commits.append(self.payload)
            return
        self.commit_time = datetime.now(timezone.utc)
        self._client.commits.append(self.payload)


class _FakeFirestoreClient:
    def __init__(self, document: Dict[str, Any] | None, commit_errors: List[BaseException] | None = None):
        self.document = document
        self.commit_errors = list(commit_errors or [])
        self.commits: List[Dict[str, Any] | None] = []
        self.ledger_commits: List[Dict[str, Any]] = []
        self.transactions: List[_FakeTransaction] = []
        self.doc_ref = _FakeDocumentReference(self, 'doc')

    def collection(self, _collection_id: str) -> Any:
        if _collection_id == 'account_deletions':
            # No wipe is in progress: the ledger's account fence reads an absent marker.
            return _AbsentCollection()
        return _FakeCollectionReference(self)

    def transaction(self) -> _FakeTransaction:
        transaction = _FakeTransaction(self, len(self.transactions))
        self.transactions.append(transaction)
        return transaction


def test_expired_transaction_retries_and_persist_processing_result_lands(monkeypatch: pytest.MonkeyPatch):
    client = _FakeFirestoreClient(
        {'status': 'processing', 'data_protection_level': 'standard'},
        [InvalidArgument(EXPIRED_MESSAGE)],
    )
    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(conversations_db, 'invalidate_people_stats_cache', lambda _uid: None)

    persisted = conversations_db.persist_processing_result_with_lifecycle(
        'uid-1',
        {
            'id': 'conversation-1',
            'status': 'completed',
            'data_protection_level': 'standard',
            'structured': {'title': 'Recovered'},
        },
    )

    assert persisted is True
    assert len(client.transactions) == 2, 'the retry must use a fresh transaction, not the retired id'
    assert client.transactions[0].rolled_back is True
    assert len(client.commits) == 1
    written = client.commits[0]
    assert written is not None
    assert written['id'] == 'conversation-1'
    assert written['status'] == 'completed'
    assert written['structured']['title'] == 'Recovered'


@pytest.mark.parametrize('fails', [False, True])
def test_delivery_counter_only_after_committed_result_not_transaction_attempts(monkeypatch, fails):
    client = _FakeFirestoreClient(
        {'status': 'processing', 'data_protection_level': 'standard'},
        [RuntimeError('aborted')] if fails else [InvalidArgument(EXPIRED_MESSAGE)],
    )
    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(conversations_db, 'invalidate_people_stats_cache', lambda _uid: None)
    callback = Mock(return_value=True)
    delivery = conversations_db.summary_delivery
    monkeypatch.setattr(delivery.go_session, 'record_summary_delivery', callback)
    monkeypatch.setattr(delivery.batch_rollout, 'SUMMARY_COHORT', Mock(get=Mock(return_value='sid')))
    calls = []
    monkeypatch.setattr(conversations_db.summary_delivery, 'record_delivery', lambda *args: calls.append(args))
    payload = dict(
        id='synthetic',
        status='completed',
        data_protection_level='standard',
        summary_output_present=True,
        structured={'title': 'Recovered', 'overview': 'Summary'},
    )
    if fails:
        with pytest.raises(RuntimeError, match='aborted'):
            conversations_db.persist_processing_result_with_lifecycle('synthetic', payload)
        assert not calls and not client.commits
        callback.assert_not_called()
    else:
        assert conversations_db.persist_processing_result_with_lifecycle('synthetic', payload)
        # One expired real transaction, one retry, and one ledger transaction
        # that writes noted and done together.
        assert len(client.transactions) == 3 and len(client.commits) == 1
        assert calls == [('summary', 'delivered')]
        callback.assert_called_once_with('synthetic', 'sid', 'synthetic', client.transactions[1].commit_time)
