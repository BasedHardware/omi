"""Worker test doubles for the SCA-5987 grant window: a fake monotonic clock, an event log,
and ASR/diarizer doubles, so every grant age in a flight is exact."""

import numpy as np

from config.batch_pipeline_providers import ProviderConfig
from diarizer.batch_pipeline import PipelineWorker
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.dispatch_receipts import GrantReceipts

RATE = 16000


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def unit(key, seconds=2.0, **fields):
    return WorkItem(key, 'owner-' + key, 100, 'encrypted://' + key, seconds, Priority.FRESH, **fields)


class Flow:
    """Shared event log, clock and model doubles for one flight."""

    def __init__(self, *, stall_inside_model=0.0):
        self.clock = Clock()
        self.log = []
        self.holds = {}  # synchronous decisions: segment -> hold reason
        self.sync_delay = 0.0
        self.stall_inside_model = stall_inside_model

    def authorize(self, segments):
        self.log.append(('sync', tuple(sorted(segments)), self.clock.now))
        self.clock.now += self.sync_delay
        return {segment: self.holds.get(segment) for segment in segments}

    def transcribe_batch(self, samples, before_launch=None):
        if before_launch is not None:
            before_launch()
        self.log.append(('asr', tuple(len(s) / RATE for s in samples), self.clock.now))
        self.clock.now += self.stall_inside_model
        return [[{'word': 'hello', 'timestamp': [0.1, 0.2]}] for _ in samples]

    def diarize(self, samples):
        self.log.append(('diarize', len(samples) / RATE, self.clock.now))
        return {'turns': []}

    def grants(self, granted, *, window=2.0, lost=None):
        """This flight's lease-time grants: segment -> send time on this flow's clock."""
        lost = set() if lost is None else lost
        return GrantReceipts(granted, window, lost=lambda s: s in lost, clock=self.clock)

    def worker(self, *, config=None, saved=None, **kwargs):
        saved = {} if saved is None else saved

        def persist(work, payload):
            saved[work.segment_id] = payload
            return 'encrypted-result://' + work.segment_id

        settings = dict(
            language_of=lambda work: 'en',
            decode=lambda work: np.zeros(int(work.duration_seconds * RATE), dtype=np.float32),
            vad=lambda samples: [(0, len(samples) / RATE)],
            words_providers={'parakeet': self},
            diarizers={'pyannote': self.diarize},
            persist=persist,
            config=config or ProviderConfig(),
        )
        settings.update(kwargs)
        return PipelineWorker(**settings)

    def events(self, kind):
        return [event for event in self.log if event[0] == kind]
