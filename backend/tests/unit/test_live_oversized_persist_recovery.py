"""A row Firestore permanently refuses to grow must not cost the live session a word.

Failure-Class: FC-permanent-write-rejection-retried-forever

A long recording reaches Firestore's size limit and every later write to that row is refused. No retry
of the same write can succeed, so the persist loop keeps the whole batch, moves the session to a fresh
conversation on the first permanent refusal, and lands the batch there. It never drops a segment to make
a full row fit, and it opens at most one successor per pacing interval while none can be reached.
Transient failures keep the plain whole-batch retry on the same row.
"""

import asyncio
import time
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.api_core.exceptions import InvalidArgument

import routers.listen.transcripts as transcripts_module
from routers.listen.transcripts import OVERSIZED_ROLLOVER_PROBE_SECONDS, TranscriptProcessor


@pytest.fixture
def anyio_backend():
    return 'asyncio'


def _size_limit_error() -> InvalidArgument:
    return InvalidArgument(
        "Document 'projects/based-hardware/databases/(default)/documents/users/uid/conversations/conv' "
        'cannot be written because its size (1,069,442 bytes) exceeds the maximum allowed size of '
        '1,048,576 bytes.'
    )


class _Segment:
    def __init__(self, **data):
        self.id = data['id']
        self.text = data['text']
        self.start = data['start']
        self.end = data['end']
        self.speech_profile_processed = data['speech_profile_processed']
        self.is_user = False
        self.speaker_id = data.get('speaker_id')

    def model_dump(self):
        return {'id': self.id, 'text': self.text}


def _processor(monkeypatch, *, segments, update, rollover):
    """A legacy-mode processor whose `update` (persist) carries the injected failure.

    `rollover` replaces LiveConversationController.rollover_unwritable_conversation
    so the loop's await is observable without production state.
    """
    clock = [10.0]
    fake_time = SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0])

    state = SimpleNamespace(
        active=True,
        first_audio_byte_timestamp=100.0,
        last_transcript_time=None,
        words_transcribed_since_last_record=0,
        current_conversation_id='conversation-1',
        speaker_id_done=asyncio.Event(),
    )
    state.speaker_id_done.set()

    async def cache_get(_conversation_id):
        return {'transcript_segments': []}

    async def no_op(*_args, **_kwargs):
        return None

    host = SimpleNamespace(
        state=state,
        wait=no_op,
        request=SimpleNamespace(uid='user-1', onboarding_mode=False, websocket=SimpleNamespace()),
        transcript_send=None,
        user_has_credits=True,
        pusher_enabled=True,
        onboarding_handler=None,
        send_event=lambda _event: None,
        speakers=SimpleNamespace(drain=no_op, tasks=set()),
        complete_live_transcription=lambda: None,
        conversations=SimpleNamespace(rollover_unwritable_conversation=rollover),
    )
    processor = object.__new__(TranscriptProcessor)
    processor.host = host
    processor.segment_buffer = deque(segments)
    processor._v2_legacy_fallback = deque()
    processor._v2_legacy_fallback_ids = set()
    processor.photo_buffer = deque()
    processor.cache = SimpleNamespace(get=cache_get)
    processor.current_session_segments = {}
    processor.speaker_id_allocator = SimpleNamespace(
        hydrate=lambda _segments: None, hydrate_receipt=MagicMock(), assign=lambda _segment: None
    )
    processor._update_live_conversation = update
    processor._deliver_live_updates = no_op
    processor._speaker_detection = no_op
    processor._translate = no_op
    processor.flush_speaker_assignments = no_op
    processor._flush_failures = 0
    processor._flush_backoff_until = 0.0
    # Default: the rollover is paced out (a test opts in by setting this to 0.0).
    processor._oversized_rollover_probe_at = float('inf')
    processor._legacy_retry_until = 0.0
    processor._v2_retry_until = 0.0
    processor._v2_fallback_retry_until = {}
    processor._legacy_persist_failures = 0

    monkeypatch.setattr(transcripts_module, 'time', fake_time)
    monkeypatch.setattr(transcripts_module, 'TranscriptSegment', _Segment)
    monkeypatch.setattr(transcripts_module, 'deserialize_conversation', lambda _data: SimpleNamespace())
    return processor, state, clock


