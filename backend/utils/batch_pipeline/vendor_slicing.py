"""Attempt-local mapping from one compact vendor WAV to original capture samples."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from config.batch_pipeline_vendor_failover import vad_slicing_enabled

_RATE = 16000
_PAD = 4000


@dataclass(frozen=True)
class VendorSlice:
    ranges: tuple[tuple[int, int], ...]
    ends: tuple[int, ...]  # Exclusive cumulative ends on the compact clock.

    @property
    def seconds(self):
        return self.ends[-1] / _RATE

    def compact(self, pcm):
        return b''.join(pcm[2 * left : 2 * right] for left, right in self.ranges)

    def interval(self, start, end):
        # Input has passed validate_words. Clip its permitted 10 ms EOF slop.
        # At a seam an ending belongs on the left and a start on the right.
        first = min(bisect_right(self.ends, round(start * _RATE)), len(self.ends) - 1)
        last = max(first, bisect_left(self.ends, min(round(end * _RATE), self.ends[-1])))
        return first, last

    def restore(self, words):
        for word in words:
            start, end = word['timestamp']
            first, last = self.interval(start, end)
            word['timestamp'] = [
                (min(round(t * _RATE), self.ends[-1]) + self.ranges[i][1] - self.ends[i]) / _RATE
                for t, i in ((start, first), (end, last))
            ]

    def turns(self, turns):
        # A vendor utterance can straddle a cut. Never enroll excised audio as voice.
        result = []
        for turn in turns:
            start, end = turn['start'], turn['end']
            first, last = self.interval(start, end)
            for i in range(first, last + 1):
                left, right = self.ranges[i]
                offset = right - self.ends[i]
                a = max(left, round(start * _RATE) + offset)
                b = min(right, round(end * _RATE) + offset)
                if a < b:
                    result.append({**turn, 'start': a / _RATE, 'end': b / _RATE})
        return result


def plan_vendor_audio(inspected, reason, service):
    """Compute the paired shadow measurement and optional send plan in one pass."""
    if not inspected:
        return None, None
    pcm, duration, spans = inspected
    ranges = []
    speech = previous = 0
    try:
        samples = round(duration * _RATE)
        for span in spans:
            start = round(span['start'] * _RATE)
            end = min(samples, round(span['end'] * _RATE))
            if not previous <= start < end:
                return None, None
            previous = end
            speech += end - start
            left, right = max(0, start - _PAD), min(samples, end + _PAD)
            if ranges and left <= ranges[-1][1]:
                left = ranges.pop()[0]
            ranges.append((left, right))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, None
    retained = 0
    ends = []
    for left, right in ranges:
        retained += right - left
        ends.append(retained)
    measurement = {'audio': samples / _RATE, 'speech': speech / _RATE, 'retained': retained / _RATE}
    if (
        reason != 'unsupported_language'
        or service not in ('modulate', 'soniox')
        or not vad_slicing_enabled()
        or samples <= 5 * _RATE
        or retained < 2 * _RATE
        or samples - retained < _RATE
        or len(pcm) != 2 * samples
    ):
        return measurement, None
    plan = VendorSlice(tuple(ranges), tuple(ends))
    measurement['sent'] = plan.seconds
    return measurement, plan
