"""One-time release of pre-rollover stock that was re-parked on the new month's allowance (SCA-6157).

Decision (David, 2026-12-01): a batch unit enqueued before 2026-12-01T00:00Z is
processed at low priority and billed to its capture month, never the current
month's allowance (``database.batch_pipeline_legacy_period``). Before that
admission change served, the 2026-12-01 rollover released about 1.9M held units,
and admission re-parked the ones that met an exhausted December allowance. Those
rows sit in ``allowance_held`` with ``allowance_held_at`` after the acknowledged
generation's cutoff, so the controller would not offer them again until the
owner's entitlement changes. This operator tool returns them to ``ready``.

Scope of one row, fenced inside its own transaction exactly like the controller's
release (``AllowanceHolds._owner``): ``state`` is ``allowance_held``, it belongs
to the walked owner, and its ``enqueued_at`` is before the cutoff.
``Scheduler.release_allowance_in_transaction`` relinks it into its owner's FIFO
with ``compute_decision=unattempted``, and the owner's ``held_count`` decreases in
the same transaction. Every released unit still goes through the worker's normal
admission, which now admits legacy stock under ``legacy_period``.

No user content is read or printed; output is counts only.
"""

from dataclasses import dataclass
import functools
import inspect
import threading

from database.batch_pipeline_allowance_hold import OWNERS, STATE, enabled as parking_enabled
from database.batch_pipeline_allowance_migration import RateLimitStopped, RowRateLimiter
from config.batch_legacy_operator import operator_switch
from database.batch_pipeline_legacy_period import LEGACY_ENQUEUED_BEFORE, capture_period
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline.scheduler import Scheduler

KEY = 'allowance_legacy_release_v1'
ROW_PAGE = 100
OWNER_PAGE = 20


def legacy(job: dict | None, *, enqueued_before: float = LEGACY_ENQUEUED_BEFORE) -> bool:
    return capture_period(job, enqueued_before=enqueued_before) is not None


def release_in_transaction(
    tx, segment_id: str, owner_key: str, now: float, *, enqueued_before: float = LEGACY_ENQUEUED_BEFORE
) -> bool:
    """Release one held legacy row; False (nothing written) when it no longer qualifies."""
    owner = tx.get(OWNERS, owner_key)
    job = tx.get('jobs', segment_id)
    if job.get('state') != STATE or job.get('owner_key') != owner_key:
        return False
    if not legacy(job, enqueued_before=enqueued_before):
        return False
    Scheduler.release_allowance_in_transaction(tx, job, now)
    if owner:
        owner['held_count'] = max(0, owner.get('held_count', 0) - 1)
        if not owner['held_count']:
            owner['active'] = False  # as the controller's finish: an emptied owner leaves the active walk
        tx.put(OWNERS, owner_key, owner)
    return True


@dataclass
class Report:
    owners: int = 0
    owners_skipped: int = 0
    rows_scanned: int = 0
    candidates: int = 0
    released: int = 0
    fenced: int = 0
    skipped: int = 0

    def merge(self, other: 'Report') -> None:
        for name in self.__dataclass_fields__:
            setattr(self, name, getattr(self, name) + getattr(other, name))

    def as_dict(self) -> dict:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


def _run(store, body, limiter: RowRateLimiter, stopped: threading.Event):
    # FirestoreStore takes a permit before every SDK attempt; simple stores run once.
    if 'before_attempt' in inspect.signature(store.run).parameters:
        return store.run(body, before_attempt=lambda: limiter.acquire(stopped))
    limiter.acquire(stopped)
    return store.run(body)


class Releaser:
    """Walks one owner's held rows in capture order and releases the legacy ones.

    ``rows(owner_key, after, limit)`` returns ``[(segment_id, cursor, projection)]``
    from a metadata-only query, injected so the walk is testable without Firestore.
    """

    def __init__(
        self,
        store,
        rows,
        *,
        apply: bool,
        limiter: RowRateLimiter | None = None,
        enqueued_before: float = LEGACY_ENQUEUED_BEFORE,
    ):
        self.store = store
        self.rows = rows
        self.apply = apply
        self.limiter = limiter or RowRateLimiter()
        self.enqueued_before = enqueued_before
        self.stopped = threading.Event()

    def owner(self, owner_key: str, active: bool, now: float) -> Report:
        report = Report(owners=1)
        if not active:
            report.owners_skipped = 1
            return report
        after = None
        while not self.stopped.is_set():
            page = self.rows(owner_key, after, ROW_PAGE)
            for segment_id, cursor, projection in page:
                report.rows_scanned += 1
                after = cursor
                if not legacy(projection, enqueued_before=self.enqueued_before):
                    continue
                report.candidates += 1
                if not self.apply:
                    continue
                try:
                    moved = _run(
                        self.store,
                        lambda tx, segment_id=segment_id: release_in_transaction(
                            tx, segment_id, owner_key, now, enqueued_before=self.enqueued_before
                        ),
                        self.limiter,
                        self.stopped,
                    )
                except BatchPrivacyBlocked:
                    report.fenced += 1  # Erasure owns the row; the controller's revoke path retires it.
                    continue
                except RateLimitStopped:
                    return report
                if moved:
                    report.released += 1
                else:
                    report.skipped += 1
            if len(page) < ROW_PAGE:
                break
        return report


def require_enabled(*, apply: bool = True) -> str:
    """The resolved legacy switch, which an operator must set explicitly (SCA-6157).

    A dry run sizes the release while the services are dark, so it accepts ``off``; the
    receipt shows the value. Apply requires ``on``.
    """
    switch = operator_switch()
    if switch is None:
        raise ValueError('legacy period switch must be set explicitly to on or off')
    if not parking_enabled():
        raise ValueError('parking switch is off')
    if apply and switch != 'on':
        raise ValueError('legacy period switch is off')
    return switch


# Projection fields the walk needs to pre-filter rows. The transaction rereads the row.
PROJECTION = ['owner_key', 'capture_at', 'segment_id', 'enqueued_at']


def firestore_held_page(store, owner_key: str, after, limit: int = ROW_PAGE) -> list:
    """Metadata-only held-row walk on the existing allowance owner index (as ``allowance_page``)."""
    query = (
        store.client.collection(f'{store.namespace}_jobs')
        .where('state', '==', STATE)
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
    return functools.partial(firestore_held_page, store)


def firestore_owner_page(store, after: str | None, limit: int = OWNER_PAGE) -> list[tuple[str, bool]]:
    """Owner holds in document order: ``(owner_key, has_held_rows)``."""
    collection = store.client.collection(f'{store.namespace}_{OWNERS}')
    query = collection.order_by('__name__')
    if after:
        query = query.start_after({'__name__': collection.document(after)})
    out = []
    for doc in query.select(['active', 'held_count']).limit(max(1, min(limit, 100))).stream():
        data = doc.to_dict() or {}
        held = data.get('held_count')
        out.append((doc.id, data.get('active') is True or (isinstance(held, int) and held > 0)))
    return out
