"""An owner's delete that met an unfinished recording is finished later, and erases only what was deleted.

``_audio_purge_due`` is the existing purge's own gate: a row that passes it is erased by the same sweep.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.cloud import firestore

from database import conversation_tombstones, conversations_v3 as store, legal_holds, recording_deletions
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from utils.conversations.v3 import deletion_finish, outline
from utils.conversations.v3.deletion_finish import Reason

UID = 'synthetic'
NOW = datetime.now(timezone.utc)
START = NOW - timedelta(hours=1)
CARD_END = START + timedelta(minutes=10)
R = ('users', UID, 'conversations', 'r')
WAIT = ('users', UID, recording_deletions.WAITS, 'r')
NOTED = ('users', UID, recording_deletions.DELETIONS, 'r')
CARD = {'id': 'c', 'v3_derived': True, 'v3_recording_ids': ['r'], 'started_at': START, 'finished_at': CARD_END}


def words(*starts, seconds=20):
    """One line of speech at each given second of the recording."""
    return [{'text': f'synthetic words {s}', 'start': s, 'end': s + seconds} for s in starts]


SPOKEN = words(0, 30, 60, 500)


@pytest.fixture
def db(monkeypatch):
    client = StrictFirestore()

    def transactional(body):
        def run(tx, *args, **kwargs):
            with client.lock:
                return body(tx, *args, **kwargs)

        return run

    async def inline(_pool, fn, *args):
        return fn(*args)

    def waits_page(_limit, _after=None, *, firestore_client):
        user = SimpleNamespace(id=UID)
        return [
            SimpleNamespace(
                id=path[3],
                to_dict=lambda row=row: dict(row),
                reference=SimpleNamespace(parent=SimpleNamespace(parent=user)),
            )
            for path, row in list(firestore_client.rows.items())
            if path[2:3] == (recording_deletions.WAITS,)
        ]

    monkeypatch.setattr(firestore, 'transactional', transactional)
    monkeypatch.setattr(deletion_finish, 'run_blocking', inline)
    monkeypatch.setattr(recording_deletions, 'waits_page', waits_page)
    monkeypatch.setattr(legal_holds, 'account_deletion_firestore_client', lambda firestore_client=None: client)
    monkeypatch.setattr(
        StrictFirestoreSnapshot,
        'update_time',
        property(lambda s: (s.to_dict() or {}).get('_changed', NOW)),
        raising=False,
    )
    monkeypatch.delenv('CONVERSATIONS_V3_FINISH_OWNER_DELETIONS', raising=False)
    return client


def record(db, *, claims=('c',), transcript=SPOKEN, **fields):
    db.rows[R] = {
        'id': 'r',
        'recording': True,
        'status': 'in_progress',
        'started_at': START,
        'finished_at': CARD_END,
        'transcript_segments': transcript,
        'claims': [{'conversation_id': cid, 'start': START, 'end': CARD_END} for cid in claims],
        **fields,
    }


def delete(db, card=CARD, *, owner=True):
    marker = {'conversation_id': card['id'], **({conversation_tombstones.OWNER_DELETED_FIELD: True} if owner else {})}
    db.rows[('users', UID, 'deleted_conversations', card['id'])] = marker
    store.release_claims(UID, card, firestore_client=db)


def look(db, after=timedelta(0)):
    """One sweep ``after`` the delete; returns the counted reasons."""
    seen = []
    original = deletion_finish._count
    deletion_finish._count = lambda reason, marked_at, now: (seen.append(reason), original(reason, marked_at, now))
    try:
        # Any hour: the slot rule has its own test.
        due, deletion_finish._due = deletion_finish._due, lambda *_: True
        failures = asyncio.run(deletion_finish.sweep(db, datetime.now(timezone.utc) + after, lambda _error: 1))
    finally:
        deletion_finish._count, deletion_finish._due = original, due
    assert failures == 0
    return seen


def erasable(db):
    return store._audio_purge_due(db.rows[R])


SOON, NEXT_DAY = timedelta(minutes=16), timedelta(hours=25)


def test_a_delete_while_recording_is_finished_once_the_recording_completes(db):
    record(db)
    delete(db)
    assert not erasable(db) and look(db, SOON) == [Reason.WAITING]
    db.rows[R]['status'] = 'completed'
    assert look(db) == [Reason.WAITING]  # Not quiet yet.
    assert look(db, SOON) == [Reason.ARMED]
    assert erasable(db)
    assert look(db, SOON) == [Reason.WAITING]
    db.rows[R].update(v3_audio_erased=True, v3_audio_purge_pending=False)
    assert look(db, SOON) == [Reason.FINISHED]
    assert WAIT not in db.rows and NOTED not in db.rows


def test_a_delete_while_pending_is_finished_once_nothing_is_left_to_build(db):
    record(db, status='completed', v3_pending=True)
    delete(db)
    assert not erasable(db) and look(db, SOON) == [Reason.WAITING]
    db.rows[R]['v3_pending'] = False
    assert look(db, SOON) == [Reason.ARMED] and erasable(db)


def test_words_outside_the_deleted_card_survive_with_and_without_their_own_card(db):
    record(db, status='completed', v3_pending=True)
    delete(db)
    db.rows[R].update(v3_pending=False, transcript_segments=[*SPOKEN, *words(900)])
    assert look(db, SOON) == [Reason.OUTSIDE_WORDS]
    db.rows[R]['claims'] = [
        {'conversation_id': 'new', 'start': START + timedelta(minutes=15), 'end': START + timedelta(minutes=16)}
    ]
    assert look(db, NEXT_DAY) == [Reason.LIVING_CLAIM]
    assert not erasable(db) and WAIT in db.rows


@pytest.mark.parametrize(
    'state', [{'status': 'in_progress'}, {'status': 'in_progress', 'v3_pending': True}, {'status': 'failed'}]
)
def test_a_recording_that_never_completes_is_finished_after_a_quiet_day(db, state):
    record(db, **state)
    delete(db)
    assert look(db, timedelta(hours=23)) == [Reason.WAITING]
    db.rows[R]['_changed'] = datetime.now(timezone.utc) + timedelta(hours=10)  # Still being written.
    assert look(db, NEXT_DAY) == [Reason.WAITING] and not erasable(db)
    assert look(db, timedelta(hours=35)) == [Reason.ARMED] and erasable(db)


def test_words_that_landed_later_inside_the_deleted_card_are_not_erased(db):
    record(db)
    delete(db)
    db.rows[R]['status'] = 'completed'
    # The same speech transcribed again: moved a little, a short hole filled.
    db.rows[R]['transcript_segments'] = words(1, 31, 52, 61, 501)
    again = dict(db.rows[R])
    # A late upload filled minutes the card never showed.
    db.rows[R]['transcript_segments'] = [*SPOKEN, *words(240)]
    assert look(db, SOON) == [Reason.OUTSIDE_WORDS] and not erasable(db)
    db.rows[R] = again
    assert look(db, SOON) == [Reason.ARMED]


def test_a_living_second_card_keeps_the_recording_until_the_owner_deletes_it_too(db):
    other = {**CARD, 'id': 'other', 'started_at': CARD_END, 'finished_at': CARD_END + timedelta(minutes=10)}
    record(db, claims=(), transcript=[*SPOKEN, *words(700)])
    db.rows[R]['claims'] = [
        {'conversation_id': card['id'], 'start': card['started_at'], 'end': card['finished_at']}
        for card in (CARD, other)
    ]
    delete(db)
    db.rows[R]['status'] = 'completed'
    assert look(db, NEXT_DAY) == [Reason.LIVING_CLAIM] and WAIT in db.rows
    assert look(db, timedelta(days=31)) == [Reason.LIVING_CLAIM] and WAIT not in db.rows
    db.rows[R]['status'] = 'in_progress'
    delete(db, other)
    assert look(db, NEXT_DAY) == [Reason.ARMED]  # The first delete's times were kept.


def test_a_merge_or_a_repair_that_removes_a_card_leaves_no_wait(db):
    record(db)
    delete(db, owner=False)
    assert db.rows[R]['deleted_spans'] and WAIT not in db.rows and NOTED not in db.rows
    db.rows[R]['status'] = 'completed'
    assert look(db, timedelta(days=9)) == [] and not erasable(db)


def test_a_transferred_card_and_a_backfilled_recording_leave_no_wait(db):
    record(db)
    delete(db, {**CARD, 'v3_claims_transferred_to': 'merged'})
    assert WAIT not in db.rows
    record(db, v3_backfill_run='run')
    delete(db)
    assert WAIT not in db.rows and NOTED not in db.rows


@pytest.mark.parametrize('state', [{'sync_merged_into': 'x'}, {'v3_backfill_run': 'run'}, {'recording': False}, None])
def test_a_recording_that_became_something_else_is_left_alone(db, state):
    record(db)
    delete(db)
    if state is None:
        del db.rows[R]
    else:
        db.rows[R].update(state)
    before = dict(db.rows.get(R) or {})
    assert look(db, NEXT_DAY) == [Reason.NOT_OURS]
    assert (db.rows.get(R) or {}) == before and WAIT not in db.rows


def test_a_hold_placed_after_the_delete_stops_it_until_the_hold_is_lifted(db):
    record(db)
    delete(db)
    hold = ('legal_holds', UID)
    db.rows[hold] = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
    before = dict(db.rows[R])
    assert look(db, timedelta(days=40)) == [Reason.HELD] and db.rows[R] == before and WAIT in db.rows
    db.rows[hold] = {'schema_version': 'unknown'}
    assert look(db, timedelta(days=40)) == [Reason.UNREADABLE] and db.rows[R] == before
    del db.rows[hold]
    assert look(db, NEXT_DAY) == [Reason.ARMED]


def test_retries_change_nothing(db):
    record(db)
    delete(db)
    noted, wait = dict(db.rows[NOTED]), dict(db.rows[WAIT])
    db.rows[R]['transcript_segments'] = [*SPOKEN, *words(240)]
    delete(db)  # A retry must not count later words as seen, nor restart the clock.
    assert db.rows[NOTED] == noted and db.rows[WAIT] == wait
    db.rows[R]['transcript_segments'] = SPOKEN
    assert look(db, NEXT_DAY) == [Reason.ARMED]
    armed = dict(db.rows[R])
    assert look(db, NEXT_DAY) == [Reason.WAITING] and db.rows[R] == armed
    del db.rows[WAIT]  # Another sweep finished it between the list and the look.
    assert deletion_finish.finish_one(db, UID, 'r', NOW) is None


@pytest.mark.parametrize(
    'state',
    [
        {'status': 'in_progress'},
        {'status': 'completed', 'v3_pending': True},
        {'status': 'in_progress', 'v3_pending': True},
        {'status': 'failed'},
    ],
)
def test_the_recordings_stuck_before_the_release_are_not_touched(db, state):
    """Their cards are gone, their tombstones carry no owner mark, and no document lists them."""
    span = {'conversation_id': 'c', 'start': START, 'end': CARD_END}
    record(db, claims=(), deleted_spans=[span], v3_audio_purge_pending=False, **state)
    db.rows[('users', UID, 'deleted_conversations', 'c')] = {'conversation_id': 'c', 'deleted_at': START}
    before = dict(db.rows[R])
    assert look(db, timedelta(days=60)) == []
    store.release_claims(UID, CARD, firestore_client=db)  # A late retry of the old delete.
    assert look(db, timedelta(days=60)) == [] and WAIT not in db.rows
    assert db.rows[R] == before
    # A new delete of another card on the same recording does not vouch for the old one.
    late = {**CARD, 'id': 'late', 'started_at': CARD_END, 'finished_at': CARD_END + timedelta(minutes=5)}
    delete(db, late)
    assert look(db, timedelta(days=2)) == [Reason.OUTSIDE_WORDS] and not erasable(db)


def test_the_kill_switch_stops_the_step_and_turning_it_on_catches_up(db, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_FINISH_OWNER_DELETIONS', 'off')
    record(db)
    delete(db)
    before = dict(db.rows[R])
    assert look(db, NEXT_DAY) == [] and db.rows[R] == before and WAIT in db.rows
    monkeypatch.delenv('CONVERSATIONS_V3_FINISH_OWNER_DELETIONS')
    assert look(db, NEXT_DAY) == [Reason.ARMED]


BROKEN = {'transcript_segments': b'not zlib', 'transcript_segments_compressed': True}


def test_unreadable_words_keep_the_recording(db):
    record(db)
    delete(db)
    db.rows[R].update(BROKEN)
    assert look(db, NEXT_DAY) == [Reason.UNREADABLE] and not erasable(db)
    # Unreadable at the delete: nobody can say later which words the card showed.
    record(db, **BROKEN)
    del db.rows[WAIT], db.rows[NOTED]
    delete(db)
    assert db.rows[NOTED]['deletions'] == [{'conversation_id': 'c', 'seen': None}]
    db.rows[R].update(transcript_segments=SPOKEN, transcript_segments_compressed=False)
    assert look(db, timedelta(days=60)) == [Reason.UNREADABLE] and not erasable(db) and WAIT in db.rows


@pytest.mark.parametrize(
    'state, waits',
    [
        ({'record_upload_sessions': {'token': 1}}, True),
        ({'record_audio_partial': {'generation': 2, 'applied_generation': 1}}, True),
        ({'record_lane_owner': 'batch_live_v1'}, True),
        ({'record_lane_owner': 'batch_live_v1', 'record_sealed_at': 9.0, 'record_units_landed_seal_at': 8.0}, True),
        ({'record_lane_owner': 'batch_live_v1', 'record_sealed_at': 9.0, 'record_units_landed_seal_at': 9.0}, False),
        ({'record_lane_owner': 'batch_sync_v1', 'record_projection_revision': 1}, False),
        ({'transcript_segments': []}, True),
        ({'record_lane_owner': 'batch_sync_v1'}, True),
        ({'record_lane_owner': 'batch_live_v1', 'sync_batch_session_id': 's'}, False),  # Go closes it in the purge.
    ],
)
def test_sound_that_was_not_transcribed_yet_keeps_the_recording(db, state, waits):
    record(db)
    delete(db)
    db.rows[R].update(state, status='completed')
    assert look(db, NEXT_DAY) == [Reason.UNHEARD if waits else Reason.ARMED]


def test_the_words_are_timed_by_the_builders_clock():
    row = {'id': 'r', 'started_at': START, 'transcript_segments': [*words(5, 90), {'text': 'x', 'start': 3, 'end': 1}]}
    assert recording_deletions.word_times(UID, row) == [(w['start'], w['end']) for w in outline._timed_lines([row])]


def test_a_blocked_builder_is_never_asked(db):
    lease = ('users', UID, 'conversation_v3_leases', 'builder')
    db.rows[lease] = blocked = {'v3_blocked_reason': 'target_deleted', 'v3_backoff_until': NOW + timedelta(days=99)}
    record(db, status='completed', v3_pending=True, v3_pending_since=START)
    delete(db)
    assert look(db, SOON) == [Reason.WAITING] and look(db, NEXT_DAY) == [Reason.ARMED]
    assert erasable(db) and db.rows[R]['v3_pending_since'] is None and db.rows[lease] == blocked


def test_only_owed_work_becomes_overdue_and_one_failure_does_not_hide_the_next(db, monkeypatch):
    def count(reason, age):
        return deletion_finish.OWNER_DELETIONS.labels(reason, age)._value.get()

    record(db)
    delete(db)
    db.rows[R].update(BROKEN)
    before = count('unreadable', 'overdue'), count('waiting', 'overdue')
    look(db, timedelta(hours=47))
    assert (count('unreadable', 'overdue'), count('waiting', 'overdue')) == before
    look(db, timedelta(hours=49))
    assert count('unreadable', 'overdue') == before[0] + 1

    db.rows[(*WAIT[:3], 'later')] = {'marked_at': NOW}
    looked = []

    def finish_one(_client, _uid, rid, _now):
        looked.append(rid)
        if rid == 'r':
            raise RuntimeError('synthetic')
        return Reason.WAITING

    monkeypatch.setattr(deletion_finish, 'finish_one', finish_one)
    assert asyncio.run(deletion_finish.sweep(db, datetime.now(timezone.utc), lambda _error: 1)) == 1
    assert looked == ['r', 'later']


def test_a_young_wait_is_looked_at_every_sweep_and_an_old_one_once_an_hour():
    ticks = [NOW + timedelta(minutes=5 * i) for i in range(12)]
    assert all(deletion_finish._due('r', NOW, tick) for tick in ticks)
    for rid in ('r', 'another', 'third'):
        assert sum(deletion_finish._due(rid, NOW - timedelta(days=1), tick) for tick in ticks) == 1
