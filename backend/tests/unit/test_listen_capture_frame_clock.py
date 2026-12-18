"""A zero-sample archive frame must share the capture timeline's clock.

The listen receiver stamps decoded frames with ``CaptureTimeline.wall`` but used to stamp
zero-sample frames (tiny packets, decoder refusals, empty decodes) with their arrival time.
Network jitter drifts the two clocks apart, so a later decoded frame projected behind an
earlier empty frame's arrival made the custody frame table overlap and every pack on that
socket fail ``validate_frames`` (error ``capture frames overlap``).
"""

from types import SimpleNamespace

import pytest

from routers.listen.receiver import ListenReceiver
from utils.audio_timeline import CaptureTimeline
from utils.other.audio_frame_table import validate_frames

RATE = 16000
FRAME = b'\x01\x00' * 320  # 20 ms of PCM16


def _empty_time(timeline: CaptureTimeline, arrival: float) -> float:
    return ListenReceiver._archive_empty_frame_time(SimpleNamespace(capture_timeline=timeline), arrival)


def _frame_table(events):
    """Build the archive frame rows the receiver emits for ('audio'|'empty', arrival) events."""
    timeline = CaptureTimeline(sample_rate=RATE)
    frames, previous_end = [], None
    for index, (kind, arrival) in enumerate(events):
        if kind == 'audio':
            start, _, _ = timeline.accept(FRAME, arrival, arrival)
            timestamp, samples = timeline.wall(start), len(FRAME) // 2
        else:
            timestamp, samples = _empty_time(timeline, arrival), 0
        frames.append(
            {
                'sequence': index,
                'start': timestamp,
                'samples': samples,
                'gap_before': previous_end is not None and abs(timestamp - previous_end) > 0.002,
            }
        )
        previous_end = timestamp + samples / RATE
    return frames


def test_empty_frame_between_audio_frames_stays_at_the_projected_end():
    # Arrival jitter: the empty frame arrives after the timeline's projected end.
    frames = _frame_table([('audio', 1000.0), ('empty', 1000.030), ('audio', 1000.050)])

    assert validate_frames(frames, RATE, allow_empty=True) == 2 * (len(FRAME) // 2)
    assert frames[1]['start'] == pytest.approx(1000.0)


def test_arrival_stamped_empty_frame_is_the_overlap_regression():
    frames = _frame_table([('audio', 1000.0), ('empty', 1000.030), ('audio', 1000.050)])
    # The old arrival-clock position for the empty row overlaps the next decoded frame.
    frames[1]['start'] = 1000.030
    frames[1]['gap_before'] = True

    with pytest.raises(ValueError, match='capture frames overlap'):
        validate_frames(frames, RATE, allow_empty=True)


def test_leading_empty_frame_anchors_the_timeline():
    frames = _frame_table([('empty', 1000.0), ('audio', 1000.010)])

    assert validate_frames(frames, RATE, allow_empty=True) == len(FRAME) // 2
    assert frames[0]['start'] == 1000.0
    assert frames[1]['start'] == pytest.approx(1000.0)


def test_leading_empty_frame_does_not_shift_a_later_first_audio_anchor():
    frames = _frame_table([('empty', 1000.0), ('audio', 1002.010)])

    assert validate_frames(frames, RATE, allow_empty=True) == len(FRAME) // 2
    assert frames[1]['start'] == pytest.approx(1002.010 - len(FRAME) // 2 / RATE)


def test_empty_frame_without_a_capture_timeline_keeps_arrival_time():
    assert _empty_time(SimpleNamespace(capture_timeline=None), 1234.5) == 1234.5
