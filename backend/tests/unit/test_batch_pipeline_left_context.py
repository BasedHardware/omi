"""Left ASR context from a unit's contiguous predecessor in the same capture stream."""

import numpy as np

from diarizer.batch_pipeline_context import LeftContextIndex, capture_stream, select_context, starts_in_speech
from utils.batch_pipeline.audio import audio_unit, read_context, with_context
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.sync.capture import chunk_identity

RATE = 16000
STREAM = 'capture:stream-1'


def item(key, capture_at, seconds, owner='owner-a', generation=1, device='pendant-1', locked=False):
    """A capture span exactly as intake builds it: a per-unit chunk identity."""
    return WorkItem(
        key,
        owner,
        capture_at,
        'encrypted://' + key,
        seconds,
        Priority.FRESH,
        unit_kind='capture_span',
        conversation_id=chunk_identity(owner, 'omi', device, locked, capture_at),
        privacy_generation=generation,
    )


def staged(work, samples, device='pendant-1', locked=False):
    """Intake's frozen staged WAV: PCM16 plus the authenticated intake context."""
    pcm = np.round(samples * 32768).clip(-32768, 32767).astype('<i2').tobytes()
    return with_context(
        audio_unit(work.capture_at, pcm).wav,
        {
            'owner_id': work.owner_id,
            'segment_id': work.segment_id,
            'capture_at': work.capture_at,
            'source': 'omi',
            'should_lock': locked,
            'client_device_id': device,
            'conversation_id': None,
        },
    )


def tone(seconds, level):
    return np.full(int(seconds * RATE), level, dtype=np.float32)


# ---- context selection and index -------------------------------------------------


def test_context_starts_at_the_onset_of_the_speech_run_crossing_the_seam():
    samples = np.zeros(20 * RATE, dtype=np.float32)
    assert select_context(samples, [(2, 5), (15.5, 20)], 8) == (int(15.0 * RATE), 20 * RATE)
    # A run longer than the bound starts at the bound, still mid-run.
    assert select_context(samples, [(1, 20)], 8) == (12 * RATE, 20 * RATE)
    # Predecessor ended in silence: only a short non-speech tail.
    assert select_context(samples, [(2, 5)], 8) == (19 * RATE, 20 * RATE)
    assert select_context(samples, [(2, 5)], 0) is None


def test_index_matches_only_a_contiguous_same_owner_same_generation_predecessor():
    clock = [0.0]
    index = LeftContextIndex(max_seconds=8, max_units=4, ttl_seconds=60, clock=lambda: clock[0])
    index.remember(item('p', 100, 10), tone(10, 0.25), [(5, 10)], STREAM)
    context = index.lookup(item('s', 110.2, 10), 10, STREAM)
    assert context is not None and len(context) == int(5.5 * RATE)
    assert np.allclose(context, 0.25, atol=1 / 32768)
    assert index.lookup(item('s', 112, 10), 10, STREAM) is None  # gap > 1s
    assert index.lookup(item('s', 110, 10, owner='owner-b'), 10, STREAM) is None
    assert index.lookup(item('s', 110, 10), 10, 'capture:stream-2') is None  # another device
    assert index.lookup(item('s', 110, 10), 10, None) is None
    # A unit never takes its own tail as context.
    assert index.lookup(item('p', 100, 10), 10, STREAM) is None
    clock[0] = 61
    assert index.lookup(item('s', 110, 10), 10, STREAM) is None  # expired


def test_a_new_privacy_generation_drops_the_owners_older_tails():
    index = LeftContextIndex(max_seconds=8, max_units=8)
    index.remember(item('p', 100, 10), tone(10, 0.25), [(5, 10)], STREAM)
    assert index.lookup(item('s', 110, 10, generation=2), 10, STREAM) is None
    assert index.lookup(item('s', 110, 10), 10, STREAM) is None  # gone, not merely unmatched


def test_an_overlapping_predecessor_is_trimmed_so_audio_is_never_replayed():
    index = LeftContextIndex(max_seconds=8, max_units=8)
    index.remember(item('p', 100, 10), tone(10, 0.25), [(5, 10)], STREAM)
    context = index.lookup(item('s', 109.6, 10), 10, STREAM)
    assert context is not None and len(context) == int(5.5 * RATE) - int(0.4 * RATE)


def test_index_is_bounded():
    index = LeftContextIndex(max_seconds=8, max_units=2)
    for i in range(3):
        index.remember(item(f'u{i}', 10 * i, 10), tone(10, 0.1), [(9, 10)], STREAM)
    assert index.lookup(item('n', 10, 10), 10, STREAM) is None  # u0 evicted
    assert index.lookup(item('n', 30, 10), 10, STREAM) is not None
    disabled = LeftContextIndex(max_seconds=8, max_units=0)
    disabled.remember(item('u', 0, 10), tone(10, 0.1), [(9, 10)], STREAM)
    assert disabled.lookup(item('n', 10, 10), 10, STREAM) is None


def test_capture_stream_ignores_the_per_unit_chunk_identity():
    first, second = item('p', 100, 10), item('s', 110, 10)
    # Intake's conversation_id differs for every unit of one upload stream...
    assert first.conversation_id != second.conversation_id
    # ...but the stream is source + device + lock from the staged intake context.
    stream = capture_stream(first, read_context(staged(first, tone(1, 0.1))))
    assert stream and stream == capture_stream(second, read_context(staged(second, tone(1, 0.1))))
    other = capture_stream(second, read_context(staged(second, tone(1, 0.1), device='desktop-1')))
    locked = capture_stream(second, read_context(staged(second, tone(1, 0.1), locked=True)))
    assert len({stream, other, locked}) == 3
    assert capture_stream(second, None) is None  # no authenticated context: no stream
    record = WorkItem('r', 'owner-a', 0, 'record://r', 10, Priority.FRESH, conversation_id='conv-1')
    assert capture_stream(record) == 'conversation:conv-1'


def test_only_speech_starting_at_the_first_samples_counts_as_mid_utterance():
    assert starts_in_speech([(0.0, 3.0)]) and starts_in_speech([(4, 5), (0.4, 1)])
    assert not starts_in_speech([(0.8, 3.0)]) and not starts_in_speech([])
