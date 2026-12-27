"""Funded-capacity reservations for cap-held audio handed to batch (lane 6; Subscription ruling 10-19).

Legacy recovery debits the ladder budget synchronously when it transcribes a held piece. A hold handed to
batch admission is debited only when projection commits its usage, so the backlog worker would otherwise
check the next candidate against stale capacity. Each hand-off therefore reserves the hold's units (the
worker's own ``_candidate`` units) until the batch outcome is known:

- projected: projection committed ``transcription_seconds`` atomically with the content ledger, so the
  reservation is dropped. The usage is already visible before the reservation goes, so the two briefly
  both count (conservative, never over-admits); there is never a moment where neither counts;
- failed (every unit terminally quarantined) or abandoned (no intake): released, nothing was debited;
- still pending after ``STALE_SECONDS``: kept and still counted (slow is not lost; a lost job reads as
  abandoned), marked stale once with an error log and ``outcome=stale`` so it is alerted on.

Only reservations made in the current funded period reduce capacity: a previous month's reservation never
shrinks the new month. One document per owner holds a small map; the backlog job lease serializes its
writers, and every write is a read-modify-write transaction.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import math
import time
from typing import Any, Callable, NamedTuple

from google.cloud import firestore
from prometheus_client import Counter

from database._client import get_data_plane_firestore_client as get_firestore_client
from database.batch_pipeline_projection_usage import usage_stamp
from database.batch_pipeline_store import FirestoreStore
from database.legal_holds import external_write_fence
from database import batch_pipeline_backfill_usage as backfill_usage, llm_usage, monthly_usage_totals
from utils.batch_pipeline import speech_steps
from utils.batch_pipeline.cap_hold_admission import held_content_id
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.sync.cap_hold import RETAINED_NEXT_ATTEMPT_AT
from utils.sync.stage import current_stage
from utils.sync.cap_source_cut import source_cut

COLLECTION = 'stt_cap_hold_reservations'
DOCUMENT = 'current'
STALE_SECONDS = 6 * 3600  # alert threshold only; a pending reservation is never released by age
PRUNE_SECONDS = 7 * 24 * 3600  # other-period entries no longer count; drop them after a week
# A bound, not a quota. One sweep admits up to 100 turns x 10 items for a single owner before any batch
# outcome can settle, so a page-sized bound refused legitimate hand-offs: production owners sat at 201-205
# live holds (censored at the old 200) and their held audio stopped advancing. 1000 matches that burst
# ceiling, and the ledger document stays ~150 KB, far under Firestore's 1 MiB limit. The settle pass in
# reserve() keeps terminal entries out, so this bounds live work only.
MAX_OPEN = 1000
OUTCOMES = ('projected', 'failed', 'abandoned', 'pruned', 'stale')

logger = logging.getLogger(__name__)
CAP_HOLD_RESERVATIONS_RELEASED = Counter(
    'omi_cap_hold_reservations_released_total',
    'Cap-hold funded-capacity reservation events by outcome: projected/failed/abandoned/pruned release one; '
    'stale marks one still pending past STALE_SECONDS (kept and counted; should stay at zero).',
    ['outcome'],
)


def _bounded_outcome(outcome: str) -> str:
    """Label value for CAP_HOLD_RESERVATIONS_RELEASED: a member of OUTCOMES, else 'unknown'."""
    return outcome if outcome in OUTCOMES else 'unknown'


StatusReader = Callable[[str, str], str]  # (uid, batch_job_id) -> 'projected' | 'failed' | 'abandoned' | 'pending'


def _ref(uid: str, client: Any) -> Any:
    return client.collection('users').document(uid).collection(COLLECTION).document(DOCUMENT)


def _entries(data: Any) -> dict[str, dict[str, Any]]:
    entries = (data or {}).get('entries') if isinstance(data, dict) else None
    return dict(entries) if isinstance(entries, dict) else {}


def _valid_units(units: object) -> float:
    if isinstance(units, bool) or not isinstance(units, (int, float)) or not math.isfinite(units) or units < 0:
        raise ValueError('reservation units must be a finite non-negative number')
    return float(units)


class ReservationBoundExceeded(ValueError):
    """A ledger is full of live reservations: the hand-off is deferred, not failed.

    ``live`` is the entry count after the settle pass and ``settled`` is how many terminal entries that
    pass released. ``settled == 0`` means every entry is genuinely live (backpressure); ``settled > 0``
    means terminal entries were released and the ledger is still full, which is the deadlock signature.
    """

    def __init__(self, live: int, settled: int) -> None:
        super().__init__('cap-hold reservation bound exceeded')
        self.live = live
        self.settled = settled


class _Ledger(NamedTuple):
    units: float
    settled: int
    live: int


def reserve(
    uid: str,
    hold_id: str,
    *,
    units: float,
    period: str,
    batch_job_id: str,
    now: float | None = None,
    firestore_client: Any = None,
) -> None:
    """Idempotent per hold: a retried hand-off keeps the first reservation (and its age clock)."""
    units = _valid_units(units)
    client = firestore_client or get_firestore_client()
    ref = _ref(uid, client)
    stamp = time.time() if now is None else now

    @firestore.transactional
    def commit(transaction: Any) -> bool:
        snapshot = ref.get(transaction=transaction)
        entries = _entries(snapshot.to_dict() if snapshot.exists else None)
        if hold_id in entries:
            return True
        if len(entries) >= MAX_OPEN:
            return False
        entries[hold_id] = {'units': units, 'period': period, 'batch_job_id': batch_job_id, 'reserved_at': stamp}
        transaction.set(ref, {'entries': entries})
        return True

    def try_reserve() -> bool:
        with external_write_fence(uid, firestore_client=client):
            return commit(client.transaction())

    if not try_reserve():
        # Older sweeps could erase a projected hold without releasing its reservation.
        # Settle those entries outside the reservation transaction, then recheck the bound.
        ledger = _open_ledger(uid, period, status_reader=batch_status, now=stamp, firestore_client=client)
        if not try_reserve():
            logger.warning(
                'event=cap_hold_reservation outcome=bound_exceeded live=%d settled=%d max_open=%d',
                ledger.live,
                ledger.settled,
                MAX_OPEN,
            )
            raise ReservationBoundExceeded(live=ledger.live, settled=ledger.settled)


def release_failed(uid: str, hold_id: str, batch_job_id: str) -> None:
    """All manifest chunks failed. Free capacity while retaining the original audio."""
    _settle(uid, {hold_id: (batch_job_id, 'failed')}, {}, time.time(), get_firestore_client())


def release_projected(uid: str, hold_id: str, batch_job_id: str) -> None:
    """Release the matching reservation after the hand-off's projection has been verified."""
    _settle(uid, {hold_id: (batch_job_id, 'projected')}, {}, time.time(), get_firestore_client())


