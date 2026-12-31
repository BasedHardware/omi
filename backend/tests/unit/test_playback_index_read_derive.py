"""Synthetic playback-index derivation: modes, holds, CAS, cooldown and v3 repair."""

from types import SimpleNamespace

import pytest

from config.playback_index import read_mode
from database.conversations import AudioFilesChanged
from database import record_projection_rebuild as jobs
from models.playback_spans import pack_audio_file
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


def _files(*parts):
    return [SimpleNamespace(model_dump=lambda part=part: part) for part in parts]


@pytest.fixture(autouse=True)
def _reset_mode(monkeypatch):
    monkeypatch.delenv('PLAYBACK_INDEX_READ_DERIVE', raising=False)
    demand.reset_demand_for_tests()
    yield
    demand.reset_demand_for_tests()


def _patch(monkeypatch, mapping):
    for target, value in mapping.items():
        owner, name = target
        monkeypatch.setattr(owner, name, value)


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


def test_packed_spans_compare_as_match():
    derived = [_part(chunk_timestamps=[10.0], chunk_spans=[{'start': 10.0, 'end': 30.0}])]
    stored = [pack_audio_file(derived[0])]
    assert stored[0]['chunk_spans'].startswith('z1:')
    assert audio_index.compare(stored, derived, []) == 'match'


