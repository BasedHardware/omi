"""Replay one fixed, local recognizer timeline on arbitrary upload-clock intervals."""

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from threading import Lock

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
SAMPLE_RATE = 16_000
# Matches utils.batch_pipeline.word_validation.validate_words.
EOF_WORD_TOLERANCE = 0.01
_INTERVAL = re.compile(r'([^@]+)@(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)s')
_FAULTS = {'delay_once', 'fail_retryable_once', 'lose_response_once', 'empty_once', 'empty'}


@dataclass(frozen=True)
class Recognition:
    words: list[dict]
    vad: list[dict]
    language: str
    fault: str | None
    turns: list[dict]


class TimelineRecognizer:
    """Pure local results, with one-shot faults shared by all workers for a case."""

    def __init__(self, spec: dict):
        key = spec['timeline']
        if not re.fullmatch(r'[a-z0-9-]+', key):
            raise ValueError('invalid replay timeline key')
        self._timeline = json.loads((FIXTURES / f'{key}.json').read_text())
        if self._timeline['version'] != 1:
            raise ValueError('unsupported replay timeline')
        self._faults = {}
        self._fired = set()
        self._lock = Lock()
        for interval, fault in spec.get('faults', {}).items():
            match = _INTERVAL.fullmatch(interval)
            if not match or fault not in _FAULTS:
                raise ValueError('invalid replay recognizer fault')
            ref, start, end = match.groups()
            start, end = float(start), float(end)
            if start >= end:
                raise ValueError('invalid replay recognizer fault interval')
            self._faults[ref, start, end] = fault

    def recognize(self, upload: str, start: float, end: float, audio: dict) -> Recognition:
        """Return word and VAD clocks relative to the requested unit."""
        duration = audio['seconds']
        if not 0 <= start < end <= duration:
            raise ValueError('invalid replay recognizer interval')
        words = []
        vad = []
        turns = []
        offset = audio['seed'] / SAMPLE_RATE
        repeat = self._timeline.get('repeat_seconds', max(1, int(duration) + 1))
        last = int(end // repeat)
        muted = set(audio.get('silent_repeats', ()))
        for repetition in range(int(start // repeat), last + 1):
            if repetition in muted:
                continue
            origin = repetition * repeat - offset
            for word in self._timeline['words']:
                if word['start'] < offset:
                    continue
                left, right = word['start'] + origin, word['end'] + origin
                if start <= left <= right <= end:
                    words.append({**word, 'start': left - start, 'end': right - start})
                elif end == duration and start <= left <= right <= end + EOF_WORD_TOLERANCE and right > end:
                    # Preserve a provider's tolerated EOF overrun for product B27
                    # validation and clamping. Interior straddlers are omitted.
                    words.append({**word, 'start': left - start, 'end': right - start})
            for field, output in (('vad', vad), ('turns', turns)):
                for span in self._timeline.get(field, []):
                    left, right = max(start, span['start'] + origin), min(end, span['end'] + origin)
                    if left < right:
                        output.append({**span, 'start': left - start, 'end': right - start})
        # The worker VAD receipt and the planner use the same sample edges.
        # Ties round away from zero, matching the Go replay's PCM receipts.
        vad = [sample_span(span) for span in vad]
        vad = [span for span in vad if span['start'] < span['end']]
        fault = self._take_fault(upload, start, end)
        if fault in {'empty_once', 'empty'}:
            words = []
        return Recognition(words, vad, self._timeline['language'], fault, turns)

    def _take_fault(self, upload, start, end):
        with self._lock:
            for key, fault in self._faults.items():
                ref, left, right = key
                if upload == ref and start < right and left < end and key not in self._fired:
                    if fault != 'empty':
                        self._fired.add(key)
                    return fault
        return None


def sample_span(span):
    return {
        **span,
        **{edge: math.floor(span[edge] * SAMPLE_RATE + 0.5) / SAMPLE_RATE for edge in ('start', 'end')},
    }
