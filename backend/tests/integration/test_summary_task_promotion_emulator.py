"""Real Firestore prepare/accept concurrency and retry tests; loopback only."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import os
from unittest.mock import Mock
from urllib.parse import urlparse
from uuid import uuid4

from google.api_core.exceptions import Aborted
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.transaction import Transaction
import pytest

from database import _client, candidates
from database.summary_task_links import read_summary_task_row
from models.candidate import SummaryTaskReference
from testing.hermetic_network import block_local_redis, block_outbound_network
from utils.task_intelligence import candidate_service

SELECTED = {'conversation_id': 'conversation-1', 'action_item_index': 0, 'expected_description': 'Send budget'}


@pytest.fixture
def harness(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if urlparse(f'//{host}').hostname not in {'localhost', '127.0.0.1', '::1'}:
        pytest.fail('A loopback Firestore emulator is required')
    db = firestore.Client(project='demo-summary-tasks', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', db)
    monkeypatch.setenv('MEMORY_ENABLED', 'on')
    uid = uuid4().hex
    user = db.collection('users').document(uid)
    user.collection('task_intelligence_control').document('state').set({'account_generation': 3})
    user.collection('conversations').document('conversation-1').set(
        {
            'structured': {
                'title': 'Budget',
                'action_items': [
                    {
                        'description': 'Send budget',
                        'capture_owner': 'user',
                        'capture_confidence': 0.9,
                        'ownership_confidence': 1.0,
                        'source_segment_ids': ['segment-1'],
                        'due_at': datetime(2026, 10, 1, 9, tzinfo=timezone.utc),
                    }
                ],
            },
            'transcript_segments': b'opaque transcript',
        }
    )
    for name in ('_dispatch_task_integration', '_sync_task_reminder'):
        monkeypatch.setattr(candidate_service, name, Mock())
    with block_outbound_network(), block_local_redis():
        yield user
    db.close()


def prepare(uid):
    row = read_summary_task_row(uid, SummaryTaskReference(**SELECTED))
    return candidate_service.create_candidate(
        uid, row.proposal(), idempotency_key='summary-gesture', account_generation=3
    ).candidate_id


def accept(uid, candidate_id, summary=True):
    return candidate_service.accept_candidate(
        uid, candidate_id, account_generation=3, summary_item=SummaryTaskReference(**SELECTED) if summary else None
    )


def state(user):
    return {collection.id: {doc.id: doc.to_dict() for doc in collection.stream()} for collection in user.collections()}


def test_concurrent_summary_and_suggested_accept_commit_one_linked_task(harness):
    user = harness
    with ThreadPoolExecutor(max_workers=2) as pool:
        prepared = list(pool.map(lambda _: prepare(user.id), range(2)))
    assert prepared[0] == prepared[1]
    assert list(user.collection('action_items').stream()) == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda summary: accept(user.id, prepared[0], summary), [True, False]))
    receipts = [response.model_dump() for response in responses]
    assert sum(receipt['newly_resolved'] for receipt in receipts) == 1
    assert receipts[0]['task_id'] == receipts[1]['task_id']
    saved = state(user)
    assert len(saved['action_items']) == 1
    task = saved['action_items'][receipts[0]['task_id']]
    assert task['conversation_id'] == 'conversation-1'
    assert task['provenance'][0]['transcript_segment_ids'] == ['segment-1']
    assert saved['conversations']['conversation-1']['structured']['action_items'][0]['target_task_id'] == task['id']
    assert saved['candidates'][prepared[0]]['status'] == 'accepted'
    replay = accept(user.id, prepared[0])
    assert replay.newly_resolved is False
    assert state(user) == saved


@pytest.mark.parametrize('mutation', ['description', 'due_at', 'account_generation'])
def test_transaction_retry_rereads_summary_and_generation_before_any_commit(harness, monkeypatch, mutation):
    user = harness
    candidate_id = prepare(user.id)
    original_commit = Transaction._commit
    commits = []
    expected = []

    def abort_once(transaction):
        commits.append(transaction)
        if len(commits) == 1:
            transaction._rollback()
            if mutation == 'account_generation':
                user.collection('task_intelligence_control').document('state').update({'account_generation': 4})
            else:
                ref = user.collection('conversations').document('conversation-1')
                structured = deepcopy(ref.get().to_dict()['structured'])
                structured['action_items'][0][mutation] = (
                    'Changed after transaction read'
                    if mutation == 'description'
                    else datetime(2026, 10, 2, 9, tzinfo=timezone.utc)
                )
                ref.update({'structured': structured})
            expected.append(state(user))
            raise Aborted('synthetic abort after summary edit')
        return original_commit(transaction)

    monkeypatch.setattr(Transaction, '_commit', abort_once)
    with pytest.raises((candidates.CandidateConflictError, candidates.CandidateGenerationMismatchError)):
        accept(user.id, candidate_id)
    assert len(commits) == 1
    assert state(user) == expected[0]
    assert list(user.collection('action_items').stream()) == []
