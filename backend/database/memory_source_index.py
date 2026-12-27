"""Per-owner historical source index: lets conversation retraction skip the legacy scan.

One content-free document per owner (``users/{uid}/memory_state/historical_source_index``)
holds short hashes of every conversation id that a stored historical row references
(``conversation_id`` or a conversation evidence ``source_id``), rejected and ended rows
included. Conversation retraction checks it and skips the full dual-keyset scan of ``users/{uid}/memories``
when the donor is absent.

Every write that could add a reference, or move a live row in the scan's keyset
order, holds ``fence``: it bumps ``epoch`` and holds ``writers`` above zero for its
duration (``database/memories.py`` decorators, ``entities.reassign_fact_subject``).
An index is trusted only when ``row_epoch == epoch`` and no writer is in flight,
and is stored only under a last-update-time precondition from before its scan. A
writer that dies or fails to release leaves ``writers`` raised; that owner then keeps
the full scan (the pre-index behaviour) until an operator deletes the document,
because no clock can tell a lost release from a long write that is still moving rows.

``MEMORY_HISTORICAL_SOURCE_INDEX=off`` is the kill switch for readers and builders;
writers always bump so re-enabling never trusts a stale index.
"""

import hashlib
import logging
import os
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, ContextManager, Optional

from google.cloud import firestore
from prometheus_client import Counter

from database._client import get_firestore_client

try:
    from google.api_core.exceptions import AlreadyExists, FailedPrecondition  # type: ignore[reportAssignmentType]
except Exception:  # pragma: no cover - lightweight tests may stub only google.cloud

    class AlreadyExists(Exception):
        pass

    class FailedPrecondition(Exception):
        pass


logger = logging.getLogger(__name__)

ENV = 'MEMORY_HISTORICAL_SOURCE_INDEX'
DOC = 'historical_source_index'
# ``keys`` and ``indexed_epoch`` belong to releases whose index left out rejected and ended rows.
KEYS_FIELD = 'row_keys'
EPOCH_FIELD = 'row_epoch'
MAX_KEYS = 40_000
_OFF_VALUES = frozenset({'off', 'false', '0', 'no', 'disabled'})

EVENTS = Counter(
    'omi_memory_historical_source_index_events_total',
    'Historical source index: retraction scans skipped or run, index builds, and writer bumps',
    ['event', 'outcome'],
)


def enabled() -> bool:
    return os.environ.get(ENV, '').strip().lower() not in _OFF_VALUES


def source_key(conversation_id: str) -> str:
    return hashlib.sha256(conversation_id.encode()).hexdigest()[:16]


def _db(firestore_client: Any) -> Any:
    return firestore_client if firestore_client is not None else get_firestore_client()


def _ref(database: Any, uid: str) -> Any:
    return database.collection('users').document(uid).collection('memory_state').document(DOC)


def bump(uid: str, firestore_client: Any, writers: int) -> None:
    _ref(_db(firestore_client), uid).set(
        {'epoch': firestore.Increment(1), 'writers': firestore.Increment(writers)},
        merge=True,
    )


@contextmanager
def fence(uid: str, firestore_client: Any = None) -> Iterator[None]:
    """Hold around a legacy-row write; no such writer may bypass it."""
    # A failed claim aborts the write, so no row can outlive a trusted index
    # that misses it. The release is retried; a lost release fails safe.
    try:
        bump(uid, firestore_client, 1)
    except Exception:
        EVENTS.labels(event='bump', outcome='failed').inc()
        raise
    try:
        yield
    finally:
        for attempt in range(2):
            try:
                bump(uid, firestore_client, -1)
                break
            except Exception:
                if attempt:
                    # ``writers`` stays raised: this owner's retractions scan.
                    EVENTS.labels(event='bump', outcome='release_failed').inc()
                    logger.exception('historical source index writer release failed uid=%s', uid)


class Snapshot:
    """One read of the index document, kept as the precondition for a rebuild."""

    def __init__(
        self, *, exists: bool, update_time: Any, epoch: Any, keys: Optional[frozenset[str]], writers: int = 0
    ) -> None:
        self.exists = exists
        self.update_time = update_time
        self.epoch = epoch
        self.keys = keys
        self.writers = writers
        self.malformed = False
        self.epoch_mismatch = False

    def excludes(self, conversation_id: str) -> bool:
        """True only when a current index proves no historical row names the id."""
        return self.keys is not None and source_key(conversation_id) not in self.keys


def _valid_counter(value: object) -> bool:
    return type(value) is int and value >= 0


def read(uid: str, *, firestore_client: Any = None) -> Snapshot:
    snapshot = _ref(_db(firestore_client), uid).get()
    if not getattr(snapshot, 'exists', False):
        return Snapshot(exists=False, update_time=None, epoch=0, keys=None)
    raw: object = snapshot.to_dict()
    data: dict[str, Any] = raw if isinstance(raw, dict) else {}  # type: ignore[reportUnknownVariableType]
    epoch = data.get('epoch', 0)
    raw_writers = data.get('writers', 0)
    # An unreadable counter counts as a writer in flight.
    writers = raw_writers if isinstance(raw_writers, int) and not isinstance(raw_writers, bool) else 1
    keys: Optional[frozenset[str]] = None
    encoded = data.get(KEYS_FIELD)
    if isinstance(encoded, str) and data.get(EPOCH_FIELD) == epoch and writers <= 0:
        keys = frozenset(key for key in encoded.split(',') if key)
    observed = Snapshot(exists=True, update_time=snapshot.update_time, epoch=epoch, keys=keys, writers=writers)
    if keys is None:
        # Diagnostics only. Don't mistake a coerced writer count for an active writer.
        if not isinstance(raw, dict) or not _valid_counter(raw_writers) or not _valid_counter(epoch):
            observed.malformed = True
        elif writers == 0 and (KEYS_FIELD in data or EPOCH_FIELD in data):
            row_epoch = data.get(EPOCH_FIELD)
            if isinstance(encoded, str) and 'epoch' in data and _valid_counter(row_epoch):
                observed.epoch_mismatch = row_epoch != epoch
            else:
                observed.malformed = True
    return observed


