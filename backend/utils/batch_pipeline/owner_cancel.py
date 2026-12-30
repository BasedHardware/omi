"""Owner-requested deletion of an uploaded batch recording that is not (fully) in a conversation yet.

``DELETE /v2/sync-local-files/{job_id}`` calls :func:`cancel_owner_upload`. Two phases:

1. **Fence**: one store transaction over the intake, the content ledger and every
   sibling unit. It records the owner's request on the intake, unless the whole upload is
   already processed or cannot be cancelled, and stops every unit that is detached from
   compute (queued, retry, waiting for a speech provider, text ready but not assigned,
   allowance/vendor held, quarantined or parked without a running recovery, dead) or closed
   without text. Those units become the existing terminal
   ``privacy_blocked`` state with ``merge_pending=False``, queued units are unlinked from the
   owner's FIFO and allowance-hold counts are released.
   When some unit is running or already in a conversation, the ledger keeps its status and
   gets ``owner_cancel_requested_at`` instead of ``owner_cancelled``: assignment refuses new
   text under that mark and closes the unit without text, so the owner's later recordings
   are not held up and follow-ups of text already in a conversation still finish.
2. **Erase**: idempotent and retryable. Each fenced unit's objects and rows, then the
   upload's private-cloud raw originals that no published unit came from. An original that
   may belong to a published unit stays, and the intake keeps its path, unless the owner has deleted
   that unit's text since. A failure leaves the fence, so nothing transcribes, and the owner's next
   call finishes the erasure.

While no text of the upload is in a conversation, the recorded request already guarantees that
none will be: the answer is ``cancelled``, with ``erasure`` pending until a running unit has
finished and everything is erased. After ``cancelled`` the phone sends the upload's other
recordings again, and the same file gets the same original. So an upload of several files
answers ``in_progress`` until its originals are erased, or the erasure would take one that is in use again.
Some uploads have no list of their originals. Once every original that names such an upload is erased
the answer is ``cancelled`` too, but ``erasure`` stays pending while the owner has unlinked originals
that name another upload: one of them could be this upload's.

Text that is already in a conversation is never touched here. The answer is ``in_progress``
until nothing runs and everything else is erased, then ``already_processed`` with the
conversation ids; the owner deletes those conversations normally. A completed upload answers
that at once and is not changed.

The request does not say which recording of an upload was deleted, so all that still wait are stopped,
and the phone sends the others again. In an upload of several files nothing is stopped or recorded, and
the answer is ``in_progress``, while a recording runs, while the text of one in a conversation would be
added a second time, or while nothing says which original it came from: what can still finish does.

An upload of which a part has ever waited for the monthly allowance goes as a whole or not at all: the app may
have asked by itself, and nothing says that anybody deleted a recording. It goes when nothing works on it and
no unit has ended, has a stored transcript, waits for a speech provider or was stopped by an operator. Otherwise
nothing is stopped or recorded, and the answer is ``in_progress``, or ``already_processed`` once the receipt of the
upload is partial. When the row of a unit went with its conversation, nothing says whether that unit had waited: then
the others are stopped only if they could go under the same rule.

Under a legal hold (``erase=False``) an upload of one file is only stopped, and the next request after
the hold erases it. One of several files is left alone: the others could not come back during the hold. So is one
that waited for the allowance.

An open request has no end date: only a finished erasure sets ``expires_at`` on the intake.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
import logging
import time
from typing import Any, Iterable, Protocol

from config.sync_owner_cancel import OWNER_CANCEL_REQUESTED_FIELD
from config import sync_owner_cancel
from config.batch_pipeline_source_reuse import enabled as source_reuse_enabled
from database.batch_pipeline_privacy import BatchPrivacyReason
from database.batch_pipeline_source_reuse import TABLE as SOURCE_REUSE_TABLE, receipt_id as source_receipt_id
from database.record_wal_handoff import JOB_PREFIX as WAL_HANDOFF_PREFIX
from database.sync_ledger import (
    BATCH_PARTIAL_STATUS,
    LEDGER_RETENTION_DAYS,
    is_valid_completed_sync_content_result,
    is_valid_partial_sync_content_result,
)
from utils.sync.files import get_timestamp_from_path

logger = logging.getLogger(__name__)

JOB_PREFIX = 'bp_'
GO_PREFIX = 'bp_go_'  # a handle the Go worker issued; such an upload has no intake here
REASON_CODE = 'owner_cancelled'
HELD_REASON_CODE = 'batch_unit_held'  # the phone keeps its file and asks again later
LEDGER_STATUS = 'owner_cancelled'
UNPROVEN_FIELD = 'owner_cancel_unproven'  # see ``OriginalsUnproven``
PUBLISHED_FIELD = 'owner_cancel_published'  # units with text and their conversations; outlives those units' rows
# Whether a unit had waited for the monthly allowance. The app also cancels such an upload by itself, once the
# phone has transcribed all of it, and its request looks like the owner's. Absent on a request from before this field.
WAITED_FIELD = 'owner_cancel_waited'
FENCED_STATE = 'privacy_blocked'
ALLOWANCE_HELD = 'allowance_held'
ALLOWANCE_OWNERS = 'allowance_holds'

# Detached from compute: no lease, no merge or projection in flight.
CANCELLABLE_STATES = frozenset(
    {'ready', 'retry', ALLOWANCE_HELD, 'vendor_held', 'quarantined', 'quarantine_parked', 'dead', FENCED_STATE}
)
# In the owner's order without a worker: the transcript is stored and unassigned, or a speech provider will be asked.
_WAITING_IN_ORDER = frozenset({'result_ready', 'provider_pending'})
# Rows that keep their last worker's token.
_KEEPS_TOKEN = frozenset({'committed', 'result_ready'})
# A paid or operator recovery has been prepared or is running for the unit.
_RUNNING_RECOVERY = frozenset({'prepared', 'running'})
_RECOVERABLE = frozenset({'quarantined', 'quarantine_parked', 'committed'})
_OPERATOR_INTENTS = ('speech_redrive', 'terminal_disposition', 'silence_disposition')
# A committed unit whose place in the owner's order is settled; only its output ids say whether it has text.
_SETTLED_PROJECTION = frozenset({'ready', 'completed', 'quarantine_held'})
MERGE_HOPS = 8
# Between the answer ``failed`` and the last moment the phone may send the file again.
_RESEND_TIME = timedelta(days=1)
# The same when the other recordings are stopped: the phone may be offline before it reads that answer.
_STOP_TIME = timedelta(days=14)


class Outcome(str, Enum):
    CANCELLED = 'cancelled'
    ALREADY_PROCESSED = 'already_processed'
    NOT_FOUND = 'not_found'
    IN_PROGRESS = 'in_progress'
    NOT_CANCELLABLE = 'not_cancellable'


@dataclass(frozen=True)
class CancelResult:
    outcome: Outcome
    conversation_ids: tuple[str, ...] = ()
    erasure: str | None = None  # 'complete' | 'pending' once everything is stopped
    archive_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Fenced:
    """What the fence left to do. ``segments`` are the units to erase."""

    result: CancelResult
    segments: tuple[str, ...] = ()
    stopped: tuple[str, ...] = ()  # every unit of the upload that will never be published, erased ones included
    published: tuple[str, ...] = ()
    running: bool = False
    came_again: frozenset[str] = frozenset()  # units of a later upload of the same file
    originals_in_use: bool = False  # that later upload may still need them
    texts: dict[str, list[str]] = field(default_factory=dict)  # each published unit's conversations
    own: tuple[str, ...] = ()  # every conversation the originals of this upload may be filed under
    spans: dict[str, tuple[float, float]] = field(default_factory=dict)
    left_alone: bool = False  # nothing was recorded, so nothing may be erased
    asked_by: str = 'unknown'  # or ``owner``: see ``WAITED_FIELD``

    @property
    def shared(self) -> bool:
        """The upload also has units this request does not erase now."""
        return self.running or bool(self.published)


class CancelDisabled(RuntimeError):
    """The kill switch is off; the phone keeps its tombstone and retries later."""


class OriginalsUnproven(RuntimeError):
    """All originals that name the upload are erased, but it has no list, and others of its owner name another upload."""


class Eraser(Protocol):
    def erase_unit(self, uid: str, segment_id: str) -> None:
        """Erase one fenced unit's objects and rows; a no-op for an absent row. Raises on failure."""

    def erase_archives(
        self,
        uid: str,
        job_id: str,
        paths: tuple[str, ...],
        keep: tuple[str, ...] = (),
        own: tuple[str, ...] = (),
    ) -> None:
        """Erase the upload's unlinked private-cloud originals except ``keep``. Raises on failure.

        Every original of an upload is filed under all its conversations. ``own`` are those: being filed there does
        not keep an original. Nor does a conversation that the owner deleted.
        ``OriginalsUnproven`` when only originals are left that may belong to another upload.
        """

    def text_deleted(self, uid: str, conversation_ids: list[str]) -> bool:
        """The owner deleted every one of these conversations, and none of them went into another by a merge."""
        ...

    def settle_siblings(self, uid: str, stopped: tuple[str, ...], published: tuple[str, ...]) -> None:
        """Leave a terminal marker for each stopped unit, then let the published ones close the upload."""

    def erase_hold(self, uid: str, hold_id: str) -> None:
        """Erase one fenced legacy cap hold's objects and row; a no-op when absent. Raises on failure."""


