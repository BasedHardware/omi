"""Run only with a loopback Firestore emulator and synthetic held units."""

from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

from google.cloud import firestore
import pytest

from database import conversations, home_feed, review_store
from database._client import get_firestore_client
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreStore
from utils.conversations.recorded_time import conversation_span
from utils.sync import held_local_replay as replay

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')),
    reason='requires loopback Firestore emulator',
)


# When the held piece was recorded: the phone counts its lines from here, wherever the conversation starts.
PIECE = datetime(2026, 12, 10, 23, 39, 13, 458000, tzinfo=timezone.utc)


def _span(start, end):
    return {
        'conversation_id': 'card',
        'start': PIECE + timedelta(seconds=start),
        'end': PIECE + timedelta(seconds=end),
    }


@pytest.fixture
def held():
    client = get_firestore_client()
    uid = uuid4().hex
    store = FirestoreStore('batch_pipeline_test_' + uid, firestore_client=client)
    user = client.collection('users').document(uid)
    user.set({'data_protection_level': 'standard', 'private_cloud_sync_enabled': True})
    cid = replay.deterministic_conversation_id(uid, 'session')
    target = user.collection('conversations').document(cid)
    tombstone = user.collection('deleted_conversations').document(cid)
    target.set(
        conversations.encode_conversation_for_write(
            uid,
            {
                'id': cid,
                'status': 'completed',
                'recording': True,
                'home_hidden': True,
                'data_protection_level': 'standard',
                'transcript_segments': [],
                'structured': {'custom': 'keep'},
                'starred': True,
                'custom': {'untouched': 1},
            },
        )
    )
    job = client.collection(store.namespace + '_jobs').document('one')
    job.set({'segment_id': 'one', 'owner_id': uid, 'state': 'allowance_held'})
    hold = client.collection(store.namespace + '_allowance_holds').document(replay.owner_key_for(uid))
    hold.set({'held_count': 1, 'active': True, 'owner_id': uid})
    invalidations = []

    def commit(*, explicit=True, end=1):
        return replay.commit_held_local_transcript(
            uid,
            segment_ids=['one'],
            client_session_id='session',
            target_conversation_id=cid if explicit else None,
            segments=[{'text': 'synthetic', 'start': 0, 'end': end}],
            store=store,
            invalidate_cache=invalidations.append,
        )

    return commit, target, tombstone, job, hold, invalidations


@pytest.mark.parametrize(
    'race',
    [
        'erase',
        'retry',
        'tombstone',
        'soft_delete',
        'part',
        'edit',
        'null',
        'false',
        'in_progress',
        'owner',
        'account',
    ],
)
def test_rejoin_race(held, monkeypatch, race):
    commit, target, tombstone, job, hold, invalidations = held
    if race == 'retry':
        # A previous standalone create saved the receipt but failed before releasing the unit.
        target.update({'local_replay_unit_ids': ['one']})
    original = replay.dedupe_and_merge_segments
    after = []

    def concurrent_edit(*args):
        batch = get_firestore_client().batch()
        if race in ('erase', 'retry'):
            batch.delete(target)
            batch.create(tombstone, {'erased': True})
        elif race == 'tombstone':
            batch.create(tombstone, {'erased': True})
        elif race == 'owner':
            batch.update(job, {'owner_id': 'other'})
        elif race == 'account':
            batch.set(
                get_firestore_client().collection('account_deletions').document(target.parent.parent.id),
                {'wipe_status': 'pending'},
            )
        else:
            batch.update(
                target,
                {
                    'soft_delete': {'deleted': True},
                    'part': {'deleted_spans': [_span(0, 1)]},
                    'edit': {'starred': False},
                    'null': {'retained_without_transcription_at': None},
                    'false': {'retained_without_transcription_at': False},
                    'in_progress': {'status': 'in_progress'},
                }[race],
            )
        batch.commit()
        after.append(target.get())
        return original(*args)

    monkeypatch.setattr(replay, 'dedupe_and_merge_segments', concurrent_edit)
    with pytest.raises((replay.HeldUnitNotFound, replay.HeldUnitConflict)):
        commit(explicit=race != 'retry')
    assert target.get().update_time == after[0].update_time
    assert target.get().to_dict() == after[0].to_dict()
    assert tombstone.get().exists == (race in ('erase', 'retry', 'tombstone'))
    assert 'local_replay_conversation_id' not in job.get().to_dict()
    assert hold.get().get('held_count') == 1
    assert not invalidations


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_rejoin_control_and_lost_response(held, level):
    commit, target, tombstone, job, hold, invalidations = held
    uid = target.parent.parent.id
    job.update({'projection_binding': {'record_origin': True, 'owner_id': uid}, 'conversation_id': target.id})
    target.update({'data_protection_level': level})
    assert commit(explicit=False).outcome == 'committed'
    saved = target.get()
    row = saved.to_dict()
    assert row['home_list_visible'] and not row['recording']
    assert row['custom'] == {'untouched': 1} and row['starred'] and row['structured']['custom'] == 'keep'
    assert row['local_replay_unit_ids'] == ['one']
    assert job.get().get('local_replay_conversation_id') == target.id
    assert hold.get().get('held_count') == 0
    assert isinstance(row['transcript_segments'], str if level == 'enhanced' else bytes)
    assert len(conversations.decode_transcript_segments_verified(uid, row['transcript_segments'], True)) == 1
    assert commit().outcome == 'already_committed'
    assert target.get().update_time == saved.update_time
    batch = get_firestore_client().batch()
    batch.delete(target)
    batch.create(tombstone, {'erased': True})
    batch.commit()
    with pytest.raises(replay.HeldUnitNotFound):
        commit()
    assert not target.get().exists and tombstone.get().exists
    assert len(invalidations) == 1


@pytest.mark.parametrize(
    'change',
    [
        {'retained_without_transcription_at': None},
        {'retained_without_transcription_at': False},
        {'local_replay_unit_ids': []},
        {'status': 'in_progress'},
    ],
)
def test_stale_job_receipt_is_not_an_acknowledgement(held, change):
    commit, target, _, job, hold, invalidations = held
    job.update({'state': 'privacy_blocked', 'local_replay_conversation_id': target.id})
    target.update({'local_replay_unit_ids': ['one'], **change})
    prior = target.get()
    with pytest.raises(replay.HeldUnitConflict):
        commit()
    assert target.get().update_time == prior.update_time
    assert hold.get().get('held_count') == 1 and not invalidations


def test_privacy_refusal_at_flush_rolls_back_rejoin_and_receipts(held):
    commit, target, _, job, hold, invalidations = held
    job.update({'privacy_generation': 99})
    before = [ref.get().update_time for ref in (target, job, hold)]
    with pytest.raises(BatchPrivacyBlocked):
        commit()
    assert [ref.get().update_time for ref in (target, job, hold)] == before
    assert not invalidations


def test_corrected_overlap_preserves_original_and_held_job(held):
    commit, target, _, job, hold, invalidations = held
    uid = target.parent.parent.id
    original = {'id': 'old', 'start': 0, 'end': 1, 'text': 'synthetic'}
    entry = {
        'segment_index': 0,
        'segment_id': 'old',
        'start': 0,
        'kind': 'transcript',
        'before': 'synthetic',
        'after': 'corrected',
        'undone': False,
    }
    target.update(
        {
            **conversations.encode_conversation_for_write(uid, {'transcript_segments': [original]}),
            'has_transcript_corrections': True,
            'transcript_correction_overlay': review_store.encode_doc(uid, {'source': [entry]}),
        }
    )
    projected = conversations.get_conversation(uid, target.id)
    assert projected['transcript_segments'][0]['text'] == 'corrected'
    before = [ref.get().update_time for ref in (target, job, hold)]
    with pytest.raises(replay.HeldUnitConflict):
        commit()
    assert [ref.get().update_time for ref in (target, job, hold)] == before
    assert job.get().get('state') == 'allowance_held'
    assert 'local_replay_conversation_id' not in job.get().to_dict()
    assert 'local_replay_unit_ids' not in target.get().to_dict()
    assert not invalidations


