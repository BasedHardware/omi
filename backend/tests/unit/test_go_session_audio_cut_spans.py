"""Write-time cut-span (deleted_spans, send_blocked_spans) and audio-erasure guards in go_session_audio."""

from datetime import datetime, timezone

import pytest

from database import conversation_batch_purge_jobs, session_audio_purge_jobs
from database.recording_cuts import SEND_BLOCKED
from tests.unit.test_go_session_audio import CID, KEYS, START, UID, save, world as world
from utils.batch_pipeline import go_session_audio
from utils.other import storage


def _ts(offset: float) -> datetime:
    return datetime.fromtimestamp(START + offset, timezone.utc)


def _span(start_offset: float, end_offset: float) -> dict:
    return {'conversation_id': 'deleted-card', 'start': _ts(start_offset), 'end': _ts(end_offset)}


def _merge_origin_to_target(world, target_id: str = 'survivor') -> tuple[dict, dict]:
    """Turn CID into a deleted merge source pointing at a live survivor target."""
    origin_row = world.row
    target_row = {
        **origin_row,
        'id': target_id,
        'sync_merged_from': [CID],
    }
    target_row.pop('sync_batch_session_id', None)
    origin_row['deleted'] = True
    origin_row['sync_merged_into'] = target_id
    world.client.rows[('users', UID, 'conversations', target_id)] = target_row
    return origin_row, target_row


@pytest.mark.parametrize('dry_run', [False, True])
@pytest.mark.parametrize('use_guard', [False, True])
def test_deleted_span_skips_overlapping_piece_and_keeps_adjacent(world, dry_run, use_guard):
    # Piece 0 is [START, START+10), piece 1 is [START+10, START+20).
    # Half-open cut [START+2, START+10) overlaps piece 0 only; adjacent piece 1 is saved.
    world.row['deleted_spans'] = [_span(2.0, 10.0)]
    guard = go_session_audio.SaverGuard(0, 0) if use_guard else None
    result = save(dry_run=dry_run, guard=guard)
    assert result == {'deleted_span': 1, 'stored': 1, 'saved': 1}
    if dry_run:
        assert not world.stored and not world.fetches and world.states == {}
    else:
        assert len(world.fetches) == 1 and KEYS[1] in world.fetches[0]
        assert len(world.stored) == 1
        assert world.states == {KEYS[0]: 'no_retained_text', KEYS[1]: 'saved'}
        assert world.finished == 1


@pytest.mark.parametrize('dry_run', [False, True])
@pytest.mark.parametrize('use_guard', [False, True])
def test_send_blocked_span_stays_unsettled_and_owed_until_lifted(world, dry_run, use_guard):
    world.row[SEND_BLOCKED] = [_span(0.0, 5.0)]
    guard = go_session_audio.SaverGuard(0, 0) if use_guard else None
    result = save(dry_run=dry_run, guard=guard)
    assert result == {'send_blocked': 1, 'stored': 1, 'blocked': 1}
    if dry_run:
        assert not world.stored and not world.fetches and world.states == {}
        return
    assert len(world.fetches) == 1 and KEYS[1] in world.fetches[0]
    assert len(world.stored) == 1
    # Piece 0 stays unsettled (not in states) while piece 1 settles via finished=False (owed).
    assert world.states == {KEYS[1]: 'saved'}
    assert world.finished == 0
    assert world.projected == []

    # Lifting send_blocked_spans lets the next save store the previously owed piece.
    world.row[SEND_BLOCKED] = []
    world.chunks = [c for c in world.chunks if c['key'] == KEYS[0]]
    resumed = save(guard=guard)
    assert resumed == {'stored': 1, 'saved': 1}
    assert len(world.stored) == 2
    assert world.states == {KEYS[0]: 'saved', KEYS[1]: 'saved'}
    assert world.finished == 1


def test_single_instant_send_blocked_span_blocks_containing_piece(world):
    world.row[SEND_BLOCKED] = [_span(5.0, 5.0)]
    result = save(guard=go_session_audio.SaverGuard(0, 0))
    assert result == {'send_blocked': 1, 'stored': 1, 'blocked': 1}
    assert world.states == {KEYS[1]: 'saved'}
    assert world.finished == 0


