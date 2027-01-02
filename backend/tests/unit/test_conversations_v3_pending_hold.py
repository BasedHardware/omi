"""An automatic stretch does not lock while a batch capture beside it still owes its transcript (``v3/pending_hold``).

On 2026-12-07 six automatic cards split 0.2 s to 78 s apart: the stretch locked five minutes after its last landed
speech while the next batch capture of the same talk was still recording or transcribing, and that speech then
landed behind a locked card. Synthetic rows only.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from utils.conversations.v3 import outline, pending_hold, policy

AT = datetime(2026, 12, 8, 1, 30, tzinfo=timezone.utc)
LOCK = outline.SILENCE


def at(seconds):
    return AT + timedelta(seconds=seconds)


@pytest.fixture(autouse=True)
def default_switch(monkeypatch):
    monkeypatch.delenv('CONVERSATIONS_V3_PENDING_CAPTURE_HOLD', raising=False)


def spoken(**extra):
    """Speech from 0 s to 100 s, landed."""
    return {
        'id': 'a',
        'recording': True,
        'status': 'completed',
        'record_lane_owner': 'batch_live_v1',
        'started_at': AT,
        'finished_at': at(100),
        'transcript_segments': [{'text': 'speech for a synthetic plan', 'start': 0, 'end': 100}],
        **extra,
    }


def capture(opened=104, **extra):
    """The next live batch capture of the talk, opened ``opened`` s in, still recording with no transcript."""
    return {
        'id': 'b',
        'recording': True,
        'status': 'in_progress',
        'record_lane_owner': 'batch_live_v1',
        'started_at': at(opened),
        'created_at': at(opened),
        **extra,
    }


def last(members, seconds):
    return outline.stretches(members, at(seconds), lock_delay=LOCK)[-1]


def test_a_stretch_locks_on_its_delay_with_no_pending_capture():
    group = last([spoken()], 100 + 301)
    assert group['locked'] and group['finished']


def test_the_next_capture_still_recording_keeps_the_stretch_open_and_moves_its_wake():
    group = last([spoken(), capture()], 100 + 301)
    assert not group['locked'] and not group['finished']
    # The builder's wake (settle_from + lock delay) lands when the hold ends: TRANSCRIPT_WAIT after the open.
    assert group['settle_from'] + LOCK == at(104) + policy.TRANSCRIPT_WAIT


def test_pending_capture_defers_the_wake_only_when_the_lock_is_due():
    due = at(100) + LOCK
    members = [spoken(), capture()]
    before_due = last(members, (due - AT).total_seconds() - 1)
    assert not before_due['locked']
    assert before_due['settle_from'] + LOCK == due

    at_due = last(members, (due - AT).total_seconds())
    assert not at_due['locked']
    assert at_due['settle_from'] + LOCK == at(104) + policy.TRANSCRIPT_WAIT


def test_its_speech_joins_the_same_stretch_when_it_lands():
    landed = capture(
        status='completed',
        finished_at=at(400),
        transcript_segments=[{'text': 'more speech for the plan', 'start': 2, 'end': 290}],
    )
    (group,) = outline.stretches([spoken(), landed], at(420), lock_delay=LOCK)
    assert {line['conversation_id'] for line in group['lines']} == {'a', 'b'}
    assert not group['finished']


def test_an_overlapping_capture_awaiting_batch_transcription_holds():
    sealed = capture(opened=-30, status='processing', finished_at=at(150), record_admitted_at=at(150).timestamp())
    assert not last([spoken(), sealed], 100 + 301)['locked']


def test_a_landed_or_failed_capture_does_not_hold():
    landed = capture(status='completed', finished_at=at(150), record_projection_revision=3)
    assert last([spoken(), landed], 100 + 301)['locked']
    failed = capture(status='processing', finished_at=at(150), finalization_status='dead_letter')
    assert last([spoken(), failed], 100 + 301)['locked']


NO_AUDIO = {
    'status': 'completed',
    'finished_at': at(150),
    'record_sealed_at': at(150).timestamp(),
    'v3_pending': True,
    'record_audio_closed': True,
    'record_upload_sessions': {},
    'has_content': False,
    'record_transcription_empty': True,
}


def test_a_capture_closed_without_audio_does_not_hold():
    # Workerd's seal (pushdrecord/due.go duePatch): no projection revision ever comes.
    silent = capture(**NO_AUDIO)
    assert not policy.awaiting_batch_transcript(silent)
    assert not policy.awaiting_batch_transcript(SimpleNamespace(**silent))
    assert last([spoken(), silent], 100 + 301)['locked']
    pending_hold.keep_visible([silent], at(100 + 301))
    assert pending_hold.VISIBLE_UNTIL not in silent


@pytest.mark.parametrize(
    'change',
    [
        {'record_audio_closed': False},
        {'record_upload_sessions': {'late': {'pod': 'pusher'}}},
        {'record_audio_partial': {'version': 1}},
        {'status': 'processing'},
        {'record_transcription_empty': {'version': 1}},  # a transcription receipt is not this marker
        {'record_transcription_empty': None},
    ],
)
def test_a_reopened_capture_without_audio_holds_again(change):
    reopened = capture(**{**NO_AUDIO, **change})
    assert policy.awaiting_batch_transcript(reopened)
    assert not last([spoken(), reopened], 100 + 301)['locked']
    pending_hold.keep_visible([reopened], at(100 + 301))
    assert reopened[pending_hold.VISIBLE_UNTIL] > at(100 + 301)


def test_the_hold_is_bounded_by_the_successor_wait():
    assert last([spoken(), capture()], 104 + policy.TRANSCRIPT_WAIT.total_seconds() + 1)['locked']


@pytest.mark.parametrize(
    'row',
    [
        capture(opened=100 + 181),  # opens past the three-minute gap
        capture(record_lane_owner=None),  # streaming capture: its speech shows as it comes
        capture(record_lane_owner='batch_sync_v1', created_at=at(100 + 301)),  # appeared after the lock was due
        capture(opened=-600, finished_at=at(-1), status='processing'),  # ended before the stretch began
    ],
)
def test_captures_that_cannot_continue_the_talk_never_hold(row):
    assert last([spoken(), row], 100 + 301)['locked']


def test_a_manual_end_still_closes_at_once():
    group = {'manual_end': True, 'lines': [{'start': AT}], 'end': at(100), 'settle_from': at(100)}
    assert pending_hold.until(group, [capture()], at(101), LOCK) is None


def test_a_manual_end_cut_is_not_held_by_a_pending_capture():
    ended = spoken(v3_manual_end=True)
    group = last([ended, capture()], 101)
    assert group['manual_end'] and group['locked'] and group['finished']


def test_kill_switch_restores_the_plain_lock_delay(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_PENDING_CAPTURE_HOLD', 'off')
    assert last([spoken(), capture()], 100 + 301)['locked']


def test_an_earlier_stretch_is_never_held():
    earlier = spoken(id='z', started_at=at(-3600), finished_at=at(-3500))
    first, _ = outline.stretches([earlier, spoken(), capture()], at(100 + 301), lock_delay=LOCK)
    assert first['finished'] and first['locked']