def _compact_card(uid):
    client = get_firestore_client()
    for _ in range(5):
        if home_feed.prepare(uid, firestore_client=client)['ready']:
            break
    (card,) = home_feed.feed(uid, firestore_client=client)['items']
    return card


def test_compact_home_keeps_existing_summary_after_rejoin(held):
    commit, target, *_ = held
    uid = target.parent.parent.id
    structured = {'title': 'Project notes', 'overview': 'The team agreed on dates.', 'custom': 'keep'}
    target.update(
        {
            'started_at': datetime(2026, 12, 22, tzinfo=timezone.utc),
            'structured': structured,
            'record_projection_revision': 'ready',
        }
    )
    assert commit().outcome == 'committed'
    saved = target.get().to_dict()
    assert saved['structured'] == structured
    card = _compact_card(uid)
    assert card['title'] == structured['title']
    assert card['preview'] == structured['overview']
    assert card['summary_available']
    assert saved['home_content_invalidated'] is False


def test_extended_recording_reaches_home_in_same_commit_as_receipts(held):
    commit, target, _, job, hold, _ = held
    uid = target.parent.parent.id
    start = datetime(2026, 12, 22, tzinfo=timezone.utc)
    arrival = start + timedelta(hours=2)
    target.update(
        {
            'started_at': start,
            'recorded_start': start,
            'recorded_end': start + timedelta(seconds=2),
            'arrival_at': arrival,
            'clock': 'live_capture',
            'record_projection_revision': 'ready',
            **conversations.encode_conversation_for_write(
                uid, {'transcript_segments': [{'id': 'first', 'text': 'earlier', 'start': 0, 'end': 2}]}
            ),
        }
    )
    job.update({'capture_at': start.timestamp(), 'duration_seconds': 80})
    assert commit(end=75).outcome == 'committed'
    saved = target.get()
    assert saved.update_time == job.get().update_time == hold.get().update_time
    span = conversation_span(saved.to_dict())
    assert span.recorded_start == start
    assert span.recorded_end == start + timedelta(seconds=75)
    assert span.arrival_at == arrival and span.clock == 'live_capture'
    assert _compact_card(uid)['finished_at'] == span.recorded_end


@pytest.fixture
def recording(held):
    """A recorder's recording with one line, and its held piece, whose words only the phone has."""
    _, target, _, job, hold, invalidations = held
    uid = target.parent.parent.id
    job.update(
        {
            'projection_binding': {'record_origin': True, 'owner_id': uid},
            'conversation_id': target.id,
            'owner_key': replay.owner_key_for(uid),
            'capture_at': PIECE.timestamp(),
            'duration_seconds': 10.0,
        }
    )
    line = {'id': 'server', 'text': 'server line', 'start': 0.0, 'end': 2.0, 'speaker': 'SPEAKER_00', 'is_user': False}
    raw = conversations.encode_conversation_for_write(uid, {'transcript_segments': [line]}, 'standard')
    target.update({**raw, 'started_at': PIECE - timedelta(seconds=100), 'structured': {}})

    def send(*lines, explicit_start=True, units=('one',), session='session', at=PIECE):
        return replay.commit_held_local_transcript(
            uid,
            segment_ids=list(units),
            client_session_id=session,
            started_at=at if explicit_start else None,
            segments=[{'text': f'{start} to {end}', 'start': start, 'end': end} for start, end in lines],
            store=FirestoreStore('batch_pipeline_test_' + uid, firestore_client=get_firestore_client()),
            invalidate_cache=invalidations.append,
        )

    return send, target, job, hold


def _delete(target, *cards, at=60, **mark):
    """The owner's delete marks, ``at`` seconds after the held piece began."""
    for card in cards:
        marks = target.parent.parent.collection('deleted_conversations')
        marks.document(card).set({'conversation_id': card, 'deleted_at': PIECE + timedelta(seconds=at), **mark})


def _lines(reference):
    row = reference.get().to_dict()
    uid = reference.parent.parent.id
    segments = conversations.decode_transcript_segments_verified(uid, row['transcript_segments'], True)
    return [line['text'] for line in segments]


def _apart(target):
    """The conversations that hold what the owner did not delete, oldest first: their references."""
    rows = [doc for doc in target.parent.stream() if doc.to_dict().get('local_replay_unit_ids') and doc.id != target.id]
    return [doc.reference for doc in sorted(rows, key=lambda doc: doc.get('started_at'))]


def _shown(reference):
    """What the app's own request for the conversation returns."""
    from fastapi import HTTPException
    from routers.conversations import _get_valid_conversation_by_id

    try:
        row = _get_valid_conversation_by_id(
            reference.parent.parent.id, reference.id, follow_sync_bridge=True, allow_hidden_history=True
        )
    except HTTPException as error:
        return error.status_code
    return [line['text'] for line in row['transcript_segments']]


def _counted(outcome):
    return replay.HELD_REPLAY_DELETED_TEXT.labels(outcome=outcome)._value.get()


def _card(target, card, start, end):
    """A conversation cut from the recording, and its claim there."""
    claim = {**_span(start, end), 'conversation_id': card}
    target.parent.document(card).set(
        {
            'id': card,
            'v3_derived': True,
            'status': 'completed',
            'started_at': claim['start'],
            'finished_at': claim['end'],
            'v3_recording_ids': [target.id],
        }
    )
    return claim


OTHER = {**_span(-100, -90), 'conversation_id': 'other'}


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
@pytest.mark.parametrize('explicit_start', [True, False])
def test_a_deleted_part_does_not_return_and_the_rest_is_not_lost(recording, explicit_start, field):
    send, target, job, hold = recording
    _delete(target, 'card')
    target.update({field: [_span(3, 5), _span(7, 8)], 'claims': [OTHER]})
    before, counted = target.get(), _counted('part_left_out')
    lines = [(8, 10), (1, 2.9), (1, 2.9), (2.9, 3.1), (3, 5), (3.5, 4), (4, 4), (4.9, 5.1), (5, 7), (5.5, 5.5), (6, 9)]
    answer = send(*lines, explicit_start=explicit_start)
    assert answer.outcome == 'committed' and answer.committed_segment_ids == ['one'] and answer.segment_count == 5
    # A released phone refuses an answer that names another conversation, and would send again.
    assert answer.conversation_id == target.id and not answer.rejoined_existing
    assert target.get().update_time == before.update_time
    (new,) = _apart(target)
    assert _lines(new) == ['1 to 2.9', '5 to 7', '5.5 to 5.5', '8 to 10']
    row = new.get().to_dict()
    assert row['started_at'] == PIECE + timedelta(seconds=1) and row['finished_at'] == PIECE + timedelta(seconds=10)
    segments = conversations.get_conversation(target.parent.parent.id, new.id)['transcript_segments']
    assert [(s['start'], s['end']) for s in segments] == [(0, pytest.approx(1.9)), (4, 6), (4.5, 4.5), (7, 9)]
    assert row['structured']['title'] == '1 to 2.9 5 to 7 5.5 to'
    assert row['structured']['overview'] == '1 to 2.9 5 to 7 5.5 to 5.5'
    assert row['local_replay_unit_ids'] == ['one'] and row['home_list_visible'] and not row['recording']
    assert job.get().get('local_replay_conversation_id') == new.id and hold.get().get('held_count') == 0
    assert _counted('part_left_out') == counted + 1


@pytest.mark.parametrize(
    'deleted, lines, stored',
    [
        # Really 0-1, 2-6, 4-4.5 and 6-8 seconds into the unit: two of them were deleted.
        ([(3, 5)], [(20, 21), (22, 26), (24, 24.5), (26, 28)], None),
        # Speech begins 30 seconds into the unit. The second line may lie before the deleted part, in it or after it.
        ([(100, 130)], [(30, 31), (135, 140), (200, 205)], None),
        ([(100, 130)], [(30, 31), (125, 126), (200, 205)], None),
        ([(100, 130)], [(125, 126)], None),
        ([(100, 130)], [(30, 31), (165, 170)], ['30 to 31', '165 to 170']),
        # Deleted wherever it was spoken within those 30 seconds.
        ([(100, 170)], [(30, 31), (135, 140), (200, 205)], ['30 to 31', '200 to 205']),
        ([(100, 170), (300, 380)], [(30, 31), (135, 140), (340, 345), (500, 505)], ['30 to 31', '500 to 505']),
        # One of two deleted parts at either end, and nothing deleted between them.
        ([(100, 106), (130, 140)], [(30, 31), (133, 134), (200, 205)], None),
    ],
)
def test_an_older_phone_keeps_its_units_while_a_line_is_in_doubt(recording, deleted, lines, stored):
    """It counts from the first unit of the group and may send the start of a later one, and nothing says which."""
    send, target, job, hold = recording
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(*part) for part in deleted], 'claims': [OTHER]})
    if stored:
        assert send(*lines, session='held-live-old').outcome == 'committed'
        assert [_lines(new) for new in _apart(target)] == [stored] and hold.get().get('held_count') == 0
        return
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send(*lines, session='held-live-old')
    assert job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1 and not _apart(target)


