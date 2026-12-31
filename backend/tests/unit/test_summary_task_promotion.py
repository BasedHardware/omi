"""Candidate preparation and acceptance over strict transaction ordering; no network IO."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from database import _client, candidates
from database.summary_task_links import read_summary_task_row
from models.candidate import SummaryTaskReference
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.universal_memory_test_helpers import configure_universal_memory
from utils.task_intelligence import candidate_service

UID = 'summary-reader'
GENERATION = 3
CONVERSATION_PATH = ('users', UID, 'conversations', 'conversation-1')
SELECTED = {'conversation_id': 'conversation-1', 'action_item_index': 0, 'expected_description': 'Send the budget'}
DUE = datetime(2026, 10, 1, 9, tzinfo=timezone.utc)


@pytest.fixture
def harness(monkeypatch):
    db = StrictFirestore()
    db.rows[('users', UID, 'task_intelligence_control', 'state')] = {'account_generation': GENERATION}
    db.rows[CONVERSATION_PATH] = {
        'structured': {
            'title': 'Budget meeting',
            'action_items': [
                {
                    'description': 'Send the budget',
                    'capture_owner': 'user',
                    'capture_confidence': 0.9,
                    'ownership_confidence': 1.0,
                    'due_at': DUE,
                    'source_segment_ids': ['segment-1'],
                },
                {'description': 'Ask the accountant', 'capture_owner': 'other'},
            ],
        },
        'transcript_segments': b'opaque encrypted transcript remains untouched',
        'data_protection_level': 'enhanced',
    }
    monkeypatch.setattr(_client, '_firestore_client', db)
    monkeypatch.setattr(candidates, 'db', db)
    configure_universal_memory(monkeypatch, UID)
    monkeypatch.setattr(candidate_service, '_dispatch_task_integration', Mock())
    monkeypatch.setattr(candidate_service, '_sync_task_reminder', Mock())
    return db


def tasks(db):
    return [row for path, row in db.rows.items() if len(path) == 4 and path[2] == 'action_items']


def pending(db):
    return [
        row
        for path, row in db.rows.items()
        if len(path) == 4 and path[2] == 'candidates' and row['status'] == 'pending'
    ]


def prepare(uid):
    row = read_summary_task_row(uid, SummaryTaskReference(**SELECTED))
    return candidate_service.create_candidate(
        uid, row.proposal(), idempotency_key='summary-gesture', account_generation=3
    ).candidate_id


def accept(uid, candidate_id, summary=True):
    return candidate_service.accept_candidate(
        uid, candidate_id, account_generation=3, summary_item=SummaryTaskReference(**SELECTED) if summary else None
    )


def test_summary_prepares_only_then_accepts_the_extractions_semantic_candidate(harness):
    db = harness
    before = deepcopy(db.rows[CONVERSATION_PATH])
    extracted = candidates.create_candidate(
        UID,
        read_summary_task_row(UID, SummaryTaskReference(**SELECTED)).proposal(),
        idempotency_key='automatic-extraction',
        account_generation=GENERATION,
    )
    response = prepare(UID)
    assert response == extracted.candidate_id
    assert len(pending(db)) == 1
    assert tasks(db) == []
    assert db.rows[CONVERSATION_PATH] == before

    accepted = accept(UID, extracted.candidate_id)
    task_id = accepted.model_dump()['task_id']
    assert pending(db) == []
    assert len(tasks(db)) == 1
    task = tasks(db)[0]
    assert task['id'] == task_id
    assert task['conversation_id'] == 'conversation-1'
    assert task['due_at'] == DUE
    assert task['owner'] == 'user'
    assert task['provenance'][0]['transcript_segment_ids'] == ['segment-1']
    after = db.rows[CONVERSATION_PATH]
    assert after['structured']['action_items'][0]['target_task_id'] == task_id
    assert after['structured']['action_items'][1] == before['structured']['action_items'][1]
    assert after['transcript_segments'] == before['transcript_segments']

    # The Suggested card and summary are one resolution, not two task writers.
    replay = accept(UID, extracted.candidate_id, summary=False)
    assert replay.model_dump()['newly_resolved'] is False
    assert replay.model_dump()['task_id'] == task_id
    assert len(tasks(db)) == 1


def test_accepting_suggested_first_then_summary_reuses_task_and_saves_link(harness):
    db = harness
    candidate_id = prepare(UID)
    first = accept(UID, candidate_id, summary=False).model_dump()
    replay = accept(UID, candidate_id)
    assert replay.model_dump()['task_id'] == first['task_id']
    assert db.rows[CONVERSATION_PATH]['structured']['action_items'][0]['target_task_id'] == first['task_id']
    assert tasks(db)[0]['conversation_id'] == 'conversation-1'
    assert len(tasks(db)) == 1


@pytest.mark.parametrize(
    'mutation',
    ['description', 'due_at', 'capture_owner', 'deleted', 'is_locked', 'pre_pairing_quarantined', 'different_link'],
)
def test_changed_summary_rejects_before_task_or_resolution_write(harness, mutation):
    db = harness
    candidate_id = prepare(UID)
    row = db.rows[CONVERSATION_PATH]
    item = row['structured']['action_items'][0]
    if mutation in {'deleted', 'is_locked', 'pre_pairing_quarantined'}:
        row[mutation] = True
    elif mutation == 'different_link':
        item['target_task_id'] = 'another-task'
    else:
        item[mutation] = {
            'description': 'Different item',
            'due_at': DUE + timedelta(hours=1),
            'capture_owner': 'other',
        }[mutation]
    before = deepcopy(db.rows)
    with pytest.raises((candidates.CandidateNotFoundError, candidates.CandidateConflictError)) as exc:
        accept(UID, candidate_id)
    if mutation == 'pre_pairing_quarantined':
        assert isinstance(exc.value, candidates.CandidateNotFoundError)
    assert db.rows == before
    assert tasks(db) == []
