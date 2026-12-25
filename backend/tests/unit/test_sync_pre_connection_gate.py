"""Sound an Omi recorded before its owner had an account is stored, never transcribed."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from config.recorded_time_tolerances import CLOCK_SKEW_SECONDS
from models.conversation_enums import ConversationSource
from routers import sync as router
from tests.unit.test_batch_pipeline_audio import pcm
from tests.unit.test_sync_capture_time_skew import client, _default_skew
from tests.unit.test_sync_future_recovery_admission import admission, ordinary_intake_for_synthetic_audio
from tests.unit.test_sync_receipt_clock_anchor import anchors, RECEIVED
from utils.sync import pre_connection_gate as gate

CREATED = int(RECEIVED) - 600
BEFORE = CREATED - 3600


@pytest.fixture
def owner(admission, monkeypatch):
    """The upload route, an account created at CREATED, and its archive."""
    http, _, _, staged = admission
    state = {
        'created': lambda: float(CREATED),
        'cloud': True,
        'stored': {},
        'staged': staged,
    }
    monkeypatch.setattr(gate.sync_capture_clock, 'account_created_at', lambda uid: state['created']())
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


def test_sound_from_before_the_account_is_stored_and_not_transcribed(owner, tmp_path):
    http, state = owner
    paths = [recording(tmp_path, BEFORE), recording(tmp_path, BEFORE + 60)]
    originals = {f'raw-sync/synthetic-uid/{p.name}': p.read_bytes() for p in paths}
    for _ in range(2):  # A lost answer makes the phone send it again.
        response = send(http, *paths)
        assert response.status_code == 200, response.text
        assert response.json()['new_memories'] == [] and 'job_id' not in response.json()
    assert {key: raw for key, (raw, _) in state['stored'].items()} == originals
    assert {details['reason'] for _, details in state['stored'].values()} == {'before_account_created'}
    assert not state['staged']


@pytest.mark.parametrize(
    'case',
    [
        'after',
        'clocks disagree',
        'dated',
        'one dated file',
        'unknown account age',
        'no cloud storage',
        'another device',
    ],
)
def test_anything_that_may_be_the_owners_is_transcribed(owner, tmp_path, case):
    http, state = owner
    paths = [recording(tmp_path, BEFORE)]
    if case == 'after':
        paths = [recording(tmp_path, CREATED + 1)]
    elif case == 'clocks disagree':
        paths = [recording(tmp_path, CREATED - CLOCK_SKEW_SECONDS)]
    elif case == 'dated':
        paths = [recording(tmp_path, BEFORE, run='')]
    elif case == 'one dated file':
        paths.append(recording(tmp_path, BEFORE + 60, run=''))
    elif case == 'unknown account age':
        state['created'] = Mock(side_effect=ValueError('account creation time unavailable'))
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


def test_the_custody_wrapper_does_not_ask_for_the_file_again(owner, tmp_path, monkeypatch):
    """The wrapper turns a 200 without a durable append into a 503, which the phone would retry forever."""
    http, state = owner
    lease, finished = router.custody_lease, Mock()
    monkeypatch.setattr(lease.lease, 'token_lease_mode', lambda: 'on')
    monkeypatch.setattr(lease.lease, 'token_lease_serving', lambda uid: True)
    monkeypatch.setattr(lease.record_custody_append, 'resolve_target', lambda *a: 'conversation')
    monkeypatch.setattr(lease.record_custody_append, 'begin', lambda *a: True)
    monkeypatch.setattr(lease.record_custody_append, 'finish', finished)
    path = recording(tmp_path, BEFORE)
    response = http.post(
        '/v2/sync-local-files',
        params={'recording_session_id': 'session'},
        files=[('files', (path.name, path.read_bytes(), 'application/octet-stream'))],
    )
    assert response.status_code == 200, response.text
    assert state['stored'] and finished.call_args.kwargs['accepted'] is False