def test_verified_growth_and_lost_coverage():
    stored = [
        _part(
            chunk_timestamps=[10.0],
            duration=10.0,
            chunk_spans=[{'start': 10.0, 'end': 20.0}],
            source_fingerprint=None,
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
    writes, wakes = [], []
    _patch(
        monkeypatch,
        {
            (audio_index.jobs, 'index_owner'): lambda uid, cid: ({'audio_files': [], 'recording': True}, 1),
            (audio_index, 'list_sources'): lambda uid, cid, deadline=None: [{'timestamp': 10.0}],
            (audio_index.conversations_db, 'create_audio_files_from_chunks'): lambda *a, **k: _files(_part()),
            (audio_index.jobs, 'apply_index'): lambda *a, **k: writes.append(a) or [_part()],
            (audio_index, 'jobs_wake'): lambda uid, cid: wakes.append((uid, cid)),
        },
    )
    outcome, files = audio_index.refresh('u', 'c', 'shadow', 'detail')
    assert outcome == 'filled'
    assert files == []
    assert writes == []
    assert wakes == []


def test_serve_fills_empty_index_without_marker(monkeypatch):
    _patch(
        monkeypatch,
        {
            (audio_index.jobs, 'index_owner'): lambda uid, cid: ({'audio_files': [], 'recording': False}, 1),
            (audio_index, 'list_sources'): lambda uid, cid, deadline=None: [{'timestamp': 10.0}],
            (audio_index.conversations_db, 'create_audio_files_from_chunks'): lambda *a, **k: _files(_part()),
            (audio_index.jobs, 'apply_index'): lambda *a, **k: [_part()],
        },
    )
    outcome, files = audio_index.refresh('u', 'c', 'serve', 'urls')
    assert outcome == 'filled'
    assert files == [_part()]


def test_late_audio_grows_existing_index(monkeypatch):
    prior = [_part(chunk_timestamps=[10.0], duration=10.0, source_fingerprint=None)]
    grown = _part()
    _patch(
        monkeypatch,
        {
            (audio_index.jobs, 'index_owner'): lambda uid, cid: ({'audio_files': prior}, 1),
            (audio_index, 'list_sources'): lambda uid, cid, deadline=None: [{'timestamp': 10.0}, {'timestamp': 20.0}],
            (audio_index.conversations_db, 'create_audio_files_from_chunks'): lambda *a, **k: _files(grown),
            (audio_index.jobs, 'apply_index'): lambda *a, **k: [grown],
        },
    )
    outcome, files = audio_index.refresh('u', 'c', 'serve', 'urls')
    assert outcome == 'grew'
    assert files == [grown]


def test_deleted_spans_purge_consent_and_lock_hold_publication(monkeypatch):
    _patch(
        monkeypatch,
        {
            (audio_index.jobs, 'index_owner'): lambda uid, cid: (
                {'audio_files': [], 'deleted_spans': [{'start': 1, 'end': 2}]},
                1,
            )
        },
    )
    outcome, files = audio_index.refresh('u', 'c', 'serve', 'detail')
    assert outcome == 'held'
    assert files == []

    _patch(
        monkeypatch,
        {(audio_index.jobs, 'index_owner'): lambda uid, cid: ({'audio_files': [], 'v3_audio_purge_pending': True}, 1)},
    )
    outcome, _ = audio_index.refresh('u', 'c', 'serve', 'detail')
    assert outcome == 'held'

    def held(*_a, **_k):
        raise jobs.IndexUnavailable('held')

    _patch(monkeypatch, {(audio_index.jobs, 'index_owner'): held})
    outcome, _ = audio_index.refresh('u', 'c', 'serve', 'detail')
    assert outcome == 'held'


def test_cas_race_and_partial_leave_rollback_marker(monkeypatch):
    marks = []

    def boom(*_a, **_k):
        raise AudioFilesChanged('changed')

    _patch(
        monkeypatch,
        {
            (audio_index.jobs, 'index_owner'): lambda uid, cid: ({'audio_files': []}, 1),
            (audio_index, 'list_sources'): lambda uid, cid, deadline=None: [{'timestamp': 10.0}],
            (audio_index.conversations_db, 'create_audio_files_from_chunks'): lambda *a, **k: _files(_part()),
            (audio_index.jobs, 'apply_index'): boom,
            (audio_index.jobs, 'mark_due'): lambda uid, cid: marks.append((uid, cid)),
        },
    )
    outcome, _ = audio_index.refresh('u', 'c', 'serve', 'batch')
    assert outcome == 'conflict'
    assert marks == [('u', 'c')]

    marks.clear()
    _patch(
        monkeypatch,
        {
            (audio_index.jobs, 'index_owner'): lambda uid, cid: ({'audio_files': [_part()]}, 1),
            (audio_index, 'list_sources'): lambda uid, cid, deadline=None: (_ for _ in ()).throw(TimeoutError()),
            (audio_index.jobs, 'mark_due'): lambda uid, cid: marks.append((uid, cid)),
        },
    )
    outcome, files = audio_index.refresh('u', 'c', 'serve', 'completion')
    assert outcome == 'partial'
    assert files == [_part()]
    assert marks == [('u', 'c')]


def test_v3_card_repairs_claimed_recordings_only(monkeypatch):
    seen = []

    def fake_refresh(uid, rid, mode, caller, card_id=None, rearm=False, owner=None, deadline=None):
        seen.append((rid, card_id, rearm))
        return 'filled', [_part()]

    _patch(
        monkeypatch,
        {
            (audio_index.jobs, 'index_owner'): lambda uid, cid: (
                {'recording_pieces': [{'recording_id': 'r1'}], 'v3_recording_ids': ['r1'], 'audio_files': []},
                1,
            ),
            (audio_index.jobs, 'is_index_card'): lambda row: True,
            (audio_index, 'refresh'): fake_refresh,
        },
    )
    assert audio_index.check_open('u', 'card', 'serve', 'detail', True) == 'card'
    assert seen == [('r1', 'card', True)]


def test_off_poll_serve_cooldown_and_timeout(monkeypatch):
    called = []
    _patch(monkeypatch, {(demand, 'check_open'): lambda *a, **k: called.append(a) or 'filled'})
    row = {'id': 'c', 'audio_files': []}
    assert demand.derive_on_open('u', 'c', row, 'detail') is None
    assert called == []

    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'serve')
    assert demand.derive_on_open('u', 'c', {'audio_files': []}, 'detail', polling=True) is None
    assert called == []

    _patch(
        monkeypatch,
        {
            (demand.conversations_db, 'get_conversation_raw_snapshot'): lambda *a, **k: {'audio_files': [_part()]},
        },
    )
    row = {'id': 'c', 'audio_files': []}
    assert demand.derive_on_open('u', 'c', row, 'detail') == 'filled'
    assert row['audio_files'] == [_part()]
    assert demand.derive_on_open('u', 'c', {'id': 'c', 'audio_files': []}, 'detail') == 'filled'
    assert len(called) == 1

    class Slow:
        def done(self):
            return False

        def result(self, timeout=None):
            raise AssertionError('must not block worker thread waiting on pending future')

        def add_done_callback(self, cb):
            return None

    demand.reset_demand_for_tests()
    _patch(monkeypatch, {(demand._demand, 'get'): lambda *a, **k: Slow()})
    assert demand.derive_on_open('u', 'c', {'audio_files': []}, 'urls') == 'pending'
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'shadow')
    assert demand.derive_on_open('u', 'c', {'audio_files': []}, 'detail') == 'pending'