def open_units(
    uid: str,
    period: str,
    *,
    status_reader: StatusReader,
    now: float | None = None,
    firestore_client: Any = None,
) -> float:
    """Units still reserved in ``period`` after settling every reservation whose batch outcome is known.

    Only a terminal batch outcome releases a reservation. A job still pending past ``STALE_SECONDS`` is
    slow, not lost (lost jobs read as 'abandoned'), so it keeps counting; it is marked stale once, with an
    error log and ``outcome=stale``. Entries from another period stop counting immediately and are pruned
    after ``PRUNE_SECONDS``.
    """
    return _open_ledger(uid, period, status_reader=status_reader, now=now, firestore_client=firestore_client).units


def _open_ledger(
    uid: str,
    period: str,
    *,
    status_reader: StatusReader,
    now: float | None = None,
    firestore_client: Any = None,
) -> _Ledger:
    """Settle known outcomes once and report open units, entries released, and entries still live."""
    client = firestore_client or get_firestore_client()
    ref = _ref(uid, client)
    snapshot = ref.get()
    entries = _entries(snapshot.to_dict() if snapshot.exists else None)
    if not entries:
        return _Ledger(0.0, 0, 0)
    stamp = time.time() if now is None else now
    settled: dict[str, tuple[str, str]] = {}
    stale: dict[str, str] = {}
    for hold_id, entry in entries.items():
        age = stamp - float(entry.get('reserved_at') or 0)
        batch_job_id = str(entry.get('batch_job_id') or '')
        # A Go reservation settles with its funded-period debit in finish_handoff.
        # Never abandon it on a Python ledger miss or poll up to MAX_OPEN remote jobs here.
        if batch_job_id.startswith('bp_go_'):
            outcome = 'pending'
        elif entry.get('period') != period and age >= PRUNE_SECONDS:
            settled[hold_id] = (batch_job_id, 'pruned')
            continue
        else:
            outcome = status_reader(uid, batch_job_id)
        if outcome in ('projected', 'failed', 'abandoned'):
            settled[hold_id] = (batch_job_id, outcome)
        elif age >= STALE_SECONDS and not entry.get('stale_at'):
            stale[hold_id] = batch_job_id
    if settled or stale:
        _settle(uid, settled, stale, stamp, client)
    units = sum(
        float(entry.get('units') or 0)
        for hold_id, entry in entries.items()
        if hold_id not in settled and entry.get('period') == period
    )
    return _Ledger(units, len(settled), len(entries) - len(settled))


