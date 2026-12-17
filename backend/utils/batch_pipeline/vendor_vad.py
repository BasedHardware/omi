"""Sample-exact 16 kHz vendor input and inverse map, local to one paid attempt."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from config.batch_pipeline_vendor_failover import vad_slicing_enabled
from utils.batch_pipeline.recovery_disposition import AUDIO_DURATION_TOLERANCE_SECONDS, RecoveryFailure
from utils.observability.fallback import record_fallback

RATE = 16000
PAD = RATE // 4


def sent_seconds(intent: dict, duration: float) -> float:
    """Legacy and shadow-only attempts sent the full unit, even if the switch has since changed."""
    measurement = intent.get('attempt_vad')
    sent = measurement.get('sent') if isinstance(measurement, dict) else None
    if (
        isinstance(sent, (int, float))
        and not isinstance(sent, bool)
        and 0 < sent <= duration + AUDIO_DURATION_TOLERANCE_SECONDS
    ):
        return float(sent)
    return duration


def reserve_seconds(service: str, sliced: 'VendorSlice | None', job: dict) -> float:
    """Count sliced audio against vendor health caps when the chosen vendor will receive it."""
    if sliced is not None and service in ('soniox', 'modulate'):
        return float(sliced.inspected[1])
    return float(job.get('duration_seconds') or 0.0)


def apply_service(
    service: str, measurement: dict | None, sliced: 'VendorSlice | None'
) -> tuple[dict | None, 'VendorSlice | None']:
    if sliced is not None and service in ('soniox', 'modulate'):
        return measurement, sliced
    if measurement is not None and 'sent' in measurement:
        return {k: v for k, v in measurement.items() if k != 'sent'}, None
    return measurement, None


def restore_if_sliced(sliced: 'VendorSlice | None', response: dict, inspected: tuple | None) -> dict:
    if sliced is None or inspected is None:
        return response
    return sliced.restore(response, inspected)


def inspect_for_attempt(inspect, item, audio, route, job):
    """Retry a transient VAD fault once for the required acoustic proof, then send full audio."""
    active = (
        route.provider_reason == 'unsupported_language'
        and not job.get('deliberate_finish')
        and not job.get('direct_finish')
        and not job.get('native_finish_identity')
        and vad_slicing_enabled()
    )
    try:
        return inspect(item, audio), active
    except RecoveryFailure as error:
        if not active or error.stage != 'strict_vad':
            raise
    original = inspect(item, audio)
    _full_audio_fallback()
    return original, False


def _full_audio_fallback():
    record_fallback(
        component='vad', from_mode='vendor_slice', to_mode='full_audio', reason='vad_failed', outcome='recovered'
    )


@dataclass(frozen=True)
class VendorSlice:
    inspected: tuple
    ends: list[float]  # cumulative compact end times, including EOF
    offsets: list[int]  # original minus compact, in samples

    def restore(self, payload: dict, original: tuple) -> dict:
        """Keep crossing utterances once. Voice evidence must never include a removed gap."""
        _, duration, spans = original
        last = len(self.ends) - 1

        def original_time(seconds, index):
            return (min(seconds, self.ends[-1]) * RATE + self.offsets[index]) / RATE

        for word in payload['words']:
            start, end = word['timestamp']
            # A start on a join belongs to the right piece, an end to the left.
            # A point token on a join stays a point on the right.
            first = min(bisect_right(self.ends, start), last)
            final = max(first, min(bisect_left(self.ends, end), last))
            word['timestamp'] = [original_time(start, first), original_time(end, final)]

        turns = []
        for turn in payload['diarization']['turns']:
            start, end = turn['start'], turn['end']
            for index in range(bisect_right(self.ends, start), min(bisect_left(self.ends, end), last) + 1):
                stop = min(end, self.ends[index])
                turns.append({**turn, 'start': original_time(start, index), 'end': original_time(stop, index)})
                start = stop
        payload['diarization']['turns'] = turns
        payload.update(
            audio_seconds=duration, speech_spans=spans, speech_seconds=sum(s['end'] - s['start'] for s in spans)
        )
        return payload


def plan(inspected: tuple, *, active: bool) -> tuple[dict | None, VendorSlice | None]:
    """Measure and optionally send the same union of padded strict-VAD spans."""
    try:
        pcm, duration, spans = inspected
        samples = round(duration * RATE)
        windows = []
        speech = previous = 0
        for span in spans:
            start = round(span['start'] * RATE)
            end = min(samples, round(span['end'] * RATE))
            if not previous <= start < end:
                raise ValueError('invalid sample interval')
            previous = end
            speech += end - start
            left, right = max(0, start - PAD), min(samples, end + PAD)
            if windows and left <= windows[-1][1]:
                left = windows.pop()[0]
            windows.append((left, right))
        retained = sum(right - left for left, right in windows)
        measurement = {'audio': samples / RATE, 'speech': speech / RATE, 'retained': retained / RATE}
        if not active or duration <= 5 or not 0 < retained < samples:
            return measurement, None
        if len(pcm) != samples * 2:
            raise ValueError('PCM clock mismatch')
        ends, offsets, shifted = [], [], []
        cursor = index = 0
        for left, right in windows:
            offsets.append(left - cursor)
            cursor += right - left
            ends.append(cursor / RATE)
            while index < len(spans) and round(spans[index]['start'] * RATE) < right:
                span = spans[index]
                shifted.append({key: span[key] - offsets[-1] / RATE for key in ('start', 'end')})
                index += 1
        compact = b''.join(pcm[left * 2 : right * 2] for left, right in windows)
        measurement['sent'] = retained / RATE
        return measurement, VendorSlice((compact, retained / RATE, shifted), ends, offsets)
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        if active:
            _full_audio_fallback()
        return None, None