async def _run_until(processor, clock, condition, *, max_ticks=400):
    """Drive process_loop as a supervised task until `condition` holds, then cancel.

    This mirrors production teardown: the live session's supervisor cancels the
    transcript task while a backlog is still retained (the loop deliberately
    keeps draining until its buffers empty). The fake `wait` never returns True
    so the loop's wait-gate never ends the session on its own; each call
    advances the fake clock one backoff tick.
    """
    ticks = [0]

    async def wait(_seconds):
        clock[0] += 1.0
        ticks[0] += 1
        # Yield to the loop so cancellation can land (production `wait` awaits
        # a real sleep/event; without a suspension point task.cancel() never
        # reaches the loop).
        await asyncio.sleep(0)
        return False

    processor.host.wait = wait
    task = asyncio.ensure_future(processor.process_loop())
    try:
        while not condition():
            if task.done() or ticks[0] > max_ticks:
                break
            await asyncio.sleep(0)
    finally:
        task.cancel()
        outcome = (await asyncio.gather(task, return_exceptions=True))[0]
        assert outcome is None or isinstance(outcome, asyncio.CancelledError), f'persist loop crashed: {outcome!r}'


def _raw_segments(count):
    return [{'id': f'segment-{i}', 'text': f'word {i}', 'start': float(i), 'end': float(i) + 0.5} for i in range(count)]


SIZE_LIMIT_TEXTS = [
    "Document 'projects/p/databases/(default)/documents/users/uid/conversations/conv' cannot be written because "
    'its size (1,069,442 bytes) exceeds the maximum allowed size of 1,048,576 bytes.',
    'The value of property "transcript_segments" is longer than 1048487 bytes.',
]


@pytest.mark.anyio
@pytest.mark.parametrize('text', SIZE_LIMIT_TEXTS)
@pytest.mark.parametrize('count', [1, 8, 1000])
async def test_a_full_row_costs_no_words_and_the_whole_batch_lands_on_the_successor(monkeypatch, text, count):
    """Either wording of the limit, any batch size: one refusal, one rollover, every segment saved once."""
    saved, refusals = [], []

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        if state.current_conversation_id == 'conversation-1':
            refusals.append(len(segments))
            raise InvalidArgument(text)
        saved.append([segment.id for segment in segments])
        return SimpleNamespace(id='conversation-2'), segments, []

    async def rollover(**_kwargs):
        state.current_conversation_id = 'conversation-2'

    processor, state, clock = _processor(monkeypatch, segments=_raw_segments(count), update=update, rollover=rollover)
    processor.segment_buffer = deque(processor.segment_buffer, maxlen=1000)
    processor._oversized_rollover_probe_at = 0.0

    await _run_until(processor, clock, lambda: bool(saved))

    assert refusals == [count]
    assert saved == [[f'segment-{i}' for i in range(count)]]
    assert not [*processor.unsaved_segments, *processor.segment_buffer]
    assert processor._legacy_persist_failures == 0


@pytest.mark.anyio
async def test_a_batch_waiting_for_a_successor_is_retried_whole(monkeypatch):
    """While no successor can be opened yet, a refusal must not trim the batch to make it fit."""
    batches = []

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        batches.append(len(segments))
        raise _size_limit_error()

    processor, _state, clock = _processor(
        monkeypatch, segments=_raw_segments(9), update=update, rollover=AsyncMock(return_value=None)
    )

    await _run_until(processor, clock, lambda: len(batches) >= 4)

    assert batches[:4] == [9, 9, 9, 9]
    assert len([*processor.unsaved_segments, *processor.segment_buffer]) == 9


@pytest.mark.anyio
async def test_a_photo_only_refusal_never_splits_the_conversation(monkeypatch):
    """A photo too large for its own document says nothing about the conversation row."""
    attempts = []

    async def update(_conversation, segments, photos, _finished_at, _started_at):
        attempts.append(len(photos))
        raise _size_limit_error()

    rollover = AsyncMock(return_value=None)
    processor, _state, clock = _processor(monkeypatch, segments=[], update=update, rollover=rollover)
    processor.photo_buffer = deque([SimpleNamespace(id='photo-1')])
    processor._oversized_rollover_probe_at = 0.0

    await _run_until(processor, clock, lambda: len(attempts) >= 2)

    rollover.assert_not_awaited()
    assert len([*processor.unsaved_photos, *processor.photo_buffer]) == 1


@pytest.mark.anyio
async def test_speech_pushed_out_of_a_full_buffer_is_counted(monkeypatch):
    """The buffer is bounded. When new speech pushes unsaved speech out, the loss is reported, not silent."""
    lost = []
    monkeypatch.setattr(transcripts_module, 'record_fallback', lambda **kwargs: lost.append(kwargs))
    processor, state, _clock = _processor(monkeypatch, segments=[], update=AsyncMock(), rollover=AsyncMock())
    monkeypatch.setattr(transcripts_module, 'admit_segments', lambda _uid, segments, **_kwargs: segments)
    processor.media_admission = None
    processor.checkpoint_pending = processor.checkpoint_owner = None
    processor.segment_buffer = deque(maxlen=5)
    processor.enqueue(_raw_segments(5))
    assert not lost
    processor.enqueue(_raw_segments(2))
    assert [(event['reason'], event['outcome']) for event in lost] == [('capacity_full', 'exhausted')]


