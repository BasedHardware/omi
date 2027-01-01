"""Synthetic playback-index derivation: modes, holds, CAS, cooldown and v3 repair."""

from concurrent.futures import Future
from threading import Barrier
import time
from types import SimpleNamespace

import pytest
from requests.exceptions import ConnectTimeout, ReadTimeout

from config.playback_index import read_mode
from database.conversations import AudioFilesChanged
from database import record_projection_rebuild as jobs
from models.playback_spans import pack_audio_file
from utils import audio_index
from utils.other import audio_frame_table, raw_audio_read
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
    assert audio_index.compare(stored, derived, []) == ('unstamped', 'none')


def test_packed_spans_compare_as_match():
    derived = [_part(chunk_timestamps=[10.0], chunk_spans=[{'start': 10.0, 'end': 30.0}])]
    stored = [pack_audio_file(derived[0])]
    assert stored[0]['chunk_spans'].startswith('z1:')
    assert audio_index.compare(stored, derived, []) == ('match', 'none')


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
    assert audio_index.compare(stored, grown, sources) == ('grew', 'none')
    assert audio_index.compare(grown, shrunk, sources) == ('lost', 'coverage')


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


@pytest.mark.parametrize(
    'failure, outcome, reason',
    [(ReadTimeout(), 'partial', 'deadline'), (ConnectTimeout(), 'partial', 'deadline'), (OSError(), 'error', 'none')],
)
def test_storage_timeouts_are_distinct_from_other_io_errors(monkeypatch, failure, outcome, reason):
    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(audio_index, 'list_sources', fail)
    counter = audio_index.ATTEMPTS.labels('shadow', 'detail', outcome, 'open', reason)
    before = counter._value.get()
    result, _ = audio_index.refresh('u', 'c', 'shadow', 'detail', owner=({'audio_files': []}, 1))
    assert result == outcome
    assert counter._value.get() == before + 1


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
    assert audio_index.compare(stored, derived, [{'timestamp': 10.0}]) == ('lost', 'source_identity')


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


def test_card_shares_deadline_with_encoded_and_raw_and_separates_child_failure(monkeypatch):
    checks, deadlines = [], []

    def owner(uid, cid):
        if cid == 'card':
            return {'v3_derived': True, 'v3_recording_ids': ['r1', 'r2']}, 1
        return {'recording': True, 'claims': [{'conversation_id': 'card'}]}, 1

    def encoded(uid, cid, **kwargs):
        deadlines.append(kwargs['deadline'])
        return []

    def raw(bucket, uid, cid, **kwargs):
        deadlines.append(kwargs['deadline'])
        if cid == 'r2':
            raise ValueError('invalid frame digest')
        return []

    _patch(
        monkeypatch,
        {
            (jobs, 'index_owner'): owner,
            (audio_index.storage, 'list_audio_chunks'): encoded,
            (audio_index.storage, 'get_private_cloud_sync_bucket'): lambda: object(),
            (audio_index.audio_archive, 'admitted'): lambda *args: True,
            (raw_audio_read, 'list_packs'): raw,
            (audio_index.conversations_db, 'create_audio_files_from_chunks'): lambda *args, **kwargs: [],
            (audio_index.ATTEMPTS, 'labels'): lambda *args: SimpleNamespace(inc=lambda: checks.append(args[2:])),
        },
    )
    start = time.monotonic()
    assert audio_index.check_open('u', 'card', 'shadow', 'detail') == 'partial'
    assert len(deadlines) == 4 and len(set(deadlines)) == 1
    assert start < deadlines[0] <= time.monotonic() + audio_index.LISTING_BUDGET_SECONDS
    assert sorted(checks[:-1]) == [('no_objects', 'recording', 'none'), ('partial', 'recording', 'validation')]
    assert checks[-1] == ('partial', 'card', 'child')


