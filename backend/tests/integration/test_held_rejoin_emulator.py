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
from database.conversation_disclosure import disclose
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

    def send(*lines, explicit_start=True):
        return replay.commit_held_local_transcript(
            uid,
            segment_ids=['one'],
            client_session_id='session',
            started_at=PIECE if explicit_start else None,
            segments=[{'text': f'{start} to {end}', 'start': start, 'end': end} for start, end in lines],
            store=FirestoreStore('batch_pipeline_test_' + uid, firestore_client=get_firestore_client()),
            invalidate_cache=invalidations.append,
        )

    def text():
        row = target.get().to_dict()
        lines = conversations.decode_transcript_segments_verified(uid, row['transcript_segments'], True)
        return [line['text'] for line in lines]

    return send, text, target, job, hold


def _delete(target, *cards, at=60, **mark):
    """The owner's delete marks, ``at`` seconds after the held piece began."""
    for card in cards:
        marks = target.parent.parent.collection('deleted_conversations')
        marks.document(card).set({'conversation_id': card, 'deleted_at': PIECE + timedelta(seconds=at), **mark})


def _counted(outcome):
    return replay.HELD_REPLAY_DELETED_TEXT.labels(outcome=outcome)._value.get()


OTHER = {**_span(-100, -90), 'conversation_id': 'other'}


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
@pytest.mark.parametrize('explicit_start', [True, False])
def test_a_deleted_part_does_not_return_and_the_rest_is_not_lost(recording, explicit_start, field):
    send, text, target, job, hold = recording
    _delete(target, 'card')
    target.update({field: [_span(3, 5), _span(7, 8)], 'claims': [OTHER]})
    before = _counted('part_left_out')
    lines = [(0, 2.9), (2.9, 3.1), (3, 5), (3.5, 4), (4, 4), (4.9, 5.1), (5, 7), (5.5, 5.5), (6, 9), (8, 10)]
    assert send(*lines, explicit_start=explicit_start).outcome == 'committed'
    row = target.get().to_dict()
    assert sorted(text()) == ['0 to 2.9', '5 to 7', '5.5 to 5.5', '8 to 10', 'server line']
    notes = f"{row['structured']['title']} {row['structured']['overview']}"
    assert not any(gone in notes for gone in ('2.9 to', '3 to', '3.5', '4 to', '4.9', '6 to'))
    assert row[field] == [_span(3, 5), _span(7, 8)] and row['local_replay_unit_ids'] == ['one']
    assert job.get().get('local_replay_conversation_id') == target.id and hold.get().get('held_count') == 0
    assert _counted('part_left_out') == before + 1


@pytest.mark.parametrize(
    'gone',
    [
        {'deleted_spans': [_span(-100, -95)]},
        {'deleted_spans': [_span(-100, -95)], 'v3_audio_purge_pending': True},
        {'send_blocked_spans': [_span(-100, -95)], 'claims': [_span(-100, -95)]},
        {'claims': [_span(-100, -95)]},
        {'deleted_spans': [_span(-100, -95)], 'v3_audio_purge_retry_after': PIECE},
    ],
    ids=['cut', 'erasure due', 'erasure waits', 'only the mark', 'erasure date passed'],
)
def test_text_from_before_the_delete_of_the_last_conversation_is_refused_for_good(recording, gone):
    send, text, target, job, hold = recording
    _delete(target, 'card')
    target.update(gone)
    uid, store = target.parent.parent.id, FirestoreStore(
        job.parent.id[: -len('_jobs')], firestore_client=get_firestore_client()
    )
    assert len(replay.list_held_units(uid, store=store)['units']) == 1
    before, refused = target.get(), _counted('refused')
    with pytest.raises(replay.HeldUnitNotFound, match='target_conversation_not_found'):
        send((0, 1), (3, 4), (8, 9.5))
    assert target.get().update_time == before.update_time
    row = job.get().to_dict()
    assert row['state'] == 'privacy_blocked' and row['privacy_blocked_reason'] == 'conversation_deleted'
    assert 'local_replay_conversation_id' not in row and hold.get().get('held_count') == 0
    assert _counted('refused') == refused + 1

    # The phone asks for the list first and sends nothing that left it. A late copy of the request changes nothing.
    assert replay.list_held_units(uid, store=store)['units'] == []
    with pytest.raises(replay.HeldUnitConflict, match='unit_not_held'):
        send((0, 1), (3, 4), (8, 9.5))
    assert target.get().update_time == before.update_time and _counted('refused') == refused + 1


def test_speech_recorded_after_the_delete_is_a_new_conversation(recording):
    send, text, target, *_ = recording
    _delete(target, 'first', at=2)
    _delete(target, 'card', at=5)
    gone = [_span(-100, -95), {**_span(-95, -92), 'conversation_id': 'first'}]
    target.update({'deleted_spans': gone, 'v3_audio_purge_pending': True})
    before = _counted('part_left_out')
    assert send((0, 1), (3, 4), (4.9, 5.1), (5.1, 6), (8, 9.5)).outcome == 'committed'
    row = target.get().to_dict()
    assert sorted(text()) == ['5.1 to 6', '8 to 9.5', 'server line']
    assert row['structured']['title'] == row['structured']['overview'] == '5.1 to 6 8 to 9.5'
    # The recording lives on in the new conversation. The deleted interval stays hidden, as in any partly deleted one.
    assert row['v3_audio_purge_pending'] is False and row['deleted_spans'] == gone
    shown = disclose(target.parent.parent.id, {**row, 'transcript_segments': [{'start': 0.0, 'end': 2.0, 'text': 'x'}]})
    assert shown.row is None
    assert _counted('part_left_out') == before + 1