def is_owner_cancelled(job: dict) -> bool:
    """The fence wrote this unit; the eraser re-proves it before deleting anything."""
    return job.get('state') == FENCED_STATE and job.get('owner_cancelled_at') is not None


def _handle_shape_ok(job_id: str) -> bool:
    return job_id.startswith(JOB_PREFIX) and len(job_id) <= 128 and '/' not in job_id


def conversation_ids(result: Any) -> tuple[str, ...]:
    result = result if isinstance(result, dict) else {}
    ids: list[str] = []
    for value in (*(result.get('new_memories') or []), *(result.get('updated_memories') or [])):
        if isinstance(value, str) and value not in ids:
            ids.append(value)
    return tuple(ids)


def _processed(ledger: dict) -> bool:
    return ledger.get('status') == 'completed' and is_valid_completed_sync_content_result(ledger.get('result'))


def _idle(job: dict) -> bool:
    """No worker, recovery or operator action is running or prepared for the unit."""
    if job.get('token') and job.get('state') not in _KEEPS_TOKEN and not sync_owner_cancel.stopped_by_operator(job):
        return False
    if job.get('state') in _RECOVERABLE and job.get('recovery_state') in _RUNNING_RECOVERY:
        return False
    return not any(
        isinstance(job.get(key), dict) and job[key].get('state') not in {'completed', 'failed_held'}
        for key in _OPERATOR_INTENTS
    )


