"""Held files that Python transcribes leave the same two times on the recording as Go Batch does.

Real projection and assignment run over a strict in-memory Firestore; owner, rows and words are synthetic.
"""

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone

import pytest

from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_projection_donor_dedupe import batch_projection  # noqa: F401
from tests.unit.test_sync_cross_job_assignment import chunk, conversations, intake, load_dependencies  # noqa: F401
from utils.conversations.v3 import quiet_server, triggers

ACCEPTED = 1_700_000_000.25
LATER = ACCEPTED + 3600
PHONE = None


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


@pytest.mark.parametrize('admitted', [True, False])
@pytest.mark.parametrize('accepted_at', [ACCEPTED, None])
def test_projection_reads_the_time_from_the_job(batch_projection, monkeypatch, admitted, accepted_at):  # noqa: F811
    lane = batch_projection
    monkeypatch.setattr(triggers, 'conversations_v3_enabled', lambda uid: admitted)
    monkeypatch.setattr(triggers, 'changed', lambda *a, **k: None)
    lane.context['conversation_id'] = None
    binding = replace(lane.binding, target_conversation_id=None)
    work = replace(lane.work, capture_time_trust='untrusted', requires_compute_admission=False)
    job = lane.client.rows[(f'{lane.namespace}_jobs', 'segment')]
    job.update(work.to_dict(), projection_binding=asdict(binding))
    if accepted_at:
        job['held_accepted_at'] = accepted_at
    lane.projector.project('segment')
    receipt = lane.client.rows[(f'{lane.namespace}_results', 'segment')]['projection']
    stored = lane.client.rows[('users', 'u', 'conversations', receipt['conversation_id'])]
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
