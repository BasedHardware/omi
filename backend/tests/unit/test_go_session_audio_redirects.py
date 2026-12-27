"""Go Batch playable audio for conversations that were merged away, are merging or were deleted while it was owed.

What a save owes for audio it uploads is in ``test_go_session_audio_purge.py``.
"""

from datetime import datetime, timezone

import pytest

from database.legal_holds import DestructiveOperationInProgress
from tests.unit.test_go_session_audio import CID, KEYS, SESSION, START, UID, _segment, save, world  # noqa: F401
from utils.batch_pipeline import go_session_audio, piece_audio
from utils.other import storage

SURVIVOR = 'survivor'


def _rows(world):
    return world.client.rows


def _merge(world, survivor_row=None, *, keep_source=False):
    """Turn the Go conversation into a merged-away source that points at its survivor."""
    source = _rows(world)[('users', UID, 'conversations', CID)]
    survivor = {**source, 'id': SURVIVOR, 'sync_merged_from': [CID], **(survivor_row or {})}
    survivor.pop('sync_batch_session_id', None)
    survivor.pop('deleted', None)
    _rows(world)[('users', UID, 'conversations', SURVIVOR)] = survivor
    if not keep_source:
        source.clear()
    source.update(
        {'id': CID, 'deleted': True, 'discarded': True, 'sync_merged_into': SURVIVOR, 'sync_batch_session_id': SESSION}
    )
    return survivor


@pytest.fixture
def uploads(world, monkeypatch):
    """Uploads recorded by conversation; any direct delete of audio by the save is a failure."""
    seen = []

    def uploaded(cid, timestamp):
        seen.append((cid, f'{timestamp:.3f}'))
        if getattr(world, 'after_upload', None):
            world.after_upload(len(seen))

    def delete(*_args, **_options):
        raise AssertionError('the save must never delete audio')

    world.bucket.after = uploaded
    monkeypatch.setattr(storage, 'delete_conversation_chunks', delete)
    monkeypatch.setattr(storage, 'delete_privacy_conversation_audio', delete)
    world.uploads = seen
    return world


def test_a_merged_conversation_saves_into_its_survivor_with_the_survivors_settings(uploads):
    _merge(uploads, {'data_protection_level': 'enhanced', 'private_cloud_sync_enabled': True})
    assert save() == {'stored': 2, 'saved': 1}
    assert {cid for cid, _ in uploads.uploads} == {SURVIVOR}
    assert {level for _, level in uploads.stored.values()} == {'enhanced'}
    assert uploads.finished == 1 and uploads.projected == [(UID, SURVIVOR)]


def test_nothing_is_written_into_a_survivor_on_the_leave_out_list(uploads):
    _merge(uploads)
    uploads.listed = {SURVIVOR}
    assert save() == {'left_out': 1}
    assert uploads.checked == [SURVIVOR]  # workerd itself knows only the session's own conversation.
    assert uploads.uploads == [] and uploads.states == {} and uploads.finished == 0


def test_a_survivor_that_is_merged_on_while_workerd_is_asked_is_not_called_left_out(uploads):
    survivor = _merge(uploads)
    uploads.listed = {SURVIVOR}
    uploads.on_settle = lambda: survivor.update(status='merging', merge_job_id='job')
    assert save() == {'merging': 1} and uploads.fetches == []


@pytest.mark.parametrize('found', ['present', 'staged_missing', 'no_words'])
@pytest.mark.parametrize('when', ['before the save', 'during it'])
def test_nothing_is_listed_or_recorded_for_a_survivor_on_the_leave_out_list(uploads, found, when):
    _merge(uploads)
    if found == 'present':
        save()  # Broken off before it was recorded.
        uploads.states.clear()
    elif found == 'staged_missing':
        uploads.staged.clear()
    else:
        for chunk in uploads.chunks:
            chunk['segments'] = 0
    uploads.projected.clear()
    uploads.checked.clear()
    uploads.finished = 0

    def listed(*_args):
        uploads.listed = {SURVIVOR}

    if when == 'before the save':
        listed()
    elif found == 'no_words':
        uploads.on_settle = listed
    else:
        uploads.on_fetch = listed
    before = len(uploads.fetches)
    answer = save()
    assert answer['left_out'] == 1 and uploads.states == {} and uploads.finished == 0 and uploads.projected == []
    assert set(uploads.checked) == {SURVIVOR}
    if when == 'before the save':  # It stays owed and is asked for again and again: that may cost and count nothing.
        assert answer == {'left_out': 1} and len(uploads.fetches) == before and len(uploads.checked) == 1


