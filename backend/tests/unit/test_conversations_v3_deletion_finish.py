"""An owner's delete that met an unfinished recording is finished later, and erases only what was deleted.

``_audio_purge_due`` is the existing purge's own gate: a row that passes it is erased by the same sweep.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from functools import partial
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
SESSION = ('users', UID, 'recording_sessions', 's')
WAIT = ('users', UID, recording_deletions.WAITS, 'r')
NOTED = ('users', UID, recording_deletions.DELETIONS, 'r')


def words(*starts, seconds=20):
    """One line of speech at each given second of the recording."""
    return [{'id': f'line {s}', 'text': f'synthetic words {s}', 'start': s, 'end': s + seconds} for s in starts]


SPOKEN = words(0, 30, 60, 500)
CARD = {
    'id': 'c',
    'v3_derived': True,
    'v3_recording_ids': ['r'],
    'started_at': START,
    'finished_at': CARD_END,
    'transcript_segments': SPOKEN,
}
# The owner pressed stop, and the phone has no file of this recording left.
STOPPED = {
    'end_type': 'user_initiated',
    'last_speech_at': (START + timedelta(seconds=520)).timestamp(),
    'end_decided_at': CARD_END.timestamp(),
    'pending_wals': 0,
}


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

    def waits(_limit, _after=None, *, firestore_client):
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
    monkeypatch.setattr(recording_deletions, 'next_waits', waits, raising=False)
    # The owner's lists are asked on the emulator (tests/integration/test_owner_deletion_finish_emulator.py).
    monkeypatch.setattr(deletion_finish, 'owes_transcription', lambda _uid: False, raising=False)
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
        'external_data': {'recording_session_id': 's'},
        **fields,
    }
    db.rows[SESSION] = {'uid': UID, 'conversation_id': 'r', 'capture_end': dict(STOPPED)}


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
        failures = asyncio.run(deletion_finish.sweep(db, datetime.now(timezone.utc) + after, lambda _error: 1))
    finally:
        deletion_finish._count = original
    assert failures == 0
    return seen


def erasable(db):
    return store._audio_purge_due(db.rows[R])


def claim(db):
    """The purge's own first step on the armed recording."""
    recheck = partial(deletion_finish.still_deleted, UID, 'r')
    return store.claim_audio_purge(UID, 'r', recheck=recheck, firestore_client=db)


SOON, NEXT_DAY = timedelta(minutes=16), timedelta(hours=25)


def test_a_delete_while_recording_is_finished_once_the_recording_completes(db):
    record(db)
    db.rows[SESSION]['capture_end'] = None
    delete(db)
    assert look(db, SOON) == [Reason.OPEN] and not erasable(db)
    db.rows[R]['status'] = 'completed'
    db.rows[SESSION]['capture_end'] = STOPPED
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
    assert not erasable(db) and look(db) == [Reason.WAITING]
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


@pytest.mark.parametrize('state', [{'status': 'in_progress'}, {'status': 'in_progress', 'v3_pending': True}])
def test_a_recording_that_never_completes_is_finished_once_the_phone_says_it_has_nothing_left(db, state):
    record(db, **state)
    delete(db)
    assert look(db) == [Reason.WAITING]
    db.rows[R]['_changed'] = datetime.now(timezone.utc) + timedelta(hours=10)  # Still being written.
    assert look(db, SOON) == [Reason.WAITING] and not erasable(db)
    assert look(db, timedelta(hours=11)) == [Reason.ARMED] and erasable(db)


