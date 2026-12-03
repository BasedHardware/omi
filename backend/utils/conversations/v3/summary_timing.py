"""Where one conversation's summary pass spends its wall-clock time. Measurement only: nothing reads it back.

``measured`` wraps ``service._process``, the function that writes one owed summary under the conversation's
summary lease. It starts a clock, the pass (and ``process_conversation`` inside it) calls ``mark`` as each
step ends, and the wrapper observes the seconds of every step that ran. It is ``pass_timing`` one level
down: there the whole of this function is the single stage ``summaries``.

Steps, in order: ``begin`` (the claim of the pass on the row), ``tail`` (the End's live words read and
stamped), ``context`` (budget checks, meeting context), ``speaker_evidence`` (voices joined across the
conversation and named from each unit's stored audio: the audio reads and the voice-vector requests),
``speaker_final_pass`` (the whole-conversation speaker pass that follows it, when the account has one; the
two together are the speaker step), ``people`` (the named people read), ``notes`` (the summary model call with its relevance decision), ``persist`` (the stored
write of the summary: from here a reader of the row has the text), ``shown`` (the write that shows the
row as done before the rest of the pass, experiment ``fast_end_feedback``), ``folder`` (folder
assignment), ``apps`` (summary apps and their write-back), ``effects`` (memories when they run in this
pass, tasks, goals, audio files, the created webhook hand-off) and ``settle`` (the write that ends the
pass and releases the obligation), and ``tail_work`` (remaining work until return, including wake publication). A step a pass never reached is not observed.

Three sums are observed with them: ``total``, ``to_text`` (start to the stored text: what a person
waits for) and ``after_text`` (the stored text to the end of the pass: how long the pass still holds
the conversation's summary lease after the text exists).

A pass of ``SLOW_SECONDS`` or longer also writes one log line with every step; the account appears only
as its hashed tag.
"""

import logging
import time
from contextvars import ContextVar
from functools import wraps

from utils.conversations.v3 import metrics

logger = logging.getLogger(__name__)

SLOW_SECONDS = 10.0
STEPS = (
    'begin',
    'tail',
    'context',
    'speaker_evidence',
    'speaker_final_pass',
    'people',
    'notes',
    'persist',
    'shown',
    'folder',
    'apps',
    'effects',
    'settle',
    'tail_work',
)
TEXT_STEP = 'persist'

_clock: ContextVar = ContextVar('conversations_v3_summary_clock', default=None)


class _Clock:
    def __init__(self):
        self.started = self.last = time.monotonic()
        self.steps = {}
        self.text_at = None
        self.end = 'auto'

    def mark(self, step):
        now = time.monotonic()
        self.steps[step] = self.steps.get(step, 0.0) + now - self.last
        self.last = now
        if step == TEXT_STEP:
            self.text_at = now


def mark(step):
    """The step that just ended. A no-op outside a measured pass; never raises into the pass."""
    clock = _clock.get()
    if clock is not None:
        metrics.safe_metric(lambda: clock.mark(step))


def user_ended(manual):
    """Label the pass: ``manual`` for a conversation its user ended, else ``auto``."""
    clock = _clock.get()
    if clock is not None:
        clock.end = 'manual' if manual else 'auto'


def _finish(clock, outcome, uid):
    now = time.monotonic()
    total = now - clock.started
    clock.steps['tail_work'] = now - clock.last
    for step, seconds in clock.steps.items():
        metrics.SUMMARY_STEP_SECONDS.labels(clock.end, step).observe(seconds)
    metrics.SUMMARY_STEP_SECONDS.labels(clock.end, 'total').observe(total)
    if clock.text_at is not None:
        metrics.SUMMARY_STEP_SECONDS.labels(clock.end, 'to_text').observe(clock.text_at - clock.started)
        metrics.SUMMARY_STEP_SECONDS.labels(clock.end, 'after_text').observe(now - clock.text_at)
    if total >= SLOW_SECONDS:
        logger.info(
            'event=v3_summary_timing end=%s outcome=%s owner=%s total_ms=%d to_text_ms=%d %s',
            clock.end,
            outcome,
            metrics.owner_tag(uid),
            total * 1000,
            (clock.text_at - clock.started) * 1000 if clock.text_at is not None else -1,
            ' '.join(f'{step}_ms={int(clock.steps[step] * 1000)}' for step in STEPS if step in clock.steps),
        )


def measured(run):
    @wraps(run)
    def timed(uid, *args, **kwargs):
        clock = _Clock()
        reset = _clock.set(clock)
        outcome = 'raised'
        try:
            result = run(uid, *args, **kwargs)
            outcome = 'returned'
            return result
        finally:
            _clock.reset(reset)
            metrics.safe_metric(lambda: _finish(clock, outcome, uid))

    return timed