def _detached(job: dict) -> bool:
    if job.get('state') not in CANCELLABLE_STATES or not _idle(job):
        return False
    return not (job.get('state') == 'quarantine_parked' and job.get('result'))  # its transcript may still be assigned


def _receipts(entry: dict) -> list[dict]:
    parts = entry.get('projection_parts')
    return list(parts.values()) if parts else [entry.get('projection') or {}]


def output_ids(entry: dict) -> tuple[str, ...]:
    """Conversations that already hold text of this unit."""
    outputs = (out for receipt in _receipts(entry) for out in receipt.get('size_rollover_outputs') or [receipt])
    return tuple(dict.fromkeys(out['conversation_id'] for out in outputs if out.get('conversation_id')))


def _erasable(tx, job: dict, entry: dict) -> bool:
    """The unit has no text in a conversation and nothing can be working on it right now."""
    if is_owner_cancelled(job):
        return True
    if entry.get('projection_state') in _SETTLED_PROJECTION:
        return _idle(job)
    if job.get('source_alias'):
        return False  # It waits for the result of an identical file, which is where its text would be.
    if job.get('state') in _WAITING_IN_ORDER:
        return job.get('merge_pending') is True and _idle(job) and not entry
    return _detached(job) and not _parked_protected(tx, job)


def _live_conversations(tx, uid: str, ids: tuple[str, ...]) -> tuple[str, ...]:
    """The conversations to offer for deletion: follow merges, leave out deleted ones."""
    live: list[str] = []
    for conversation_id in ids:
        target: str | None = conversation_id
        for _ in range(MERGE_HOPS):
            row = tx.get('conversations', f'{uid}/{target}')
            if not row.get('sync_merged_into'):
                target = None if not row or row.get('deleted') else target
                break
            target = row['sync_merged_into']
        if target is not None and target not in live:
            live.append(target)
    return tuple(live)


def _final_answer(tx, uid: str, intake: dict) -> CancelResult:
    """What every request after a finished erasure is told."""
    ids = intake.get('owner_cancel_conversation_ids')
    if ids is None:
        return CancelResult(Outcome.CANCELLED, erasure='complete')
    return CancelResult(Outcome.ALREADY_PROCESSED, _live_conversations(tx, uid, tuple(ids)))


def _reupload_is_recognised(tx, segment_id: str, job: dict, entry: dict, time_left: timedelta) -> bool:
    """The same file sent again within ``time_left`` joins this unit's text instead of adding it a second time."""
    whole = not any(receipt.get('disposition') not in (None, 'source_alias') for receipt in _receipts(entry))
    key = job.get('source_reuse_key')
    if not (key and whole and source_reuse_enabled()):
        return False
    # The row that recognises the file has its own end date, counted from the day the text was written.
    owner = tx.get(SOURCE_REUSE_TABLE, source_receipt_id(key))
    ends = owner.get('expires_at')
    if not isinstance(ends, datetime) or ends <= datetime.now(timezone.utc) + time_left:
        return False
    return owner.get('segment_id') in (segment_id, (job.get('source_alias') or {}).get('segment_id'))


def _span(job: dict) -> tuple[float, float] | None:
    """Start and end of a unit's audio on the clock of its file names; None when that is not known."""
    start, seconds = job.get('capture_at'), job.get('duration_seconds')
    if job.get('capture_time_trust') == 'untrusted' or job.get('capture_clock_reset') or start is None or not seconds:
        return None
    return float(start), float(start + seconds)