@pytest.mark.parametrize('gone', [False, True])
@pytest.mark.parametrize('session', ['session', 'held-live-old'])
@pytest.mark.parametrize('clock', [{'capture_at': 0}, {'invalid_capture_at': 0}, {'invalid_capture_at': None}])
def test_units_without_a_time_of_their_own_wait_when_something_was_deleted(recording, clock, session, gone):
    """A release writes its own time over one that is not valid, and the line then looks newer than the delete."""
    send, target, job, hold = recording
    _delete(target, target.id if gone else 'card')
    if gone:
        target.delete()
    else:
        target.update({'deleted_spans': [_span(3, 5)], 'claims': [OTHER]})
    row = job.get().to_dict()
    job.parent.document('two').set({**row, 'segment_id': 'two', **clock})
    hold.update({'held_count': 2})
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((20, 21), units=['one', 'two'], session=session)
    assert job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 2 and not _apart(target)


@pytest.mark.parametrize('session', ['session', 'held-live-old'])
def test_the_time_of_a_delete_is_compared_before_lines_move_to_the_clock_of_the_recording(recording, session):
    """The recording began 100 seconds before the unit. The owner deleted it after these lines."""
    send, target, job, hold = recording
    _delete(target, target.id, at=5)
    with pytest.raises(replay.HeldUnitNotFound):
        send((0, 1), session=session)
    assert job.get().get('state') == 'privacy_blocked' and hold.get().get('held_count') == 0


@pytest.mark.parametrize(
    'gone',
    [
        {'deleted_spans': [_span(-100, -95)]},
        {'deleted_spans': [_span(-100, -95)], 'v3_audio_purge_pending': True},
        {'send_blocked_spans': [_span(-100, -95)], 'claims': [_span(-100, -95)]},
        {'claims': [_span(-100, -95)]},
        {
            'deleted_spans': [_span(-100, -95)],
            'v3_audio_purge_retry_after': datetime.now(timezone.utc) + timedelta(days=9),
        },
    ],
    ids=['cut', 'erasure due', 'erasure waits', 'only the mark', 'erasure on a later date'],
)
@pytest.mark.parametrize('dated', [True, False])
def test_text_from_before_the_delete_of_the_last_conversation_is_refused_for_good(recording, gone, dated):
    send, target, job, hold = recording
    _delete(target, 'card', **({} if dated else {'deleted_at': None}))  # Then the mark's own time counts.
    target.update(gone)
    uid = target.parent.parent.id
    store = FirestoreStore(job.parent.id[: -len('_jobs')], firestore_client=get_firestore_client())
    assert len(replay.list_held_units(uid, store=store)['units']) == 1
    before, refused = target.get(), _counted('refused')
    with pytest.raises(replay.HeldUnitNotFound, match='target_conversation_not_found'):
        send((0, 1), (3, 4), (8, 9.5))
    assert target.get().update_time == before.update_time and not _apart(target)
    row = job.get().to_dict()
    assert row['state'] == 'privacy_blocked' and row['privacy_blocked_reason'] == 'conversation_deleted'
    assert 'local_replay_conversation_id' not in row and 'owner_cancelled_at' not in row
    assert hold.get().get('held_count') == 0 and hold.get().get('active') is False
    assert _counted('refused') == refused + 1

    # The phone asks for the list first and sends nothing that left it. A late copy of the request changes nothing.
    assert replay.list_held_units(uid, store=store)['units'] == []
    with pytest.raises(replay.HeldUnitConflict, match='unit_not_held'):
        send((0, 1), (3, 4), (8, 9.5))
    assert target.get().update_time == before.update_time and _counted('refused') == refused + 1


@pytest.mark.parametrize(
    'alive, kept', [((100, 200), []), ((60, 200), []), ((20, 200), ['30 to 31']), (None, ['30 to 31'])]
)
@pytest.mark.parametrize('cut', [True, False])
def test_newer_speech_does_not_open_the_time_before_the_delete(recording, alive, kept, cut):
    """The delete is at 60. Only a conversation from before it can own what was said in between."""
    send, target, job, hold = recording
    _delete(target, 'card')
    claim = (
        {**_span(*alive), 'conversation_id': 'newer'}
        if alive
        else {'conversation_id': 'newer', 'start': None, 'end': None}
    )
    spans = {'deleted_spans': [_span(0, 10)], 'claims': [claim]} if cut else {'claims': [_span(0, 10), claim]}
    if not alive and not cut:
        return  # An open claim beside one that is not cut yet: the text waits, see above.
    target.update(spans)
    if kept:
        send((5, 6), (30, 31))
    else:
        with pytest.raises(replay.HeldUnitNotFound, match='target_conversation_not_found'):
            send((5, 6), (30, 31))
        assert job.get().get('privacy_blocked_reason') == 'conversation_deleted' and hold.get().get('held_count') == 0
    assert [_lines(new) for new in _apart(target)] == ([kept] if kept else [])


@pytest.mark.parametrize('locked', [True, False])
def test_locked_speech_stays_locked_when_it_is_stored_apart(recording, monkeypatch, locked):
    send, target, job, _ = recording
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(3, 5)], 'claims': [OTHER], 'is_locked': not locked})
    create = replay.conversation_lifecycle.create_completed_conversation

    def meanwhile(*args, **kwargs):
        target.update({'is_locked': locked})
        return create(*args, **kwargs)

    with monkeypatch.context() as late:
        late.setattr(replay.conversation_lifecycle, 'create_completed_conversation', meanwhile)
        with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
            send((8, 9))
    assert not _apart(target) and job.get().get('state') == 'allowance_held'
    send((8, 9))
    (new,) = _apart(target)
    assert new.get().get('is_locked') is locked and _shown(new) == (402 if locked else ['8 to 9'])


def test_the_same_units_from_another_phone_make_no_second_conversation(recording):
    send, target, job, hold = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    send((0, 1))
    answer = send((0, 1), session='after a reinstall')
    assert answer.outcome == 'already_committed' and answer.conversation_id == target.id
    assert [_lines(new) for new in _apart(target)] == [['0 to 1']] and hold.get().get('held_count') == 0


@pytest.mark.parametrize('deleted', [False, True])
def test_words_already_stored_are_not_stored_again_with_other_units(recording, deleted):
    """Another phone groups the units in another way. The owner may have deleted the new conversation meanwhile."""
    send, target, job, hold = recording
    job.parent.document('two').set({**job.get().to_dict(), 'segment_id': 'two', 'capture_at': PIECE.timestamp() + 30})
    hold.update({'held_count': 2})
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    send((0, 1))
    if deleted:
        (new,) = _apart(target)
        _delete(target, new.id)
        new.delete()
    with pytest.raises(replay.HeldUnitConflict, match='unit_not_held'):
        send((0, 1), (30, 31), units=['one', 'two'], session='another')
    assert send((0, 1), units=['two'], session='another', at=PIECE + timedelta(seconds=30)).outcome == 'committed'
    stored = [['0 to 1'], ['0 to 1']][deleted:]
    assert [_lines(new) for new in _apart(target)] == stored and hold.get().get('held_count') == 0