def test_a_piece_recorded_after_the_delete_keeps_every_line(recording):
    send, text, target, *_ = recording
    _delete(target, 'card', at=-10)
    target.update({'deleted_spans': [_span(-100, -95)], 'v3_audio_purge_pending': True})
    before = _counted('part_left_out')
    send((0, 1), (3, 4))
    assert sorted(text()) == ['0 to 1', '3 to 4', 'server line'] and _counted('part_left_out') == before


@pytest.mark.parametrize(
    'why',
    [
        {'claims': [OTHER]},
        {'claims': [OTHER], 'v3_pending': True},
        {'v3_backfill_run': 'run'},
        {'mark': None},
        {'mark': {'conversation_id': 'card'}},
    ],
    ids=['another conversation', 'another, builder at work', 'backfill donor', 'no mark', 'mark without a time'],
)
def test_only_the_deleted_part_is_left_out_unless_the_owner_deleted_everything(recording, why):
    send, text, target, *_ = recording
    _delete(target, 'card')
    marker = target.parent.parent.collection('deleted_conversations').document('card')
    if 'mark' in why:
        marker.set(why['mark']) if why['mark'] else marker.delete()
    target.update({'deleted_spans': [_span(3, 5)], **{k: v for k, v in why.items() if k != 'mark'}})
    send((0, 1), (3, 4), (8, 9))
    assert sorted(text()) == ['0 to 1', '8 to 9', 'server line']


def test_a_conversation_that_a_merge_took_in_is_not_a_delete(recording):
    send, text, target, job, _ = recording
    line = {key: value for key, value in target.get().to_dict().items() if key.startswith('transcript')}
    _delete(target, 'card', sync_merged_into='merged')
    for hidden in ({'deleted_spans': [_span(3, 5)]}, {'claims': [_span(3, 5)]}):
        target.update({'deleted_spans': [], 'claims': [], **hidden})
        job.update({'state': 'allowance_held', 'local_replay_conversation_id': firestore.DELETE_FIELD})
        send((0, 1), (3, 4), (8, 9))
        assert sorted(text()) == ['0 to 1', '3 to 4', '8 to 9', 'server line']
        target.update(line)


def test_a_merge_beside_a_delete_leaves_the_rest_of_the_recording(recording):
    send, text, target, *_ = recording
    _delete(target, 'card')
    _delete(target, 'other', sync_merged_into='merged')
    target.update({'deleted_spans': [_span(3, 5)], 'claims': [{**_span(6, 10), 'conversation_id': 'merged'}]})
    send((0, 1), (3, 4), (8, 9))
    assert sorted(text()) == ['0 to 1', '8 to 9', 'server line']


def test_a_mark_without_an_interval_takes_the_part_the_conversation_claims(recording):
    send, text, target, *_ = recording
    _delete(target, 'card')
    target.update({'claims': [_span(0, 6), {**_span(5, 10), 'conversation_id': 'other'}]})
    send((0, 1), (3, 5), (5, 6), (8, 9))
    assert sorted(text()) == ['5 to 6', '8 to 9', 'server line']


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
        {'deleted_spans': [_span(3, 5)], 'v3_audio_purge_retry_after': datetime.now(timezone.utc) + timedelta(days=9)},
    ],
)
def test_the_text_waits_while_it_is_not_known_what_was_deleted(recording, unclear):
    send, text, target, job, hold = recording
    _delete(target, 'card')
    target.update(unclear)
    counted = _counted('refused'), _counted('part_left_out')
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        send((8, 9))
    assert text() == ['server line'] and job.get().get('state') == 'allowance_held'
    assert hold.get().get('held_count') == 1 and counted == (_counted('refused'), _counted('part_left_out'))


def test_the_title_and_overview_do_not_repeat_a_deleted_line_of_the_server(recording):
    send, text, target, *_ = recording
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(-100, -95)], 'claims': [{**_span(-90, 10), 'conversation_id': 'other'}]})
    send((0, 1))
    row = target.get().to_dict()
    # A hold can forbid erasing the stored line. Only what the card repeats changes here.
    assert sorted(text()) == ['0 to 1', 'server line']
    assert row['structured']['title'] == row['structured']['overview'] == '0 to 1'


def test_a_recording_without_deletes_is_counted_nowhere(recording):
    send, text, target, *_ = recording
    target.update({'claims': [OTHER]})
    counted = _counted('refused'), _counted('part_left_out')
    send((0, 1), (3, 3))
    assert sorted(text()) == ['0 to 1', '3 to 3', 'server line']
    assert 'v3_audio_purge_pending' not in target.get().to_dict()
    assert counted == (_counted('refused'), _counted('part_left_out'))


def test_a_second_conversation_without_a_dated_mark_keeps_the_rest(recording):
    send, text, target, *_ = recording
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(3, 5), {**_span(6, 7), 'conversation_id': 'unmarked'}]})
    send((0, 1), (3, 4), (6, 7), (8, 9))
    assert sorted(text()) == ['0 to 1', '8 to 9', 'server line']


def test_a_refusal_that_retires_nothing_is_not_counted(recording, monkeypatch):
    send, _, target, *_ = recording
    _delete(target, 'card')
    target.update({'deleted_spans': [_span(-100, -95)]})
    monkeypatch.setattr(replay, '_retire_deleted_target_units', lambda *_: 0)
    refused = _counted('refused')
    with pytest.raises(replay.HeldUnitNotFound):
        send((0, 1))
    assert _counted('refused') == refused
