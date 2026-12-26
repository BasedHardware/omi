"""Reap abandoned pre-admission staging without expiring accepted audio."""

from collections import Counter as Tally
from collections.abc import Callable
from datetime import datetime, timedelta
import hashlib
import logging
import re
import time
from typing import Any, TypeVar

from prometheus_client import Counter, Histogram

from config.reliability_experiments import BATCH_RESULT_ATTACH_RETIREMENT_FLAG_KEY, enabled_for_everyone
from database.batch_engine_pin import InvalidEnginePin, read_pin
from database.batch_pipeline_store import Store, Transaction
from database.guarded_scan import GuardedScan

T = TypeVar('T')

# Cloud Run requests have a one-hour maximum; allow an additional hour for
# detached bounded storage/transaction leaves after an interrupted upload.
ORPHAN_GRACE = timedelta(hours=2)
# Rows a receipt-level skip leaves due (erasure requested, accepted pre-unit custody) stay in the scan
# for good; the scan reads past them and rotates across passes instead of stopping at the head. A pass
# still reaps at most 100 rows on each serving tick, as before; two pages bound what stayed rows cost.
REAP_SCAN = GuardedScan('staging_reaper', page_size=100, max_pages=2, deadline_seconds=60)

# On an upload's row: the upload is finished, and the labels of its files name every conversation. A row from before this
# field has none. Not next to the purge: the GPU image loads the module that writes this, and must not load the purge.
INTAKE_ORIGINALS_LINKED = 'originals_linked'
RESULT_RESERVATION_METADATA = 'omi-result-reservation'
RESULT_RESERVATION_READS = Counter(
    'omi_batch_pipeline_result_reservation_reads_total', 'Point reads attempted for result reservations', ['stage']
)
RESULT_RESERVATION_CANDIDATES = Counter(
    'omi_batch_pipeline_result_reservation_candidates_total',
    'Potential result receipt reads at disabled bind and attach sites',
    ['stage'],
)
# Export idle stages too, so coverage checks can distinguish zero from a missing series.
for _stage in ('bind', 'attach'):
    RESULT_RESERVATION_READS.labels(_stage)
for _stage in ('upload', 'recover', 'attach'):
    RESULT_RESERVATION_CANDIDATES.labels(_stage)

RESULT_RESERVATION_OUTCOMES = Counter(
    'omi_batch_pipeline_result_reservation_outcomes_total',
    'Result reservation operations by stage and outcome',
    ['stage', 'outcome'],
)
RESULT_ATTACH_DURATION = Histogram(
    'omi_batch_pipeline_result_attach_seconds', 'Durable result attach transaction latency', ['mode']
)
RESULT_ATTACH_OUTCOMES = Counter(
    'omi_batch_pipeline_result_attach_outcomes_total',
    'Result attach transactions by rollout mode and outcome',
    ['mode', 'outcome'],
)
RESULT_UPLOAD_TO_ATTACH = Histogram(
    'omi_batch_pipeline_result_upload_to_attach_seconds', 'Time from local upload success to durable attach', ['mode']
)
RESERVATION_KINDS = ('audio', 'result', 'results', 'voice_evidence')
STAGING_RESERVATIONS = Counter(
    'omi_batch_pipeline_staging_reservations_total', 'Acknowledged new staging reservations', ['kind']
)
STAGING_VISITS = Counter(
    'omi_batch_pipeline_staging_visits_total', 'Final decisions for handled staging rows', ['kind', 'reason']
)
STAGING_SKIPPED = Counter(
    'omi_batch_pipeline_staging_skipped_total', 'Fetched staging rows never handed to the reaper', ['kind']
)
STAGING_PASSES = Counter('omi_batch_pipeline_staging_passes_total', 'Started staging scans by ending', ['outcome'])
for _kind in RESERVATION_KINDS:
    STAGING_RESERVATIONS.labels(_kind)