@pytest.mark.parametrize(
    'end',
    [
        None,
        {**STOPPED, 'pending_wals': 1},
        {key: value for key, value in STOPPED.items() if key != 'pending_wals'},
        {**STOPPED, 'end_type': 'silence_backstop'},
        {**STOPPED, 'end_type': 'unknown'},
        {**STOPPED, 'last_speech_at': None},
        # The recording went on after this stop, or its last speech has not landed.
        {**STOPPED, 'end_decided_at': (START + timedelta(minutes=5)).timestamp()},
        {**STOPPED, 'last_speech_at': (START + timedelta(minutes=30)).timestamp()},
    ],
)
@pytest.mark.parametrize('status', ['in_progress', 'completed'])
def test_a_capture_that_nobody_proved_closed_is_kept_however_quiet_it_is(db, end, status):
    record(db)
    db.rows[SESSION]['capture_end'] = end
    delete(db)
    db.rows[R]['status'] = status
    before = dict(db.rows[R])
    seen = look(db, timedelta(days=29))
    assert db.rows[R] == before and WAIT in db.rows
    # The part the phone still had: its target must not have been deleted by this step.
    assert ('users', UID, 'deleted_conversations', 'r') not in db.rows
    assert seen == [Reason.OPEN]


@pytest.mark.parametrize(
    'state',
    [
        {'external_data': None},
        {'external_data': {'recording_session_id': 'another'}},
        {'sync_batch_session_id': 'go'},
        {'sync_merged_from': ['other']},
    ],
)
def test_a_recording_the_phone_never_vouches_for_is_kept(db, state):
    record(db, **state)
    delete(db)
    db.rows[R]['status'] = 'completed'
    look(db, NEXT_DAY)
    assert not erasable(db)


def test_another_recordings_end_proves_nothing(db):
    record(db)
    db.rows[SESSION]['conversation_id'] = 'other'
    delete(db)
    look(db, NEXT_DAY)
    assert not erasable(db)


LATER = {'text': 'said by another person', 'start': 35, 'end': 45}


@pytest.mark.parametrize(
    'now_stored',
    [
        [*SPOKEN, *words(240)],  # Minutes the card never showed.
        [*SPOKEN, *words(51, seconds=8)],  # The 10 seconds between two lines it showed.
        [*SPOKEN, *words(521, seconds=10)],  # Right behind its last line.
        [*SPOKEN, LATER],  # Another voice over a line it showed.
        [{**SPOKEN[0], 'text': 'synthetic words 0 and one more thing'}, *SPOKEN[1:]],  # More text in the same line.
        [{'text': 'all in one', 'start': 0, 'end': 80}],  # One line over the gaps.
    ],
)
def test_words_the_card_did_not_show_are_not_erased(db, now_stored):
    record(db)
    delete(db)
    db.rows[R].update(status='completed', transcript_segments=now_stored)
    seen = look(db, NEXT_DAY)
    assert not erasable(db)
    assert seen == [Reason.OUTSIDE_WORDS]


def test_the_same_speech_transcribed_again_is_still_the_deleted_speech(db):
    record(db)
    delete(db)
    again = [{**line, 'id': None, 'start': line['start'] + 0.7, 'end': line['end'] + 0.7} for line in SPOKEN]
    db.rows[R].update(status='completed', transcript_segments=again)
    assert look(db, SOON) == [Reason.ARMED]


def test_words_that_landed_before_the_delete_but_never_reached_the_card_are_kept(db):
    record(db, transcript=[*SPOKEN, *words(240)])
    delete(db)  # The card still shows SPOKEN alone.
    db.rows[R]['status'] = 'completed'
    seen = look(db, NEXT_DAY)
    assert not erasable(db)
    assert seen == [Reason.OUTSIDE_WORDS]


@pytest.mark.parametrize(
    'card',
    [
        {'transcript_segments': []},
        {'transcript_segments': None},
        {'transcript_segments': b'not zlib', 'transcript_segments_compressed': True},
        {'is_locked': True},
    ],
)
def test_a_card_whose_words_are_not_known_keeps_the_recording(db, card):
    record(db)
    delete(db, {**CARD, **card})
    db.rows[R]['status'] = 'completed'
    seen = look(db, NEXT_DAY)
    assert not erasable(db)
    assert db.rows[NOTED]['deletions'] == [{'conversation_id': 'c', 'seen': None}]
    assert seen == [Reason.UNKNOWN_WORDS] and WAIT not in db.rows