def _settle(uid: str, settled: dict[str, tuple[str, str]], stale: dict[str, str], stamp: float, client: Any) -> None:
    ref = _ref(uid, client)

    @firestore.transactional
    def commit(transaction: Any) -> list[str]:
        snapshot = ref.get(transaction=transaction)
        entries = _entries(snapshot.to_dict() if snapshot.exists else None)
        outcomes = []
        for hold_id, (batch_job_id, outcome) in settled.items():
            entry = entries.get(hold_id)
            if entry is not None and str(entry.get('batch_job_id') or '') == batch_job_id:
                del entries[hold_id]
                outcomes.append(outcome)
        for hold_id, batch_job_id in stale.items():
            entry = entries.get(hold_id)
            if entry is not None and str(entry.get('batch_job_id') or '') == batch_job_id and not entry.get('stale_at'):
                entries[hold_id] = {**entry, 'stale_at': stamp}
                outcomes.append('stale')
        if outcomes:
            transaction.set(ref, {'entries': entries})
        return outcomes

    with external_write_fence(uid, firestore_client=client):
        outcomes = commit(client.transaction())
    for outcome in outcomes:
        CAP_HOLD_RESERVATIONS_RELEASED.labels(outcome=_bounded_outcome(outcome)).inc()
        if outcome == 'stale':
            # Alertable: still reserved and still counted; the batch job has not reached a terminal state.
            logger.error('event=cap_hold_reservation outcome=stale stale_seconds=%d', STALE_SECONDS)


def batch_status(uid: str, batch_job_id: str) -> str:
    """Read-only batch outcome for a handed-off hold. Unreadable state is 'pending' (keeps the reservation)."""
    if not batch_job_id:
        return 'abandoned'
    if batch_job_id.startswith('bp_go_'):
        return 'pending'
    store = FirestoreStore(f'batch_pipeline_{current_stage()}')

    def read(tx: Any) -> str:
        intake = tx.get('intakes', batch_job_id)
        if not intake or intake.get('owner_id') != uid:
            return 'abandoned'
        ledger = tx.get('content', f"{uid}/{intake['content_id']}") or {}
        if ledger.get('usage_committed_at') is not None or ledger.get('status') == 'completed':
            return 'projected'
        jobs = [tx.get('jobs', segment) or {} for segment in intake.get('segment_ids') or []]
        if jobs and all(
            job.get('state') == 'quarantined' and job.get('recovery_state') not in {'held', 'prepared', 'running'}
            for job in jobs
        ):
            return 'failed'
        return 'pending'

    try:
        return store.run(read)
    except Exception as error:
        logger.warning('event=cap_hold_reservation outcome=status_unavailable exception_type=%s', type(error).__name__)
        return 'pending'


