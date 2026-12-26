"""What a free owner's audio still costs a month: every piece that no charge includes yet, however it is published.

``free_ready`` may give out only the minutes nothing else will take. A piece reaches the charge by many ways (merge and
its bypasses, fresh or recovered audio, an alias recognised after all, a hold that ends), so none of them is trusted to
report itself. The answer is read from the rows the charge is made from:

- Published pieces whose upload is not settled, until ``prepare_accounting`` has them.
- Pieces in the queue, or still in recovery, that will be published without asking ``free_ready``: fresh ones, those of
  our own recogniser, an alias. One that will ask is judged when its turn comes.
- Every piece ``free_ready`` already let through, also a parked one: it goes whenever it returns.
- For an owner of the Go engine, what Go says it can still put on the counter. Audio that was over the cap before is
  charged here once Go is done with it (``open_in_go``): while there is some, nothing is given out.

Not here: a piece of another recording that is parked until someone decides about it. It counts from the moment it is
back in the queue.

The read is too long for the commit transaction, so it goes before it. Its answer holds while the queue of the owner is
as it was (``_queue``): every admission, recovery and commit changes the owner row, and a release of the allowance hold
its own. An operator's redrive through Go and Go's own queue change neither, hence the short life. A charge made in
between counts twice, never not at all, because the month is read last.
"""

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Lock
from time import monotonic

from cachetools import TTLCache

from database._client import get_data_plane_firestore_client
from database.batch_engine_pin import read_pin
from database.batch_pipeline_legacy_period import capture_period, legacy_period, stamped_period
from database.batch_pipeline_projection_usage import usage_stamp
from database.sync_content_documents import sync_content_document
from database.sync_ledger_ownership import BATCH_PARTIAL_STATUS  # sync_ledger pulls Cloud Tasks into the GPU worker.
from utils.batch_pipeline.backlog_release_checks import queued_behind
from utils.batch_pipeline.held_terminal import held_without_recovery
from utils.batch_pipeline.scheduler import owner_key

logger = logging.getLogger(__name__)
FIELD = 'free_ready'  # On the owner row: the pieces that were let through and are still to come.
GO = 'go'  # Beside the uploads, whose names are hashes.
MAX_PENDING = 1500
MAX_UNSETTLED = 300
MAX_SIBLINGS = 1000
PAGE_ROWS = 100
READ_SECONDS = 40
ASK_SECONDS = 60  # One read of an owner a minute, also when it fails.
KEEP_SECONDS = 120
RECENT_SECONDS = 72 * 3600  # Later, a piece is charged to the month of its recording (``late_period``).
_asked: TTLCache = TTLCache(maxsize=10_000, ttl=ASK_SECONDS)
_answers: TTLCache = TTLCache(maxsize=10_000, ttl=KEEP_SECONDS)
_lock = Lock()


@dataclass(frozen=True)
class Unpaid:
    queue: tuple
    uploads: dict[str, dict[str, float]] | None  # Seconds by month of every upload; None when they cannot be told.
    waiting: tuple[tuple[float, str], ...]  # Capture time and id of what was let through and is still to come.


def answer(owner_id: str, owner: dict, allowance: dict) -> Unpaid | None:
    """What was read for this state of the queue; None asks for a ``read``."""
    with _lock:
        known = _answers.get(owner_id)
    return known if known and known.queue == _queue(owner, allowance) else None


def read(store, owner_id: str, now: float) -> bool:
    """Called with no transaction open. False when it failed or was done a moment ago: the owner waits."""
    with _lock:
        if owner_id in _asked:
            return False
        _asked[owner_id] = True
    try:
        unpaid = _read(store, owner_id, now)
    except Exception as error:
        logger.warning('event=free_ready outcome=unpaid_unavailable exception_type=%s', type(error).__name__)
        return False
    with _lock:
        _answers[owner_id] = unpaid
    return True


def granted(owner: dict) -> tuple[str, ...]:
    return tuple((owner.get(FIELD) or {}).get('pieces', ()))


def _queue(owner: dict, allowance: dict) -> tuple:
    return owner.get('revision', 0), allowance.get('revision', 0), allowance.get('held_count', 0), granted(owner)