for _kind in (*RESERVATION_KINDS, 'other'):
    STAGING_SKIPPED.labels(_kind)
    for _reason in (
        'absent_deadline',
        'invalid_deadline',
        'future_deadline',
        'grace',
        'erasure',
        'accepted_source',
        'active_lease',
        'go_custody',
        'missing_uri',
        'matched',
        'orphan_scheduled',
        'error',
    ):
        STAGING_VISITS.labels(_kind, _reason)
for _ending in ('short', 'short_with_row_error', 'deadline', 'saturated', 'partial', 'error'):
    STAGING_PASSES.labels(_ending)


def _count(metric, *labels, amount=1):
    try:
        metric.labels(*labels).inc(amount)
    except Exception:
        pass  # A failed observation must never retry a committed operation.


def observe_reservation(kind: str) -> None:
    _count(STAGING_RESERVATIONS, kind)


RESULT_RESERVATION_COLLECTORS = (
    STAGING_RESERVATIONS,
    RESULT_RESERVATION_READS,
    RESULT_RESERVATION_CANDIDATES,
    RESULT_RESERVATION_OUTCOMES,
    RESULT_ATTACH_DURATION,
    RESULT_ATTACH_OUTCOMES,
    RESULT_UPLOAD_TO_ATTACH,
)


class StagedResultURI(str):
    """Carry the upload clock in process without changing the URI on disk or the wire."""

    uploaded_at: float | None

    def __new__(cls, uri: str, uploaded_at: float | None = None):
        value = super().__new__(cls, uri)
        value.uploaded_at = uploaded_at
        return value


class ResultReservationUnavailable(RuntimeError):
    """A current result can no longer take custody of the submitted object."""


def result_attach_retirement_enabled() -> bool:
    return enabled_for_everyone(BATCH_RESULT_ATTACH_RETIREMENT_FLAG_KEY)


def artifact_id(segment_id: str, uri: str) -> str:
    reserved = uri.split('#', 1)[0]
    return hashlib.sha256(f'{segment_id}\0{reserved}'.encode()).hexdigest()


def retire_upload_reservation(receipt: dict[str, Any]) -> None:
    """End active upload custody while preserving its exact late-erasure window."""
    deadline = receipt.pop('write_pending_until', None)
    if isinstance(deadline, datetime):
        receipt['late_erasure_pending_until'] = deadline


def check_result_reservation(
    receipt: dict, segment_id: str, uri: str, owner_id: str, privacy_generation: int | None
) -> None:
    if (
        receipt.get('kind') not in {'result', 'results'}
        or receipt.get('segment_id') != segment_id
        or receipt.get('uri') != uri.partition('#')[0]
        or receipt.get('owner_id') != owner_id
        or receipt.get('privacy_generation') != privacy_generation
        or not isinstance(receipt.get('write_pending_until'), datetime)
        or receipt.get('cleanup_after')
        or receipt.get('erasure_requested')
    ):
        raise ResultReservationUnavailable('result reservation unavailable')


def result_uri_generation(uri: str) -> str:
    generation = uri.partition('#')[2]
    if not re.fullmatch(r'[1-9][0-9]{0,19}', generation):
        raise ResultReservationUnavailable('result URI has no immutable generation')
    return generation


def check_result_generation(receipt: dict, uri: str) -> None:
    if receipt.get('result_object_generation') != result_uri_generation(uri):
        raise ResultReservationUnavailable('result reservation generation mismatch')


def note_reservation_candidate(stage: str, uri: object) -> None:
    try:
        if isinstance(uri, str) and uri.startswith('gs://'):
            RESULT_RESERVATION_CANDIDATES.labels(stage).inc()
    except Exception:
        # A metrics failure must never interrupt upload custody or transaction replay.
        logging.getLogger(__name__).warning('event=result_reservation_candidate_lost stage=%s', stage)