def _file_starts(paths: tuple[str, ...]) -> list[tuple[float, str]] | None:
    try:
        # raw-sync|raw-mobile-batch/<uid>/<original file name>/<digest>.bin
        return [(float(get_timestamp_from_path(path.split('/')[2])), path) for path in paths]
    except (IndexError, TypeError, ValueError):
        return None


def _whole_upload_refused(tx, segments: tuple[str, ...], ledger: dict) -> CancelResult | None:
    """The answer when an upload that may only go as a whole cannot go now; None when all of it can."""
    if ledger.get('status') == BATCH_PARTIAL_STATUS and is_valid_partial_sync_content_result(ledger.get('result')):
        return CancelResult(Outcome.ALREADY_PROCESSED, conversation_ids(ledger.get('result')))
    jobs = [job for segment_id in segments if (job := tx.get('jobs', segment_id))]
    for job in jobs:
        if job.get('source_alias') or job.get('source_alias_fallback'):
            return CancelResult(Outcome.NOT_CANCELLABLE)
        if not _detached(job) or sync_owner_cancel.stopped_by_operator(job) or _parked_protected(tx, job):
            return CancelResult(Outcome.IN_PROGRESS)
    return None


def _archives_to_keep(
    paths: tuple[str, ...], spans: dict[str, tuple[float, float]], published: Iterable[str]
) -> tuple[str, ...] | None:
    """The originals that a published unit came from, or may have come from.

    The decoder joins neighbouring files into one unit and cuts long audio into several. A file whose own unit
    starts with it belongs to that unit. Any other file belongs to the unit it starts in, and a unit that does
    not start with a file may continue any earlier one. ``spans`` holds every unit of the upload whose clock is
    known. None when a published unit is not among them or matches no file: nothing may be erased then.
    """
    files = _file_starts(paths)
    if files is None:
        return None
    files_at, units_at = Counter(at for at, _ in files), Counter(start for start, _ in spans.values())

    def starts_own_unit(at: float) -> bool:
        # File names have whole seconds, so a unit may end up to a second after the next file starts.
        return units_at[at] == files_at[at] and not any(start < at and at + 1 < end for start, end in spans.values())

    keep: set[str] = set()
    for segment_id in published:
        if segment_id not in spans:
            return None
        start, end = spans[segment_id]
        own = starts_own_unit(start)
        first = {path for at, path in files if at == start or (at < start and not own)}
        if not first:
            return None
        keep |= first | {path for at, path in files if start < at < end and not starts_own_unit(at)}
    return tuple(path for path in paths if path in keep)


def _parked_protected(tx, job: dict) -> bool:
    """A stored transcript row or an unsettled recovery intent protects a parked unit (as in held_requeue_eligible)."""
    if job.get('state') != 'quarantine_parked':
        return False
    recovery = job.get('recovery')
    # Any truthy recovery without a settled_at counts as unsettled, a malformed non-dict one included.
    unsettled = bool(recovery) and not (isinstance(recovery, dict) and recovery.get('settled_at'))
    return bool(tx.get('results', job['segment_id']) or unsettled)


def _unlink(tx, job: dict, removed: dict[str, str | None]) -> None:
    """Remove ``job`` from its owner's FIFO so no pull can lease it.

    Only the queue head and a ready predecessor reach a unit; stale ``next``
    links on leased or completed rows are never followed. ``removed`` maps each
    unit already unlinked in this transaction to its own predecessor, because
    the predecessor query reads committed state, not this transaction's writes.
    """
    segment_id = job['segment_id']
    key, priority = job['owner_key'], int(job['priority'])
    queue_key = f'{priority}_{key}'
    queue = tx.get('queues', queue_key)
    if not queue:
        removed[segment_id] = None
        return
    predecessor_id = None
    if queue.get('head') != segment_id:
        found = tx.ready_predecessor(key, priority, segment_id)
        predecessor_id = found['segment_id'] if found else None
        while predecessor_id in removed:
            predecessor_id = removed[predecessor_id]
        if predecessor_id is not None:
            predecessor = tx.get('jobs', predecessor_id)
            if predecessor.get('next') != segment_id:
                predecessor_id = None
    removed[segment_id] = predecessor_id
    following = tx.get('jobs', segment_id).get('next', '')
    if queue.get('head') == segment_id:
        queue['head'] = following
    elif predecessor_id is not None:
        predecessor = tx.get('jobs', predecessor_id)
        predecessor['next'] = following
        tx.put('jobs', predecessor_id, predecessor)
    else:
        return  # Not reachable from the FIFO: nothing can lease it.
    if queue.get('tail') == segment_id:
        queue['tail'] = predecessor_id or ''
    if not queue.get('head'):
        queue.update(head='', tail='', deficit=0.0, continuing=False)
    tx.put('queues', queue_key, queue)


