"""The end of hidden speech asks real queries whether Batch, or a cap hold, still has sound that nobody was shown.

Owns the queries of database/batch_pipeline_waiting_sound.py. Who asks, and what an answer means, is tested in
tests/unit/test_hidden_speech_term_waits.py.
"""

import json
import os
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import batch_pipeline_waiting_sound as sound
from database.batch_pipeline_privacy import privacy_owner_key
from utils.encryption import encrypt
from utils.sync import cap_hold

pytestmark = pytest.mark.integration

FIRST, LAST = 100_000.0, 103_600.0
FAR = LAST + sound.AROUND_SECONDS + 1


@pytest.fixture
def batch():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    client = firestore.Client(project=f'demo-waiting-sound-{uuid4().hex[:12]}', credentials=AnonymousCredentials())

    class Batch:
        def put(self, kind, uid='u', namespace='batch_pipeline_prod', **fields):
            row = {
                'owner_key': privacy_owner_key(uid),
                'capture_at': FIRST,
                'segment_id': 's',
                'conversation_id': 'other',
            }
            client.collection(f'{namespace}_{kind}').add({**row, **fields})

        def waits(self):
            return sound.waits(client, 'u', ['recording', 'merged'], FIRST, LAST)

        def hold(self, uid='u', target='recording', **fields):
            metadata = encrypt(json.dumps({'origin': 'live', 'target_conversation_id': target}), uid)
            row = {'state': 'held', 'listed_at': FIRST, 'metadata': metadata, **fields}
            client.collection('users').document(uid).collection(cap_hold.COLLECTION).add(row)

        def held(self):
            return sound.held(client, 'u', 'recording', FIRST, LAST)

    return Batch()


@pytest.mark.parametrize('namespace', ['batch_pipeline_prod', 'batch_pipeline_dev'])
@pytest.mark.parametrize('state', sound.WAITS)
def test_a_unit_that_was_not_shown_waits(batch, namespace, state):
    assert not batch.waits()
    batch.put('jobs', namespace=namespace, state=state)
    assert batch.waits()


@pytest.mark.parametrize('state', sound.PROJECTION_OBLIGATION_STATES)
@pytest.mark.parametrize(
    'place', [{'conversation_id': 'merged', 'capture_at': FAR}, {'capture_at': LAST}, {'capture_at': None}]
)
def test_words_that_no_conversation_has_yet_wait(batch, state, place):
    batch.put('results', projection_state=state, **place)
    assert batch.waits()


@pytest.mark.parametrize('capture_at', [FIRST - sound.AROUND_SECONDS, LAST + sound.AROUND_SECONDS])
def test_a_unit_can_begin_an_hour_before_or_after(batch, capture_at):
    batch.put('jobs', state='allowance_held', capture_at=capture_at)
    assert batch.waits()


@pytest.mark.parametrize('recording', ['recording', 'merged'])
def test_a_unit_of_the_recording_waits_whatever_its_time(batch, recording):
    batch.put('jobs', state='allowance_held', capture_at=FAR, conversation_id=recording)
    assert batch.waits()


def test_nothing_else_waits(batch):
    for state in ('committed', 'dead', 'partial_retired', 'provider_superseded'):
        batch.put('jobs', state=state, conversation_id='recording')
    batch.put('jobs', state='allowance_held', capture_at=FAR)
    batch.put('jobs', state='allowance_held', capture_at=FIRST - sound.AROUND_SECONDS - 1)
    batch.put('jobs', uid='another account', state='allowance_held', conversation_id='recording')
    batch.put('jobs', state='quarantined', conversation_id='recording', **{sound.INPUT_AGE_DELETED_FIELD: 1.0})
    batch.put('results', projection_state='projected', conversation_id='recording')
    batch.put('results', projection_state='ready', capture_at=FAR)
    batch.put('results', uid='another account', projection_state='ready', conversation_id='recording')
    assert not batch.waits()


@pytest.mark.parametrize(
    'kind,fields',
    [('jobs', {'state': 'ready', sound.INPUT_AGE_DELETED_FIELD: 1.0}), ('results', {'projection_state': 'ready'})],
    ids=['units whose sound is gone', 'words of another time'],
)
def test_more_than_one_page_counts_as_waiting(batch, monkeypatch, kind, fields):
    """What is behind the page was not seen."""
    monkeypatch.setattr(sound, 'PAGE', 3)
    capture_at = FIRST if kind == 'jobs' else FAR
    for piece in range(3):
        assert not batch.waits()
        batch.put(kind, segment_id=f's{piece}', capture_at=capture_at, **fields)
    assert batch.waits()


@pytest.mark.parametrize('state', sound.HELD)
@pytest.mark.parametrize('listed_at', [FIRST - sound.AROUND_SECONDS, LAST + sound.HELD_AFTER_SECONDS])
def test_sound_that_waits_for_the_allowance_waits(batch, state, listed_at):
    """It can begin long after the last words of the recording: those ended with the allowance."""
    assert not batch.held()
    batch.hold(state=state, listed_at=listed_at)
    assert batch.held() and not batch.waits()


@pytest.mark.parametrize('metadata', [{'metadata': 'unreadable'}, {'metadata': None}, {'metadata': '[]'}])
def test_a_hold_that_cannot_be_read_counts_as_waiting(batch, metadata):
    batch.hold(**metadata)
    assert batch.held()


def test_no_other_held_sound_waits(batch):
    for state in cap_hold.UNCLAIMABLE_STATES - set(sound.HELD) | {'batch_admitted'}:
        batch.hold(state=state)
    batch.hold(target='another recording')
    batch.hold(target=None)
    batch.hold(uid='another account')
    batch.hold(listed_at=FIRST - sound.AROUND_SECONDS - 1)
    batch.hold(listed_at=LAST + sound.HELD_AFTER_SECONDS + 1)
    assert not batch.held()


def test_more_holds_than_one_page_count_as_waiting(batch, monkeypatch):
    monkeypatch.setattr(sound, 'HELD_PAGE', 3)
    for _ in range(3):
        assert not batch.held()
        batch.hold(target='another recording')
    assert batch.held()
