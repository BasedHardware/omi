"""Content-free denominator for the authenticated enrichment route only.

A worker may finish after its HTTP deadline. Attribute its CPU on worker exit
and record one wall-time sample on HTTP exit, independently of that late result.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import logging
import time

from prometheus_client import Counter

_logger = logging.getLogger(__name__)
_CALLS = Counter('omi_enrichment_obligation_route_attempts_total', 'Authenticated route attempts.', ['source', 'path'])
_WALL = Counter(
    'omi_enrichment_obligation_route_wall_seconds_total', 'Time through the HTTP response.', ['source', 'path']
)
_CPU = Counter(
    'omi_enrichment_obligation_route_thread_cpu_seconds_total',
    'Consumer thread CPU, including late exits.',
    ['source', 'path'],
)


@dataclass
class _Attempt:
    source: str = 'unclaimed'
    path: str = 'preflight'
    preclaim: str = ''


_current: ContextVar[_Attempt | None] = ContextVar('enrichment_route', default=None)


def _record(counter, source, path, value):
    try:
        counter.labels(source, path).inc(value)
    except Exception:
        _logger.warning('event=enrichment_route_metric_failed')


@contextmanager
def attempt():
    state = _Attempt()
    token = _current.set(state)
    start = time.monotonic()
    try:
        yield state
    finally:
        _current.reset(token)
        source, path = state.source, state.path
        _record(_CALLS, source, path, 1)
        _record(_WALL, source, path, max(0, time.monotonic() - start))


def consumer_pending():
    if state := _current.get():
        state.path = 'consumer_pending'


def demand_parked():
    if state := _current.get():
        state.preclaim = 'demand_parked'


def early_wake(row):
    if state := _current.get():
        state.preclaim = 'early_wake'
        state.source = _source(row)


def claimed(row):
    """Only inspect the final transaction result. Never retain the row, token or owner."""
    if state := _current.get():
        state.source = _source(row)


def _source(row):
    if row.get('effects_only'):
        return 'eager_effects' if 'go_eager_revision' in row else 'effects'
    if row.get('summary_repair') or row.get('first_week_summary') or row.get('first_week_forced_policy'):
        return 'repair_or_first_week'
    if row.get('go_session_summary') and not row.get('summary_seen'):
        return 'session'
    return 'other'


def source_profile(row):
    state = _current.get()
    if state is None or state.source != 'session' or not row:
        return
    if row.get('smart_merge') or row.get('sync_merged_into'):
        state.source = 'session_merge'
    elif (
        row.get('client_platform') == 'desktop'
        or row.get('photos')
        or row.get('has_photos')
        or row.get('uses_custom_stt')
    ):
        state.source = 'session_non_text'
    elif not row.get('sync_batch_session_id') or row.get('record_lane_owner') not in (
        None,
        'batch_live_v1',
        'batch_sync_v1',
    ):
        state.source = 'session_other_owner'
    elif not _single_scope(row.get('transcript_segments')):
        state.source = 'session_speakers_or_missing'
    else:
        state.source = 'session_text_source'


def _single_scope(segments):
    # Inspect only speaker metadata on the already-loaded callback row.
    if not isinstance(segments, list) or not segments or not isinstance(segments[0], dict):
        return False
    speakers = set()
    scope = segments[0].get('speaker_id_scope')
    for item in segments:
        if (
            not isinstance(item, dict)
            or item.get('speaker_id_scope') != scope
            or item.get('person_id')
            or item.get('is_user')
        ):
            return False
        speaker = item.get('speaker_id')
        if type(speaker) is not int or speaker < 0:
            return False
        speakers.add(speaker)
        if len(speakers) > 8:
            return False
    return True


def _path(state, result):
    source = state.source
    reason = result.reason.value
    if reason == 'not_due':
        if state.preclaim:
            return state.preclaim
        if source == 'unclaimed':
            return 'deferred_before_claim'
        return 'deferred_empty' if result.defer_cause == 'empty_output' else 'deferred_after_claim'
    if reason == 'stale_token':
        return 'stale_wake' if source == 'unclaimed' else 'lost_claim'
    if reason in ('redirected', 'empty_output_blocked', 'lease_held', 'superseded'):
        return reason
    if result.outcome.value == 'retry':
        return 'retry'
    return 'processed' if reason == 'processed' else 'other_result'


def run_consumer(fn, *args, **kwargs):
    state = _current.get()
    if state is None:
        return fn(*args, **kwargs)
    start = time.thread_time()
    path = 'error'
    try:
        if state.path == 'final_pass':
            # This consumer returns an HTTP payload instead of an outbox Result.
            path = state.path
            return fn(*args, **kwargs)
        result = fn(*args, **kwargs)
        path = _path(state, result)
        return result
    finally:
        # Context is propagated by run_blocking. Only publish a terminal label
        # here. An HTTP budget cut can already have recorded "consumer_pending".
        state.path = path
        _record(_CPU, state.source, path, max(0, time.thread_time() - start))