@pytest.mark.anyio
async def test_the_final_drain_retries_without_freezing_other_sessions(monkeypatch):
    """After shutdown, ``host.wait`` returns at once. A pending backoff must neither spin the event loop
    (every other session on the pod would stop) nor outlast the bounded drain."""
    calls = []

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        calls.append(len(segments))
        if len(calls) < 3:
            raise RuntimeError('transient')
        return SimpleNamespace(id='conversation-1'), segments, []

    processor, state, _clock = _processor(
        monkeypatch, segments=_raw_segments(3), update=update, rollover=AsyncMock(return_value=None)
    )
    monkeypatch.setattr(transcripts_module, 'time', time)
    monkeypatch.setattr(transcripts_module, 'SHUTDOWN_RETRY_SECONDS', 0.02)
    monkeypatch.setattr(transcripts_module, 'SHUTDOWN_DRAIN_PAUSE_SECONDS', 0.005)
    state.active = False
    processor._legacy_retry_until = time.monotonic() + 5.0  # a backoff earned just before the socket closed

    async def ended(_seconds):
        return True

    processor.host.wait = ended
    others = [0]

    async def other_session():
        while True:
            others[0] += 1
            await asyncio.sleep(0)

    neighbour = asyncio.ensure_future(other_session())
    try:
        await asyncio.wait_for(processor.process_loop(), timeout=3.0)
    finally:
        neighbour.cancel()

    assert calls == [3, 3, 3]
    assert not [*processor.unsaved_segments, *processor.segment_buffer]
    assert others[0] > 10


@pytest.mark.anyio
async def test_transient_persist_failure_keeps_the_whole_batch_retried(monkeypatch):
    """Only a permanent refusal leaves the row: a timeout or contention retries the batch where it is."""
    batches = []

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        batches.append(len(segments))
        raise ValueError('transient')

    rollover = AsyncMock(return_value=None)
    processor, _state, clock = _processor(monkeypatch, segments=_raw_segments(3), update=update, rollover=rollover)
    processor._oversized_rollover_probe_at = 0.0  # even with the probe armed, transients never probe

    await _run_until(processor, clock, lambda: len(batches) >= 2)

    assert batches == [3, 3], 'transient failures must requeue the full batch'
    assert len([*processor.unsaved_segments, *processor.segment_buffer]) == 3
    rollover.assert_not_called()


@pytest.mark.anyio
async def test_rollover_probe_failure_does_not_crash_the_persist_loop(monkeypatch):
    """A failing rollover must be absorbed by the loop (the #19905 lesson): the retained
    batch stays queued for the next backoff tick instead of tearing down the session."""
    rollover = AsyncMock(side_effect=RuntimeError('binding unavailable'))

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        raise _size_limit_error()

    processor, _state, clock = _processor(monkeypatch, segments=_raw_segments(2), update=update, rollover=rollover)
    processor._oversized_rollover_probe_at = 0.0

    await _run_until(processor, clock, lambda: rollover.await_count >= 1)

    rollover.assert_awaited_once_with(v3_recording=False)
    assert (
        len([*processor.unsaved_segments, *processor.segment_buffer]) == 2
    ), 'a failed probe leaves the retained batch queued'


@pytest.mark.anyio
async def test_probe_paces_at_one_attempt_per_interval_while_the_row_stays_saturated(monkeypatch):
    """A row that stays over the limit must not churn one rollover generation per
    backoff tick: the probe re-arms only after the full pacing interval."""
    rollover = AsyncMock(return_value=None)

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        raise _size_limit_error()

    processor, _state, clock = _processor(monkeypatch, segments=_raw_segments(1), update=update, rollover=rollover)
    processor._oversized_rollover_probe_at = 0.0
    # Advance the clock far past two pacing intervals while the row keeps rejecting:
    # the second probe must fire only after OVERSIZED_ROLLOVER_PROBE_SECONDS.
    await _run_until(processor, clock, lambda: clock[0] >= 10.0 + 2 * OVERSIZED_ROLLOVER_PROBE_SECONDS + 5.0)

    assert rollover.await_count == 2, f'exactly one probe per pacing interval expected, got {rollover.await_count}'