def _read(store, owner_id: str, now: float) -> Unpaid:
    key = owner_key(owner_id)
    # First of all: whatever joins the queue or is published after this changes one of the two.
    owner, allowance = store.run(lambda tx: (tx.get('owners', key), tx.get('allowance_holds', key)))
    queue, through = _queue(owner, allowance), granted(owner)
    in_go = _in_go(owner_id, read_pin(owner).engine)
    if in_go is None:
        return Unpaid(queue, None, ())
    outside = store.unsettled_pieces(key, MAX_UNSETTLED + 1)
    if len(outside) > MAX_UNSETTLED:
        return Unpaid(queue, None, ())

    def body(tx) -> Unpaid:
        uploads: dict[str, list[str]] = {}
        rows = [tx.get('jobs', segment) for segment in {*through, *outside}]
        cursor = None
        for _ in range(MAX_PENDING // PAGE_ROWS):
            page = tx.pending_page(key, PAGE_ROWS, after=cursor)
            rows += page
            if len(page) < PAGE_ROWS:
                break
            cursor = (page[-1]['capture_at'], page[-1]['segment_id'])
        else:
            return Unpaid(queue, None, ())
        for row in rows:
            binding = row.get('projection_binding')
            if binding and comes(owner, row):
                uploads.setdefault(binding['content_id'], binding['segment_ids'])
        if sum(map(len, uploads.values())) > MAX_SIBLINGS:
            return Unpaid(queue, None, ())
        client, months, waiting = get_data_plane_firestore_client(), {GO: in_go} if in_go else {}, []
        for content, segments in uploads.items():
            known = ledger(client, owner_id, content)
            left = [] if _closed(known) else uncharged(tx, known, segments, lambda row: comes(owner, row))
            if left:
                months[content] = by_month(tx, left, now)
                waiting += [
                    place(row) for row, _ in left if row['segment_id'] in through and row['state'] != 'committed'
                ]
        return Unpaid(queue, months, tuple(waiting))

    snapshot = getattr(store, 'run_read_only', None)
    return snapshot(body, deadline=monotonic() + READ_SECONDS) if snapshot else store.run(body)


def _in_go(owner_id: str, engine: str) -> dict[str, float] | None:
    """Seconds by month; None while they cannot be told."""
    # These pull the fair-use meter and the staging of uploads, which the GPU worker does not need at its start.
    from utils.batch_pipeline.go_usage import uncounted
    from utils.sync.cap_hold_reservations import open_in_go

    known = uncounted(owner_id) if engine != 'python' else {}
    return None if open_in_go(owner_id) else known  # Second: a hold is reserved here before Go can be done with it.


def comes(owner: dict, row: dict) -> bool:
    """Whether this piece is, or will be, published without a judgement."""
    if row['state'] == 'committed' or row['segment_id'] in granted(owner):
        return True
    asks = (row.get('stt_route') or {}).get('stt_route') == 'provider' and row.get('fresh_capture') is not True
    # A later part of the same recording can still take one of ours along.
    asks = asks or (queued_behind(owner, row) and not (row.get('projection_binding') or {}).get('native_record'))
    if asks and not row.get('source_alias_fallback'):
        return False
    return bool(row.get('merge_pending')) or (row['state'] == 'quarantined' and not held_without_recovery(row))


def uncharged(tx, known: dict, segments: list[str], counts: Callable[[dict], bool]) -> list[tuple[dict, float]]:
    """The pieces of an upload that its charge does not include yet, each with the most it can add.

    ``counts`` says which of those that are not on a card will be charged. A partial charge is the speech of every piece
    whose text is on a card at that moment. While those have more speech than was charged, another charge comes and all
    of them count.
    """
    written, coming, erased = [], [], False
    for segment in segments:
        row = tx.get('jobs', segment)
        entry = {} if row.get('merge_pending') else tx.get('results', segment)
        if entry.get('projection_state') == 'erased':
            erased = True
        elif measured(row):
            receipt = entry.get('projection') or {}
            if receipt.get('state') == 'ready':
                written.append((row, receipt.get('speech_seconds') or 0.0))
            elif counts(row):
                coming.append((row, row['duration_seconds']))
    charged = known.get('usage_committed_seconds') or 0.0 if known.get('status') == BATCH_PARTIAL_STATUS else 0.0
    if erased or sum(speech for _, speech in written) > charged + 1e-6:
        coming += written
    return coming


def _closed(known: dict) -> bool:
    """Whether an upload is charged for good or never: its conversation was deleted, or its record has expired."""
    reason = (known.get('result') or {}).get('reason_code')
    return not known or known.get('status') == 'completed' or reason == 'source_deleted'


def by_month(tx, pieces: list[tuple[dict, float]], now: float) -> dict[str, float]:
    needed: dict[str, float] = {}
    for row, seconds in pieces:
        intake = tx.get('intakes', row['projection_binding']['job_id'])
        if row['projection_binding'].get('native_record') and intake.get('server_batch_only') is not True:
            continue  # Charged while it was recorded, not from here.
        for month in _months(row, intake, now):
            needed[month] = needed.get(month, 0.0) + seconds
    return needed


def _months(job: dict, intake: dict, now: float) -> set[str]:
    """Every month ``prepare_accounting`` may charge this piece to, now or if projection runs later."""
    chosen = (
        stamped_period(job)
        or (job.get('idle_backlog') or {}).get('period')
        or legacy_period(job)
        or intake.get('usage_period')
    )
    current = datetime.fromtimestamp(now, timezone.utc)
    if chosen:
        return {usage_stamp(current, chosen).strftime('%Y-%m')}
    late = capture_period(job, enqueued_before=now - RECENT_SECONDS)
    if late:
        return {late}
    soon = current + timedelta(seconds=RECENT_SECONDS)
    months = {current.strftime('%Y-%m'), soon.strftime('%Y-%m')}
    return months | {capture_period(job, enqueued_before=math.inf) or current.strftime('%Y-%m')}


def measured(row: dict) -> bool:
    length = row.get('duration_seconds')
    known = isinstance(length, (int, float)) and math.isfinite(length) and length >= 0
    return known and bool(row.get('projection_binding'))


def place(row: dict) -> tuple[float, str]:
    return row['capture_at'], row['segment_id']


def ledger(client, owner_id: str, content: str) -> dict:
    return sync_content_document(client, owner_id, content).get().to_dict() or {}