def retire_attached_result(tx: Transaction, job: dict, segment_id: str, uri: str, *, enabled: bool) -> None:
    if not enabled:
        note_reservation_candidate('attach', uri)
        return
    if job.get('shadow') and uri == f'shadow:{segment_id}':
        return
    if not uri.startswith('gs://'):
        raise ResultReservationUnavailable('result URI has no staged object')
    key = artifact_id(segment_id, uri)
    RESULT_RESERVATION_READS.labels('attach').inc()
    receipt = tx.get('artifacts', key)
    check_result_reservation(receipt, segment_id, uri, job['owner_id'], job.get('privacy_generation'))
    if not receipt.get('result_reservation_id'):
        return  # A pre-rollout result can complete with legacy reservation custody.
    check_result_generation(receipt, uri)
    retire_upload_reservation(receipt)
    tx.put('artifacts', key, receipt)


def run_result_attach(
    run: Callable[[Callable[[Transaction], T]], T],
    commit: Callable[[Transaction], T],
    uri: str | None,
    *,
    enabled: bool,
) -> T:
    if not uri or not uri.startswith('gs://'):
        return run(commit)
    mode = 'enabled' if enabled else 'legacy'
    started = time.monotonic()
    try:
        result = run(commit)
    except ResultReservationUnavailable:
        RESULT_ATTACH_OUTCOMES.labels(mode, 'refused').inc()
        raise
    except Exception:
        RESULT_ATTACH_OUTCOMES.labels(mode, 'error').inc()
        raise
    accepted = result[0] if isinstance(result, tuple) else result
    RESULT_ATTACH_OUTCOMES.labels(mode, 'accepted' if accepted else 'noop').inc()
    if accepted:
        finished = time.monotonic()
        RESULT_ATTACH_DURATION.labels(mode).observe(finished - started)
        if isinstance(uri, StagedResultURI) and uri.uploaded_at is not None:
            RESULT_UPLOAD_TO_ATTACH.labels(mode).observe(finished - uri.uploaded_at)
    return result


def cleanup_artifact_uri(receipt: dict) -> str:
    uri = receipt['uri']
    generation = receipt.get('result_object_generation')
    return f"{uri.partition('#')[0]}#{generation}" if generation else uri


def unsettled(
    client: Any, namespace: str, before: datetime, limit: int = 100, after: Any = None
) -> list[tuple[str, Any]]:
    """Due reservations oldest first as ``(id, write_pending_until)``; ``after`` is the last pair's reverse."""
    return [(key, deadline) for key, deadline, _ in _due_page(client, namespace, before, limit, after)]


def _kind_of(row):
    kind = row.get('kind')
    return kind if isinstance(kind, str) and kind in RESERVATION_KINDS else 'other'


def _due_page(client, namespace, before, limit, after):
    query = (
        client.collection(f'{namespace}_artifacts')
        .where('write_pending_until', '<=', before)
        .order_by('write_pending_until')
    )
    if after is not None:
        # The implicit order of a single inequality, made explicit for the cursor: no new index.
        query = query.order_by('__name__').start_after({'write_pending_until': after[0], '__name__': after[1]})
    docs = query.limit(max(1, min(limit, 100))).stream()
    page = []
    for doc in docs:
        row = doc.to_dict() or {}
        page.append((doc.id, row.get('write_pending_until'), _kind_of(row)))
    return page


def _pass_ending(result, size):
    if result.read > result.scanned:  # No stop callback. Only the deadline interrupts a page.
        return 'deadline'
    if result.complete:
        return 'short_with_row_error' if result.error else 'short'
    if result.pages and result.read == result.pages * size:
        return 'saturated'
    return 'partial'


def reap(store: Any, now: datetime, *, limit: int = 100) -> int:
    """One guarded pass; returns rows reaped. A raising or skipped row never stops the rows behind it."""
    before = now - ORPHAN_GRACE
    size = max(1, min(limit, REAP_SCAN.page_size))
    pending = Tally()
    visits = Tally()
    extra = Tally()

    def fetch(after, size):
        if not extra:
            extra['start_head' if after is None else 'start_resume'] = 1
        page = _due_page(store.client, store.namespace, before, size, after)
        pending.update(kind for _, _, kind in page)
        return page

    def handle(row):
        key, _, kind = row
        pending[kind] -= 1
        return _reap_one(store, key, now, kind, visits)

    ending = 'error'
    try:
        result = REAP_SCAN.run(
            fetch, handle, key=lambda row: (row[1], row[0]), page_size=size, extra=extra, log_cursor=True
        )
        ending = _pass_ending(result, size)
        return result.progressed
    finally:
        if extra:  # A paced no-op never entered fetch.
            _count(STAGING_PASSES, ending)
            for (kind, reason), count in visits.items():
                _count(STAGING_VISITS, kind, reason, amount=count)
            for kind, count in pending.items():
                if count:
                    _count(STAGING_SKIPPED, kind, amount=count)