@pytest.mark.parametrize('where', ['origin', 'target'])
@pytest.mark.parametrize(
    'field,expected_key,expected_outcome',
    [
        ('deleted_spans', 'deleted_span', 'saved'),
        (SEND_BLOCKED, 'send_blocked', 'blocked'),
    ],
)
def test_merged_save_checks_both_origin_and_target_cuts(world, where, field, expected_key, expected_outcome):
    origin_row, target_row = _merge_origin_to_target(world)
    (origin_row if where == 'origin' else target_row)[field] = [_span(1.0, 4.0)]
    result = save(guard=go_session_audio.SaverGuard(0, 0))
    assert result == {expected_key: 1, 'stored': 1, expected_outcome: 1}
    assert len(world.fetches) == 1 and KEYS[1] in world.fetches[0]
    assert len(world.stored) == 1
    if field == 'deleted_spans':
        assert world.states == {KEYS[0]: 'no_retained_text', KEYS[1]: 'saved'}
        assert world.finished == 1
    else:
        assert world.states == {KEYS[1]: 'saved'}
        assert world.finished == 0


@pytest.mark.parametrize('where', ['origin', 'target'])
@pytest.mark.parametrize(
    'field,bad_value',
    [
        ('deleted_spans', 'not-a-list'),
        ('deleted_spans', None),
        ('deleted_spans', [{'start': _ts(8.0), 'end': _ts(2.0)}]),
        ('deleted_spans', [{'start': _ts(5.0), 'end': _ts(5.0)}]),
        (SEND_BLOCKED, 'not-a-list'),
        (SEND_BLOCKED, [{'start': 'not-a-date', 'end': _ts(5.0)}]),
    ],
)
def test_malformed_cut_spans_fail_closed_on_origin_and_target(world, where, field, bad_value):
    origin_row, target_row = _merge_origin_to_target(world)
    (origin_row if where == 'origin' else target_row)[field] = bad_value
    result = save(guard=go_session_audio.SaverGuard(0, 0))
    assert result == {'blocked': 1}
    assert not world.stored and not world.fetches
    assert world.states == {} and world.finished == 0


@pytest.mark.parametrize('where', ['origin', 'target'])
@pytest.mark.parametrize('flag', ['v3_audio_erased', 'v3_audio_purge_pending', 'record_audio_removal_pending'])
def test_audio_erasure_flags_block_without_writing(world, where, flag):
    origin_row, target_row = _merge_origin_to_target(world)
    (origin_row if where == 'origin' else target_row)[flag] = True
    result = save(guard=go_session_audio.SaverGuard(0, 0))
    assert result == {'blocked': 1}
    assert not world.stored and not world.fetches
    assert world.states == {} and world.finished == 0


@pytest.mark.parametrize('use_guard', [False, True])
@pytest.mark.parametrize(
    'mutation',
    [
        lambda row: row.__setitem__('deleted_spans', [_span(0.0, 10.0)]),
        lambda row: row.__setitem__(SEND_BLOCKED, [_span(0.0, 10.0)]),
        lambda row: row.__setitem__('deleted_spans', 'corrupt'),
        lambda row: row.__setitem__('v3_audio_erased', True),
    ],
)
def test_live_recheck_before_upload_blocks_cut_written_after_encoding(world, monkeypatch, use_guard, mutation):
    flipped = []
    encode = storage.encode_pcm_to_opus

    def encode_then_cut(*args, **kwargs):
        opus = encode(*args, **kwargs)
        if not flipped:
            flipped.append(True)
            mutation(world.row)
        return opus

    monkeypatch.setattr(storage, 'encode_pcm_to_opus', encode_then_cut)
    guard = go_session_audio.SaverGuard(0, 0) if use_guard else None
    result = save(guard=guard)
    assert flipped == [True]
    assert result == {'blocked': 1}
    assert not world.stored
    assert world.states == {} and world.finished == 0


@pytest.mark.parametrize('field', ['deleted_spans', SEND_BLOCKED])
@pytest.mark.parametrize('use_guard', [False, True])
def test_cut_landing_during_cached_window_erases_overlapping_upload(world, monkeypatch, field, use_guard):
    # Freeze clock inside ALLOWED_SECONDS so piece 1 does not trigger a fresh _allow_upload;
    # the post-write cut check must detect the new cut on piece 0 and erase its generation.
    monkeypatch.setattr(go_session_audio.time, 'monotonic', lambda: 100.0)
    cut_written = []

    def after_upload(cid, start):
        if start == START and not cut_written:
            cut_written.append(start)
            world.row[field] = [_span(0.0, 10.0)]

    world.bucket.after = after_upload
    guard = go_session_audio.SaverGuard(0, 0) if use_guard else None
    result = save(guard=guard)
    assert cut_written == [START]
    assert result['blocked'] == 1
    assert result.get('stored', 0) == 1  # Piece 0 erased; adjacent piece 1 kept.
    assert len(world.stored) == 1
    assert not any(f'{START:.3f}' in name for name in world.stored)
    assert world.states == {KEYS[1]: 'saved'}
    assert world.finished == 0
    assert world.relisted == [(UID, CID)]