def test_a_unit_the_server_took_meanwhile_leaves_nothing_stored(recording, monkeypatch):
    send, target, job, hold = recording
    two = job.parent.document('two')
    two.set({**job.get().to_dict(), 'segment_id': 'two', 'capture_at': PIECE.timestamp() + 30})
    hold.update({'held_count': 2})
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    original = replay._new_conversation

    def taken(*args, **kwargs):
        two.update({'state': 'ready'})
        hold.update({'held_count': 1})
        return original(*args, **kwargs)

    with monkeypatch.context() as once:
        once.setattr(replay, '_new_conversation', taken)
        with pytest.raises(replay.HeldUnitConflict, match='unit_not_held'):
            send((0, 1), (30, 31), units=['one', 'two'])
    assert not _apart(target) and job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1
    assert send((0, 1)).outcome == 'committed'
    assert [_lines(new) for new in _apart(target)] == [['0 to 1']] and hold.get().get('held_count') == 0


def test_other_units_of_the_same_session_are_not_taken_for_stored(recording):
    send, target, job, hold = recording
    job.parent.document('two').set({**job.get().to_dict(), 'segment_id': 'two', 'capture_at': PIECE.timestamp() + 30})
    hold.update({'held_count': 2})
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    send((0, 1))
    send((2, 3), units=['two'], at=PIECE + timedelta(seconds=30))
    assert [_lines(new) for new in _apart(target)] == [['0 to 1'], ['2 to 3']] and hold.get().get('held_count') == 0


@pytest.mark.parametrize('how', ['joined into another', 'row gone', 'marked'])
def test_a_merge_that_took_the_row_away_does_not_close_the_units(recording, how):
    """Nobody deleted these words. The units stay held, and the phone may ask again."""
    send, target, job, hold = recording
    if how == 'joined into another':
        target.update({'deleted': True, 'sync_merged_into': 'survivor'})
        target.parent.document('survivor').set({'id': 'survivor', 'status': 'completed'})
    else:
        if how == 'marked':
            _merge_away(target, target.id)
        target.delete()
    refused = _counted('refused')
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((0, 1))
    assert job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1
    assert _counted('refused') == refused and not _apart(target)


def test_speech_recorded_after_the_delete_is_a_new_conversation(recording):
    send, target, *_ = recording
    _delete(target, 'first', at=2)
    _delete(target, 'card', at=5)
    gone = [_span(-100, -95), {**_span(-95, -92), 'conversation_id': 'first'}]
    target.update({'deleted_spans': gone, 'v3_audio_purge_pending': True})
    before, counted = target.get(), _counted('part_left_out')
    # The delete came at 5: what touches the time before it is left out, what begins with it is not.
    assert send((0, 1), (3, 5), (4.9, 5.1), (4.999, 4.999), (5, 5), (5, 6), (8, 9.5)).outcome == 'committed'
    (new,) = _apart(target)
    assert _shown(new) == _lines(new) == ['5 to 5', '5 to 6', '8 to 9.5']
    assert new.get().get('started_at') == PIECE + timedelta(seconds=5)
    # The recording is not written: it stays hidden and its erasure stays due.
    assert target.get().update_time == before.update_time and target.get().get('v3_audio_purge_pending') is True
    assert _shown(target) == 404
    assert _counted('part_left_out') == counted + 1


def test_a_piece_recorded_after_the_delete_keeps_every_line(recording):
    send, target, *_ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)], 'v3_audio_purge_pending': True})
    counted = _counted('part_left_out')
    send((0, 1), (3, 4))
    assert [_lines(new) for new in _apart(target)] == [['0 to 1', '3 to 4']] and _counted('part_left_out') == counted


@pytest.mark.parametrize('when', ['accepted', 'cut', 'cut after the speech came'])
@pytest.mark.parametrize('whole', [True, False])
def test_a_deleted_line_of_the_server_stays_hidden_after_new_speech(recording, monkeypatch, when, whole):
    from database import batch_pipeline_purge, conversation_tombstones

    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda *_, **__: None)
    send, target, *_ = recording
    uid = target.parent.parent.id
    target.update({'claims': [_card(target, 'card', -100, -95)] + ([] if whole else [_card(target, 'alive', 40, 50)])})
    (conversation_tombstones.record_deletion if when == 'cut' else conversation_tombstones.accept_deletion)(uid, 'card')
    _delete(target, 'card', at=-10)
    assert 'server line' not in str(_shown(target))
    send((20, 21))
    assert 'server line' not in str(_shown(target))
    if when == 'cut after the speech came':
        conversation_tombstones.record_deletion(uid, 'card')
    row = target.get().to_dict()
    if when != 'accepted':  # The later erasure still finds the recording and cuts it.
        assert [s['conversation_id'] for s in row['deleted_spans']] == ['card'] and not row.get('send_blocked_spans')
        assert row['v3_audio_purge_pending'] is whole
    assert row['recording'] and 'server line' not in str(_shown(target))
    (new,) = _apart(target)
    assert _shown(new) == ['20 to 21']


@pytest.mark.parametrize(
    'why',
    [
        {'claims': [OTHER]},
        {'claims': [OTHER], 'v3_pending': True},
        {'v3_backfill_run': 'run', 'structured': {'title': 'server line', 'overview': 'server line'}},
        {'mark': None},
    ],
    ids=['another conversation', 'another, builder at work', 'backfill donor', 'no mark'],
)
def test_only_the_deleted_part_is_left_out_unless_the_owner_deleted_everything(recording, why):
    send, target, *_ = recording
    _delete(target, 'card')
    if 'mark' in why:
        target.parent.parent.collection('deleted_conversations').document('card').delete()
    target.update({'deleted_spans': [_span(3, 5)], **{k: v for k, v in why.items() if k != 'mark'}})
    before = target.get()
    send((0, 1), (3, 4), (8, 9))
    (new,) = _apart(target)
    assert _lines(new) == ['0 to 1', '8 to 9'] and target.get().update_time == before.update_time
    assert 'server' not in str(new.get().get('structured'))


def _sound(target, segment_id, kind='audio', **row):
    """The receipt of one staged object, as the intake leaves it. Returns its document and its address."""
    uid = target.parent.parent.id
    reference = get_firestore_client().collection(f'batch_pipeline_test_{uid}_artifacts').document(uuid4().hex)
    uri = f'gs://based-hardware-batch-pipeline-staging/owners/synthetic/{segment_id}/{kind}#1'
    timing = {'capture_at': PIECE.timestamp(), 'duration_seconds': 10.0}
    owner = {'owner_id': uid, 'owner_key': replay.owner_key_for(uid), 'privacy_generation': 0}
    reference.set({'segment_id': segment_id, 'kind': kind, 'uri': uri, **owner, **timing, **row})
    return reference, uri


def _clean(target, *, days=0, held=()):
    """One pass of the real cleanup, over a bucket that only notes what it is asked to erase."""
    from utils.batch_pipeline import retention

    store = FirestoreStore('batch_pipeline_test_' + target.parent.parent.id, firestore_client=get_firestore_client())
    erased = []
    retention.CLEANUP.new_term(None)
    retention.cleanup_completed_artifacts(
        store,
        datetime.now(timezone.utc) + timedelta(days=days),
        delete_uri=lambda _, uri: erased.append(uri) or True,
        pace=1000,
        read_legal_holds=lambda _: [{'uid': uid, 'active': True} for uid in held],
    )
    return erased


@pytest.mark.parametrize('legal_hold', [False, True])
def test_the_sound_of_a_closed_piece_goes_with_the_next_cleanup(recording, legal_hold):
    send, target, job, hold = recording
    job.parent.document('two').set({**job.get().to_dict(), 'segment_id': 'two'})
    hold.update({'held_count': 2})
    receipt, sound = _sound(target, 'one', expires_at=PIECE + timedelta(days=400))
    other, _ = _sound(target, 'two')
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(-1, 11)], 'claims': [OTHER]})
    assert _clean(target, days=60) == []
    with pytest.raises(replay.HeldUnitNotFound, match='target_conversation_not_found'):
        send((0, 1))
    assert job.get().get('privacy_blocked_reason') == 'conversation_deleted' and hold.get().get('held_count') == 1
    row = receipt.get().to_dict()
    assert row['erasure_requested'] is True and 'expires_at' not in row  # no end date may drop the request
    if legal_hold:
        assert _clean(target, held=[target.parent.parent.id]) == [] and receipt.get().exists
    assert _clean(target, days=2 if legal_hold else 0) == [sound] and not receipt.get().exists
    assert _clean(target, days=60) == [] and other.get().exists  # the other piece still waits


