"""One-off re-park of allowance-released stock that admission has not authorized (SCA-6157).

Product decision (David, 2026-12-01): audio over a free owner's monthly allowance
stays parked until the owner chooses to process it; a month rollover must not
spend the new month's allowance on the previous month's backlog. The 2026-12-01
rollover had already released about 1.6M units back to ``ready``. This operator
tool returns the released units that no admission decision has authorized yet to
``allowance_held`` through the same parking helper the scheduler uses.

Scope of one row, all fenced inside its own transaction:

- ``state`` is ``ready`` (linked in its owner's FIFO) or ``retry`` (detached);
- it carries ``allowance_held_at`` (only parked rows get it) and its compute
  decision is still ``unattempted`` (released, never authorized);
- no live lease/token, no result, not on the provider route.

Owners whose current allowance is unlimited (they upgraded or were granted) are
skipped as a whole: their released audio is entitled and keeps its place.
No user content is read or printed; output is counts only.
"""

from dataclasses import dataclass, field
import functools
import inspect
import threading

from database.batch_pipeline_allowance_hold import EXHAUSTED, OWNERS, enabled, park
from database.batch_pipeline_allowance_migration import RateLimitStopped, RowRateLimiter
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline.scheduler import unlink_ready_in_transaction

KEY = 'allowance_repark_v1'
STATES = ('ready', 'retry')
ROW_PAGE = 100
OWNER_PAGE = 20


def released(job: dict | None, now: float, *, state: str | None = None) -> bool:
    """``state`` overrides the row's own for a projection read from a state-filtered page."""
    if not job:
        return False
    decision = job.get('compute_decision') or {}
    held_at = job.get('allowance_held_at')
    return (
        (state or job.get('state')) in STATES
        and isinstance(held_at, (int, float))
        and not isinstance(held_at, bool)
        and decision.get('outcome') == 'unattempted'
        and job.get('merge_pending') is True
        and not job.get('token')
        and job.get('lease_until', 0) <= now
        and not job.get('result')
        and (job.get('stt_route') or {}).get('stt_route') != 'provider'
    )


def repark_in_transaction(tx, segment_id: str, owner_key: str, now: float) -> bool:
    """Re-park one released row; False (nothing written) when it no longer qualifies."""
    job = tx.get('jobs', segment_id)
    if not released(job, now) or job.get('owner_key') != owner_key:
        return False
    # Read the owner hold before the queue splice stages its writes.
    tx.get(OWNERS, owner_key)
    if job['state'] == 'ready':
        # A row we cannot prove is linked is left alone; the next pass rechecks it.
        if not unlink_ready_in_transaction(tx, job):
            return False
        parked = park(tx, job, now, at_intake=True)
    else:
        job['compute_decision'] = {'outcome': 'held', 'reason': EXHAUSTED, 'at': now}
        job['last_policy_hold'] = {'reason': EXHAUSTED, 'at': now}
        parked = park(tx, job, now)
    if not parked:
        raise RuntimeError('released row failed the parking predicate after unlink')
    row = tx.get('jobs', segment_id)
    row['allowance_reparked_at'] = now
    tx.put('jobs', segment_id, row)
    return True


@dataclass
class Report:
    owners: int = 0
    owners_unlimited: int = 0
    rows_scanned: int = 0
    candidates: int = 0
    reparked: int = 0
    fenced: int = 0
    skipped: int = 0
    states: dict = field(default_factory=lambda: {state: 0 for state in STATES})

    def merge(self, other: 'Report') -> None:
        for name in ('owners', 'owners_unlimited', 'rows_scanned', 'candidates', 'reparked', 'fenced', 'skipped'):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        for state, count in other.states.items():
            self.states[state] = self.states.get(state, 0) + count

    def as_dict(self) -> dict:
        return {
            'owners': self.owners,
            'owners_unlimited': self.owners_unlimited,
            'rows_scanned': self.rows_scanned,
            'candidates': self.candidates,
            'candidates_by_state': dict(self.states),
            'reparked': self.reparked,
            'fenced': self.fenced,
            'skipped': self.skipped,
        }


def _run(store, body, limiter: RowRateLimiter, stopped: threading.Event):
    # FirestoreStore takes a permit before every SDK attempt; simple stores run once.
    if 'before_attempt' in inspect.signature(store.run).parameters:
        return store.run(body, before_attempt=lambda: limiter.acquire(stopped))
    limiter.acquire(stopped)
    return store.run(body)


