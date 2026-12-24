"""Run only with a loopback Firestore emulator and synthetic held units."""

from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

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
    'race', ['erase', 'retry', 'tombstone', 'soft_delete', 'edit', 'null', 'false', 'in_progress', 'owner', 'account']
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