def _without_end_date(tx, table: str, key: str) -> None:
    row = tx.get(table, key)
    if row and row.pop('expires_at', None) is not None:
        tx.put(table, key, row)


def _fence(tx, uid: str, job_id: str, now: float, erase: bool = True) -> _Fenced:
    intake = tx.get('intakes', job_id)
    if not intake or intake.get('owner_id') != uid:
        return _Fenced(CancelResult(Outcome.NOT_FOUND))
    segments = tuple(intake.get('segment_ids') or ())
    requested = intake.get('owner_cancelled_at') is not None
    if intake.get('owner_cancel_erased_at') is not None:
        return _Fenced(_final_answer(tx, uid, intake))
    content_id = intake.get('content_id')
    if intake.get('coalesce_group') or not isinstance(content_id, str) or not content_id:
        return _Fenced(CancelResult(Outcome.NOT_CANCELLABLE))
    ledger_key = f'{uid}/{content_id}'
    ledger = tx.get('content', ledger_key)
    own_ledger = ledger.get('job_id') in (None, '', job_id)
    if not requested:
        if _processed(ledger):
            return _Fenced(CancelResult(Outcome.ALREADY_PROCESSED, conversation_ids(ledger.get('result'))))
        if not own_ledger:
            return _Fenced(CancelResult(Outcome.NOT_CANCELLABLE))  # another upload owns this content
    fence: list[dict] = []
    published: dict[str, tuple[dict, dict]] = {}
    running: list[dict] = []
    partly: dict[str, list[str]] = {}  # running units with some text in a conversation, which may be deleted meanwhile
    spans: dict[str, tuple[float, float]] = {}
    textless: set[str] = set()
    assigned = False
    waited = False
    later: set[str] = set()
    known = intake.get(PUBLISHED_FIELD) or {}
    # A deleted conversation takes its units off the intake. The ledger still names them, and later ``known``.
    admitted = () if requested else (ledger.get('batch_pipeline') or {}).get('segment_ids') or ()
    for segment_id in dict.fromkeys((*segments, *known, *admitted)):
        job, entry = tx.get('jobs', segment_id), tx.get('results', segment_id)
        if job and job.get('owner_id') != uid:
            return _Fenced(CancelResult(Outcome.NOT_CANCELLABLE))
        if (job.get('projection_binding') or {}).get('job_id') not in (None, job_id):
            # A unit's id comes from its file. The same file came again, and this row belongs to that later upload.
            if not requested:
                return _Fenced(CancelResult(Outcome.NOT_CANCELLABLE))
            later.add(segment_id)
            job, entry = {}, {}
        if span := _span(job):
            spans[segment_id] = span
        waited = waited or job.get('allowance_held_at') is not None
        # Its conversation went. The purge took it already, or a follow-up met the deletion before the purge did.
        state = entry.get('projection_state')
        if job:
            deleted = any(receipt.get('disposition') == 'output_deleted' for receipt in _receipts(entry))
            gone = deleted and state in _SETTLED_PROJECTION and _idle(job)
        else:
            gone = segment_id not in segments or state == 'erased'
        earlier = not requested or segment_id in known  # not a unit that this request erased itself
        if gone and earlier and not output_ids(entry) and not known.get(segment_id):
            published[segment_id] = (job, entry)  # Nothing says which conversation it was, deleted or merged.
            continue
        if segment_id in known and not output_ids(entry):
            published[segment_id] = (job, entry)  # Its rows are gone, or its conversation was deleted.
            continue
        if not (requested or job or entry):
            published[segment_id] = (job, entry)  # Its rows reached their end date: nothing says where its text is.
            continue
        if entry.get('projection_state') == 'erased' or not (job or output_ids(entry)):
            continue
        if output_ids(entry) and entry.get('projection_state') != 'pending':
            published[segment_id] = (job, entry)
        elif _erasable(tx, job, entry):
            fence.append(job)
            if job.get('state') == 'committed' and entry.get('projection_state') != 'quarantine_held':
                textless.add(segment_id)
        else:
            running.append(job)
            if output_ids(entry):
                partly[segment_id] = list(output_ids(entry))
            # Some of its text is there already, or where an identical file's text is, or nothing says where.
            unknown = job.get('state') == 'committed' and not entry
            assigned = assigned or unknown or bool(output_ids(entry) or job.get('source_alias'))
    paths = tuple(intake.get('raw_capture_paths') or ())
    texts = {sid: list(output_ids(entry) or known.get(sid) or ()) for sid, (_, entry) in published.items()} | partly
    several = intake.get('total_files', 0) > 1 or len(paths) > 1
    # A unit's row went, with its conversation or by its end date: nothing says whether that unit had waited.
    unseen = not requested and any(not job for job, _ in published.values())
    if waited and not requested:
        # Perhaps nobody deleted anything: the app asks like this by itself once the phone has the text. So nothing
        # goes that did not go before part of an upload could be erased: the whole upload, or none of it.
        refused = _whole_upload_refused(tx, segments, ledger)
        outside = any(job['segment_id'] not in segments for job in (*fence, *running))
        if refused or published or outside or not erase:
            return _Fenced(refused or CancelResult(Outcome.IN_PROGRESS), left_alone=True)
    elif unseen and (refused := _whole_upload_refused(tx, segments, ledger)):
        return _Fenced(refused, left_alone=True)
    elif several and not requested:
        # The request does not say which recording was deleted, so this stops all that wait. Each one but the
        # deleted one must be able to come back from the phone. Otherwise leave them alone; the phone asks again.
        placed = _archives_to_keep(paths, spans, published) is not None
        returns = not published or (placed and _can_return(tx, uid, texts, _STOP_TIME))
        if running or not returns or not erase:
            return _Fenced(CancelResult(Outcome.IN_PROGRESS), left_alone=True)
    if not erase:
        # A unit that was settled without text has none to stop; only an erasure would touch it.
        fence = [job for job in fence if job['segment_id'] not in textless]
    shared = bool(running or published)
    # After ``cancelled`` the phone sends the upload's other recordings again, and the same file gets the
    # same original: erase before that answer. The list of originals does not prove how many there are.
    settle_first = bool(published) or assigned or (several and intake.get(UNPROVEN_FIELD) is not True)
    removed: dict[str, str | None] = {}
    holds: dict[str, int] = {}
    for job in fence:
        # Nothing the open request still needs may end by an old date: completion may have set one since.
        _without_end_date(tx, 'results', job['segment_id'])
        if is_owner_cancelled(job):
            _without_end_date(tx, 'jobs', job['segment_id'])
            continue
        if job['state'] == ALLOWANCE_HELD:
            holds[job['owner_key']] = holds.get(job['owner_key'], 0) + 1
        _unlink(tx, job, removed)
        fenced = tx.get('jobs', job['segment_id'])  # may carry a sibling's relink
        fenced.pop('expires_at', None)
        fenced.update(
            state=FENCED_STATE,
            token='',
            lease_until=0.0,
            merge_pending=False,
            next='',
            privacy_blocked_at=now,
            privacy_blocked_reason=BatchPrivacyReason.OWNER_CANCELLED.value,
            owner_cancelled_at=now,
            owner_cancelled_from=job['state'],
        )
        tx.put('jobs', job['segment_id'], fenced)
    for key, count in holds.items():
        hold = tx.get(ALLOWANCE_OWNERS, key)
        if hold:
            hold['held_count'] = max(0, hold.get('held_count', 0) - count)
            hold['active'] = hold['held_count'] > 0
            tx.put(ALLOWANCE_OWNERS, key, hold)
    before = dict(intake)
    intake.pop('expires_at', None)
    if not requested:
        intake.update({'owner_cancelled_at': now, WAITED_FIELD: waited or unseen})
        if paths:  # Erasure removes the rows that say where each unit was; a later call still needs it.
            intake['owner_cancel_spans'] = {segment_id: list(span) for segment_id, span in spans.items()}
    marks = {'owner_cancel_shared': settle_first, PUBLISHED_FIELD: texts}
    for name, value in marks.items():
        intake.pop(name, None)
        if value:
            intake[name] = value
    if intake != before:
        tx.put('intakes', job_id, intake)
    status = ledger.get('status') if shared else LEDGER_STATUS
    stale = not requested or ledger.get('status') != status or ledger.get('expires_at') is not None
    if ledger and own_ledger and stale:  # The same content may have come again under another upload.
        # A status of ``owner_cancelled`` would also stop the follow-ups of text already in a
        # conversation, and would hold a running unit at the head of the owner's order.
        ledger.pop('expires_at', None)
        updated = datetime.fromtimestamp(now, timezone.utc)
        mark = {OWNER_CANCEL_REQUESTED_FIELD: intake['owner_cancelled_at']} if shared else {}
        tx.put('content', ledger_key, {**ledger, **mark, 'status': status, 'updated_at': updated})
    if settle_first:
        result = CancelResult(Outcome.IN_PROGRESS, archive_paths=paths)
    else:
        result = CancelResult(Outcome.CANCELLED, erasure='pending', archive_paths=paths)
    busy = {job['segment_id'] for job in running}
    # The Go worker has no unit rows here. Only the content row says that it is working on the same file now.
    with_go = not own_ledger and ledger.get('engine') == 'go'
    with_go = with_go and ledger.get('status') != LEDGER_STATUS and not _processed(ledger)
    recorded = {segment_id: tuple(span) for segment_id, span in (intake.get('owner_cancel_spans') or {}).items()}
    # A native recording's later units commit only past an earlier sibling whose row still says it stopped.
    waits_for_sibling = any((job.get('projection_binding') or {}).get('native_record') for job in running)
    return _Fenced(
        result,
        segments=() if waits_for_sibling else tuple(job['segment_id'] for job in fence),
        stopped=() if waits_for_sibling else tuple(s for s in segments if s not in {*published, *busy, *later}),
        published=tuple(published),
        running=bool(running),
        came_again=frozenset(later),
        originals_in_use=bool(later) or with_go,
        texts={segment_id: texts[segment_id] for segment_id in published},
        own=tuple(dict.fromkeys(cid for ids in texts.values() for cid in ids)),
        spans=recorded,
        asked_by='owner' if intake.get(WAITED_FIELD) is False else 'unknown',
    )


