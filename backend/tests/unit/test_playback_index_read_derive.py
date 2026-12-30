"""Synthetic playback-index derivation: modes, holds, CAS, cooldown and v3 repair."""

from types import SimpleNamespace

import pytest

from config.playback_index import read_mode
from database.conversations import AudioFilesChanged
from database import record_projection_rebuild as jobs
from utils import audio_index
from utils.sync import playback_index_demand as demand


def _part(**overrides):
    part = {
        'id': 'a1',
        'chunk_timestamps': [10.0, 20.0],
        'duration': 20.0,
        'source_fingerprint': 'fp-1',
        'chunk_spans': [{'start': 10.0, 'end': 30.0}],
        'playback_start': 10.0,
    }
    part.update(overrides)
    return part


@pytest.fixture(autouse=True)
def _reset_mode(monkeypatch):
    monkeypatch.delenv('PLAYBACK_INDEX_READ_DERIVE', raising=False)
    demand.reset_demand_for_tests()
    yield
    demand.reset_demand_for_tests()


def test_unset_and_malformed_flag_are_off(monkeypatch):
    assert read_mode() == 'off'
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'nope')
    assert read_mode() == 'off'
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'shadow')
    assert read_mode() == 'shadow'
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'serve')
    assert read_mode() == 'serve'


def test_legacy_unstamped_equal_coverage_is_not_lost():
    stored = [_part(source_fingerprint=None, chunk_spans=None, playback_start=None, id='legacy')]
    derived = [_part()]
    assert audio_index.compare(stored, derived, []) == 'unstamped'


def test_verified_growth_and_lost_coverage():
    stored = [
        _part(
            chunk_timestamps=[10.0], duration=10.0, chunk_spans=[{'start': 10.0, 'end': 20.0}], source_fingerprint=None
        )
    ]
    grown = [_part()]
    shrunk = [_part(chunk_timestamps=[10.0], duration=10.0, source_fingerprint=None)]
    sources = [
        {'timestamp': 10.0, 'path': 'chunks/u/c/10.opus', 'generation': '1'},
        {'timestamp': 20.0, 'path': 'chunks/u/c/20.opus', 'generation': '1'},
    ]
    assert audio_index.compare(stored, grown, sources) == 'grew'
    assert audio_index.compare(grown, shrunk, sources) == 'lost'


def test_shadow_never_writes_or_wakes(monkeypatch):
    writes = []
    wakes = []
    monkeypatch.setattr(audio_index.jobs, 'index_owner', lambda uid, cid: ({'audio_files': [], 'recording': True}, 1))
    monkeypatch.setattr(audio_index, 'list_sources', lambda uid, cid, deadline=None: [{'timestamp': 10.0}])
    monkeypatch.setattr(
        audio_index.conversations_db,
        'create_audio_files_from_chunks',
        lambda uid, cid, listed_chunks=None: [SimpleNamespace(model_dump=lambda: _part())],
    )
    monkeypatch.setattr(audio_index.jobs, 'apply_index', lambda *a, **k: writes.append(a) or [_part()])
    monkeypatch.setattr(audio_index, 'jobs_wake', lambda uid, cid: wakes.append((uid, cid)))
    outcome, files = audio_index.refresh('u', 'c', 'shadow', 'detail')
    assert outcome == 'filled'
    assert files == []
    assert writes == []
    assert wakes == []


def test_serve_fills_empty_index_without_marker(monkeypatch):
    stored = {'audio_files': [], 'recording': False}
    monkeypatch.setattr(audio_index.jobs, 'index_owner', lambda uid, cid: (stored, 1))
    monkeypatch.setattr(audio_index, 'list_sources', lambda uid, cid, deadline=None: [{'timestamp': 10.0}])
    monkeypatch.setattr(
        audio_index.conversations_db,
        'create_audio_files_from_chunks',
        lambda uid, cid, listed_chunks=None: [SimpleNamespace(model_dump=lambda: _part())],
    )
    monkeypatch.setattr(audio_index.jobs, 'apply_index', lambda *a, **k: [_part()])
    outcome, files = audio_index.refresh('u', 'c', 'serve', 'urls')
    assert outcome == 'filled'
    assert files == [_part()]


def test_late_audio_grows_existing_index(monkeypatch):
    prior = [_part(chunk_timestamps=[10.0], duration=10.0, source_fingerprint=None)]
    grown = _part()
    monkeypatch.setattr(audio_index.jobs, 'index_owner', lambda uid, cid: ({'audio_files': prior}, 1))
    monkeypatch.setattr(
        audio_index,
        'list_sources',
        lambda uid, cid, deadline=None: [{'timestamp': 10.0}, {'timestamp': 20.0}],
    )
    monkeypatch.setattr(
        audio_index.conversations_db,
        'create_audio_files_from_chunks',
        lambda uid, cid, listed_chunks=None: [SimpleNamespace(model_dump=lambda: grown)],
    )
    monkeypatch.setattr(audio_index.jobs, 'apply_index', lambda *a, **k: [grown])
    outcome, files = audio_index.refresh('u', 'c', 'serve', 'urls')
    assert outcome == 'grew'
    assert files == [grown]