def test_a_card_of_two_recordings_vouches_only_for_the_lines_of_each(db):
    second = {'id': 'other line', 'text': 'spoken into the other device', 'start': 240, 'end': 260}
    record(db)
    delete(db, {**CARD, 'v3_recording_ids': ['r', 'other'], 'transcript_segments': [*SPOKEN, second]})
    late = {'id': 'new', 'text': 'late words of this one', 'start': 240, 'end': 260}
    db.rows[R].update(status='completed', transcript_segments=[*SPOKEN, late])
    look(db, NEXT_DAY)
    assert not erasable(db)
    db.rows[R]['transcript_segments'] = SPOKEN
    assert look(db, NEXT_DAY) == [Reason.ARMED]


def test_a_living_second_card_keeps_the_recording_until_the_owner_deletes_it_too(db):
    other = {**CARD, 'id': 'other', 'started_at': CARD_END, 'finished_at': CARD_END + timedelta(minutes=10)}
    other['transcript_segments'] = [{**words(700)[0], 'start': 100, 'end': 120}]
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
    reason = Reason.UNHEARD if state['status'] == 'failed' else Reason.OUTSIDE_WORDS
    assert look(db, timedelta(days=2)) == [reason] and not erasable(db)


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
    assert look(db, timedelta(days=31)) == [Reason.UNREADABLE] and WAIT not in db.rows and not erasable(db)


SEALED = {'record_sealed_at': 9.0, 'record_audio_closed': True}


@pytest.mark.parametrize(
    'state, waits',
    [
        ({'record_upload_sessions': {'token': 1}}, True),
        ({'record_upload_failed': True}, True),
        ({'status': 'failed'}, True),
        ({'record_audio_partial': {'generation': 2, 'applied_generation': 1}}, True),
        ({'record_lane_owner': 'batch_live_v1'}, True),
        ({'record_lane_owner': 'batch_live_v1', **SEALED, 'record_units_landed_seal_at': 8.0}, True),
        ({'record_lane_owner': 'batch_live_v1', **SEALED, 'record_units_landed_seal_at': 9.0}, False),
        # One piece landed. The revision counts pieces; it does not say that it was the last one.
        ({'record_lane_owner': 'batch_sync_v1', 'record_projection_revision': 1, 'record_audio_closed': True}, True),
        ({'record_lane_owner': 'batch_sync_v1', 'record_projection_revision': 1}, False),
        ({'transcript_segments': []}, True),
    ],
)
def test_sound_that_was_not_transcribed_yet_keeps_the_recording(db, state, waits):
    record(db)
    delete(db)
    db.rows[R].update({'status': 'completed', **state})
    seen = look(db, NEXT_DAY)
    assert erasable(db) is not waits
    assert seen == [Reason.UNHEARD if waits else Reason.ARMED]


@pytest.mark.parametrize(
    'jobs, owes, stage', [(1, False, 'prod'), (None, False, 'prod'), (0, True, 'prod'), (0, False, '')]
)
def test_a_piece_that_is_held_or_waiting_elsewhere_keeps_the_recording(db, monkeypatch, jobs, owes, stage):
    monkeypatch.undo()
    monkeypatch.setenv('OMI_ENV_STAGE', stage)
    monkeypatch.setattr(deletion_finish, 'live_legacy_jobs', lambda _uid: jobs)
    monkeypatch.setattr(recording_deletions, 'owes_transcription', lambda _uid, _namespace: owes)
    assert deletion_finish.owes_transcription(UID)  # A stage that is not set is an error, and an error is a yes.
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(deletion_finish, 'live_legacy_jobs', lambda _uid: 0)
    monkeypatch.setattr(recording_deletions, 'owes_transcription', lambda _uid, _namespace: False)
    assert not deletion_finish.owes_transcription(UID)


