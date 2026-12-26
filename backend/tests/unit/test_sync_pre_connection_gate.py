"""Sound an Omi recorded before its owner had an account is stored, never transcribed."""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.deleted_time import DeletedSpan
from config.recorded_time_tolerances import CLOCK_SKEW_SECONDS
from database.deleted_time import AccountTimes
from routers import sync as router
from tests.unit.test_batch_pipeline_audio import pcm
from tests.unit.test_sync_capture_time_skew import client, _default_skew
from tests.unit.test_sync_future_recovery_admission import admission, ordinary_intake_for_synthetic_audio
from tests.unit.test_sync_receipt_clock_anchor import anchors, RECEIVED
from utils.other import storage
from utils.sync import deleted_time_door, pre_connection_gate as gate

CREATED = int(RECEIVED) - 600
BEFORE = CREATED - 3600


@pytest.fixture
def owner(admission, monkeypatch):
    """The upload route, an account created at CREATED, and its archive."""
    http, _, _, staged = admission
    state = {
        'created': lambda: float(CREATED),
        'cloud': True,
        'conversation': lambda: None,
        'storage': lambda: None,
        'stored': [],
        'staged': staged,
    }
    monkeypatch.setattr(gate.sync_capture_clock, 'account_created_at', lambda uid: state['created']())
    monkeypatch.setattr(gate.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: state['cloud'])

    def archive(uid, raw, prefix, name, details):
        state['storage']()
        state['stored'].append((f'{prefix}/{uid}/{name}', raw, details))

    monkeypatch.setattr(gate, 'archive_capture_bytes', archive)
    monkeypatch.setattr(gate, 'recovery_source_conversation', lambda *a: state['conversation']())
    return http, state


def recording(tmp_path, stamp, *, run='abc', device='omi'):
    name = f'audio_{device}_pcm16_16000_1_fs320_{f"clke{run}_" if run else ""}{stamp}.bin'
    return Path(pcm(tmp_path, stamp, 16000)).rename(tmp_path / name)


def send(http, *paths, **params):
    files = [('files', (p.name, p.read_bytes(), 'application/octet-stream')) for p in paths]
    return http.post('/v2/sync-local-files', files=files, params=params)


@pytest.mark.parametrize('clamp', ['true', 'false'])
def test_sound_from_before_the_account_is_stored_and_not_transcribed(owner, tmp_path, monkeypatch, clamp):
    """Services run with this switch in both positions."""
    monkeypatch.setenv('SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', clamp)
    http, state = owner
    paths = [recording(tmp_path, BEFORE), recording(tmp_path, BEFORE + 60)]
    originals = [(f'raw-sync/synthetic-uid/{p.name}', p.read_bytes()) for p in paths]
    for attempt in (1, 2):  # A lost answer makes the phone send it again, to the same names.
        response = send(http, *paths)
        assert response.status_code == 200, response.text
        assert response.json()['new_memories'] == [] and 'job_id' not in response.json()
        assert [(key, raw) for key, raw, _ in state['stored']] == originals * attempt
    assert {details['reason'] for _, _, details in state['stored']} == {'before_account_created'}
    assert not state['staged']


@pytest.mark.parametrize(
    'switch,read,status',
    [
        ('on', Mock(return_value=AccountTimes((DeletedSpan(None, CREATED + 100.0, CREATED + 100.0),))), 409),
        ('on', Mock(side_effect=TimeoutError()), 503),
        ('on', Mock(return_value=AccountTimes()), 200),
        ('off', Mock(side_effect=AssertionError('the time was read')), 200),
    ],
    ids=['deleted', 'unread', 'nothing_deleted', 'off'],
)
def test_a_deleted_time_is_asked_for_before_a_file_counts_as_delivered(
    owner, tmp_path, monkeypatch, switch, read, status
):
    """A 200 lets the phone drop its file. So nothing is archived or acknowledged for an owner who deleted that time."""
    http, state = owner
    monkeypatch.setenv('DELETED_TIME_ENABLED', switch)
    monkeypatch.setattr(deleted_time_door, 'scoped_times', read)
    response = send(http, recording(tmp_path, BEFORE), recording(tmp_path, BEFORE + 60))
    assert response.status_code == status, response.text
    assert len(state['stored']) == (2 if status == 200 else 0) and not state['staged']


