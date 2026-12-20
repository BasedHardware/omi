"""Lane attribution for the Python Batch custody sweep loops (SCA-7495 Phase C).

Observability only. Nothing here issues a Firestore read, changes a query, or
alters what a sweep does. The read probe (``database.firestore_document_probe``)
hands this module the snapshot it has already counted; this module reads fields
of that in-memory snapshot and increments bounded counters.

Two views, both labelled by a closed lane enum (``LANES``):

``omi_batch_python_sweep_reads_total{loop,lane}``
    Billed reads that returned a Batch custody row (``batch_pipeline_<stage>_jobs``,
    ``_results`` or ``_intakes``) while the read origin was one of the five Python
    sweep loops in ``SWEEP_LOOPS``. Index floors, misses and reads of other
    collections are not counted here; the loop's total stays in
    ``omi_firestore_billed_reads_by_origin_total{origin="task:<loop>"}``.

``omi_batch_python_custody_stock{lane}``
    Distinct ``jobs`` rows this instance read during its most recent completed
    periodic serving pass (``observe_stock_pass``), with the pass end in
    ``omi_batch_python_custody_stock_observed_at_seconds``. A sweep pass reads
    pages, not the whole collection, so this is a lower bound of the custody stock
    by lane, not a census. Read the instance with the newest observation.

Lanes come only from fields the row already carries. A query that projects
fields away (``select``) returns a row without them, so that row is ``other``.
A row read again in full in the same pass replaces its ``other`` lane.
"""

from contextvars import ContextVar
import threading
import time
from typing import Any

from prometheus_client import Counter, Gauge

# Closed label values: no identifiers, no free text.
LANES = ('old_upload', 'native_record', 'wal', 'coalesced', 'byok', 'other')

# Read origin -> loop label. The origins are the task names these loops already
# run under (``utils.executors.start_background_task`` -> ``task:<name>``).
SWEEP_LOOPS = {
    'task:batch_pipeline_serving': 'batch_pipeline_serving',
    'task:batch_projection_followup': 'batch_projection_followup',
    'task:batch_commit_wake': 'batch_commit_wake',
    'task:batch_projection_owner_drain': 'batch_projection_owner_drain',
    'task:provider_owner_drain': 'provider_owner_drain',
}

# ``database.record_wal_handoff.JOB_PREFIX``; pinned by a unit test so the probe
# does not import the WAL module.
WAL_JOB_PREFIX = 'bp_wh_'

_ROW_COLLECTIONS = ('jobs', 'results', 'intakes')
_STAGES = ('prod', 'dev')
CUSTODY_PATTERNS = frozenset(f'batch_pipeline_{stage}_{kind}' for stage in _STAGES for kind in _ROW_COLLECTIONS)
STOCK_PATTERNS = frozenset(f'batch_pipeline_{stage}_jobs' for stage in _STAGES)

# One pass keeps at most this many row paths in memory; a larger pass is not published.
MAX_STOCK_ROWS = 200_000

SWEEP_READS = Counter(
    'omi_batch_python_sweep_reads_total',
    'Billed Firestore reads that returned a Batch custody row (jobs, results, intakes) while a Python Batch '
    'sweep loop was the read origin, by loop and custody lane. Derived from rows already read; adds no reads.',
    ['loop', 'lane'],
)
CUSTODY_STOCK = Gauge(
    'omi_batch_python_custody_stock',
    'Distinct Python Batch jobs rows read during the latest completed periodic serving pass on this '
    'instance, by custody lane. A paged lower bound, not a census; adds no reads.',
    ['lane'],
)
CUSTODY_STOCK_OBSERVED_AT = Gauge(
    'omi_batch_python_custody_stock_observed_at_seconds',
    'Unix time the latest serving pass published omi_batch_python_custody_stock on this instance.',
)
for _loop in SWEEP_LOOPS.values():
    for _lane in LANES:
        SWEEP_READS.labels(_loop, _lane)