@pytest.mark.parametrize(
    'change,reason,shape',
    [
        ('remove', 'coverage', 'missing_keys'),
        ('shorten', 'coverage', 'changed_spans'),
        ('retime', 'coverage', 'retimed_keys'),
        ('overwrite', 'source_identity', 'same_spans'),
        ('overwrite_and_add', 'source_identity', 'added_keys'),
    ],
)
def test_stamped_losses_surface_on_direct_open_and_parent_card(monkeypatch, change, reason, shape):
    def chunk(start):
        return {
            'path': f'chunks/u/r/{start}.opus',
            'timestamp': start,
            'size': 300,
            'generation': '1',
            'span': {'start': start, 'samples': 16000, 'sample_rate': 16000},
        }

    original = [chunk(10.0), chunk(11.0)]
    stored = [
        pack_audio_file(part.model_dump())
        for part in audio_index.conversations_db.create_audio_files_from_chunks('u', 'r', listed_chunks=original)
    ]
    assert stored and all(part['source_fingerprint'] for part in stored)
    current = [chunk(10.0), chunk(11.0)]
    if change == 'remove':
        current.pop()
    elif change == 'shorten':
        current[1]['span']['samples'] //= 2
    elif change == 'retime':
        current[1]['timestamp'] = 11.001
    else:
        current[1]['generation'] = '2'
        if change == 'overwrite_and_add':
            current.append(chunk(12.0))

    def owner(uid, cid):
        if cid == 'card':
            return {'v3_derived': True, 'v3_recording_ids': ['r', 'ok']}, 1
        return {'recording': True, 'claims': [{'conversation_id': 'card'}], 'audio_files': stored}, 1

    def forbidden(*args, **kwargs):
        pytest.fail('shadow must not publish, wake or touch markers')

    events = []
    _patch(
        monkeypatch,
        {
            (jobs, 'index_owner'): owner,
            (jobs, 'apply_index'): forbidden,
            (jobs, 'mark_due'): forbidden,
            (audio_index, 'jobs_wake'): forbidden,
            (audio_index, 'list_sources'): lambda uid, cid, **kw: current if cid == 'r' else original,
            (audio_index.ATTEMPTS, 'labels'): lambda *args: SimpleNamespace(inc=lambda: events.append(args[2:])),
        },
    )
    detail = audio_index.MISMATCH.labels('recording', reason, shape)
    before = detail._value.get()
    assert audio_index.check_open('u', 'r', 'shadow', 'urls') == 'lost'
    assert audio_index.check_open('u', 'card', 'shadow', 'urls') == 'partial'
    assert events[0] == ('lost', 'open', reason)
    assert sorted(events[1:-1]) == [('lost', 'recording', reason), ('match', 'recording', 'none')]
    assert events[-1] == ('partial', 'card', 'child_lost')
    assert detail._value.get() == before + 1


def test_shadow_pairs_overlap_but_never_restart_the_card_deadline(monkeypatch):
    barrier = Barrier(2, timeout=2)
    seen = []

    def check(uid, rid, mode, caller, **kwargs):
        seen.append((rid, kwargs['deadline']))
        barrier.wait()
        return 'match', []

    monkeypatch.setattr(audio_index, 'refresh', check)
    deadline = time.monotonic() + 8
    assert audio_index._check_children('u', 'c', list('abcde'), 'shadow', 'urls', False, deadline) == ('card', 'none')
    assert sorted(seen) == [(rid, deadline) for rid in 'abcd']


def test_serial_fallback_stops_before_next_child_on_deadline(monkeypatch):
    seen = []
    clock = SimpleNamespace(monotonic=lambda: 0)

    def full(*args):
        raise audio_index.ExecutorSaturatedError('busy')

    def check(uid, rid, *args, **kwargs):
        seen.append(rid)
        clock.monotonic = lambda: 9
        return 'match', []

    monkeypatch.setattr(audio_index, 'time', clock)
    monkeypatch.setattr(audio_index, 'refresh', check)
    monkeypatch.setattr(audio_index, 'submit_with_context', full)
    assert audio_index._check_children('u', 'c', ['a', 'b'], 'shadow', 'urls', False, 8) == ('partial', 'deadline')
    assert seen == ['a']


def test_shadow_does_not_wait_past_deadline_for_sibling(monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: 0)
    sibling = Future()

    def first(*args, **kwargs):
        clock.monotonic = lambda: 9
        return 'match', []

    monkeypatch.setattr(audio_index, 'time', clock)
    monkeypatch.setattr(audio_index, 'refresh', first)
    monkeypatch.setattr(audio_index, 'submit_with_context', lambda *args: sibling)
    assert audio_index._check_children('u', 'c', ['a', 'b'], 'shadow', 'urls', False, 8) == ('partial', 'deadline')
    assert sibling.cancelled()


