"""Synthetic holds and publication, with no external providers or real recordings."""

from copy import deepcopy

import pytest

from config import capture_deletion_control as control
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_sync_cross_job_assignment import chunk, intake
from utils.batch_pipeline.audio import audio_unit
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentSuperseded
from utils.sync import capture_deletion_fence as fence


@pytest.mark.parametrize('mode', ['off', 'shadow', 'on'])
def test_deleted_overlap_is_fenced_in_assignment_after_transcription(mode, monkeypatch):
    monkeypatch.setattr(fence, 'mode', lambda: mode)
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard'}
    original = chunk('old', 1000)
    intake(store, original)
    store.rows[('users', 'u', 'deleted_conversations', 'old')] = {'deleted': True}
    del store.rows[('users', 'u', 'conversations', 'old')]
    retry = chunk('new', 1001)
    with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
        assert_batch_write_allowed(store, store.transaction(), 'u', conversation_ids=['old'], live=True)
    with pytest.raises(SyncAssignmentSuperseded):
        intake(store, retry, target_id='old')
    assert_batch_write_allowed(store, store.transaction(), 'u', conversation_ids=[], live=True)
    if mode == 'on':
        before = deepcopy(store.rows)
        with pytest.raises(SyncAssignmentConflict) as exc:
            intake(store, retry)
        assert exc.value.subtype == 'capture_deletion_pending'
        assert store.rows == before
        # A legal adjacent conversation is inside the ordinary merge gap.
        result, created, _ = intake(store, chunk('adjacent', 1009.5))
        assert created and result['id'] == 'adjacent'
        return
    result, created, _ = intake(store, retry)
    assert created and result['id'] == 'new'
    assert result['transcript_segments'][0]['text'] == original['transcript_segments'][0]['text']


@pytest.mark.parametrize('fallback', ['missing', 'later', 'mismatch', 'redirect'])
def test_explicit_target_never_bypasses_a_deleted_overlap_on_replan(monkeypatch, fallback):
    monkeypatch.setattr(fence, 'mode', lambda: 'on')
    store = StrictFirestore()
    intake(store, chunk('old', 1000))
    store.rows['users', 'u', 'deleted_conversations', 'old'] = {}
    del store.rows['users', 'u', 'conversations', 'old']
    if fallback != 'missing':
        live = chunk('live', 9000 if fallback == 'later' else 1001)
        if fallback == 'mismatch':
            live['client_device_id'] = 'other'
        if fallback == 'redirect':
            live.update(deleted=True, sync_merged_into='survivor')
            store.rows['users', 'u', 'conversations', 'survivor'] = chunk('survivor', 9000)
        store.rows['users', 'u', 'conversations', 'live'] = live
    before = deepcopy(store.rows)
    with pytest.raises(SyncAssignmentConflict) as exc:
        intake(store, chunk('retry', 1001), target_id='live')
    assert exc.value.subtype == 'capture_deletion_pending'
    assert store.rows == before


@pytest.mark.parametrize(
    'end', ['marker', 'middle_marker', 'missing', 'cycle', 'broken', 'deleted', 'too_long', 'live']
)
def test_stale_index_follows_donors_inside_the_assignment_transaction(monkeypatch, end):
    monkeypatch.setattr(fence, 'mode', lambda: 'on')
    store = StrictFirestore()
    intake(store, chunk('d0', 1000))
    for i in range(16):
        store.rows['users', 'u', 'conversations', f'd{i}'] = dict(deleted=True, sync_merged_into=f'd{i+1}')
    survivor = chunk('d16', 1000)
    store.rows['users', 'u', 'conversations', 'd16'] = survivor
    if end in ('marker', 'middle_marker'):
        store.rows['users', 'u', 'deleted_conversations', 'd16' if end == 'marker' else 'd7'] = {}
    elif end == 'missing':
        del store.rows['users', 'u', 'conversations', 'd16']
    elif end == 'cycle':
        store.rows['users', 'u', 'conversations', 'd8']['sync_merged_into'] = 'd0'
    elif end == 'broken':
        survivor['smart_merge'] = {'role': 'donor'}
    elif end == 'deleted':
        survivor['deleted'] = True
    elif end == 'too_long':
        survivor['sync_merged_into'] = 'd17'
        store.rows['users', 'u', 'conversations', 'd17'] = chunk('d17', 1000)
    else:
        result, _, _ = intake(store, chunk('retry', 1001), target_id='d16')
        assert result['id'] == 'd16'
        return
    before = deepcopy(store.rows)
    with pytest.raises(SyncAssignmentConflict) as exc:
        intake(store, chunk('retry', 1001))
    assert exc.value.subtype == 'capture_deletion_pending'
    assert store.rows == before