@pytest.mark.parametrize('native', [True, False])
def test_the_list_of_a_native_record_is_no_sound_of_the_piece(recording, monkeypatch, native):
    """A native record's audio row lists parts of the recording's own sound, which the recording keeps."""
    from database import batch_pipeline_recovery as recovery

    _, target, job, _ = recording
    uid, copied = target.parent.parent.id, []
    monkeypatch.setattr(recovery, 'mirror_refresh', lambda _, keys: copied.extend(keys))
    job.update({'projection_binding.native_record': native})
    listed, audio = _sound(target, 'one')
    second, result = _sound(target, 'one', kind='gpu_result')
    foreign, _ = _sound(target, 'one', owner_id='somebody-else')
    now = datetime.now(timezone.utc).timestamp()
    namespace, client = f'batch_pipeline_test_{uid}', get_firestore_client()
    assert recovery.retire_deleted_held_units(client, namespace, uid, target.id, ['one'], now) == 1
    sound = {second.id: result} if native else {listed.id: audio, second.id: result}
    assert sorted(copied) == sorted([('jobs', 'one'), *(('artifacts', key) for key in sound)])
    assert sorted(_clean(target)) == sorted(sound.values())
    assert listed.get().exists is native and foreign.get().exists


def _merge_away(target, card):
    """The mark the server itself leaves for a card that a merge removed."""
    from database import conversation_tombstones

    uid = target.parent.parent.id
    with pytest.MonkeyPatch.context() as no_files:
        no_files.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda *_, **__: None)
        conversation_tombstones.record_deletion(uid, card, kept_by_merge=True)
    assert conversation_tombstones.is_deleted(uid, card) and conversation_tombstones.marked_by_merge(uid, card)


def test_a_conversation_that_a_merge_took_in_is_not_a_delete(recording):
    send, target, job, _ = recording
    line = {key: value for key, value in target.get().to_dict().items() if key.startswith('transcript')}
    _merge_away(target, 'card')
    for hidden in ({'deleted_spans': [_span(3, 5)]}, {'claims': [_span(3, 5)]}):
        target.update({'deleted_spans': [], 'claims': [], **hidden})
        job.update({'state': 'allowance_held', 'local_replay_conversation_id': firestore.DELETE_FIELD})
        assert send((0, 1), (3, 4), (8, 9)).rejoined_existing
        assert sorted(_lines(target)) == ['0 to 1', '3 to 4', '8 to 9', 'server line'] and not _apart(target)
        target.update(line)


def test_a_merge_beside_a_delete_leaves_the_rest_of_the_recording(recording):
    send, target, *_ = recording
    _delete(target, 'card')
    _merge_away(target, 'other')
    target.update(
        {
            'deleted_spans': [_span(3, 5), {**_span(0, 1), 'conversation_id': 'other'}],
            'claims': [{**_span(6, 10), 'conversation_id': 'merged'}],
        }
    )
    send((0, 1), (3, 4), (8, 9))
    assert [_lines(new) for new in _apart(target)] == [['0 to 1', '8 to 9']]


def test_a_mark_without_an_interval_takes_the_part_the_conversation_claims(recording):
    send, target, *_ = recording
    _delete(target, 'card')
    target.update({'claims': [_span(0, 6), {**_span(5, 10), 'conversation_id': 'other'}]})
    send((0, 1), (3, 5), (5, 6), (8, 9))
    assert [_lines(new) for new in _apart(target)] == [['5 to 6', '8 to 9']]


def test_a_deleted_conversation_does_not_shield_what_another_deleted_one_held(recording):
    from database import conversation_tombstones

    send, target, *_ = recording
    alive = _card(target, 'alive', 40, 50)
    target.update({'claims': [_card(target, 'card', 0, 6), _card(target, 'second', 3, 10), alive]})
    for card in ('card', 'second'):
        conversation_tombstones.accept_deletion(target.parent.parent.id, card)
    send((4, 5), (20, 21))
    assert [_lines(new) for new in _apart(target)] == [['20 to 21']]


@pytest.mark.parametrize(
    'unclear',
    [
        {'deleted_spans': [{'conversation_id': 'card', 'start': PIECE}]},
        {'deleted_spans': [_span(4, 4)]},
        {'deleted_spans': [_span(5, 3)]},
        {'deleted_spans': 'not a list'},
        {'claims': [{'conversation_id': 'card'}, OTHER]},
        {'claims': [_span(0, 6), {'conversation_id': 'other'}]},
        {'deleted_spans': [_span(3, 5)], 'v3_pending': True},
        {'deleted_spans': [_span(3, 5)], 'status': 'in_progress'},
        {'v3_audio_purge_pending': True},
        {'v3_audio_erased': True, 'claims': [OTHER]},
    ],
)
def test_the_text_waits_while_it_is_not_known_what_was_deleted(recording, unclear):
    send, target, job, hold = recording
    _delete(target, 'card', at=1)
    target.update(unclear)
    counted = _counted('refused'), _counted('part_left_out')
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((8, 9))
    assert _lines(target) == ['server line'] and not _apart(target) and job.get().get('state') == 'allowance_held'
    assert hold.get().get('held_count') == 1 and counted == (_counted('refused'), _counted('part_left_out'))


def test_the_text_waits_when_nobody_knows_when_it_was_recorded(recording):
    send, target, job, _ = recording
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(3, 5)], 'claims': [OTHER]})
    job.update({'capture_at': 0})
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((8, 9), explicit_start=False)
    assert not _apart(target) and job.get().get('state') == 'allowance_held'


def test_a_recording_without_deletes_is_joined_and_counted_nowhere(recording):
    send, target, *_ = recording
    target.update({'claims': [OTHER]})
    counted = _counted('refused'), _counted('part_left_out')
    assert send((0, 1), (3, 3)).rejoined_existing
    assert sorted(_lines(target)) == ['0 to 1', '3 to 3', 'server line'] and not _apart(target)
    assert counted == (_counted('refused'), _counted('part_left_out'))


def test_a_second_conversation_without_a_mark_keeps_the_rest(recording):
    send, target, *_ = recording
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(3, 5), {**_span(6, 7), 'conversation_id': 'unmarked'}]})
    send((0, 1), (3, 4), (6, 7), (8, 9))
    assert [_lines(new) for new in _apart(target)] == [['0 to 1', '8 to 9']]


@pytest.mark.parametrize(
    'already', [True, False], ids=['another part was deleted before', 'nothing was deleted before']
)
def test_a_delete_that_lands_while_the_text_is_being_stored(recording, monkeypatch, already):
    from database import conversation_tombstones

    send, target, job, _ = recording
    uid = target.parent.parent.id
    target.update({'claims': [_card(target, 'card', 0, 2), _span(3, 6) | {'conversation_id': 'second'}]})
    if already:
        conversation_tombstones.accept_deletion(uid, 'card')
        _delete(target, 'card', at=30)
    before = target.get()
    step = '_new_conversation' if already else 'dedupe_and_merge_segments'
    original = getattr(replay, step)

    def meanwhile(*args, **kwargs):
        monkeypatch.setattr(replay, step, original)
        _delete(target, 'second', at=31)  # Only its mark: the version of the recording does not change.
        return original(*args, **kwargs)

    monkeypatch.setattr(replay, step, meanwhile)
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((4, 5), (40, 41))
    assert target.get().update_time == before.update_time and not _apart(target)
    assert job.get().get('state') == 'allowance_held'
    send((4, 5), (40, 41))
    assert [_lines(new) for new in _apart(target)] == [['40 to 41']]


def test_a_delete_that_lands_where_a_line_of_an_older_phone_may_belong(recording, monkeypatch):
    send, target, job, hold = recording
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(-100, -95)], 'claims': [OTHER]})
    original = replay._new_conversation

    def meanwhile(*args, **kwargs):
        monkeypatch.setattr(replay, '_new_conversation', original)
        target.update({'deleted_spans': [_span(-100, -95), _span(5, 6)]})  # Where the line is if it was spoken earlier.
        return original(*args, **kwargs)

    monkeypatch.setattr(replay, '_new_conversation', meanwhile)
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((30, 31), (35.2, 35.8), session='held-live-old')
    assert job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1 and not _apart(target)