@pytest.mark.anyio
async def test_v2_persistence_keeps_its_own_retry(monkeypatch):
    """The rollover is legacy-arm only: a v2 (audio-timeline) batch has its own budget and fallback lane."""
    seen = {}

    async def fake_process_v2_batches(segments, photos, _diarized):
        seen['segments'] = list(segments)
        raise _size_limit_error()

    rollover = AsyncMock(return_value=None)
    segments = [dict(raw, id=f'v2-{raw["id"]}') for raw in _raw_segments(2)]
    processor, state, clock = _processor(
        monkeypatch, segments=segments, update=AsyncMock(return_value=None), rollover=rollover
    )
    state.capture_timeline_v2 = True
    processor._process_v2_batches = fake_process_v2_batches
    processor._v2_committed_ids = set()
    processor._v2_photos_committed = False
    processor._v2_photos_requeued = False
    processor._v2_retry_counts = {}
    processor._v2_retry_until = 0.0
    processor._v2_photo_failures = 0
    processor._oversized_rollover_probe_at = 0.0  # armed: the v2 arm must never consult it

    await _run_until(processor, clock, lambda: 'segments' in seen)

    assert [raw['id'] for raw in [*processor.unsaved_segments, *processor.segment_buffer]] == [
        'v2-segment-0',
        'v2-segment-1',
    ], 'v2 retains the whole failed batch for its own retry'
    assert rollover.await_count == 0, 'the legacy rollover probe must not fire from a v2 failure'


@pytest.mark.anyio
async def test_cancellation_during_a_failed_persist_requeues_the_whole_batch_and_propagates(monkeypatch):
    """Teardown must behave exactly as before: CancelledError propagates (the supervisor
    owns the session lifecycle) and the retained batch is requeued intact; the
    rollover is reserved for genuine persist failures."""
    batches = []

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        batches.append(len(segments))
        raise asyncio.CancelledError()

    rollover = AsyncMock(return_value=None)
    processor, _state, clock = _processor(monkeypatch, segments=_raw_segments(3), update=update, rollover=rollover)
    processor._oversized_rollover_probe_at = 0.0

    async def wait(_seconds):
        clock[0] += 1.0
        await asyncio.sleep(0)
        return False

    processor.host.wait = wait
    task = asyncio.ensure_future(processor.process_loop())
    await asyncio.wait({task}, timeout=5.0)

    assert task.cancelled() or (
        task.done() and isinstance(task.exception(), asyncio.CancelledError)
    ), 'cancellation must propagate out of the persist loop'
    assert batches == [3], 'the batch was attempted whole before the cancellation'
    assert len([*processor.unsaved_segments, *processor.segment_buffer]) == 3, 'the retained batch is requeued intact'
    rollover.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize('escapes', [True, False])
async def test_rollover_telemetry_says_whether_the_session_left_the_full_row(monkeypatch, escapes):
    fallbacks = []

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        raise _size_limit_error()

    async def rollover(**_kwargs):
        if escapes:
            state.current_conversation_id = 'conversation-2'

    processor, state, clock = _processor(monkeypatch, segments=_raw_segments(2), update=update, rollover=rollover)
    processor._oversized_rollover_probe_at = 0.0
    monkeypatch.setattr(transcripts_module, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))

    await _run_until(processor, clock, lambda: bool(fallbacks))

    event = fallbacks[0]
    assert (event['from_mode'], event['reason'], event['outcome']) == (
        'live_transcript_persist',
        'document_size_limit',
        'degraded',
    )
    assert event['to_mode'] == ('fresh_generation' if escapes else 'none')


@pytest.mark.anyio
async def test_expired_transaction_invalidargument_is_not_classified_oversized(monkeypatch):
    """The classifier must split Firestore's two InvalidArgument 400s: an expired
    transaction id ('The referenced transaction has expired...') is transient — the
    storage boundary already restarts it — so the loop must keep the batch
    on this row and never roll over for it."""
    expired = InvalidArgument('400 The referenced transaction has expired or is no longer valid.')
    batches = []

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        batches.append(len(segments))
        raise expired

    rollover = AsyncMock(return_value=None)
    processor, _state, clock = _processor(monkeypatch, segments=_raw_segments(3), update=update, rollover=rollover)
    processor._oversized_rollover_probe_at = 0.0  # armed: the expired-txn class must not consult it

    await _run_until(processor, clock, lambda: len(batches) >= 2)

    assert batches == [3, 3], 'expired-transaction InvalidArgument keeps the whole-batch retry'
    assert len([*processor.unsaved_segments, *processor.segment_buffer]) == 3
    rollover.assert_not_called()


def _permission_denied_error() -> Exception:
    return InvalidArgument('403 The caller does not have permission for the requested document.')


def _failed_precondition_error() -> Exception:
    return InvalidArgument('400 Failed Precondition: The request must be modified to be a valid request.')


@pytest.mark.anyio
@pytest.mark.parametrize('refusal', [_permission_denied_error, _failed_precondition_error])
async def test_every_permanent_refusal_moves_the_whole_batch(monkeypatch, refusal):
    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        raise refusal()

    rollover = AsyncMock(return_value=None)
    processor, _state, clock = _processor(monkeypatch, segments=_raw_segments(7), update=update, rollover=rollover)
    processor._oversized_rollover_probe_at = 0.0

    await _run_until(processor, clock, lambda: rollover.await_count >= 1)

    rollover.assert_awaited_once()
    assert len([*processor.unsaved_segments, *processor.segment_buffer]) == 7