def test_read_back_treats_concurrent_cut_as_gone_without_stopping_pod(world, monkeypatch):
    guard = go_session_audio.SaverGuard(0, 1)
    metric = go_session_audio.CHECKED.labels('gone')
    before = list(metric.collect())[0].samples[0].value
    world.chunks = world.chunks[:1]

    def race(*args):
        world.row['deleted_spans'] = [_span(0.0, 10.0)]
        return 'missing'

    monkeypatch.setattr(go_session_audio, '_read_back', race)
    result = save(guard=guard)
    assert not guard.reason
    assert list(metric.collect())[0].samples[0].value == before + 1
    assert result == {'blocked': 1}
    assert not world.stored
    assert world.states == {} and world.finished == 0


def test_line_sliced_piece_keeps_surviving_slice_and_skips_cut_slice(world):
    # Piece 0 has two segments: a0 [START+1, START+2) and a1 [START+3, START+4).
    # Force line-slicing (segments=3 > 2 retained) and cut only [START+3, START+5).
    world.chunks[0]['segments'] = 3
    world.row['deleted_spans'] = [_span(3.0, 5.0)]
    result = save(guard=go_session_audio.SaverGuard(0, 0))
    assert result == {'stored': 2, 'saved': 1}
    assert any(f'{START + 1.0:.3f}' in name for name in world.stored)
    assert not any(f'{START + 3.0:.3f}' in name for name in world.stored)
    assert world.finished == 1


def test_cut_racing_publish_erases_upload_keeps_owed_and_does_not_wake_old_recording(world, monkeypatch):
    # Old recording (recording=True; fixture started_at is already in the past): cut lands during quiet listing.
    world.row['recording'] = True
    world.chunks = world.chunks[:1]

    def cut_during_publish(*args, **kwargs):
        world.row['deleted_spans'] = [_span(0.0, 10.0)]
        return 'cut'

    monkeypatch.setattr(go_session_audio.go_session_audio_listing, 'publish', cut_during_publish)
    result = save(guard=go_session_audio.SaverGuard(0, 0))
    assert result == {'stored': 0, 'blocked': 1}
    assert not world.stored
    assert world.states == {} and world.finished == 0
    assert world.relisted == []
    assert [path for path in world.client.rows if path[0] == 'session_audio_purge_jobs']


def test_successful_cut_delete_persists_then_retires_cut_job(world, monkeypatch):
    world.chunks = world.chunks[:1]
    world.bucket.after = lambda *_: world.row.update(deleted_spans=[_span(0.0, 10.0)])
    queue = conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION
    events: list[str] = []
    real_owe_cut = session_audio_purge_jobs.owe_cut
    real_delete = go_session_audio.audio_purge.delete_generation
    real_retire = session_audio_purge_jobs.retire

    def track_owe_cut(*args, **kwargs):
        events.append('owe_cut')
        return real_owe_cut(*args, **kwargs)

    def track_delete(blob):
        events.append('delete')
        assert any(p[0] == queue and 'cut' in row for p, row in world.client.rows.items())
        return real_delete(blob)

    def track_retire(job):
        events.append('retire')
        return real_retire(job)

    monkeypatch.setattr(session_audio_purge_jobs, 'owe_cut', track_owe_cut)
    monkeypatch.setattr(go_session_audio.audio_purge, 'delete_generation', track_delete)
    monkeypatch.setattr(session_audio_purge_jobs, 'retire', track_retire)
    assert save(guard=go_session_audio.SaverGuard(0, 0))['blocked'] == 1
    assert not world.stored
    assert events == ['owe_cut', 'delete', 'retire']
    assert not [p for p, row in world.client.rows.items() if p[0] == queue and 'cut' in row]
    assert sum(path[0] == queue for path in world.client.rows) == 1


def test_non_raced_save_never_writes_cut_job(world, monkeypatch):
    world.chunks = world.chunks[:1]
    monkeypatch.setattr(session_audio_purge_jobs, 'owe_cut', lambda *_: pytest.fail('unexpected cut job'))
    assert save(guard=go_session_audio.SaverGuard(0, 0))['stored'] == 1


