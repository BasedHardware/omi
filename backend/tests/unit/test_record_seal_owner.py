"""The sealer of a new recording is chosen once, and a marked recording always reaches it."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from config import record_seal_owner as owner
from database import conversations as conversations_db
from database import record_audio, recording_facts
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_conversation_revision_contract import _ConversationRef, _existing_write, _Firestore, _Snapshot
from utils.batch_pipeline.record_seal_repair import seal_refusal
from utils.conversations import lifecycle

CASES = Path(__file__).resolve().parents[3] / 'backend-go/internal/adapters/listenbatch/testdata/seal_owner.json'
with open(CASES, encoding='utf-8') as cases:
    SHARED = json.load(cases)
PATH = ('users', 'owner', 'conversations', 'record')
ENV = ('GO_RECORD_SEAL_OWNER_ENABLED', 'GO_RECORD_SEAL_OWNER_PERCENT', 'GO_RECORD_SEAL', 'GO_RECORDING_SHADOW')


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    for key in ENV:
        monkeypatch.delenv(key, raising=False)

    def choose(**values):
        for key, value in values.items():
            monkeypatch.setenv(key, value)

    return choose


def turn_on(settings, percent='100'):
    settings(GO_RECORD_SEAL_OWNER_ENABLED='true', GO_RECORD_SEAL_OWNER_PERCENT=percent)


def capture(**changes):
    return {
        'id': 'record',
        'status': 'in_progress',
        'source': 'desktop',
        'language': 'en',
        'private_cloud_sync_enabled': True,
        'uses_custom_stt': False,
        'data_protection_level': 'standard',
        'started_at': datetime.fromtimestamp(100, timezone.utc),
        'finished_at': datetime.fromtimestamp(100, timezone.utc),
        'transcript_segments': [],
        **changes,
    }


@pytest.fixture
def create(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'true')
    stored = []
    monkeypatch.setattr(
        conversations_db,
        'create_conversation_if_absent_with_lifecycle',
        lambda uid, row: stored.append(dict(row)) or True,
    )

    def run(uid='synthetic', **changes):
        lifecycle.create_in_progress_conversation(uid, capture(**changes), idempotent=True)
        return stored[-1]

    return run


@pytest.mark.parametrize('case', SHARED['settings'], ids=lambda case: json.dumps(case['env']))
def test_settings_match_go(settings, case):
    settings(**case['env'])
    assert owner.percent() == case['percent']


def test_owners_match_go(settings):
    assert SHARED['salt'] == owner.COHORT_SALT
    for case in SHARED['owners']:
        assert owner.cohort_bucket(case['uid'], owner.COHORT_SALT) == case['bucket']
        for percent in (0, 1, 10, 50, 100):
            turn_on(settings, str(percent))
            assert owner.selected(case['uid']) == (case['bucket'] < percent)
    turn_on(settings)
    assert not owner.selected('')


def test_creation_marks_only_selected_owners(settings, create):
    inside = next(c['uid'] for c in SHARED['owners'] if c['bucket'] < 10)
    outside = next(c['uid'] for c in SHARED['owners'] if c['bucket'] >= 10)
    assert create(inside)['record_lane_owner'] == 'batch_live_v1'
    assert owner.FIELD not in create(inside)
    settings(GO_RECORD_SEAL_OWNER_PERCENT='100')
    assert owner.FIELD not in create(inside)
    turn_on(settings, '0')
    assert owner.FIELD not in create(inside)
    turn_on(settings, '10')
    assert create(inside)[owner.FIELD] == 'go'
    assert owner.FIELD not in create(outside)
    turn_on(settings)
    assert create(outside)[owner.FIELD] == 'go'


def test_enhanced_protection_is_sealable_by_go(settings, create, monkeypatch):
    # decideDue refuses only the 'private' level.
    turn_on(settings)
    monkeypatch.setattr('database.users.get_data_protection_level', lambda uid: 'enhanced')
    assert create(data_protection_level='enhanced')[owner.FIELD] == 'go'


@pytest.mark.parametrize(
    'change',
    [
        {'uses_custom_stt': True},
        {'private_cloud_sync_enabled': False},
        {'private_cloud_sync_enabled': None},
        {'record_lane_owner': None},
        {'record_lane_owner': 'batch_sync_v1'},
        {'status': 'processing'},
        {'data_protection_level': 'private'},
        {'retained_without_transcription_at': 1},
        *(
            {key: True}
            for key in (
                'deleted',
                'is_deleted',
                'discarded',
                'is_locked',
                'sync_merged_into',
                'deleted_spans',
                'record_audio_partial',
                'record_upload_failed',
            )
        ),
    ],
    ids=str,
)
def test_recordings_go_refuses_stay_with_python(change):
    row = capture(record_lane_owner='batch_live_v1')
    assert owner.sealable(row)
    assert not owner.sealable({**row, **change})


@pytest.mark.parametrize('change', [{'uses_custom_stt': True}, {'private_cloud_sync_enabled': False}], ids=str)
def test_ineligible_creation_is_unmarked(settings, create, change):
    turn_on(settings)
    assert owner.FIELD not in create(**change)


def test_an_existing_lane_is_not_marked(settings, create):
    turn_on(settings)
    assert owner.FIELD not in create(record_lane_owner='batch_live_v1')


@pytest.mark.parametrize('stored', [None, 'python', 'go'])
def test_a_later_write_never_changes_the_sealer(monkeypatch, stored):
    row = {'id': 'record', 'data_protection_level': 'standard', **({owner.FIELD: stored} if stored else {})}
    ref = _ConversationRef(_Snapshot(row))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    conversations_db.upsert_conversation_with_lifecycle(
        'user-1', {'id': 'record', 'transcript_segments': [], 'data_protection_level': 'standard', owner.FIELD: 'go'}
    )
    assert owner.FIELD not in _existing_write(ref)


@pytest.mark.parametrize(
    'writer', ['upsert_conversation_with_lifecycle', 'create_conversation_if_absent_with_lifecycle']
)
@pytest.mark.parametrize('marked', [True, False])
def test_creation_queues_the_seal_go_owes(monkeypatch, writer, marked):
    ref = _ConversationRef(_Snapshot(None, exists=False))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    emitted = []
    monkeypatch.setattr(recording_facts, 'emit', lambda tx, ref, state, **kw: emitted.append((state, kw)))
    row = {'id': 'record', 'transcript_segments': [], 'data_protection_level': 'standard'}
    getattr(conversations_db, writer)('user-1', {**row, **({owner.FIELD: 'go'} if marked else {})})
    assert emitted == ([('open', {'engine': 'go'})] if marked else [])


def facts(client):
    return [(row['state'], row['engine']) for key, row in client.rows.items() if key[2:3] == ('recording_facts',)]


def test_python_producer_leaves_the_seal_to_go_and_late_audio_queues_it_again(monkeypatch):
    client = StrictFirestore({PATH: capture(record_lane_owner='batch_live_v1', record_seal_engine='go')})
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    pending = lambda value: record_audio.set_record_upload_pending(
        'owner', 'record', 'socket', value, firestore_client=client
    )
    assert pending(True) and pending(False)
    assert facts(client) == [('open', 'go')]
    assert record_audio.seal_record_audio('owner', 'record', firestore_client=client) == 'not_batch_owner'
    assert client.rows[PATH]['record_audio_closed'] is False
    client.rows[PATH]['record_audio_closed'] = True  # workerd sealed it
    assert pending(True)
    assert facts(client) == [('open', 'go')] * 2


def test_python_words_do_not_retire_an_open_go_seal():
    row = {
        owner.FIELD: 'go',
        'status': 'in_progress',
        'transcript_segments': [{'text': 'synthetic'}],
        'record_audio_closed': False,
    }
    for closed, want in ((False, 0), (True, 2)):
        client = StrictFirestore()
        tx, ref = client.transaction(), client.document('users/owner/conversations/record')
        row['record_audio_closed'] = closed
        recording_facts.project(tx, ref, row, 'builder', 1, 450)
        recording_facts.summary(tx, ref.parent.parent, ref.id, ('done',), row)
        assert len(tx.creates) == want
    # The words were held back while open, so the first write after the seal reports them.
    recording_facts.project(tx, ref, row, 'builder', 1, 450, previous={**row, 'record_audio_closed': False})
    assert len(tx.creates) == 3
    recording_facts.project(tx, ref, row, 'builder', 1, 450, previous=dict(row))
    assert len(tx.creates) == 3


def test_failed_upload_keeps_its_python_repair():
    row = capture(status='completed', record_lane_owner='batch_live_v1', record_seal_engine='go')
    job = {'state': 'record_pending', 'record_content_id': 'content'}
    assert seal_refusal(job, row) == 'go_owned'
    failed = {**row, 'record_upload_failed': True}
    assert seal_refusal(job, failed) == 'upload_failed'
    assert seal_refusal(job, failed, repair_upload_failed=True) is None