def test_cooldown_expiry_is_independent_of_insertion_order(monkeypatch):
    now = {'t': 100.0}
    demand.reset_demand_for_tests()
    _patch(monkeypatch, {(demand.time, 'monotonic'): lambda: now['t']})
    demand._demand.cooldown[('u', 'ok')] = 100.0 + demand.SUCCESS_COOLDOWN_SECONDS
    demand._demand.cooldown[('u', 'late')] = 100.0 + demand.FAILURE_COOLDOWN_SECONDS
    now['t'] = 131.0
    _patch(
        monkeypatch,
        {
            (demand, 'check_open'): lambda *a, **k: 'filled',
            (demand.conversations_db, 'get_conversation_raw_snapshot'): lambda *a, **k: {'audio_files': [_part()]},
        },
    )
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'serve')
    first = demand.derive_on_open('u', 'late', {'audio_files': []}, 'urls')
    assert first in {'pending', 'filled'}
    fut = demand._demand.active.get(('u', 'late'))
    if fut is not None:
        fut.result(timeout=2)
    row = {'audio_files': []}
    assert demand.derive_on_open('u', 'late', row, 'urls') == 'filled'
    assert row['audio_files'] == [_part()]


def test_serve_cooldown_returns_terminal_outcome_instead_of_pending(monkeypatch):
    _patch(monkeypatch, {(demand, 'check_open'): lambda *a, **k: 'no_objects'})
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'serve')
    row = {'id': 'c', 'audio_files': []}
    first = demand.derive_on_open('u', 'c', row, 'urls')
    assert first in {'pending', 'no_objects'}
    fut = demand._demand.active.get(('u', 'c'))
    if fut is not None:
        fut.result(timeout=2)
    assert demand.derive_on_open('u', 'c', {'id': 'c', 'audio_files': []}, 'urls') == 'no_objects'


def test_apply_index_distinguishes_committed_live_write_from_no_write_hold(monkeypatch):
    committed_list = [_part()]

    def fake_committed(*args, wrote_out=None, **kwargs):
        wrote_out.append(committed_list)
        return None

    _patch(monkeypatch, {(jobs, 'apply_projection'): fake_committed})
    assert jobs.apply_index('u', 'c', {'audio_files': []}, 1, committed_list) == committed_list

    def fake_held(*args, wrote_out=None, **kwargs):
        return None

    _patch(monkeypatch, {(jobs, 'apply_projection'): fake_held})
    try:
        jobs.apply_index('u', 'c', {'audio_files': []}, 1, committed_list)
    except jobs.IndexUnavailable as exc:
        assert str(exc) == 'held'
    else:
        raise AssertionError('expected IndexUnavailable(held) on no-write None return')


def test_equal_coverage_validates_stamped_identity(monkeypatch):
    stored = [_part(source_fingerprint='fp-old')]
    derived = [_part(source_fingerprint='fp-new')]

    def reject_source(part, sources):
        raise audio_index.PlaybackSourceChanged('changed')

    _patch(monkeypatch, {(audio_index, 'resolve_sources'): reject_source})
    assert audio_index.compare(stored, derived, [{'timestamp': 10.0}]) == 'lost'


def test_card_preserves_short_retry_when_source_has_no_objects(monkeypatch):
    _patch(
        monkeypatch,
        {
            (audio_index.jobs, 'index_owner'): lambda u, c: ({'v3_recording_ids': ['r1'], 'recording_pieces': []}, 1),
            (audio_index.jobs, 'is_index_card'): lambda row: True,
            (audio_index, 'refresh'): lambda *a, **k: ('no_objects', []),
        },
    )
    assert audio_index.check_open('u', 'card1', 'serve', 'urls') == 'no_objects'