def private_cloud_sync_explicitly_disabled(uid: str) -> bool:
    """Only an explicit owner opt-out authorizes cleanup without a saved copy."""
    user = get_firestore_client().collection('users').document(uid)
    data = user.get(field_paths=['private_cloud_sync_enabled'], timeout=2, retry=None).to_dict() or {}
    return data.get('private_cloud_sync_enabled') is False


def settle_go(uid: str, snapshot: Any, handle: str, receipt: dict[str, Any]) -> bool:
    """Commit the funded-period debit and drop the reservation together, once per hold."""

    client = get_firestore_client()
    ref = _ref(uid, client)
    owner = client.collection('users').document(uid)
    speech = 0.0 if receipt.get('failed') is True else receipt['seconds']
    seconds = int(speech)
    plan = llm_usage.resolve_usage_plan_id(uid, firestore_client=client) if seconds else None
    now = datetime.now(timezone.utc)
    step = {'go_usage_seconds': speech, 'go_usage_at': now.timestamp()}

    retain = receipt.get('failed') is True or receipt.get('projected') is False
    retained = {'state': 'retained', 'next_attempt_at': RETAINED_NEXT_ATTEMPT_AT}

    def commit(tx: Any) -> tuple[float, float, bool] | None:
        row = snapshot.reference.get(transaction=tx).to_dict() or {}
        if row.get('state') != 'batch_admitted' or row.get('batch_job_id') != handle:
            return None
        if row.get('go_usage_job') == handle:
            if 'go_usage_seconds' in row:
                return row['go_usage_seconds'], row['go_usage_at'], row.get('go_retain_audio', False)
            # An older worker debited this handle without publishing speech.
            tx.update(snapshot.reference, {**step, 'go_retain_audio': retain})
            return speech, now.timestamp(), retain
        entries = _entries(ref.get(transaction=tx).to_dict())
        entry = entries.get(snapshot.id) or {}
        if entry.get('batch_job_id') != handle:
            return None
        if seconds:
            hour = usage_stamp(now, receipt.get('period') or entry['period'])
            updates = backfill_usage.usage_updates(hour, seconds, plan)
            tx.set(owner.collection('hourly_usage').document(hour.strftime('%Y-%m-%d-%H')), updates, merge=True)
            monthly_usage_totals.queue_increment(tx, owner, hour, updates)
        del entries[snapshot.id]
        tx.set(ref, {'entries': entries})
        update: dict[str, Any] = {'go_usage_job': handle, **step}
        if retain:
            # Keep the handoff discoverable until fair-use delivery succeeds.
            update.update({'go_retain_audio': True} if speech else retained)
        tx.update(snapshot.reference, update)
        return speech, now.timestamp(), retain

    committed = backfill_usage.publish(client, uid, commit)
    if committed is None:
        return False
    amount, at, keep_audio = committed
    if amount > 0:
        content = held_content_id(uid, snapshot.id)
        binding = ProjectionBinding(uid, handle, content, (content,))
        speech_steps.record_speech_steps(binding, 'sync_backfill', [0.0, amount], [at], time.time())
        if keep_audio:

            def finish(tx: Any) -> None:
                row = snapshot.reference.get(transaction=tx).to_dict() or {}
                if (
                    row.get('state') == 'batch_admitted'
                    and row.get('batch_job_id') == row.get('go_usage_job') == handle
                    and row.get('go_retain_audio') is True
                ):
                    tx.update(snapshot.reference, retained)

            backfill_usage.publish(client, uid, finish)
            return False  # A later receipt cannot authorize erasing a mixed hold.
    if keep_audio:
        return True  # No speech. The first transaction already marked this hold retained.

    # Park only after fair-use delivery. A crash before this point replays the same usage key.
    def park(tx: Any) -> bool:
        row = snapshot.reference.get(transaction=tx).to_dict() or {}
        if (
            row.get('state') != 'batch_admitted'
            or row.get('batch_job_id') != handle
            or row.get('go_usage_job') != handle
            or row.get('go_retain_audio')
        ):
            return False
        tx.update(
            snapshot.reference,
            {
                'state': 'awaiting_audio',
                'audio_opt_out_pending': True,
                'next_attempt_at': RETAINED_NEXT_ATTEMPT_AT,
                **cut_fields(row, receipt),
            },
        )
        return True

    parked = backfill_usage.publish(client, uid, park)
    if parked:
        # Outside the transaction so a Firestore retry cannot emit the same transition twice.
        logger.info('event=cap_hold_redrive outcome=awaiting_audio')
    return parked