def _record_unindexed_scan(observed: Snapshot) -> None:
    if observed.malformed:
        EVENTS.labels(event='unindexed_reason', outcome='malformed').inc()
    elif observed.writers > 0:
        EVENTS.labels(event='unindexed_reason', outcome='writer_active').inc()
    elif observed.epoch_mismatch:
        EVENTS.labels(event='unindexed_reason', outcome='epoch_mismatch').inc()
    else:
        EVENTS.labels(event='unindexed_reason', outcome='missing_index').inc()


def store(uid: str, observed: Snapshot, conversation_ids: Iterable[str], *, firestore_client: Any = None) -> str:
    """Store the index for a scan that began after ``observed`` was read.

    Returns a bounded outcome. Any writer bump since ``observed`` fails the
    precondition, so the index never claims a scan that missed a later write.
    """
    keys = sorted({source_key(cid) for cid in conversation_ids})
    now = datetime.now(timezone.utc)
    if observed.writers > 0:
        # The scan may have run while that write was moving rows.
        outcome = 'writer_active'
    elif len(keys) > MAX_KEYS:
        outcome = 'too_large'
    else:
        database = _db(firestore_client)
        ref = _ref(database, uid)
        payload = {KEYS_FIELD: ','.join(keys), 'key_count': len(keys), 'built_at': now}
        try:
            if observed.exists:
                # A bump since ``observed`` moves update_time and fails this.
                ref.update(
                    {**payload, EPOCH_FIELD: observed.epoch, 'keys': firestore.DELETE_FIELD},
                    option=database.write_option(last_update_time=observed.update_time),
                )
            else:
                ref.create({**payload, 'epoch': 0, EPOCH_FIELD: 0, 'writers': 0})
            outcome = 'stored'
        except (AlreadyExists, FailedPrecondition):
            outcome = 'raced'
        except Exception:
            logger.exception('historical source index store failed uid=%s', uid)
            outcome = 'failed'
    EVENTS.labels(event='build', outcome=outcome).inc()
    return outcome


def conversation_sources(record: Any) -> Iterator[str]:
    """Every conversation id ``names`` can match for this historical record."""
    yield from getattr(record, 'historical_sources', ())
    if isinstance(record.memory.conversation_id, str):
        yield record.memory.conversation_id
    for evidence in record.memory.evidence:
        if evidence.source_type == "conversation" and isinstance(evidence.source_id, str):
            yield evidence.source_id


def names(record: Any, conversation_id: str) -> bool:
    """Whether this historical record cites the conversation."""
    return conversation_id in conversation_sources(record)


def inactive(record: Any) -> bool:
    return record.memory.user_review is False or record.memory.invalid_at is not None


def in_retraction(record: Any, conversation_id: str, cascade_sources: frozenset[str]) -> bool:
    """Joined sources lose inactive history together. Live rows still follow their own retraction."""
    return names(record, conversation_id) or (
        bool(cascade_sources) and inactive(record) and not cascade_sources.isdisjoint(conversation_sources(record))
    )


def retraction_historical_ids(
    uid: str,
    conversation_id: str,
    *,
    scan: Callable[[], Sequence[Any]],
    fresh_pages: Callable[[], ContextManager[Any]],
    firestore_client: Any = None,
    cascade_sources: frozenset[str] = frozenset(),
) -> list[str]:
    """Historical rows in the requested retraction.

    ``scan`` is the full historical scan, which may replay the task memo.
    A scan that rebuilds the index runs inside ``fresh_pages`` so it describes
    rows read after the index's epoch read.
    """
    observed: Optional[Snapshot] = None
    outcome = 'scanned_disabled'
    if enabled():
        try:
            observed = read(uid, firestore_client=firestore_client)
        except Exception:
            logger.warning('historical source index read failed uid=%s', uid, exc_info=True)
            outcome = 'scanned_read_failed'
    if (
        observed is not None
        and observed.excludes(conversation_id)
        and all(observed.excludes(key) for key in cascade_sources)
    ):
        EVENTS.labels(event='retraction_scan', outcome='skipped').inc()
        logger.info('event=memory_retraction_historical_scan outcome=skipped uid=%s', uid)
        return []
    if observed is None:
        records = scan()
    else:
        outcome = 'scanned_match' if observed.keys is not None else 'scanned_unindexed'
        with fresh_pages():
            records = scan()
        store(
            uid,
            observed,
            (source for record in records for source in conversation_sources(record)),
            firestore_client=firestore_client,
        )
    EVENTS.labels(event='retraction_scan', outcome=outcome).inc()
    if observed is not None and observed.keys is None:
        _record_unindexed_scan(observed)
    logger.info('event=memory_retraction_historical_scan outcome=%s uid=%s rows=%d', outcome, uid, len(records))
    return [record.memory.id for record in records if in_retraction(record, conversation_id, cascade_sources)]
