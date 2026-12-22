"""PL-1231: requeue a retained Record refusal once without replacing its evidence."""

import json
from pathlib import Path

import pytest

from database.batch_pipeline_record_dead_letter import requeue_record
from testing.store_fixtures import store_backend  # noqa: F401

pytestmark = pytest.mark.integration
FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures' / 'record_admission_redrive.json'


def test_pl1231_record_admission_redrive_preserves_repair_evidence(store_backend):  # noqa: F811
    case = json.loads(FIXTURE.read_text())
    owner = store_backend.seed_user('redrive-owner')
    conversation = 'retained-conversation'
    segment = 'retained-record'
    store_backend.customer.add_conversation(owner, conversation)
    store = store_backend.store
    store.run(
        lambda tx: tx.put(
            'jobs',
            segment,
            {**case['record'], 'owner_id': owner, 'conversation_id': conversation, 'segment_id': segment},
        )
    )

    before = store.run(lambda tx: tx.get('jobs', segment))
    due = case['redrive_at']
    assert requeue_record(store, segment, due)
    queued = {
        **before,
        'state': 'record_pending',
        'available_at': due,
        'merge_pending': False,
        'dead_letter_reason': None,
        'record_dead_letter_at': None,
        'record_dead_letter_deadline_at': None,
    }
    assert store.run(lambda tx: tx.get('jobs', segment)) == queued
    assert not requeue_record(store, segment, due + 60)
    assert store.run(lambda tx: tx.get('jobs', segment)) == queued