@pytest.mark.parametrize('listed', [False, True])
@pytest.mark.parametrize('refusal', ['row_sync_off', 'unlisted_card', 'sync_off'])
def test_workerd_is_asked_about_the_survivor_also_when_the_save_is_refused_before_it_begins(uploads, refusal, listed):
    survivor = _merge(uploads, {'private_cloud_sync_enabled': False} if refusal == 'row_sync_off' else None)
    survivor['v3_derived'] = refusal == 'unlisted_card'
    uploads.user['private_cloud_sync_enabled'] = refusal != 'sync_off'
    uploads.listed = {SURVIVOR} if listed else set()
    assert save()['left_out' if listed else refusal] == 1
    assert uploads.checked == [SURVIVOR] and uploads.finished == (0 if listed else 1)
    assert uploads.states == ({} if listed else dict.fromkeys(KEYS, refusal))


def test_a_merge_that_starts_during_a_save_that_writes_nothing_keeps_the_audio_owed(uploads):
    uploads.staged.clear()
    uploads.on_fetch = lambda *_args: uploads.row.update(status='merging', merge_job_id='job')
    assert save()['merging'] == 1
    assert uploads.projected == [] and uploads.states == {} and uploads.finished == 0


def test_a_chain_of_merges_is_followed(uploads):
    _merge(uploads)
    _rows(uploads)[('users', UID, 'conversations', SURVIVOR)].update({'deleted': True, 'sync_merged_into': 'final'})
    _rows(uploads)[('users', UID, 'conversations', 'final')] = {
        **_rows(uploads)[('users', UID, 'conversations', SURVIVOR)],
        'id': 'final',
        'deleted': False,
    }
    _rows(uploads)[('users', UID, 'conversations', 'final')].pop('sync_merged_into')
    assert save() == {'stored': 2, 'saved': 1}
    assert {cid for cid, _ in uploads.uploads} == {'final'}


@pytest.mark.parametrize(
    'breakage', ['missing survivor', 'tombstoned survivor', 'deleted survivor', 'loop', 'other owner', 'too long']
)
def test_a_broken_redirect_keeps_the_audio_owed(uploads, breakage):
    _merge(uploads)
    survivor = _rows(uploads)[('users', UID, 'conversations', SURVIVOR)]
    if breakage == 'missing survivor':
        del _rows(uploads)[('users', UID, 'conversations', SURVIVOR)]
    elif breakage == 'tombstoned survivor':
        _rows(uploads)[('users', UID, 'deleted_conversations', SURVIVOR)] = {'deleted': True}
    elif breakage == 'deleted survivor':
        survivor['deleted'] = True
    elif breakage == 'loop':
        survivor.update({'deleted': True, 'sync_merged_into': CID})
    elif breakage == 'other owner':
        survivor['owner_uid'] = 'someone-else'
    else:
        for hop in range(40):
            nxt = f'hop{hop}'
            _rows(uploads)[('users', UID, 'conversations', SURVIVOR if hop == 0 else f'hop{hop - 1}')].update(
                {'deleted': True, 'sync_merged_into': nxt}
            )
            _rows(uploads)[('users', UID, 'conversations', nxt)] = {'id': nxt}
    assert save() == {'redirect_unresolved': 1}
    assert uploads.finished == 0 and uploads.stored == {}


@pytest.mark.parametrize('where', ['source without redirect', 'tombstoned source', 'absent'])
def test_a_deleted_conversation_is_gone_and_the_save_deletes_nothing(uploads, where):
    uploads.bucket.names.add(
        f'chunks/{UID}/{CID}/1790000000.000.opus'
    )  # Left by an earlier request that was cut short.
    if where == 'source without redirect':
        _rows(uploads)[('users', UID, 'conversations', CID)].update({'deleted': True})
    elif where == 'tombstoned source':
        _merge(uploads)
        _rows(uploads)[('users', UID, 'deleted_conversations', CID)] = {'deleted': True}
    else:
        del _rows(uploads)[('users', UID, 'conversations', CID)]
    assert save() == {'gone': 1}
    assert uploads.finished == 1 and uploads.uploads == []
    assert set(uploads.stored) == {'1790000000.000'}  # Only the delete path erases audio.