for _lane in LANES:
    CUSTODY_STOCK.labels(_lane)


def _field(row: Any, name: str) -> Any:
    if isinstance(row, dict):
        return row.get(name)
    try:
        return row.get(name)
    except Exception:
        return None  # Missing or projected away.


def lane_of(row: Any) -> str:
    """Return the closed lane of one custody row (a snapshot or a dict). Never raises."""
    try:
        if row is None:
            return 'other'
        binding = _field(row, 'projection_binding')
        binding = binding if isinstance(binding, dict) else {}
        policy = _field(row, 'policy')
        policy = policy if isinstance(policy, dict) else {}
        if policy.get('provider_reason') == 'byok':
            return 'byok'
        job_id = binding.get('job_id') or _field(row, 'job_id')
        if isinstance(job_id, str) and job_id.startswith(WAL_JOB_PREFIX):
            return 'wal'
        if isinstance(_field(row, 'coalescing'), dict) or _field(row, 'coalesce_group'):
            return 'coalesced'
        if binding.get('native_record') is True or binding.get('record_origin') is True:
            return 'native_record'
        if _field(row, 'record_origin') is True:
            return 'native_record'
        if binding or policy:
            return 'old_upload'
        return 'other'
    except Exception:
        return 'other'


class _StockPass:
    __slots__ = ('rows', 'lock', 'closed', 'overflow')

    def __init__(self):
        self.rows: dict[str, str] = {}
        self.lock = threading.Lock()
        self.closed = False
        self.overflow = False

    def add(self, key: str, lane: str) -> None:
        with self.lock:
            if self.closed:
                return  # A task the pass spawned outlived it; the next pass counts its own rows.
            previous = self.rows.get(key)
            if previous is None:
                if len(self.rows) >= MAX_STOCK_ROWS:
                    self.overflow = True
                    return
                self.rows[key] = lane
            elif previous == 'other' and lane != 'other':
                self.rows[key] = lane

    def close(self) -> dict[str, int] | None:
        with self.lock:
            self.closed = True
            if self.overflow:
                return None
            counts: dict[str, int] = {lane: 0 for lane in LANES}
            for lane in self.rows.values():
                counts[lane] += 1
            self.rows.clear()
            return counts


_stock_pass: ContextVar[_StockPass | None] = ContextVar('batch_custody_stock_pass', default=None)


def _row_key(document: Any) -> str | None:
    reference = getattr(document, 'reference', None)
    path = getattr(reference, 'path', None)
    return path if isinstance(path, str) and path else None


def observe(origin: str, pattern: str, amount: float, document: Any) -> None:
    """Called by the read probe for each counted read. Never raises; reads nothing."""
    try:
        loop = SWEEP_LOOPS.get(origin)
        if loop is None or document is None or pattern not in CUSTODY_PATTERNS:
            return
        if not getattr(document, 'exists', True):
            return
        lane = lane_of(document)
        SWEEP_READS.labels(loop, lane).inc(amount)
        stock = _stock_pass.get()
        if stock is not None and pattern in STOCK_PATTERNS:
            key = _row_key(document)
            if key is not None:
                stock.add(key, lane)
    except Exception:
        pass  # Attribution must never affect a read.


async def observe_stock_pass(awaitable):
    """Await one periodic serving pass and publish the custody rows it read, by lane.

    A pass that raises publishes nothing, so the gauge keeps its last complete pass and
    its observed-at time does not move.
    """
    stock = _StockPass()
    token = _stock_pass.set(stock)
    try:
        result = await awaitable
    except BaseException:
        stock.close()
        raise
    finally:
        _stock_pass.reset(token)
    counts = stock.close()
    if counts is not None:
        for lane, count in counts.items():
            CUSTODY_STOCK.labels(lane).set(count)
        CUSTODY_STOCK_OBSERVED_AT.set(time.time())
    return result