def reap_one(store: Store, key: str, now: datetime) -> bool:
    return _reap_one(store, key, now, 'other', None)


def _reap_one(store, key, now, page_kind, visits):
    kind = page_kind

    def commit(tx):
        nonlocal kind
        kind = page_kind  # Discard attribution from a replayed attempt, even if the next get fails.
        row = tx.get('artifacts', key)
        if row:
            kind = _kind_of(row)
        deadline = row.get('write_pending_until')
        if not isinstance(deadline, datetime):
            return False, 'absent_deadline' if 'write_pending_until' not in row else 'invalid_deadline'
        if deadline + ORPHAN_GRACE > now:
            return False, 'future_deadline' if deadline > now else 'grace'
        if row.get('erasure_requested'):
            return False, 'erasure'
        reserved = row.get('uri')
        if not isinstance(reserved, str) or not reserved:
            # No URI names no object: cleanup already erased it (and, before SCA-7909, left the
            # reservation behind) or none was ever written. Retire the reservation so the row leaves the
            # scan; its late-erasure window is kept, and no object or job is touched.
            retire_upload_reservation(row)
            tx.put('artifacts', key, row)
            return True, 'missing_uri'
        job = tx.get('jobs', row['segment_id'])
        uri = reserved.split('#', 1)[0]
        source = tx.get('coalesce_sources', row['segment_id'])
        if source.get('uri', '').split('#', 1)[0] == uri:
            return False, 'accepted_source'  # Accepted pre-unit custody has no TTL, including OFF/outage.
        attached = job.get('audio_uri') if row['kind'] == 'audio' else (job.get('result') or {}).get('result_uri')
        matches = (
            attached == cleanup_artifact_uri(row)
            if row.get('result_object_generation')
            else attached and attached.split('#', 1)[0] == uri
        )
        if not matches:
            if job.get('state') == 'leased' and row['kind'] != 'audio' and job.get('lease_until', 0) > now.timestamp():
                return False, 'active_lease'  # A current model batch may not have submitted results yet.
            if row['kind'] == 'audio' and _go_has_custody(tx, row, job):
                return False, 'go_custody'
            row['cleanup_after'] = now
        retire_upload_reservation(row)
        tx.put('artifacts', key, row)
        return True, 'matched' if matches else 'orphan_scheduled'

    reason = 'error'
    try:
        progressed, reason = store.run(commit)
        return progressed
    finally:
        if visits is None:
            _count(STAGING_VISITS, kind, reason)
        else:
            visits[kind, reason] += 1


def _go_has_custody(tx, row: dict, job: dict) -> bool:
    uid = row.get('owner_id')
    if not uid:
        return False
    owner_key = row.get('owner_key') or hashlib.sha256(uid.encode()).hexdigest()
    try:
        if read_pin(tx.get('owners', owner_key)).engine != 'python':
            return True
    except InvalidEnginePin:
        return True  # A malformed fence cannot authorize cleanup.
    # An accepted Go upload can outlive a hand-back. Only candidates with a
    # content identity need the ledger read, including pre-job reservations
    # stamped immediately before dispatch.
    content_id = (
        row.get('go_content_id') or row.get('content_id') or (job.get('projection_binding') or {}).get('content_id')
    )
    if not content_id:
        return False
    ledger = tx.get('content', f'{uid}/{content_id}')
    return ledger.get('engine') == 'go' or 'batch_go' in ledger