@pytest.mark.parametrize('deleted', [True, False])
def test_the_marks_are_read_again_in_the_transaction_that_writes(recording, monkeypatch, deleted):
    send, target, *_ = recording
    target.update({'claims': [_span(3, 6), OTHER]})
    if deleted:
        _delete(target, 'card')
    seen, get_all = [], firestore.Client.get_all

    def watch(self, references, *args, transaction=None, **kwargs):
        references = list(references)
        if any('/deleted_conversations/' in reference.path for reference in references):
            seen.append(bool(transaction is not None and transaction.in_progress))
        return get_all(self, references, *args, transaction=transaction, **kwargs)

    monkeypatch.setattr(firestore.Client, 'get_all', watch)
    assert send((8, 9)).outcome == 'committed'
    assert seen == [False, True] and bool(_apart(target)) == deleted


def _purge(target):
    """The real erasure of a recording whose every conversation was deleted."""
    from database import conversations_v3

    uid = target.parent.parent.id
    assert conversations_v3.claim_audio_purge(uid, target.id, firestore_client=get_firestore_client())
    row, mark = target.get().to_dict(), _mark_of(target)
    assert row['deleted'] and row['v3_audio_erased'] and mark.get('by_audio_purge') is True


def _mark_of(target):
    return target.parent.parent.collection('deleted_conversations').document(target.id).get().to_dict()


@pytest.fixture
def deleted_whole(recording, monkeypatch):
    """The only conversation of the recording, from 100 to 95 s before the held piece, deleted 10 s before it."""
    from database import batch_pipeline_purge, conversation_tombstones

    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda *_, **__: None)
    send, target, job, hold = recording
    target.update({'claims': [_card(target, 'card', -100, -95)]})
    conversation_tombstones.record_deletion(target.parent.parent.id, 'card')
    _delete(target, 'card', at=-10)
    assert target.get().get('v3_audio_purge_pending') is True
    return recording


@pytest.mark.parametrize('erased', [True, False])
def test_an_erased_recording_keeps_the_boundary_of_its_deletes(deleted_whole, erased):
    """The erasure may run before the phone answers. It changes nothing about what the owner deleted."""
    send, target, job, hold = deleted_whole
    row = job.get().to_dict()
    job.parent.document('late').set({**row, 'segment_id': 'late', 'capture_at': PIECE.timestamp() - 60})
    hold.update({'held_count': 2})
    if erased:
        _purge(target)
    before, refused = target.get(), _counted('refused')
    assert send((0, 1)).outcome == 'committed'
    with pytest.raises(replay.HeldUnitNotFound, match='target_conversation_not_found'):
        send((0, 1), units=['late'], session='late', at=PIECE - timedelta(seconds=60))
    assert [_lines(new) for new in _apart(target)] == [['0 to 1']] and _counted('refused') == refused + 1
    assert job.parent.document('late').get().get('privacy_blocked_reason') == 'conversation_deleted'
    assert hold.get().get('held_count') == 0 and target.get().update_time == before.update_time
    assert _shown(target) == 404


def test_a_line_across_the_delete_is_left_out_after_the_erasure_too(deleted_whole):
    send, target, *_ = deleted_whole
    _purge(target)
    send((0, 2), (9.9, 10.1), (10, 11), at=PIECE - timedelta(seconds=20))
    assert [_lines(new) for new in _apart(target)] == [['10 to 11']]


def test_an_older_phone_after_the_delete_of_the_whole_recording(deleted_whole):
    """Its unit began 10 seconds before the delete. The request says 20 seconds later."""
    send, target, job, _ = deleted_whole
    _purge(target)
    job.update({'capture_at': PIECE.timestamp() - 20})
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((5, 6), session='held-live-old')  # From before the delete or not: nobody knows, so nothing is closed.
    assert job.get().get('state') == 'allowance_held' and not _apart(target)
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((5, 6), (30, 31), session='held-live-old')  # The first line is still in doubt, and would be lost.
    job.update({'capture_at': PIECE.timestamp() - 5})
    mark = _mark_of(target)
    marks = target.parent.parent.collection('deleted_conversations')
    marks.document(target.id).set({'conversation_id': target.id, 'deleted_at': PIECE + timedelta(seconds=30)})
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((40, 41), session='held-live-old')  # From before that mark or not, and it does not say who wrote it.
    marks.document(target.id).set(mark)
    assert send((5, 6), (30, 31), session='held-live-old').outcome == 'committed'
    assert [_lines(new) for new in _apart(target)] == [['5 to 6', '30 to 31']]


def test_an_erasure_in_the_middle_loses_nothing(deleted_whole, monkeypatch):
    send, target, job, hold = deleted_whole
    original = replay._new_conversation

    def meanwhile(*args, **kwargs):
        _purge(target)
        return original(*args, **kwargs)

    with monkeypatch.context() as once:
        once.setattr(replay, '_new_conversation', meanwhile)
        try:
            send((0, 1))
        except replay.HeldUnitConflict as error:
            assert error.code == 'replay_not_persisted' and job.get().get('state') == 'allowance_held'
    assert send((0, 1)).outcome in ('committed', 'already_committed')
    assert [_lines(new) for new in _apart(target)] == [['0 to 1']] and hold.get().get('held_count') == 0
    assert job.get().get('local_replay_conversation_id')


@pytest.mark.parametrize(
    'unclear',
    [
        'no longer there',
        'its mark says nothing of the purge',
        'no deleted interval',
        'its conversation has no mark',
        'no mark',
        'the mark of a merge',
    ],
)
def test_the_text_waits_when_an_erased_recording_does_not_say_what_was_deleted(deleted_whole, unclear):
    send, target, job, hold = deleted_whole
    _purge(target)
    marks = target.parent.parent.collection('deleted_conversations')
    if unclear == 'no longer there':
        target.delete()
    elif unclear == 'its mark says nothing of the purge':  # Written by an earlier version, at 30 s.
        marks.document(target.id).set({'conversation_id': target.id, 'deleted_at': PIECE + timedelta(seconds=30)})
    elif unclear == 'no deleted interval':
        target.update({'deleted_spans': []})
    elif unclear == 'the mark of a merge':
        marks.document(target.id).update({'kept_by_merge': True})
    else:
        marks.document('card' if unclear == 'its conversation has no mark' else target.id).delete()
    refused = _counted('refused')
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((0, 1))
    assert job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1
    assert not _apart(target) and _counted('refused') == refused
    if unclear == 'its mark says nothing of the purge':  # What began after that mark is not in doubt.
        with pytest.raises(replay.HeldUnitConflict):
            send((29, 29.5), (30, 31))
        send((30, 31))
        assert [_lines(new) for new in _apart(target)] == [['30 to 31']]


@pytest.mark.parametrize('change', [{'v3_audio_erased': False}, {'recording': False}, {'deleted': False}])
def test_only_a_deleted_recording_without_its_sound_counts_as_erased(deleted_whole, change):
    send, target, job, hold = deleted_whole
    _purge(target)
    target.update(change)
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((0, 1))
    assert not _apart(target) and job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1


def test_lines_on_both_sides_of_the_delete_of_a_recording_that_is_gone_wait(recording):
    send, target, job, _ = recording
    _delete(target, target.id, at=10)
    target.delete()
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((0, 1), (20, 21))
    assert job.get().get('state') == 'allowance_held'


@pytest.mark.parametrize('at, closed', [(-10, False), (0, False), (0.001, True), (60, True), (None, True)])
def test_a_recording_that_is_gone_closes_only_what_began_before_its_delete(recording, at, closed):
    send, target, job, hold = recording
    _delete(target, target.id, at=at or 0)
    if at is None:  # An old mark does not say when. It was written now, long after the speech.
        marks = target.parent.parent.collection('deleted_conversations')
        marks.document(target.id).update({'deleted_at': firestore.DELETE_FIELD})
    target.delete()
    refused = _counted('refused')
    with pytest.raises(replay.HeldUnitNotFound if closed else replay.HeldUnitConflict):
        send((0, 1))
    assert job.get().get('state') == ('privacy_blocked' if closed else 'allowance_held')
    assert hold.get().get('held_count') == (0 if closed else 1) and _counted('refused') == refused + closed