def cut_fields(row: dict, receipt: dict) -> dict:
    cut = source_cut(row, receipt)
    purged = receipt.get('purged_count')
    partial = type(purged) is int and 0 < purged < receipt.get('segments', 0)
    unknown = receipt.get('cancelled') is True and purged is None
    count = purged if type(purged) is int and purged >= 0 else row.get('source_purged_count', 0)
    previous = row.get('source_purged_count', 0)
    if count < previous:
        raise ValueError('stale hold purge receipt')
    if count > previous and cut == row.get('source_cut'):
        cut = {**cut, 'complete': False, 'revision': cut['revision'] + 1}
    return {
        'source_purged_count': count,
        'source_cut': cut,
        'partial_audio_blocked': (partial or unknown) and not cut['complete'],
        'partial_audio_unsaved': partial and receipt.get('remaining_audio_saved') is not True,
    }


def refresh_cut(uid: str, snapshot: Any, handle: str, receipt: dict) -> bool:
    def refresh(tx: Any) -> bool:
        row = snapshot.reference.get(transaction=tx).to_dict() or {}
        if (
            row.get('state') != 'awaiting_audio'
            or row.get('batch_job_id') != handle
            or row.get('go_usage_job') != handle
            or row.get('go_retain_audio')
        ):
            return False
        fields = cut_fields(row, receipt)
        if fields['source_cut']['revision'] < (row.get('source_cut') or {}).get('revision', 0):
            return False
        if any(row.get(k) != v for k, v in fields.items()):
            tx.update(snapshot.reference, fields)
        return not fields['partial_audio_blocked']

    return backfill_usage.publish(get_firestore_client(), uid, refresh)


def python_release_allowed(uid: str, row: dict) -> bool:
    from database.conversation_sources import deletions_carried_out

    if private_cloud_sync_explicitly_disabled(uid):
        return True
    ids = row.get('python_conversation_ids')
    return (
        row.get('python_full_source') is True
        and not row.get('text_coverage')
        and isinstance(ids, list)
        and bool(ids)
        and all(isinstance(cid, str) and cid for cid in ids)
        and deletions_carried_out(uid, set(ids)) == set(ids)
    )


def retain_python(uid: str, snapshot: Any, handle: str, ids: tuple[str, ...]) -> bool:
    # Usage was delivered by projection. No Go audio receipt exists for this job.
    release_projected(uid, snapshot.id, handle)

    def finish(tx: Any) -> bool:
        row = snapshot.reference.get(transaction=tx).to_dict() or {}
        if row.get('state') != 'batch_admitted' or row.get('batch_job_id') != handle:
            return False
        tx.update(
            snapshot.reference,
            {
                'state': 'awaiting_python',
                'next_attempt_at': RETAINED_NEXT_ATTEMPT_AT,
                'python_projected': True,
                'python_conversation_ids': list(ids) if row.get('python_full_source') is True else [],
                'audio_opt_out_pending': True,
                'settled': True,
            },
        )
        return True

    client = get_firestore_client()
    with external_write_fence(uid, firestore_client=client):
        return firestore.transactional(finish)(client.transaction())