def test_a_merge_running_before_the_save_keeps_the_audio_owed(uploads):
    uploads.row.update(status='merging', merge_job_id='job')
    assert save() == {'merging': 1}
    assert uploads.finished == 0 and uploads.uploads == [] and uploads.stored == {}
    uploads.row.pop('status')
    assert save() == {'merging': 1}  # The job id alone is a running merge.
    uploads.row.pop('merge_job_id')
    assert save() == {'stored': 2, 'saved': 1}


def test_a_merge_that_starts_during_the_save_keeps_the_audio_owed(uploads):
    uploads.after_upload = lambda number: uploads.row.update(status='merging', merge_job_id='job')
    assert save()['merging'] == 1
    assert uploads.finished == 0 and uploads.projected == []


def test_a_merge_that_finishes_during_the_save_stores_into_the_survivor_on_the_retry(uploads):
    uploads.after_upload = lambda number: _merge(uploads) if number == 1 else None
    out = save()
    assert out['target_changed'] == 1 and uploads.finished == 0
    uploads.after_upload = None
    uploads.bucket.names.clear()  # The merge removed the source's audio.
    assert save() == {'stored': 2, 'saved': 1}
    assert {cid for cid, _ in uploads.uploads[-2:]} == {SURVIVOR} and uploads.finished == 1


def test_a_survivor_that_kept_none_of_a_pieces_text_leaves_it_visible_and_owed(uploads):
    survivor = _merge(uploads)
    segments = survivor['transcript_segments']
    survivor['transcript_segments'] = []
    assert save() == {'no_retained_text': 2, 'saved': 1}
    assert uploads.states == dict.fromkeys(KEYS, 'no_retained_text') and uploads.stored == {}
    survivor['transcript_segments'] = segments  # The next save of the session finds the text back.
    assert save() == {'stored': 2, 'saved': 1} and uploads.states == dict.fromkeys(KEYS, 'saved')


def test_an_account_wipe_during_the_save_stops_it_and_leaves_an_erasure_owed(uploads):
    class RealBucket(type(uploads.bucket)):
        __module__ = 'google.cloud.storage.bucket'  # The account fence covers real buckets only.

    uploads.bucket.__class__ = RealBucket
    wipe = {('account_deletions', UID): {'wipe_status': 'running'}}
    uploads.after_upload = lambda number: _rows(uploads).update(wipe)
    with pytest.raises(DestructiveOperationInProgress) as raised:
        save()
    assert go_session_audio.transient(raised.value) and len(uploads.uploads) == 1
    assert uploads.finished == 0 and uploads.states == {} and uploads.projected == []
    owed = [row for path, row in _rows(uploads).items() if path[0] == 'session_audio_purge_jobs']
    assert [row['conversation_ids'] for row in owed] == [[CID]]  # Outlives the wipe, and erases what landed.


def test_a_segment_a_float_before_its_chunk_start_is_still_stored(uploads):
    chunk = uploads.chunks[1]  # One segment, b0, that starts exactly at the chunk start.
    chunk['capture_start'] = START + 11.0 + 2e-7
    chunk['capture_end'] = chunk['capture_start'] + 10
    assert save() == {'stored': 2, 'saved': 1}
    assert len(uploads.uploads) == 2


@pytest.mark.parametrize('offset, kept', [(2e-7, True), (0.0009, True), (0.0011, False)])
def test_retained_segments_allow_about_a_millisecond(offset, kept):
    row = {'started_at': datetime.fromtimestamp(START, timezone.utc)}
    segment = {**_segment(KEYS[0], 's', 5.0, 6.0), 'unit': f'final:batch:{KEYS[0]}', 'split_piece': False}
    capture = START + 5.0 + offset
    got = piece_audio.retained_segments(row, [segment], capture, capture + 10, segment['unit'])
    assert bool(got) is kept
    assert not got or got[0]['start'] == 0.0