def test_deleted_spans_and_purge_hold_publication(monkeypatch):
    monkeypatch.setattr(
        audio_index.jobs,
        'index_owner',
        lambda uid, cid: ({'audio_files': [], 'deleted_spans': [{'start': 1, 'end': 2}]}, 1),
    )
    outcome, files = audio_index.refresh('u', 'c', 'serve', 'detail')
    assert outcome == 'held'
    assert files == []

    monkeypatch.setattr(
        audio_index.jobs,
        'index_owner',
        lambda uid, cid: ({'audio_files': [], 'v3_audio_purge_pending': True}, 1),
    )
    outcome, _ = audio_index.refresh('u', 'c', 'serve', 'detail')
    assert outcome == 'held'


def test_consent_and_lock_holds(monkeypatch):
    def held(*_a, **_k):
        raise jobs.IndexUnavailable('held')

    monkeypatch.setattr(audio_index.jobs, 'index_owner', held)
    outcome, _ = audio_index.refresh('u', 'c', 'serve', 'detail')
    assert outcome == 'held'


def test_cas_race_retries_then_conflicts(monkeypatch):
    monkeypatch.setattr(audio_index.jobs, 'index_owner', lambda uid, cid: ({'audio_files': []}, 1))
    monkeypatch.setattr(audio_index, 'list_sources', lambda uid, cid, deadline=None: [{'timestamp': 10.0}])
    monkeypatch.setattr(
        audio_index.conversations_db,
        'create_audio_files_from_chunks',
        lambda uid, cid, listed_chunks=None: [SimpleNamespace(model_dump=lambda: _part())],
    )

    def boom(*_a, **_k):
        raise AudioFilesChanged('changed')

    marks = []
    monkeypatch.setattr(audio_index.jobs, 'apply_index', boom)
    monkeypatch.setattr(audio_index.jobs, 'mark_due', lambda uid, cid: marks.append((uid, cid)))
    outcome, _ = audio_index.refresh('u', 'c', 'serve', 'batch')
    assert outcome == 'conflict'
    assert marks == [('u', 'c')]


def test_serve_failure_leaves_rollback_marker(monkeypatch):
    monkeypatch.setattr(audio_index.jobs, 'index_owner', lambda uid, cid: ({'audio_files': [_part()]}, 1))
    monkeypatch.setattr(
        audio_index, 'list_sources', lambda uid, cid, deadline=None: (_ for _ in ()).throw(TimeoutError())
    )
    marks = []
    monkeypatch.setattr(audio_index.jobs, 'mark_due', lambda uid, cid: marks.append((uid, cid)))
    outcome, files = audio_index.refresh('u', 'c', 'serve', 'completion')
    assert outcome == 'partial'
    assert files == [_part()]
    assert marks == [('u', 'c')]


def test_v3_card_repairs_claimed_recordings_only(monkeypatch):
    seen = []
    monkeypatch.setattr(
        audio_index.jobs,
        'index_owner',
        lambda uid, cid: (
            {
                'recording_pieces': [{'recording_id': 'r1'}],
                'v3_recording_ids': ['r1'],
                'audio_files': [],
            },
            1,
        ),
    )
    monkeypatch.setattr(audio_index.jobs, 'is_index_card', lambda row: True)

    def fake_refresh(uid, rid, mode, caller, card_id=None, rearm=False, owner=None, deadline=None):
        seen.append((rid, card_id, rearm))
        return 'filled', [_part()]

    monkeypatch.setattr(audio_index, 'refresh', fake_refresh)
    assert audio_index.check_open('u', 'card', 'serve', 'detail', True) == 'card'
    assert seen == [('r1', 'card', True)]


def test_off_mode_skips_demand(monkeypatch):
    called = []
    monkeypatch.setattr(demand, 'check_open', lambda *a, **k: called.append(a) or 'filled')
    row = {'id': 'c', 'audio_files': []}
    assert demand.derive_on_open('u', 'c', row, 'detail') is None
    assert called == []
    assert row['audio_files'] == []


def test_status_poll_excluded(monkeypatch):
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'serve')
    called = []
    monkeypatch.setattr(demand, 'check_open', lambda *a, **k: called.append(a) or 'filled')
    assert demand.derive_on_open('u', 'c', {'audio_files': []}, 'detail', polling=True) is None
    assert called == []


def test_serve_detail_wait_and_cooldown(monkeypatch):
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'serve')
    calls = []

    def fake_check(uid, cid, mode, caller, missing_pieces=True):
        calls.append((uid, cid, mode, caller))
        return 'filled'

    monkeypatch.setattr(demand, 'check_open', fake_check)
    monkeypatch.setattr(
        demand.conversations_db,
        'get_conversation_raw_snapshot',
        lambda *a, **k: {'audio_files': [_part()]},
    )
    row = {'id': 'c', 'audio_files': []}
    assert demand.derive_on_open('u', 'c', row, 'detail') == 'filled'
    assert row['audio_files'] == [_part()]
    assert demand.derive_on_open('u', 'c', {'id': 'c', 'audio_files': []}, 'detail') == 'pending'
    assert len(calls) == 1


def test_timeout_returns_pending(monkeypatch):
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'serve')

    class Slow:
        def result(self, timeout=None):
            raise demand.TimeoutError()

        def add_done_callback(self, cb):
            return None

    monkeypatch.setattr(demand._demand, 'get', lambda *a, **k: Slow())
    assert demand.derive_on_open('u', 'c', {'audio_files': []}, 'urls') == 'pending'