@pytest.mark.parametrize('setting', [None, 'false', 'yes', 'true'])
@pytest.mark.parametrize('failure', ['unavailable', 'invalid', 'missing'])
def test_cold_control_wait_requires_an_independent_opt_in(cold_capture_control, monkeypatch, setting, failure):
    if setting is not None:
        monkeypatch.setenv('CAPTURE_DELETION_REQUIRE_CONTROL', setting)
    strict = setting == 'true'
    now = 100.0
    monkeypatch.setattr(control, 'monotonic', lambda: now)
    store = StrictFirestore()
    key = ('rollout_cohorts', '_ramp_capture_deletion_fence')
    if failure != 'unavailable':
        cold_capture_control.side_effect = None
        cold_capture_control.return_value = store
    if failure == 'invalid':
        store.rows[key] = {'schema_version': True, 'mode': 'on'}
    count = fence._DECISIONS.labels('control', 'unavailable' if strict else 'off', 'cold_' + failure)
    before = count._value.get()
    assert fence.mode() == (None if strict else 'off')
    assert fence.pending('synthetic', {}, {}) is strict
    valid_missing = failure == 'missing' and not strict
    assert count._value.get() == before + (0 if valid_missing else 1)
    cold_capture_control.side_effect = None
    cold_capture_control.return_value = store
    store.rows[key] = {'schema_version': 1, 'mode': 'on'}
    now += 29 if valid_missing else 1
    assert fence.mode() == (None if strict else 'off')
    cold_capture_control.assert_called_once()
    now += 1
    assert fence.mode() == 'on'


@pytest.mark.parametrize('last_good', ['off', 'shadow', 'on'])
def test_strict_missing_control_keeps_last_good_mode_and_retries(cold_capture_control, monkeypatch, last_good):
    monkeypatch.setenv('CAPTURE_DELETION_REQUIRE_CONTROL', 'true')
    now = 100.0
    monkeypatch.setattr(control, 'monotonic', lambda: now)
    key = ('rollout_cohorts', '_ramp_capture_deletion_fence')
    store = StrictFirestore({key: {'schema_version': 1, 'mode': last_good}})
    cold_capture_control.side_effect = None
    cold_capture_control.return_value = store
    assert fence.mode() == last_good
    now += 30
    del store.rows[key]
    assert fence.mode() == last_good
    now += 2
    store.rows[key] = {'schema_version': 1, 'mode': 'off'}
    assert fence.mode() == 'off'


def test_shared_control_handles_rollback_and_cache_failure(monkeypatch):
    store = StrictFirestore()
    key = ('rollout_cohorts', '_ramp_capture_deletion_fence')
    stamp = 0
    monkeypatch.setattr(control, 'monotonic', lambda: stamp)
    monkeypatch.setattr(control, '_until', 0)
    monkeypatch.setattr(control, '_mode', None)
    monkeypatch.setattr(fence, 'get_data_plane_firestore_client', lambda: store)
    monkeypatch.delenv('CAPTURE_DELETION_REQUIRE_CONTROL', raising=False)
    assert fence.mode() == 'off'
    store.rows[key] = {'schema_version': 1, 'mode': 'on'}
    stamp += 29
    assert fence.mode() == 'off'
    stamp += 1
    assert fence.mode() == 'on'
    store.rows[key]['mode'] = 'unexpected'
    stamp += 30
    assert fence.mode() == 'on'
    store.rows[key]['mode'] = 'shadow'
    stamp += 2
    assert fence.mode() == 'shadow'

    def unavailable():
        raise TimeoutError

    monkeypatch.setattr(fence, 'get_data_plane_firestore_client', unavailable)
    stamp += 30
    assert fence.mode() == 'shadow'


@pytest.fixture
def capture(monkeypatch):
    store = StrictFirestore()
    card = {
        'id': 'old',
        'external_data': {'recording_session_id': 'generation', 'recording_origin_id': 'origin'},
        'started_at': 1000,
        'finished_at': 1010,
    }
    rows = [card]
    meta = {'target_conversation_id': 'old', 'timestamp': 1001, 'recording_session_id': 'origin'}
    monkeypatch.setattr(fence, 'mode', lambda: 'on')
    monkeypatch.setattr(fence, 'get_data_plane_firestore_client', lambda: store)
    monkeypatch.setattr(fence.sync_recording_lineage, 'get_recording_id_probe', lambda *a, **kw: card)

    def lineage(uid, origin, end, client, start):
        assert (uid, origin, end.timestamp(), start.timestamp()) == ('u', 'origin', 1010, 1001)
        return rows, None, False

    monkeypatch.setattr(fence, 'load_lineage', lineage)
    return store, rows, meta