def _mark_unproven(tx, uid: str, job_id: str) -> CancelResult:
    """No original names the upload any more, so its other recordings may be sent again. The erasure stays open."""
    intake = tx.get('intakes', job_id)
    if not intake or intake.get('owner_id') != uid or intake.get('owner_cancelled_at') is None:
        raise RuntimeError('owner cancellation fence missing')
    intake.pop('owner_cancel_shared', None)
    tx.put('intakes', job_id, {**intake, UNPROVEN_FIELD: True})
    return CancelResult(Outcome.CANCELLED, erasure='pending')


def _published_answer(tx, intake: dict) -> tuple[tuple[str, ...], bool]:
    """The conversations that hold text of the upload, and whether a sibling recording may be sent again."""
    texts = intake.get(PUBLISHED_FIELD) or {}
    order = dict.fromkeys((*(intake.get('segment_ids') or ()), *sorted(texts)))
    ids = tuple(dict.fromkeys(cid for segment_id in order for cid in texts.get(segment_id, ())))
    siblings = intake.get('total_files', 0) > 1
    return ids, siblings and _can_return(tx, intake['owner_id'], texts, _RESEND_TIME)


def _can_return(tx, uid: str, texts: dict[str, list[str]], time_left: timedelta) -> bool:
    """The phone may send every recording of the upload again: text that is in a conversation is not added twice."""
    # The rows of a deleted conversation go later than the conversation itself, and then its words would be new again.
    if not all(_live_conversations(tx, uid, (cid,)) for ids in texts.values() for cid in ids):
        return False
    units = [(segment_id, tx.get('jobs', segment_id), tx.get('results', segment_id)) for segment_id in texts]
    return all(output_ids(unit[2]) and _reupload_is_recognised(tx, *unit, time_left) for unit in units)