@pytest.mark.parametrize('when', ['before', 'only its mark is left', 'while it is stored'])
def test_units_of_a_recording_its_owner_deleted_later_are_closed(recording, monkeypatch, when):
    send, target, job, hold = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)], 'v3_audio_purge_pending': True})
    refused = _counted('refused')

    def erase():
        _delete(target, target.id)
        target.delete()

    if when == 'before':
        erase()
    elif when == 'only its mark is left':
        target.update({'deleted_spans': [], 'v3_audio_purge_pending': False})
        _delete(target, target.id)
    else:
        original = replay._new_conversation

        def meanwhile(*args, **kwargs):
            erase()
            return original(*args, **kwargs)

        monkeypatch.setattr(replay, '_new_conversation', meanwhile)
    with pytest.raises(replay.HeldUnitNotFound, match='target_conversation_not_found'):
        send((0, 1))
    assert (
        job.get().get('state') == 'privacy_blocked'
        and job.get().get('privacy_blocked_reason') == 'conversation_deleted'
    )
    assert hold.get().get('held_count') == 0 and _counted('refused') == refused + 1
    assert not _apart(target)


@pytest.mark.parametrize('first', ['the conversation', 'the units', 'refused'])
def test_new_speech_is_not_lost_when_a_step_fails_at_first(recording, monkeypatch, first):
    send, target, job, hold = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})

    class Broken(Exception):
        pass

    with monkeypatch.context() as broken:
        if first == 'the units':
            broken.setattr(replay, 'stage_held_release', _raise(Broken))
        else:
            create = _raise(Broken) if first == 'the conversation' else lambda *_, **__: False
            broken.setattr(conversations, 'create_conversation_if_absent_with_lifecycle', create)
        with pytest.raises(replay.HeldUnitConflict if first == 'refused' else Broken):
            send((0, 1))
    assert job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1
    assert not _apart(target)
    for outcome in ('committed', 'already_committed', 'already_committed'):
        answer = send((0, 1))
        assert answer.outcome == outcome and answer.conversation_id == target.id
        assert [_lines(new) for new in _apart(target)] == [['0 to 1']]
    assert job.get().get('state') == 'privacy_blocked' and hold.get().get('held_count') == 0


def _raise(error):
    def step(*_, **__):
        raise error

    return step


def test_two_pieces_in_a_row_and_a_late_one_from_before_the_delete(recording):
    send, target, job, hold = recording
    row = job.get().to_dict()
    for name, at in (('two', 30), ('late', -40)):
        job.parent.document(name).set({**row, 'segment_id': name, 'capture_at': PIECE.timestamp() + at})
    hold.update({'held_count': 3})
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)], 'v3_audio_purge_pending': True})
    second = dict(units=['two'], session='second', at=PIECE + timedelta(seconds=30))
    for outcome in ('committed', 'already_committed'):
        assert send((0, 1)).outcome == outcome
        assert send((2, 3), **second).outcome == outcome
        assert [_lines(new) for new in _apart(target)] == [['0 to 1'], ['2 to 3']]
    versions = [new.get().update_time for new in _apart(target)]
    with pytest.raises(replay.HeldUnitNotFound):
        send((0, 1), units=['late'], session='late', at=PIECE - timedelta(seconds=40))
    assert [new.get().update_time for new in _apart(target)] == versions and hold.get().get('held_count') == 0
    assert job.parent.document('late').get().get('privacy_blocked_reason') == 'conversation_deleted'


@pytest.mark.parametrize('recorded', ['another', None], ids=['same units of another recording', 'elsewhere'])
def test_a_receipt_of_a_conversation_that_is_not_ours_is_no_answer(recording, recorded):
    send, target, job, _ = recording
    cid = replay._separate_id(target.parent.parent.id, recorded, ['one']) if recorded else 'elsewhere'
    target.parent.document(cid).set({'id': cid, 'status': 'completed', 'local_replay_unit_ids': ['one']})
    job.update({'state': 'privacy_blocked', 'local_replay_conversation_id': cid, 'local_replay_session_id': 'session'})
    with pytest.raises(replay.HeldUnitValidationError, match='target_conversation_mismatch'):
        send((0, 1))


def test_a_new_conversation_its_owner_deleted_does_not_come_back(recording):
    send, target, job, hold = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    send((0, 1))
    (new,) = _apart(target)
    _delete(target, new.id)
    new.delete()
    with pytest.raises(replay.HeldUnitNotFound):
        send((0, 1))
    assert not _apart(target) and hold.get().get('held_count') == 0
    assert job.get().get('privacy_blocked_reason') == 'owner_cancelled'


@pytest.mark.parametrize(
    'other',
    [
        {'owner_id': 'someone else'},
        {'state': 'committed'},
        {'local_replay_conversation_id': 'x'},
        {'conversation_id': 'another recording'},
        {'projection_binding': {'record_origin': False}},
        {'projection_binding': None},
    ],
)
def test_only_held_units_of_that_recording_are_closed(recording, other):
    from database.batch_pipeline_recovery import retire_deleted_held_units

    _, target, job, hold = recording
    row = job.get().to_dict()
    job.parent.document('other').set({**row, 'segment_id': 'other', **other})
    hold.update({'held_count': 2})
    before = job.parent.document('other').get().update_time
    names = ['one', 'other', 'missing']
    args = get_firestore_client(), job.parent.id[: -len('_jobs')], target.parent.parent.id, target.id, names, 5.0
    assert retire_deleted_held_units(*args) == 1 and job.get().get('privacy_blocked_at') == 5.0
    assert job.parent.document('other').get().update_time == before
    assert hold.get().get('held_count') == 1 and hold.get().get('active') is True
    assert retire_deleted_held_units(*args) == 0 and hold.get().get('held_count') == 1


def test_units_are_released_all_together_or_not_at_all(recording):
    from database.batch_pipeline_recovery import stage_held_release

    _, target, job, hold = recording
    row = job.get().to_dict()
    job.parent.document('none').set({**row, 'segment_id': 'none', 'projection_binding': None, 'conversation_id': 'own'})
    job.parent.document('other').set({**row, 'segment_id': 'other', 'conversation_id': 'another recording'})
    hold.update({'held_count': 3})
    client = get_firestore_client()
    args = client, job.parent.id[: -len('_jobs')], target.parent.parent.id, target.id
    update = {'state': 'privacy_blocked', 'local_replay_conversation_id': 'new'}

    def release(names):
        staged = lambda tx: stage_held_release(tx, *args, names, update, target.get().to_dict())
        return firestore.transactional(staged)(client.transaction())

    def states():
        return {name: job.parent.document(name).get().get('state') for name in ('one', 'none', 'other')}

    for names in (['one', 'none', 'other'], ['one', 'missing']):
        assert release(names) == []
        assert set(states().values()) == {'allowance_held'} and hold.get().get('held_count') == 3
    assert sorted(release(['one', 'none', 'one'])) == [('jobs', 'none'), ('jobs', 'one')]
    assert states() == {'one': 'privacy_blocked', 'none': 'privacy_blocked', 'other': 'allowance_held'}
    assert job.get().get('local_replay_conversation_id') == 'new' and hold.get().get('held_count') == 1


def test_the_released_units_reach_the_mirror(recording, monkeypatch):
    send, target, *_ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    seen = []
    monkeypatch.setattr(replay, 'mirror_refresh', lambda namespace, rows: seen.append((namespace, list(rows))))
    send((0, 1))
    assert seen == [('batch_pipeline_test_' + target.parent.parent.id, [('jobs', 'one')])]


