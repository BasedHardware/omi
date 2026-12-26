"""The builder makes no conversation from a recording its owner deleted, even while the recording's row is stored."""

from copy import deepcopy

import pytest

from database import conversations_v3 as store
from utils.conversations.v3 import Conflict, metrics, policy, service
from tests.unit.test_conversations_v3_transactions import (  # noqa: F401 -- fixtures
    AT,
    R,
    lifecycle_owner_import,
    strict,
)

CARD = R[:-1] + ('c',)
MARKER = ('users', 'synthetic', 'deleted_conversations', 'r')
RECORDING = {'recording': True, 'v3_pending': True}


def card(**fields):
    return {
        'id': 'c',
        'status': 'processing',
        'started_at': AT,
        'finished_at': AT,
        'v3_recording_ids': ['r'],
        'transcript_segments': [],
        'structured': {},
        **fields,
    }


def commit(strict, *rows, existing=None, key='builder'):
    token = store.leases.acquire('synthetic', key, firestore_client=strict)
    source = {'id': 'r', **strict.rows[R], '_v3_revision': 1}
    return store.commit_projection(
        'synthetic', token, {'r': source}, existing or {}, list(rows), [], key=key, firestore_client=strict
    )


@pytest.mark.parametrize('written_rows_only', [False, True])
@pytest.mark.parametrize('batch_reads', ['on', 'off'])
def test_a_deleted_recording_makes_no_conversation_and_leaves_the_queue(
    strict, monkeypatch, batch_reads, written_rows_only
):
    monkeypatch.setenv('CONVERSATIONS_V3_BATCH_COMMIT_READS', batch_reads)
    monkeypatch.setattr(store, 'experiment', lambda flag, uid: written_rows_only)
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER] = {'client_session_id': 's'}
    counted = metrics.SET_ASIDE.labels('source_deleted', 'set_aside')._value
    before = counted.get()
    with pytest.raises(Conflict, match='^source_changed$') as raced:
        commit(strict, card())
    assert counted.get() == before + 1
    assert str(raced.value) in service.RACES  # The next pass runs soon, for the owner's other recordings.
    assert CARD not in strict.rows
    row = strict.rows[R]
    assert row['v3_pending'] is False and row[policy.OWNER_DELETED] is True
    assert not row.get('deleted')  # What the deletion still has to erase is found as before.
    assert not policy.builder_eligible(row)
    assert store.terminal_recording(row)


def test_a_recording_that_a_merge_absorbed_is_not_a_deleted_one(strict):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER] = {'sync_merged_into': 'other'}
    commit(strict, card())
    assert CARD in strict.rows and policy.OWNER_DELETED not in strict.rows[R]


def test_a_deleted_recording_joins_no_conversation_that_is_there_already(strict):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER] = {'client_session_id': 's'}
    strict.rows[CARD] = stored = card(v3_recording_ids=['older'])
    before = deepcopy(stored)
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(strict, card(v3_recording_ids=['older', 'r']), existing={'c': {**stored, '_v3_revision': 1}})
    assert strict.rows[CARD] == before and strict.rows[R][policy.OWNER_DELETED] is True


def test_a_conversation_that_has_the_recording_already_goes_on(strict):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER] = {'client_session_id': 's'}
    strict.rows[CARD] = stored = card()
    commit(strict, card(), existing={'c': {**stored, '_v3_revision': 1}})
    assert policy.OWNER_DELETED not in strict.rows[R]


def test_late_words_of_a_deleted_recording_leave_the_queue_again(strict):
    strict.rows[R] = {**RECORDING, policy.OWNER_DELETED: True}
    commit(strict)
    assert strict.rows[R]['v3_pending'] is False
    assert store._is_discarded_or_deleted(strict.rows[R])


def test_a_marker_taken_back_before_the_recording_is_set_aside_changes_nothing(strict):
    strict.rows[R] = dict(RECORDING)
    store._set_aside_deleted(strict, 'synthetic', ['r', 'gone'])
    assert strict.rows[R] == RECORDING
