"""Batch sync playback projects stored chunks into the recording's audio_files, then wakes v3."""

import pytest

from database import conversations as conversations_db
from utils.batch_pipeline import record_projection_rebuild as rebuild
from utils.conversations.v3 import triggers


class _File:
    def __init__(self, fid, fingerprint='fp'):
        self.fid, self.fingerprint = fid, fingerprint

    def model_dump(self):
        return {'id': self.fid, 'source_fingerprint': self.fingerprint}


@pytest.fixture
def world(monkeypatch):
    calls = {'discover': [], 'apply': [], 'due': [], 'wake': []}
    state = {'expected': [], 'files': [_File('f1')], 'apply': [True], 'gone': False, 'raw': True, 'allowed': True}

    def discover(uid, cid):
        calls['discover'].append((uid, cid))
        if state['gone']:
            return None
        return state['expected'], [], state['files'], state['raw']

    def apply(uid, cid, payload, *, expected_audio_files):
        calls['apply'].append((uid, cid, payload, expected_audio_files))
        result = state['apply'].pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(rebuild, 'discover', discover)
    monkeypatch.setattr(rebuild.jobs, 'apply_projection', apply)
    monkeypatch.setattr(rebuild.jobs, 'mark_due', lambda uid, cid: calls['due'].append((uid, cid)))
    monkeypatch.setattr(rebuild.jobs, 'preflight_projection', lambda uid, cid: state['allowed'])
    monkeypatch.setattr(rebuild.time, 'sleep', lambda _seconds: None)
    monkeypatch.setattr(triggers, 'changed', lambda uid, cid, **kw: calls['wake'].append((uid, cid, kw)))
    monkeypatch.delenv('SYNC_PLAYBACK_AUDIO_FILES_ENABLED', raising=False)
    return calls, state


def outcome_count(outcome):
    return rebuild.SYNC_PLAYBACK_AUDIO_FILES.labels(outcome=outcome)._value.get()


def test_applies_the_full_listing_under_cas_and_wakes_v3_under_its_own_name(world):
    calls, state = world
    state['expected'] = [{'id': 'old', 'source_fingerprint': 'x'}]
    before = outcome_count('applied')

    rebuild.persist_sync_playback('u', 'rec', {'recording': True})

    assert calls['apply'] == [
        ('u', 'rec', {'audio_files': [{'id': 'f1', 'source_fingerprint': 'fp'}]}, state['expected'])
    ]
    assert calls['wake'] == [('u', 'rec', {'source': 'playback_rebuild', 'wake_key': 'sync-playback:rec'})]
    assert calls['due'] == []
    assert outcome_count('applied') == before + 1


def test_unchanged_listing_never_rewrites_but_a_recording_is_still_woken(world):
    # A replay after a lost wake finds the row already projected; the card still owes its pieces.
    calls, state = world
    state['expected'] = [{'id': 'f1', 'source_fingerprint': 'fp'}]
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'unchanged'
    assert calls['apply'] == [] and len(calls['wake']) == 1
    assert rebuild.project_sync_playback('u', 'legacy', recording=False) == 'unchanged'
    assert len(calls['wake']) == 1


def test_no_chunks_and_gone_rows_write_nothing(world):
    calls, state = world
    state['files'] = []
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'no_chunks'
    state['gone'] = True
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'gone'
    assert calls['apply'] == [] and calls['wake'] == [] and calls['due'] == []


def test_refused_write_is_gone_without_a_wake(world):
    calls, state = world
    state['apply'] = [False]
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'gone'
    assert calls['wake'] == [] and calls['due'] == []


def test_held_or_producer_fenced_write_leaves_debt_and_still_wakes(world):
    calls, state = world
    state['apply'] = [None]
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'deferred'
    assert calls['due'] == [('u', 'rec')] and len(calls['wake']) == 1


def test_a_concurrent_writer_is_relisted_once_then_left_to_cold_repair(world):
    calls, state = world
    state['apply'] = [conversations_db.AudioFilesChanged('x'), True]
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'applied'
    assert len(calls['discover']) == 2

    calls['discover'].clear()
    state['apply'] = [conversations_db.AudioFilesChanged('x'), conversations_db.AudioFilesChanged('y')]
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'deferred'
    assert len(calls['discover']) == 2 and calls['due'] == [('u', 'rec')]


def test_a_legacy_row_gets_audio_files_without_a_v3_wake(world):
    calls, _state = world
    assert rebuild.project_sync_playback('u', 'legacy', recording=False) == 'applied'
    assert calls['wake'] == []


def test_a_v3_card_is_never_given_recording_audio(world):
    calls, _state = world
    rebuild.persist_sync_playback('u', 'card', {'recording': True, 'v3_derived': True})
    assert calls['discover'] == [] and calls['apply'] == []


def test_consent_hold_lists_nothing_and_leaves_debt(world):
    calls, state = world
    state['allowed'] = False
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'held'
    assert calls['discover'] == [] and calls['apply'] == [] and calls['due'] == [('u', 'rec')]


def test_a_partial_pack_listing_is_never_projected(world):
    calls, state = world
    state['raw'] = False
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'deferred'
    assert calls['apply'] == [] and calls['wake'] == [] and calls['due'] == [('u', 'rec')]


def test_a_failing_wake_is_retried_after_the_committed_write(world, monkeypatch):
    calls, _state = world
    failures = [OSError('unavailable'), OSError('unavailable')]

    def flaky(uid, cid, **kw):
        if failures:
            raise failures.pop(0)
        calls['wake'].append((uid, cid, kw))

    monkeypatch.setattr(triggers, 'changed', flaky)
    assert rebuild.project_sync_playback('u', 'rec', recording=True) == 'applied'
    assert calls['wake'] == [('u', 'rec', {'source': 'playback_rebuild', 'wake_key': 'sync-playback:rec'})]

    failures[:] = [OSError('down')] * 3
    with pytest.raises(OSError):
        rebuild._wake_v3('u', 'rec')


def test_kill_switch_off_skips_everything(world, monkeypatch):
    calls, _state = world
    monkeypatch.setenv('SYNC_PLAYBACK_AUDIO_FILES_ENABLED', 'false')
    rebuild.persist_sync_playback('u', 'rec', {'recording': True})
    assert calls['discover'] == [] and calls['apply'] == []


def test_an_error_never_fails_the_unit_and_leaves_debt(world, monkeypatch, caplog):
    calls, _state = world

    def boom(uid, cid):
        raise TimeoutError('listing')

    monkeypatch.setattr(rebuild, 'discover', boom)
    before = outcome_count('error')
    rebuild.persist_sync_playback('owner-9', 'conv-9', {'recording': True})
    assert calls['due'] == [('owner-9', 'conv-9')]
    assert outcome_count('error') == before + 1
    assert 'event=sync_playback_audio_files outcome=error exception_type=TimeoutError' in caplog.text
    assert 'owner-9' not in caplog.text and 'conv-9' not in caplog.text


def test_changed_passes_its_wake_key_to_the_task_name(monkeypatch):
    enqueued = []
    monkeypatch.setattr(triggers.store, 'mark_pending', lambda uid, cid, manual_end=False, **_: True)
    monkeypatch.setattr(triggers, 'enqueue', lambda uid, **kw: enqueued.append(kw))
    triggers.changed('u', 'rec', source='playback_rebuild', wake_key='sync-playback:rec')
    triggers.changed('u', 'rec', source='speech_write')
    assert enqueued == [
        {'source': 'playback_rebuild', 'wake_key': 'sync-playback:rec'},
        {'source': 'speech_write'},
    ]
