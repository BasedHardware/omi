"""Uploads that the server kept and Python transcribes leave the same two times on the recording as Go Batch does.

Real projection and assignment run over a strict in-memory Firestore; owner, rows and words are synthetic.
"""

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from database import conversations as db
from database.finalization_tasks import PENDING_JOB
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from tests.unit.test_batch_pipeline_projection_donor_dedupe import batch_projection  # noqa: F401
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from tests.unit.test_sync_cross_job_assignment import chunk, conversations, intake, load_dependencies  # noqa: F401
from tests.unit.test_sync_donor_live_dedupe import WORDS, flags, setup_transfer  # noqa: F401
from utils.batch_pipeline.go_backfill import Backfill
from utils.batch_pipeline.scheduler import Scheduler
from utils.conversations.factory import deserialize_conversation
from utils.conversations.v3 import quiet_server, triggers

ACCEPTED = 1_700_000_000.25
LATER = ACCEPTED + 3600
PHONE = None
DAY = 86400
UPLOAD = SimpleNamespace(record_origin=False, native_record=False)


def at(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def words(index, accepted_at):
    """The next ten seconds of one talk, from a held file or (without a time) from the phone."""
    line = chunk(f'unit-{index}', 1000 + 10 * index, text=f'Sentence number {index} is about topic {index * 7}.')
    line.update(recording=True, v3_pending=True, v3_speech_landed_at=datetime.now(timezone.utc))
    return {**line, '_batch_held_accepted_at': accepted_at}


@pytest.mark.parametrize(
    'arrivals, taken, expected',
    [
        ([ACCEPTED], False, ACCEPTED),
        ([PHONE], False, None),
        ([ACCEPTED, LATER], False, LATER),
        ([LATER, ACCEPTED], False, LATER),
        ([LATER, ACCEPTED], True, LATER),
        ([ACCEPTED, PHONE], False, None),
        ([PHONE, ACCEPTED], False, 0),  # The card has the phone's words too, and those are fresh.
        ([PHONE, ACCEPTED], True, 0),
        ([ACCEPTED, PHONE, LATER], False, 1),
        ([PHONE, ACCEPTED, LATER], True, 0),
    ],
)
def test_the_newest_words_carry_when_the_server_accepted_them(arrivals, taken, expected):
    """``taken``: the builder takes the words after each arrival. A small number is the arrival whose landing counts."""
    store = StrictFirestore()
    landed = []
    for index, accepted_at in enumerate(arrivals):
        intake(store, words(index, accepted_at))
        [row] = conversations(store)
        assert '_batch_held_accepted_at' not in row
        landed.append(row['v3_speech_landed_at'])
        if taken:
            row['v3_pending'] = False
            store.rows[('users', 'u', 'conversations', row['id'])] = row
    assert len(row['transcript_segments']) == len(arrivals)
    times = {None: None, ACCEPTED: at(ACCEPTED), LATER: at(LATER), **dict(enumerate(landed))}
    assert quiet_server._released_file_accepted_at(row) == times[expected]


def test_a_repeat_of_the_same_file_changes_neither_time():
    store = StrictFirestore()
    intake(store, words(0, ACCEPTED))
    [before] = conversations(store)
    intake(store, words(0, LATER))
    [after] = conversations(store)
    for field in ('v3_speech_landed_at', quiet_server.RELEASED_LANDED_FIELD, quiet_server.HELD_ACCEPTED_FIELD):
        assert after[field] == before[field]


def test_a_held_file_that_joins_two_recordings_without_new_words_is_dated_too(flags, monkeypatch):  # noqa: F811
    store, live, _donor = setup_transfer(monkeypatch, WORDS + ' tomorrow')
    live.update(recording=True, v3_pending=True, v3_speech_landed_at=at(ACCEPTED - DAY))
    live.update(record_lane_owner='batch_live_v1', record_projection_revision=1)
    repeat = {**chunk('repeat', 1002, WORDS), 'data_protection_level': 'standard', '_batch_held_accepted_at': ACCEPTED}
    row, created, _ = db.assign_sync_conversation('u', repeat, target_id='live', firestore_client=store)
    assert not created
    texts = [segment['text'] for segment in row['transcript_segments']]
    assert texts == [WORDS, WORDS + ' tomorrow']  # Only the words of the other recording moved here.
    assert quiet_server._released_file_accepted_at(row) == at(ACCEPTED)


@pytest.mark.parametrize('waited, kept', [(2 * DAY, True), (DAY + 1, True), (DAY, False), (600, False)])
def test_an_upload_parked_until_its_owner_has_allowance_counts_from_its_arrival(waited, kept):
    store, work = MemoryStore(), replace(item('parked'), requires_compute_admission=True)
    store.run(lambda tx: Scheduler.enqueue_in_transaction(tx, work, ACCEPTED, park_allowance=True))
    assert store.rows['jobs', 'parked']['state'] == 'allowance_held'
    released = ACCEPTED + waited
    store.run(lambda tx: Scheduler.release_allowance_in_transaction(tx, tx.get('jobs', 'parked'), released))
    job = store.rows['jobs', 'parked']
    assert job['state'] == 'ready'
    assert quiet_server.upload_kept_since(job, UPLOAD, released) == (ACCEPTED if kept else None)


@pytest.mark.parametrize(
    'job, binding, since',
    [
        ({'enqueued_at': ACCEPTED}, UPLOAD, ACCEPTED),
        ({'enqueued_at': ACCEPTED, 'held_accepted_at': LATER}, UPLOAD, LATER),
        ({'enqueued_at': ACCEPTED}, SimpleNamespace(record_origin=True, native_record=False), None),
        ({'enqueued_at': ACCEPTED}, SimpleNamespace(record_origin=False, native_record=True), None),
        ({'enqueued_at': 'yesterday'}, UPLOAD, None),
        ({'enqueued_at': float('nan')}, UPLOAD, None),
        ({'enqueued_at': 0.0}, UPLOAD, None),
        ({}, UPLOAD, None),
        (None, UPLOAD, None),
    ],
)
def test_only_uploads_the_server_kept_are_dated(job, binding, since):
    assert quiet_server.upload_kept_since(job, binding, ACCEPTED + 2 * DAY) == since


@pytest.mark.parametrize('value', [float('inf'), float('nan'), ACCEPTED * 1000, -1, 0, True, 'yesterday', None])
def test_a_broken_accept_time_is_dropped(value):
    held = Backfill('content', accepted_at=value)
    assert held.accepted_at is None and held.capture_facts() == {}


def projected(lane, monkeypatch, admitted, **job_fields):
    """Project one upload into a new recording and return the stored row."""
    monkeypatch.setattr(triggers, 'conversations_v3_enabled', lambda uid: admitted)
    monkeypatch.setattr(triggers, 'changed', lambda *a, **k: None)
    lane.context['conversation_id'] = None
    binding = replace(lane.binding, target_conversation_id=None)
    work = replace(lane.work, capture_time_trust='untrusted', requires_compute_admission=False)
    job = lane.client.rows[(f'{lane.namespace}_jobs', 'segment')]
    job.update(work.to_dict(), projection_binding=asdict(binding), **job_fields)
    lane.projector.project('segment')
    receipt = lane.client.rows[(f'{lane.namespace}_results', 'segment')]['projection']
    return lane.client.rows[('users', 'u', 'conversations', receipt['conversation_id'])]


@pytest.mark.parametrize('waited, kept', [(2 * DAY, True), (600, False)])
def test_projection_dates_an_upload_that_waited_in_the_queue(batch_projection, monkeypatch, waited, kept):  # noqa: F811
    monkeypatch.setattr(batch_projection.projector, 'clock', lambda: ACCEPTED + waited)
    stored = projected(batch_projection, monkeypatch, True, enqueued_at=ACCEPTED)
    assert stored['recording'] is True
    assert quiet_server._released_file_accepted_at(stored) == (at(ACCEPTED) if kept else None)


@pytest.mark.parametrize('admitted', [True, False])
@pytest.mark.parametrize('accepted_at', [ACCEPTED, None])
def test_projection_reads_the_time_from_the_job(batch_projection, monkeypatch, admitted, accepted_at):  # noqa: F811
    stored = projected(
        batch_projection, monkeypatch, admitted, **({'held_accepted_at': accepted_at} if accepted_at else {})
    )
    assert bool(stored.get('recording')) is admitted
    marked = admitted and accepted_at
    assert quiet_server._released_file_accepted_at(stored) == (at(accepted_at) if marked else None)
    assert (quiet_server.HELD_ACCEPTED_FIELD in stored) is bool(marked)
    if marked:
        sound_ended = max(at(ACCEPTED), stored['finished_at'])
        for hours, quiet in ((23, False), (25, True)):
            card = {'finished_at': stored['finished_at'], 'v3_recording_ids': ['r']}
            quiet_server.mark(card, {'r': stored}, sound_ended + timedelta(hours=hours))
            assert card.get('v3_quiet_repair', False) is quiet


# Conversations of an app that does not use v3 have no recording, so assignment marks them itself.


@pytest.fixture
def saved(monkeypatch):
    """When each conversation was last saved, as Firestore reports it. The fixture store keeps no such time."""
    times = {}
    real = StrictFirestoreDocument.get

    def get(self, *args, **kwargs):
        snapshot = real(self, *args, **kwargs)
        snapshot.update_time = times.get(self.path[-1])
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    return times


def old_words(index, held):
    """The same ten seconds for a conversation without a recording. ``held`` is when the server accepted the file."""
    line = chunk(f'unit-{index}', 1000 + 10 * index, text=f'Sentence number {index} is about topic {index * 7}.')
    line['transcript_segments'][0]['id'] = f'line-{index}'
    return {**line, 'structured': {}, '_batch_held_accepted_at': held, '_batch_held_file': bool(held)}


FRESH, AN_HOUR, TWO_DAYS = None, timedelta(hours=1), timedelta(days=2)


def settle(store, saved, untouched, **fields):
    """The notes of the only conversation were written, so nothing is owed, and it was last saved that long ago."""
    [row] = conversations(store)
    row.update({'sync_processing_hold': {'held': False}, 'structured': {'overview': 'Written.'}, **fields})
    store.rows[('users', 'u', 'conversations', row['id'])] = row
    saved[row['id']] = datetime.now(timezone.utc) - untouched
    return row


@pytest.mark.parametrize(
    'arrivals, quiet',
    [
        ([(ACCEPTED, None)], True),
        ([(FRESH, None)], False),
        ([(ACCEPTED, None), (ACCEPTED, AN_HOUR)], True),  # Many files of one talk, minutes apart.
        ([(FRESH, None), (ACCEPTED, TWO_DAYS)], True),
        ([(FRESH, None), (ACCEPTED, AN_HOUR)], False),  # The phone's words may still owe their tasks.
        ([(ACCEPTED, None), (FRESH, AN_HOUR)], False),
        ([(ACCEPTED, None), (FRESH, AN_HOUR), (ACCEPTED, AN_HOUR)], False),
    ],
)
def test_an_old_card_of_a_held_file_is_quiet_and_fresh_words_win(saved, arrivals, quiet):
    """Each arrival is one file and how long the conversation had not been saved when it came."""
    store = StrictFirestore()
    for index, (held, untouched) in enumerate(arrivals):
        if index:
            settle(store, saved, untouched)
        intake(store, old_words(index, held))
    [row] = conversations(store)
    assert len(row['transcript_segments']) == len(arrivals)
    assert not [key for key in row if key.startswith('_batch')]
    assert bool(row.get('v3_quiet_repair')) is quiet
    assert quiet_server.HELD_ACCEPTED_FIELD not in row and 'v3_speech_landed_at' not in row
    assert deserialize_conversation(row).v3_quiet_repair is quiet  # What the notes, tasks and webhooks look at.


@pytest.mark.parametrize(
    'marked, upload, untouched, quiet',
    [
        (True, old_words(1, FRESH), AN_HOUR, False),  # Fresh words from the computer get their tasks.
        (True, old_words(1, FRESH), TWO_DAYS, False),
        (True, old_words(1, ACCEPTED), AN_HOUR, True),
        (False, old_words(1, ACCEPTED), TWO_DAYS, True),
        (False, old_words(1, ACCEPTED), AN_HOUR, False),
        (False, old_words(1, FRESH), TWO_DAYS, False),
        (False, {**old_words(1, ACCEPTED), '_batch_held_file': False}, TWO_DAYS, False),  # It only waited here.
    ],
)
def test_a_desktop_upload_into_a_server_recording_follows_the_same_rule(saved, marked, upload, untouched, quiet):
    """Such an upload replaces its part of the recording, in a branch of its own."""
    store = StrictFirestore()
    intake(store, old_words(0, FRESH))
    lane = {'record_lane_owner': 'batch_sync_v1', 'data_protection_level': 'standard'}
    row = settle(store, saved, untouched, **lane, **({'v3_quiet_repair': True} if marked else {}))
    upload = {**upload, '_batch_replace_live': {'start': 1010, 'end': 1020}}
    intake(store, upload, target_id=row['id'])
    [row] = conversations(store)
    assert len(row['transcript_segments']) == 2
    assert bool(row.get('v3_quiet_repair')) is quiet


@pytest.mark.parametrize('hours, quiet', [(23, False), (25, True)])
def test_the_day_of_an_old_card_starts_when_the_talk_ended(hours, quiet):
    """The server can accept a file before its talk ends."""
    row = {'finished_at': at(ACCEPTED + 3600)}
    quiet_server.mark_old_card(row, {}, [], {}, ACCEPTED, row['finished_at'] + timedelta(hours=hours))
    assert bool(row.get('v3_quiet_repair')) is quiet


@pytest.mark.parametrize(
    'owed, quiet',
    [
        ({'processing_deferred': True}, False),  # The notes of the phone's words wait for allowance.
        ({'sync_processing_hold': {'held': True}}, False),
        ({PENDING_JOB: 'job'}, False),
        ({'deferred': True}, False),  # A desktop conversation waits for its first opening.
        ({'status': 'processing'}, False),
        ({'status': 'failed'}, False),
        ({'summary_retryable': True}, False),
        ({'structured': {'title': 'Placeholder'}, 'summary_output_present': False}, False),
        ({'structured': None}, False),
        ({'structured': {}, 'summary_output_present': True}, True),
        ({'structured': {'sections': [{'body_markdown': 'Written.'}]}}, True),
        ({'structured': {}, 'summary_blocked_reason': 'content_below_floor'}, True),  # Too short for any notes.
        ({'processing_deferred': False, PENDING_JOB: None}, True),
        ({'processing_deferred': True, 'v3_quiet_repair': True}, True),  # Only the notes of held words wait.
    ],
)
def test_a_conversation_that_still_owes_its_notes_stays_ordinary(saved, owed, quiet):
    store = StrictFirestore()
    intake(store, old_words(0, FRESH))
    settle(store, saved, TWO_DAYS, **owed)
    intake(store, old_words(1, ACCEPTED))
    [row] = conversations(store)
    assert len(row['transcript_segments']) == 2
    assert bool(row.get('v3_quiet_repair')) is quiet


@pytest.mark.parametrize(
    'source, target, untouched, quiet',
    [
        (True, True, AN_HOUR, True),
        (True, False, TWO_DAYS, True),
        (True, False, AN_HOUR, False),
        (False, True, TWO_DAYS, False),
        (False, False, TWO_DAYS, False),
    ],
)
def test_the_bridge_to_a_live_conversation_keeps_the_silence(saved, source, target, untouched, quiet):
    """``utils/sync/bridge.py`` hands over the stored conversation itself, not a file."""
    store, other = StrictFirestore(), StrictFirestore()
    intake(store, old_words(0, ACCEPTED if source else FRESH))
    intake(other, old_words(3, FRESH))
    row = settle(store, saved, untouched)
    live = settle(other, saved, untouched, id='live', **({'v3_quiet_repair': True} if target else {}))
    store.rows[('users', 'u', 'conversations', 'live')] = live
    joined, _, _ = db.assign_sync_conversation('u', dict(row), target_id='live', firestore_client=store)
    assert joined['id'] == 'live' and len(joined['transcript_segments']) == 2
    assert bool(joined.get('v3_quiet_repair')) is quiet


def test_an_old_card_without_a_known_save_time_stays_ordinary(saved):
    store = StrictFirestore()
    intake(store, old_words(0, FRESH))
    settle(store, saved, TWO_DAYS)
    saved.clear()
    intake(store, old_words(1, ACCEPTED))
    [row] = conversations(store)
    assert 'v3_quiet_repair' not in row


def test_a_file_held_for_less_than_a_day_makes_an_ordinary_old_card():
    store = StrictFirestore()
    intake(store, old_words(0, (datetime.now(timezone.utc) - timedelta(hours=23)).timestamp()))
    [row] = conversations(store)
    assert 'v3_quiet_repair' not in row


def test_a_repeat_of_a_held_file_leaves_the_old_card_as_it_is(saved):
    store = StrictFirestore()
    intake(store, old_words(0, FRESH))
    settle(store, saved, TWO_DAYS)
    intake(store, old_words(0, ACCEPTED))
    [after] = conversations(store)
    assert 'v3_quiet_repair' not in after


@pytest.mark.parametrize('accepted_at', [ACCEPTED, None])
def test_an_old_card_without_an_end_stays_ordinary(accepted_at):
    row = {'id': 'c'}
    quiet_server.mark_old_card(row, {}, [], {}, accepted_at, at(ACCEPTED + 9 * DAY))
    assert row == {'id': 'c'}


@pytest.mark.parametrize('field', ['recording', 'v3_derived'])
def test_the_builder_keeps_deciding_for_v3_rows(field):
    row = {field: True, 'finished_at': at(ACCEPTED)}
    quiet_server.mark_old_card(row, {}, [], {}, ACCEPTED, at(ACCEPTED + 9 * DAY))
    assert quiet_server.QUIET_FIELD not in row


@pytest.mark.parametrize(
    'job, quiet',
    [
        ({'held_accepted_at': ACCEPTED}, True),
        ({'enqueued_at': ACCEPTED}, False),  # Waited here for two days, but was never held.
        ({}, False),
    ],
)
def test_projection_marks_old_cards_of_held_files_only(batch_projection, monkeypatch, job, quiet):  # noqa: F811
    monkeypatch.setattr(batch_projection.projector, 'clock', lambda: ACCEPTED + 2 * DAY)
    stored = projected(batch_projection, monkeypatch, False, **job)
    assert not stored.get('recording')
    assert bool(stored.get('v3_quiet_repair')) is quiet