@pytest.mark.parametrize('replaced', [False, True])
def test_failed_cut_delete_redrives_only_the_uploaded_generation(world, monkeypatch, replaced):
    monkeypatch.setattr(go_session_audio.time, 'monotonic', lambda: 100.0)
    world.row['recording'] = True
    world.chunks = world.chunks[:1]
    world.bucket.after = lambda *_: world.row.update(deleted_spans=[_span(0.0, 10.0)])
    attempts = []

    def fail(blob):
        attempts.append(blob)
        raise RuntimeError('gcs unavailable')

    with monkeypatch.context() as patch:
        patch.setattr(go_session_audio.audio_purge, 'delete_generation', fail)
        with pytest.raises(RuntimeError, match='gcs unavailable'):
            save(guard=go_session_audio.SaverGuard(0, 0))
    first, second = attempts
    assert first is second and world.finished == 0
    queue = conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION
    (path,) = [p for p, row in world.client.rows.items() if p[0] == queue and 'cut' in row]
    assert world.client.rows[path]['cut'] == {
        'cid': CID,
        'bucket': world.bucket.name,
        'name': first.name,
        'generation': first.generation,
    }
    if replaced:
        world.bucket.generations[first.name] += 1

    def missing(**kwargs):
        raise go_session_audio.NotFound('old generation gone')

    def versioned(name, *, generation):
        assert (name, generation) == (first.name, first.generation)
        if replaced:
            monkeypatch.setattr(first, 'reload', missing)
        return first

    monkeypatch.setattr(world.bucket, 'blob', versioned)
    job = path[-1]
    claim = conversation_batch_purge_jobs.claim_dispatch(job, collection=queue, firestore_client=world.client)
    assert claim is not None

    def erase(*_):
        pytest.fail('unexpected prefix purge')

    with pytest.raises(RuntimeError, match='cut purge callback not configured'):
        session_audio_purge_jobs.run(job, claim[0], erase=erase, firestore_client=world.client)
    assert path in world.client.rows
    assert (
        session_audio_purge_jobs.run(
            job,
            claim[0],
            erase=erase,
            erase_cut=go_session_audio.erase_cut_generation,
            firestore_client=world.client,
        )
        == 'erased'
    )
    assert (first.name in world.bucket.names) == replaced
    assert path not in world.client.rows and not world.relisted
    assert (
        session_audio_purge_jobs.run(
            job,
            claim[0],
            erase=erase,
            erase_cut=go_session_audio.erase_cut_generation,
            firestore_client=world.client,
        )
        == 'missing'
    )


def test_failed_cut_erasure_retains_generation_and_obligation(world, monkeypatch):
    monkeypatch.setattr(go_session_audio.time, 'monotonic', lambda: 100.0)
    world.chunks = world.chunks[:1]
    world.bucket.after = lambda cid, start: world.row.__setitem__('deleted_spans', [_span(0.0, 10.0)])
    attempts = []

    def fail_once(blob):
        attempts.append(blob.generation)
        if len(attempts) == 1:
            raise RuntimeError('transient gcs delete error')

    monkeypatch.setattr(go_session_audio.audio_purge, 'delete_generation', fail_once)
    with pytest.raises(RuntimeError, match='transient gcs delete error'):
        save(guard=go_session_audio.SaverGuard(0, 0))
    # First attempt raised inside _run; Save.run's except BaseException retried the tracked generation.
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert world.finished == 0
    assert [path for path in world.client.rows if path[0] == 'session_audio_purge_jobs']


def test_non_guard_allow_cut_fails_closed_when_row_missing_after_encoding(world, monkeypatch):
    encode = storage.encode_pcm_to_opus
    removed = []

    def encode_then_remove(*args, **kwargs):
        opus = encode(*args, **kwargs)
        if not removed:
            removed.append(True)
            world.client.rows.pop(('users', UID, 'conversations', CID))
        return opus

    monkeypatch.setattr(storage, 'encode_pcm_to_opus', encode_then_remove)
    result = save(guard=None)
    assert removed == [True]
    assert result == {'blocked': 1}
    assert not world.stored
    assert world.states == {} and world.finished == 0


def test_checked_and_pieces_counters_preinitialize_all_outcomes():
    checked_outcomes = {
        sample.labels['outcome']
        for family in go_session_audio.CHECKED.collect()
        for sample in family.samples
        if sample.name == 'omi_go_session_audio_checked_total'
    }
    assert {'equal', 'different', 'missing', 'gone', 'unreadable'} <= checked_outcomes
    piece_outcomes = {
        sample.labels['outcome']
        for family in go_session_audio.PIECES.collect()
        for sample in family.samples
        if sample.name == 'omi_go_session_audio_chunks_total'
    }
    assert {'deleted_span', 'send_blocked', 'erased'} <= piece_outcomes