class Reparker:
    """Walks one owner's ready/retry rows in capture order and re-parks released ones.

    ``rows(owner_key, state, after, limit)`` returns ``[(segment_id, cursor, projection)]``
    from a metadata-only query; ``unlimited(owner_id)`` answers whether the owner's
    current allowance is unlimited (True skips the owner). Both are injected so the
    walk is testable without Firestore.
    """

    def __init__(self, store, rows, unlimited, *, apply: bool, limiter: RowRateLimiter | None = None):
        self.store = store
        self.rows = rows
        self.unlimited = unlimited
        self.apply = apply
        self.limiter = limiter or RowRateLimiter()
        self.stopped = threading.Event()

    def owner(self, owner_key: str, owner_id: str, now: float) -> Report:
        report = Report(owners=1)
        if self.unlimited(owner_id):
            report.owners_unlimited = 1
            return report
        for state in STATES:
            after = None
            while not self.stopped.is_set():
                page = self.rows(owner_key, state, after, ROW_PAGE)
                for segment_id, cursor, projection in page:
                    report.rows_scanned += 1
                    after = cursor
                    if not released(projection, now, state=state):
                        continue
                    report.candidates += 1
                    report.states[state] += 1
                    if not self.apply:
                        continue
                    try:
                        moved = _run(
                            self.store,
                            lambda tx, segment_id=segment_id: repark_in_transaction(tx, segment_id, owner_key, now),
                            self.limiter,
                            self.stopped,
                        )
                    except BatchPrivacyBlocked:
                        report.fenced += 1  # Erasure owns the row; never bypass its authority.
                        continue
                    except RateLimitStopped:
                        return report
                    if moved:
                        report.reparked += 1
                    else:
                        report.skipped += 1
                if len(page) < ROW_PAGE:
                    break
        return report


def require_enabled() -> None:
    if not enabled():
        raise ValueError('parking switch is off')


# Projection fields the walk needs to pre-filter rows. The transaction rereads the row.
PROJECTION = [
    'owner_key',
    'capture_at',
    'segment_id',
    'allowance_held_at',
    'compute_decision',
    'merge_pending',
    'token',
    'lease_until',
    'result',
    'stt_route',
]


def firestore_rows_page(store, owner_key: str, state: str, after, limit: int = ROW_PAGE) -> list:
    """Metadata-only owner walk on the existing (state, owner_key, capture_at, segment_id) index."""
    query = (
        store.client.collection(f'{store.namespace}_jobs')
        .where('state', '==', state)
        .where('owner_key', '==', owner_key)
        .order_by('capture_at')
        .order_by('segment_id')
    )
    if after is not None:
        query = query.start_after({'capture_at': after[0], 'segment_id': after[1]})
    out = []
    for doc in query.select(PROJECTION).limit(max(1, min(limit, ROW_PAGE))).stream():
        data = doc.to_dict() or {}
        out.append((doc.id, [data.get('capture_at'), data.get('segment_id', doc.id)], data))
    return out


def firestore_rows(store):
    return functools.partial(firestore_rows_page, store)


def firestore_owner_page(store, after: str | None, limit: int = OWNER_PAGE) -> list[tuple[str, str | None]]:
    query = store.client.collection(f'{store.namespace}_{OWNERS}').order_by('__name__')
    if after:
        query = query.start_after({'__name__': store.client.collection(f'{store.namespace}_{OWNERS}').document(after)})
    return [
        (doc.id, (doc.to_dict() or {}).get('owner_id'))
        for doc in query.select(['owner_id']).limit(max(1, min(limit, 100))).stream()
    ]


def unlimited_allowance(owner_id: str) -> bool:
    """True when the owner's current batch allowance is unlimited. Unavailable answers raise."""
    from database._client import get_data_plane_firestore_client
    from config.support_credit import FIELD as SUPPORT_CREDIT_FIELD
    from utils.stt_cap_dispatch import funded_allowance
    from utils.subscription import TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS

    if not owner_id:
        raise RuntimeError('allowance owner has no owner id')
    snapshot = (
        get_data_plane_firestore_client().collection('users').document(owner_id).get(field_paths=[SUPPORT_CREDIT_FIELD])
    )
    credit = (snapshot.to_dict() or {}).get(SUPPORT_CREDIT_FIELD) if snapshot.exists else None
    allowance = funded_allowance(owner_id, lane='batch', support_credit=credit)
    if allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
        raise RuntimeError('allowance unavailable')
    return allowance.managed and allowance.remaining_seconds is None