def _mark_erased(tx, uid: str, job_id: str, now: float, kept: tuple[str, ...] | None = ()) -> CancelResult:
    intake = tx.get('intakes', job_id)
    if not intake or intake.get('owner_id') != uid or intake.get('owner_cancelled_at') is None:
        raise RuntimeError('owner cancellation fence missing')
    if intake.get('owner_cancel_erased_at') is not None:
        return _final_answer(tx, uid, intake)  # another request got here first
    intake.pop('owner_cancel_spans', None)
    intake.pop(UNPROVEN_FIELD, None)
    ledger_key = f"{uid}/{intake['content_id']}"
    ledger = tx.get('content', ledger_key)
    end = {'expires_at': datetime.fromtimestamp(now, timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS)}
    if intake.get('owner_cancel_shared') and intake.get(PUBLISHED_FIELD):
        ids, reupload = _published_answer(tx, intake)
        if intake.get('total_files', 0) > 1 and not reupload:
            end = {}  # A sibling that is asked to keep its file must never see this answer turn into a 404.
        if kept is not None and 'raw_capture_paths' in intake:
            # The intake is what leads from an original to its conversation: it keeps the paths that stay.
            intake['raw_capture_paths'] = list(kept)
        intake.update(owner_cancel_shared=not reupload, owner_cancel_conversation_ids=list(ids))
    else:
        intake.pop('owner_cancel_shared', None)
        intake.pop('raw_capture_paths', None)
    intake.update(owner_cancel_erased_at=now, **end)
    tx.put('intakes', job_id, intake)
    if ledger.get('job_id') == job_id and sync_owner_cancel.owner_cancelled(ledger):
        tx.put('content', ledger_key, {**ledger, **end})
    return _final_answer(tx, uid, intake)


