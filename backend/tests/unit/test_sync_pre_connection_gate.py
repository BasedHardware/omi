"""Sound an Omi recorded before its first connection is stored, never transcribed."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from database import device_pairing_state
from models.conversation_enums import ConversationSource
from routers import sync as router
from tests.unit.test_batch_pipeline_audio import pcm
from tests.unit.test_pre_pairing_untrusted_quarantine import _FakeFirestore
from tests.unit.test_sync_capture_time_skew import client, _default_skew
from tests.unit.test_sync_future_recovery_admission import admission, ordinary_intake_for_synthetic_audio
from tests.unit.test_sync_receipt_clock_anchor import anchors, RECEIVED
from utils.sync import pre_connection_gate as gate

FIRST_USE = int(RECEIVED) - 600
BEFORE = FIRST_USE - 3600


@pytest.fixture
def owner(admission, monkeypatch):
    """The upload route, an account that first used an Omi at FIRST_USE, and its archive."""
    http, _, _, staged = admission
    state = {
        'first_use': datetime.fromtimestamp(FIRST_USE, timezone.utc),
        'cloud': True,
        'stored': {},
        'staged': staged,
    }
    monkeypatch.setattr(gate.device_pairing_state, 'read_first_omi_use', lambda uid: state['first_use'])
    monkeypatch.setattr(gate.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: state['cloud'])

    def archive(uid, raw, prefix, name, details):
        state['stored'][f'{prefix}/{uid}/{name}'] = (raw, details)

    monkeypatch.setattr(gate, 'archive_capture_bytes', archive)
    return http, state


def recording(tmp_path, stamp, *, run='abc', device='omi'):
    name = f'audio_{device}_pcm16_16000_1_fs320_{f"clke{run}_" if run else ""}{stamp}.bin'
    return Path(pcm(tmp_path, stamp, 16000)).rename(tmp_path / name)


def send(http, *paths):
    files = [('files', (p.name, p.read_bytes(), 'application/octet-stream')) for p in paths]
    return http.post('/v2/sync-local-files', files=files)


def test_sound_from_before_the_first_use_is_stored_and_not_transcribed(owner, tmp_path):
    http, state = owner
    paths = [recording(tmp_path, BEFORE), recording(tmp_path, BEFORE + 60)]
    originals = {f'raw-sync/synthetic-uid/{p.name}': p.read_bytes() for p in paths}
    for _ in range(2):  # A lost answer makes the phone send it again.
        response = send(http, *paths)
        assert response.status_code == 200, response.text
        assert response.json()['new_memories'] == [] and 'job_id' not in response.json()
    assert {key: raw for key, (raw, _) in state['stored'].items()} == originals
    assert {details['reason'] for _, details in state['stored'].values()} == {'before_first_connection'}
    assert not state['staged']


@pytest.mark.parametrize(
    'case',
    ['after', 'within the margin', 'dated', 'one dated file', 'never connected', 'no cloud storage', 'another device'],
)
def test_anything_that_may_be_the_owners_is_transcribed(owner, tmp_path, case):
    http, state = owner
    paths = [recording(tmp_path, BEFORE)]
    if case == 'after':
        paths = [recording(tmp_path, FIRST_USE + 1)]
    elif case == 'within the margin':
        paths = [recording(tmp_path, FIRST_USE - gate.MARGIN_SECONDS)]
    elif case == 'dated':
        paths = [recording(tmp_path, BEFORE, run='')]
    elif case == 'one dated file':
        paths.append(recording(tmp_path, BEFORE + 60, run=''))
    elif case == 'never connected':
        state['first_use'] = None
    elif case == 'no cloud storage':
        state['cloud'] = False
    else:
        paths = [recording(tmp_path, BEFORE, device='limitless')]
    response = send(http, *paths)
    assert response.status_code == 202, response.text
    assert not state['stored'] and len(state['staged']) == len(paths)


def test_the_phone_retries_when_the_original_cannot_be_stored(owner, tmp_path, monkeypatch):
    http, state = owner

    def fail(*_):
        raise OSError('synthetic storage failure')

    monkeypatch.setattr(gate, 'archive_capture_bytes', fail)
    response = send(http, recording(tmp_path, BEFORE))
    assert response.status_code == 503 and response.headers['Retry-After']
    assert not state['staged']


def test_the_clock_clamp_switch_does_not_matter(owner, tmp_path, monkeypatch):
    http, state = owner
    monkeypatch.setenv('SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', 'false')
    assert send(http, recording(tmp_path, BEFORE)).status_code == 200
    assert state['stored'] and not state['staged']


def test_an_ordinary_upload_reads_nothing_more():
    assert not gate.may_predate_connection(['audio_omi_opus_16000_1_fs320_1798000000.bin'], ConversationSource.omi)
    assert not gate.may_predate_connection([], ConversationSource.omi)
    assert not gate.may_predate_connection(
        ['audio_omi_opus_16000_1_fs320_clkea_1600000000.bin'], ConversationSource.omi
    )


NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
MIC = {'source': 'phone', 'created_at': NOW - timedelta(days=9)}


def ask(user, conversations):
    db = _FakeFirestore(users={'owner-synth': user}, conversations=conversations)
    answer = device_pairing_state.get_or_update_device_pairing_state(
        'owner-synth', 'serial', now=NOW, firestore_client=db
    )
    return answer, device_pairing_state.read_first_omi_use('owner-synth', firestore_client=db)


@pytest.mark.parametrize(
    'conversations,expected',
    [
        ({}, NOW),
        ({'mic': MIC}, NOW),
        ({'mic': MIC, 'omi': {'source': 'omi', 'created_at': NOW - timedelta(hours=2)}}, NOW - timedelta(hours=2)),
        ({'old': {'created_at': NOW - timedelta(days=60)}}, NOW - timedelta(days=60)),
        ({'mic': MIC, 'guess': {**MIC, 'source': 'omi', 'capture_time_trust': 'untrusted'}}, NOW),
        ({f'mic{i}': MIC for i in range(20)}, None),
    ],
    ids=['no conversations', 'phone microphone', 'live Omi already', 'no source', 'estimated time', 'cannot tell'],
)
def test_the_first_question_about_an_omi_records_its_first_use(conversations, expected):
    answer, first_use = ask({'created_at': NOW - timedelta(days=90)}, conversations)
    assert first_use == expected
    assert answer['first_pairing_seen_at'] == (NOW.isoformat() if not conversations else None)
    assert answer['is_first_time_buyer'] is (not conversations)


def test_first_use_never_moves_and_a_known_omi_records_none():
    earlier = NOW - timedelta(days=3)
    assert ask({'first_omi_use_at': earlier}, {'mic': MIC})[1] == earlier
    assert ask({'first_device_paired_at': earlier}, {'mic': MIC})[1] is None