def test_live_socket_not_the_origin_and_manual_restore_requires_marker_removal(capture):
    store, rows, meta = capture
    meta.update(origin='live', recording_session_id='websocket')
    row = {'seconds': 9}
    store.rows[('users', 'other', 'deleted_conversations', 'old')] = {}
    assert not fence.pending('u', row, meta)
    key = ('users', 'u', 'deleted_conversations', 'old')
    store.rows[key] = {}
    assert fence.pending('u', row, meta)
    del store.rows[key]
    rows[0]['deleted'] = True
    assert fence.pending('u', row, meta)
    rows[0]['deleted'] = False
    assert not fence.pending('u', row, meta)


def test_held_source_cannot_follow_a_merged_or_deleted_origin(capture):
    store, rows, meta = capture
    rows[0]['sync_merged_into'] = 'survivor'
    assert fence.pending('u', {'seconds': 9}, meta)
    del rows[0]['sync_merged_into']
    store.rows['users', 'u', 'deleted_conversations', 'origin'] = {}
    assert fence.pending('u', {'seconds': 9}, meta)


def test_shared_source_waits_but_new_adjacent_capture_is_separate(capture):
    _, rows, meta = capture
    row = {'seconds': 9}
    rows.append({'id': 'other', 'started_at': 1010, 'finished_at': 1020})
    assert not fence.pending('u', row, meta)
    rows[1]['started_at'] -= 0.01
    assert fence.pending('u', row, meta)
    rows.pop()
    assert fence.pending('u', {'seconds': 9.01}, meta)
    assert fence.pending('u', row, meta, {**meta, 'target_conversation_id': 'other'})
    assert fence.pending('u', row, {**meta, 'recording_session_id': 'other'})


def test_shadow_counts_without_blocking_and_incomplete_evidence_waits(capture, monkeypatch):
    _, _, meta = capture
    row = {'seconds': 9}
    monkeypatch.setattr(fence, 'load_lineage', lambda *a: ([], float('inf'), True))
    assert fence.pending('u', row, meta)
    monkeypatch.setattr(fence, 'mode', lambda: 'shadow')
    count = fence._DECISIONS.labels('held', 'shadow', 'unknown')
    before = count._value.get()
    assert not fence.pending('u', row, meta)
    assert count._value.get() == before + 1


def test_held_source_with_a_different_live_target_waits_on_an_indexed_deletion(capture):
    store, _, meta = capture
    prior = {'id': 'prior', **fence._span(1000, 2)}
    store.rows['users', 'u', 'sync_assignment', '1970-01-01'] = {'entries': [prior]}
    store.rows['users', 'u', 'deleted_conversations', 'prior'] = {}
    assert fence.pending('u', {'seconds': 9}, meta)


def test_large_checked_upload_replays_exact_units_and_closes_private_spool(capture, tmp_path, monkeypatch):
    unit = audio_unit(1000, bytes(9 << 20))
    assert list(fence.guard_upload('u', (u for u in [unit]), tmp_path, 'on')) == [unit]
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(fence, '_MAX_BUNDLE_BYTES', len(unit.wav))
    with pytest.raises(fence.CaptureDeletionPending):
        next(fence.guard_upload('u', (u for u in [unit, unit]), tmp_path, 'on'))
    assert not list(tmp_path.iterdir())
    count = fence._DECISIONS.labels('admit', 'shadow', 'bundle_limit')
    before = count._value.get()
    assert list(fence.guard_upload('u', (u for u in [unit, unit]), tmp_path, 'shadow')) == [unit, unit]
    assert count._value.get() == before + 1


@pytest.mark.parametrize('mode', ['shadow', 'on'])
def test_bundle_limit_counts_the_129th_unit_in_both_modes(capture, tmp_path, mode):
    unit = audio_unit(1000, bytes(20))
    count = fence._DECISIONS.labels('admit', mode, 'bundle_limit')
    before = count._value.get()
    guarded = fence.guard_upload('u', (unit for _ in range(129)), tmp_path, mode)
    if mode == 'shadow':
        assert len(list(guarded)) == 129
    else:
        with pytest.raises(fence.CaptureDeletionPending):
            next(guarded)
    assert count._value.get() == before + 1