def cancel_owner_upload(
    uid: str, job_id: str, *, store, eraser: Eraser, legacy=None, now: float | None = None, erase: bool = True
) -> CancelResult:
    """Fence then erase one owner upload. Idempotent; see the module docstring.

    ``erase=False`` only records the request and stops the units.

    A legacy (non-``bp_``) handle goes to ``utils.sync.owner_cancel_legacy`` with the
    ``legacy`` store: its audio sits in cap holds, not batch units.
    """
    if not sync_owner_cancel.enabled():
        raise CancelDisabled('owner cancellation is switched off')
    if job_id.startswith(WAL_HANDOFF_PREFIX):
        return CancelResult(Outcome.NOT_CANCELLABLE)  # live-record handoff: its conversation already exists
    if job_id.startswith(GO_PREFIX):
        return CancelResult(Outcome.IN_PROGRESS)  # not ``not_found``: the phone would drop its request
    now = time.time() if now is None else now
    if not _handle_shape_ok(job_id):
        from utils.sync import owner_cancel_legacy

        if legacy is None or not owner_cancel_legacy.is_legacy_handle(job_id):
            return CancelResult(Outcome.NOT_FOUND)
        return owner_cancel_legacy.cancel_legacy_upload(uid, job_id, store=legacy, eraser=eraser, now=now, erase=erase)
    fenced = store.run(lambda tx: _fence(tx, uid, job_id, now, erase))
    result = fenced.result
    if fenced.left_alone or not (result.outcome is Outcome.IN_PROGRESS or result.erasure == 'pending'):
        logger.info('event=sync_owner_cancel outcome=%s erasure=%s', result.outcome.value, result.erasure)
        return result
    if not erase:
        logger.info(
            'event=sync_owner_cancel outcome=%s erasure=kept units=%d', result.outcome.value, len(fenced.stopped)
        )
        return result
    try:
        for segment_id in fenced.segments:
            eraser.erase_unit(uid, segment_id)
        if fenced.shared:
            own = tuple(segment_id for segment_id in fenced.published if segment_id not in fenced.came_again)
            eraser.settle_siblings(uid, fenced.stopped, () if fenced.running else own)
        if not (fenced.running or fenced.originals_in_use):
            with_text = [sid for sid, ids in fenced.texts.items() if ids and not eraser.text_deleted(uid, ids)]
            paths = result.archive_paths
            kept: tuple[str, ...] | None = ()
            if with_text:
                kept = paths if len(paths) < 2 else _archives_to_keep(paths, fenced.spans, with_text)
            if kept is None:
                # The next request finds the same, so nothing is called finished.
                logger.info('event=sync_owner_cancel outcome=%s erasure=originals_unplaced', result.outcome.value)
                return result
            # Without recorded paths nothing says which originals the published units came from.
            if paths or not with_text:
                # A unit without a known conversation may have been merged. Then its original is filed under a living one.
                unknown = not all(fenced.texts.values())
                try:
                    eraser.erase_archives(uid, job_id, paths, kept, fenced.own)
                    kept = paths if unknown else kept
                except OriginalsUnproven:
                    if not fenced.published:
                        result = store.run(lambda tx: _mark_unproven(tx, uid, job_id))
                        raise
            result = store.run(lambda tx: _mark_erased(tx, uid, job_id, now, kept))
    except Exception as error:  # The fence holds; the owner's next call resumes erasure.
        logger.warning(
            'event=sync_owner_cancel outcome=%s erasure=pending exception_type=%s',
            result.outcome.value,
            type(error).__name__,
        )
        return result
    logger.info(
        'event=sync_owner_cancel outcome=%s erasure=%s asked_by=%s units=%d published=%d',
        result.outcome.value,
        'pending' if fenced.running or fenced.originals_in_use else 'complete',
        fenced.asked_by,
        len(fenced.segments),
        len(fenced.published),
    )
    return result


def cancelled_status(tx, intake: dict, job_id: str) -> dict:
    """Poll/upload answer for a cancelled upload.

    ``failed`` returns custody to any sibling recording that shared the upload
    and was not deleted: it re-uploads on its own, never marked synced. The
    cancelled recording itself has no local copy left to re-upload.

    While part of the upload is running or already in a conversation the answer is the held
    ``processing`` instead: the phone keeps the sibling's file and does not send it again, so
    text that is already in a conversation is not added twice. It becomes ``failed`` once the
    rest is erased, if a repeat upload of every published file is recognised. That is asked at every
    poll: the rows that recognise it go with their conversation, or by their own end date.
    """
    total = len(intake.get('segment_ids') or ())
    held = bool(intake.get('owner_cancel_shared')) or (
        bool(intake.get(PUBLISHED_FIELD)) and not _published_answer(tx, intake)[1]
    )
    return {
        'job_id': job_id,
        'status': 'processing' if held else 'failed',
        'lane': intake.get('lane', 'fresh'),
        'total_files': intake.get('total_files', 0),
        'total_segments': total,
        'processed_segments': 0,
        'successful_segments': 0,
        'failed_segments': 0 if held else total,
        'errors': [],
        'result': None,
        'reason_code': HELD_REASON_CODE if held else REASON_CODE,
        'poll_after_ms': 300000 if held else 0,
    }