def test_lost_serve_child_keeps_repair_and_never_writes(monkeypatch):
    marks = []

    def owner(uid, cid):
        if cid == 'card':
            return {'v3_derived': True, 'v3_recording_ids': ['r']}, 1
        return {'recording': True, 'claims': [{'conversation_id': 'card'}], 'audio_files': [_part()]}, 1

    monkeypatch.setattr(jobs, 'index_owner', owner)
    monkeypatch.setattr(jobs, 'mark_due', lambda uid, cid: marks.append(cid))
    monkeypatch.setattr(jobs, 'apply_index', lambda *a: pytest.fail('cannot publish a loss'))
    monkeypatch.setattr(audio_index, 'list_sources', lambda *a, **kw: [])
    monkeypatch.setattr(audio_index, 'submit_with_context', lambda *a: pytest.fail('serve must stay serial'))
    assert audio_index.check_open('u', 'card', 'serve', 'urls') == 'partial'
    assert marks == ['r']


@pytest.mark.parametrize(
    'message,reason',
    [
        ('capture frames overlap', 'frame_overlap'),
        ('regional raw-live media digest mismatch', 'regional_digest'),
        ('frame manifest checksum mismatch', 'frame_manifest_checksum_mismatch'),
        ('gapped capture has no unique custody manifest', 'manifest_not_unique'),
        ('unexpected raw-live/private/path', 'validation'),
    ],
)
def test_inventory_refusals_are_bounded_and_timed(monkeypatch, message, reason):
    def invalid(*args, **kwargs):
        assert kwargs['strict'] and kwargs['fresh']
        raise ValueError(message)

    monkeypatch.setattr(audio_index.storage, 'list_audio_chunks', lambda *a, **kw: [])
    monkeypatch.setattr(audio_index.storage, 'get_private_cloud_sync_bucket', lambda: object())
    monkeypatch.setattr(audio_index.audio_archive, 'admitted', lambda *a: True)
    monkeypatch.setattr(raw_audio_read, 'list_packs', invalid)
    metric = audio_index.ATTEMPTS.labels('shadow', 'urls', 'partial', 'open', reason)
    stage = audio_index.STAGES.labels('raw_inventory', 'validation')
    before = metric._value.get()
    count = stage._sum.get()
    assert audio_index.refresh('u', 'r', 'shadow', 'urls', owner=({'audio_files': [_part()]}, 1)) == (
        'partial',
        [_part()],
    )
    assert metric._value.get() == before + 1
    assert stage._sum.get() > count


def test_late_raw_result_cannot_publish_even_on_last_recording(monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: 10.0)
    checks, marks = [], []

    def late(*args, **kwargs):
        clock.monotonic = lambda: 19.0
        return []

    _patch(
        monkeypatch,
        {
            (jobs, 'index_owner'): lambda *args: ({'audio_files': []}, 1),
            (jobs, 'mark_due'): lambda *args: marks.append(args),
            (audio_index.storage, 'list_audio_chunks'): lambda *args, **kwargs: [{'timestamp': 10.0}],
            (audio_index.storage, 'get_private_cloud_sync_bucket'): lambda: object(),
            (audio_index.audio_archive, 'admitted'): lambda *args: True,
            (raw_audio_read, 'list_packs'): late,
            (audio_index, 'time'): clock,
            (audio_frame_table, 'time'): clock,
            (audio_index.conversations_db, 'create_audio_files_from_chunks'): lambda *args, **kwargs: pytest.fail(
                'late list used'
            ),
            (audio_index.ATTEMPTS, 'labels'): lambda *args: SimpleNamespace(inc=lambda: checks.append(args[2:])),
        },
    )
    assert audio_index.check_open('u', 'c', 'serve', 'urls') == 'partial'
    assert marks == [('u', 'c')]
    assert checks == [('partial', 'open', 'deadline')]


def test_regional_window_overlaps_io_and_keeps_receipt_order(monkeypatch):
    monkeypatch.setattr(audio_index, 'REGIONAL_WINDOW', 2)
    barrier = Barrier(2, timeout=0.5)
    scheduled = []

    def rows():
        for i in range(4):
            scheduled.append(i)
            yield i

    def read(i):
        barrier.wait()
        return i

    result = audio_index._regional_map(read, rows(), deadline=time.monotonic() + 2)
    assert next(result) == 0
    assert scheduled == [0, 1]
    assert list(result) == [1, 2, 3]


def test_failed_regional_check_stops_further_windows(monkeypatch):
    monkeypatch.setattr(audio_index, 'REGIONAL_WINDOW', 2)

    def read(i):
        if i == 1:
            raise ValueError('manifest digest mismatch')
        assert i == 0
        return i

    with pytest.raises(ValueError, match='digest'):
        list(audio_index._regional_map(read, iter(range(4)), deadline=time.monotonic() + 2))