def test_the_mirror_is_told_when_the_answer_to_the_commit_was_lost(recording, monkeypatch):
    send, target, job, _ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    api, seen = get_firestore_client()._firestore_api, []
    commit = api.commit

    def lost(request, **options):
        answer = commit(request=request, **options)
        if any(write.update.name.endswith(job.path) for write in request['writes']):
            raise ConnectionError('answer lost')
        return answer

    monkeypatch.setattr(replay, 'mirror_refresh', lambda namespace, rows: seen.append(list(rows)))
    with monkeypatch.context() as once:
        once.setattr(api, 'commit', lost)
        with pytest.raises(ConnectionError):
            send((0, 1))
    assert job.get().get('state') == 'privacy_blocked' and seen == [[('jobs', 'one')]]
    assert send((0, 1)).outcome == 'already_committed' and len(_apart(target)) == 1


def test_units_released_with_the_new_conversation_are_not_released_a_second_time(recording, monkeypatch):
    """Something else may take the rows right after that commit. The phone still has its answer."""
    send, target, job, _ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    monkeypatch.setattr(replay, 'mirror_refresh', lambda *_: job.delete())
    assert send((0, 1)).outcome == 'committed' and len(_apart(target)) == 1


def test_a_remembered_privacy_answer_does_not_decide_what_is_stored_apart(recording, monkeypatch):
    """A memo may answer without reading the account, and whether the account records is read from it here."""
    from database import batch_pipeline_recovery

    send, target, *_ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    asked, allowed = [], batch_pipeline_recovery.assert_batch_write_allowed

    def noted(*args, **options):
        asked.append(options.get('live'))
        return allowed(*args, **options)

    monkeypatch.setattr(batch_pipeline_recovery, 'assert_batch_write_allowed', noted)
    assert send((0, 1)).outcome == 'committed' and asked == [True]


def _privacy(target, **fields):
    uid = target.parent.parent.id
    state = {'generation': 1, 'blocked': False, 'purging': False, **fields}
    get_firestore_client().collection('batch_pipeline_privacy').document(replay.owner_key_for(uid)).set(state)


@pytest.mark.parametrize('erased', [False, True])
@pytest.mark.parametrize(
    'close, reopen',
    [
        (
            lambda t, j: _owner(t, data_protection_level='e2ee'),
            lambda t, j: _owner(t, data_protection_level='standard'),
        ),
        (lambda t, j: _owner(t, migration_status='migrating'), lambda t, j: _owner(t, migration_status=None)),
        (lambda t, j: _privacy(t, blocked=True), lambda t, j: _privacy(t)),
        (lambda t, j: _privacy(t, purging=True), lambda t, j: _privacy(t)),
        (lambda t, j: _privacy(t, generation=2), lambda t, j: _privacy(t)),
        (
            lambda t, j: _owner(t, private_cloud_sync_enabled=False),
            lambda t, j: _owner(t, private_cloud_sync_enabled=True),
        ),
        (
            lambda t, j: t.update({'private_cloud_sync_enabled': False}),
            lambda t, j: t.update({'private_cloud_sync_enabled': True}),
        ),
        (lambda t, j: t.update({'uses_custom_stt': True}), lambda t, j: t.update({'uses_custom_stt': False})),
    ],
    ids=['protection', 'migration', 'blocked', 'purge', 'generation', 'sync off', 'sync off here', 'own provider'],
)
def test_an_account_that_allows_no_text_gets_none_stored_apart(request, recording, close, reopen, erased):
    send, target, job, hold = recording
    job.update({'privacy_generation': 1})
    _privacy(target)
    target.update({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True})
    if erased:
        request.getfixturevalue('deleted_whole')
        _purge(target)
    else:
        _delete(target, 'card', at=-10)
        target.update({'deleted_spans': [_span(-100, -95)]})
    close(target, job)
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((0, 1))
    assert not _apart(target) and job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1
    reopen(target, job)
    assert send((0, 1)).outcome == 'committed'
    assert [_lines(new) for new in _apart(target)] == [['0 to 1']] and hold.get().get('held_count') == 0


def _owner(target, **fields):
    target.parent.parent.update(
        {name: firestore.DELETE_FIELD if value is None else value for name, value in fields.items()}
    )


def test_text_the_phone_made_itself_has_no_units_to_release_and_waits(recording):
    _, target, job, _ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    uid = target.parent.parent.id
    line = {
        'id': 'x',
        'text': 'x',
        'start': 0.0,
        'end': 1.0,
        'speaker': 'SPEAKER_00',
        'speaker_id': 0,
        'is_user': False,
    }
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        replay.default_persist_create(
            uid,
            'session',
            [line],
            ('one',),
            language='en',
            started_at=PIECE,
            finished_at=None,
            firestore_client=get_firestore_client(),
        )
    assert not _apart(target) and job.get().get('state') == 'allowance_held'


def test_closed_units_leave_the_queue_counters(recording, monkeypatch):
    from database import batch_pipeline_recovery

    send, target, *_ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    seen = []
    stage = batch_pipeline_recovery.flow.stage_job

    def noted(transaction, before, after):
        seen.append((before['state'], after['state']))
        return stage(transaction, before, after)

    monkeypatch.setattr(batch_pipeline_recovery.flow, 'stage_job', noted)
    send((0, 1))
    assert seen == [('allowance_held', 'privacy_blocked')]


@pytest.mark.parametrize('gap, stored', [(0, False), (30, True)])
def test_an_older_phone_is_answered_when_two_deleted_parts_meet(recording, gap, stored):
    send, target, job, _ = recording
    _delete(target, 'card', 'other', at=-45)
    target.update({'deleted_spans': [_span(-100, 5), {**_span(5 + gap, 90), 'conversation_id': 'other'}]})
    job.update({'capture_at': PIECE.timestamp() - 40, 'duration_seconds': 100.0})
    with pytest.raises(replay.HeldUnitConflict if stored else replay.HeldUnitNotFound):
        send((10, 11), session='held-live-old', at=PIECE)
    assert job.get().get('state') == ('allowance_held' if stored else 'privacy_blocked') and not _apart(target)


def test_a_unit_from_the_future_waits_when_something_was_deleted(recording):
    send, target, job, _ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    job.update({'capture_at': datetime.now(timezone.utc).timestamp() + 86400})
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((0, 1))
    assert job.get().get('state') == 'allowance_held' and not _apart(target)


def test_a_start_without_a_zone_is_utc(recording):
    send, target, *_ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)]})
    assert send((0, 1), at=PIECE.replace(tzinfo=None)).outcome == 'committed'
    assert [new.get().get('started_at') for new in _apart(target)] == [PIECE]


def test_a_unit_of_an_erased_recording_that_was_taken_meanwhile_is_a_conflict(deleted_whole, monkeypatch):
    send, target, job, _ = deleted_whole
    _purge(target)
    original = replay._new_conversation

    def late(*args, **kwargs):
        job.update({'state': 'committed'})
        return original(*args, **kwargs)

    monkeypatch.setattr(replay, '_new_conversation', late)
    with pytest.raises(replay.HeldUnitConflict, match='unit_not_held'):
        send((0, 1))
    assert job.get().get('state') == 'committed' and not _apart(target)


def test_an_account_that_is_being_erased_keeps_its_units(recording):
    send, target, job, hold = recording
    _delete(target, target.id)
    uid = target.parent.parent.id
    get_firestore_client().collection('account_deletions').document(uid).set({'wipe_status': 'pending'})
    refused = _counted('refused')
    with pytest.raises(replay.HeldUnitNotFound):
        send((0, 1))
    assert job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1
    assert _counted('refused') == refused


def test_a_unit_of_another_lane_is_not_closed_with_the_target_it_was_sent_for(recording):
    _, target, job, hold = recording
    job.update({'projection_binding': firestore.DELETE_FIELD, 'conversation_id': firestore.DELETE_FIELD})
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(-100, -95)]})
    uid = target.parent.parent.id
    with pytest.raises(replay.HeldUnitNotFound):
        replay.commit_held_local_transcript(
            uid,
            segment_ids=['one'],
            client_session_id='session',
            target_conversation_id=target.id,
            started_at=PIECE,
            segments=[{'text': 'x', 'start': 0, 'end': 1}],
            store=FirestoreStore('batch_pipeline_test_' + uid, firestore_client=get_firestore_client()),
        )
    assert job.get().get('state') == 'allowance_held' and hold.get().get('held_count') == 1