def test_no_limit_is_read_for_it(owner, tmp_path, monkeypatch):
    """It must not wait for minutes, use them, or be told to stay on the phone."""
    http, _ = owner
    limits = Mock(side_effect=AssertionError('a limit was read'))
    for name in ('classify_sync_lane', 'get_hard_restriction_status', 'is_daily_audio_ceiling_exceeded'):
        monkeypatch.setattr(router, name, limits)
    assert send(http, recording(tmp_path, BEFORE)).status_code == 200


def test_deleting_the_conversation_reaches_its_originals(owner, tmp_path):
    http, state = owner
    assert send(http, recording(tmp_path, BEFORE), conversation_id='named').status_code == 200
    assert [details['conversation_id'] for _, _, details in state['stored']] == ['named']


def test_an_original_written_while_its_conversation_is_deleted_is_erased(owner, tmp_path, monkeypatch):
    http, state = owner
    blob = Mock(generation=7, metadata=None)
    monkeypatch.setattr(gate, 'archive_capture_bytes', storage.archive_capture_bytes)
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: SimpleNamespace(blob=lambda path: blob))
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: 'standard')
    monkeypatch.setattr(storage, 'owner_storage_write_gate', lambda *a: nullcontext())
    monkeypatch.setattr(storage, 'invalidate_pack_index', lambda *a: None)
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', Mock(side_effect=[False, True]))
    assert send(http, recording(tmp_path, BEFORE), conversation_id='named').status_code == 503
    blob.upload_from_string.assert_called_once()
    assert blob.delete.call_args.kwargs['if_generation_match'] == 7


def test_nothing_is_stored_for_a_deleted_conversation(owner, tmp_path):
    http, state = owner
    state['conversation'] = Mock(side_effect=gate.BatchPrivacyBlocked('synthetic'))
    assert send(http, recording(tmp_path, BEFORE), conversation_id='gone').status_code == 202
    assert not state['stored'] and state['staged']


@pytest.mark.parametrize(
    'case',
    [
        'after',
        'clocks disagree',
        'counted on from an older date',
        'one older file',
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
    elif case == 'counted on from an older date':
        paths = [recording(tmp_path, CREATED - gate.WINDOW_SECONDS - 1)]
    elif case == 'one older file':
        paths.append(recording(tmp_path, CREATED - gate.WINDOW_SECONDS - 1))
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


def test_the_phone_retries_when_the_original_cannot_be_stored(owner, tmp_path):
    http, state = owner
    state['storage'] = Mock(side_effect=OSError('synthetic storage failure'))
    response = send(http, recording(tmp_path, BEFORE))
    assert response.status_code == 503 and response.headers['Retry-After']
    assert not state['staged']


@pytest.mark.parametrize(
    'names',
    [
        [],
        ['audio_omi_opus_16000_1_fs320_1798000000.bin'],
        ['audio_omi_opus_16000_1_fs320_clkea_1600000000.bin'],
        ['audio_omi_opus_16000_1_fs320_clkea_1798000000.wav'],
        ['../audio_omi_opus_16000_1_fs320_clkea_1798000000.bin'],
        ['audio_omi_opus_16000_1_fs320_clkea_1798000000.bin'] * 2,
    ],
)
def test_other_names_are_left_to_the_ordinary_upload(names):
    assert gate.estimated_starts(names) == []


def test_no_custody_is_opened_that_would_ask_for_the_file_again(owner, tmp_path, monkeypatch):
    """The custody wrapper turns a 200 without a durable append into a 503, which the phone would retry forever."""
    http, state = owner
    lease, begin = router.custody_lease, Mock(return_value=True)
    monkeypatch.setattr(lease.lease, 'token_lease_mode', lambda: 'on')
    monkeypatch.setattr(lease.lease, 'token_lease_serving', lambda uid: True)
    monkeypatch.setattr(lease.record_custody_append, 'resolve_target', lambda *a: 'conversation')
    monkeypatch.setattr(lease.record_custody_append, 'begin', begin)
    assert send(http, recording(tmp_path, BEFORE), recording_session_id='session').status_code == 200
    assert state['stored'] and not begin.called