def test_a_waiting_piece_is_asked_for_last_and_keeps_the_recording(db, monkeypatch):
    record(db)
    delete(db)
    db.rows[R]['status'] = 'completed'
    monkeypatch.setattr(deletion_finish, 'owes_transcription', lambda _uid: True)
    assert look(db, NEXT_DAY) == [Reason.UNHEARD] and not erasable(db)


def test_speech_that_lands_after_the_look_stops_the_purge(db):
    record(db)
    delete(db)
    db.rows[R]['status'] = 'completed'
    assert look(db, SOON) == [Reason.ARMED] and erasable(db)
    db.rows[R]['transcript_segments'] = [*SPOKEN, *words(240)]
    assert claim(db) is False
    assert not erasable(db) and 'deleted' not in db.rows[R]
    assert ('users', UID, 'deleted_conversations', 'r') not in db.rows
    assert look(db, SOON) == [Reason.OUTSIDE_WORDS] and WAIT in db.rows
    db.rows[R]['transcript_segments'] = SPOKEN
    assert look(db, SOON) == [Reason.ARMED]
    assert claim(db) and db.rows[R]['v3_audio_erased'] is True


def test_a_purge_that_another_path_armed_is_not_asked_again(db):
    record(db, status='completed', transcript=[*SPOKEN, *words(240)])
    delete(db)
    assert erasable(db) and claim(db)


def test_the_words_are_timed_by_the_builders_clock():
    row = {'id': 'r', 'started_at': START, 'transcript_segments': [*words(5, 90), {'text': 'x', 'start': 3, 'end': 1}]}
    timed = [(line.start, line.end) for line in recording_deletions.lines(UID, row)]
    assert timed == [(w['start'], w['end']) for w in outline._timed_lines([row])]


def test_a_blocked_builder_is_never_asked(db):
    lease = ('users', UID, 'conversation_v3_leases', 'builder')
    db.rows[lease] = blocked = {'v3_blocked_reason': 'target_deleted', 'v3_backoff_until': NOW + timedelta(days=99)}
    record(db, status='completed', v3_pending=True, v3_pending_since=START)
    delete(db)
    assert look(db, SOON) == [Reason.ARMED]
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


def test_a_sweep_stops_in_time_and_the_next_one_goes_on_from_there(db, monkeypatch):
    waits = [
        SimpleNamespace(
            id=str(i),
            to_dict=lambda: {'marked_at': NOW},
            reference=SimpleNamespace(path=f'wait/{i}', parent=SimpleNamespace(parent=SimpleNamespace(id=UID))),
        )
        for i in range(5)
    ]
    clock, looked, turns = [0.0], [], []

    def finish_one(_client, _uid, rid, _now):
        looked.append(rid)
        clock[0] += deletion_finish.SECONDS / 2

    monkeypatch.setattr(deletion_finish, 'finish_one', finish_one)
    monkeypatch.setattr(deletion_finish.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(recording_deletions, 'next_waits', lambda _limit, *, firestore_client: waits)
    monkeypatch.setattr(recording_deletions, 'save_turn', turns.append)
    asyncio.run(deletion_finish.sweep(db, NOW, lambda _error: 1))
    assert looked == ['0', '1'] and turns == ['wait/1']


@pytest.mark.parametrize(
    'state', [{'claims': [{'conversation_id': 'x'}]}, BROKEN, {'record_upload_sessions': {'t': 1}}]
)
def test_every_wait_ends_after_thirty_days(db, state):
    record(db)
    delete(db)
    db.rows[R].update(state)
    look(db, timedelta(days=29))
    assert WAIT in db.rows
    counted = look(db, timedelta(days=31))
    assert WAIT not in db.rows and NOTED in db.rows and not erasable(db)
    assert len(counted) == 1 and look(db, timedelta(days=32)) == []
