"""Give back the minutes an upload cost its owner only because its source was kept (SCA-9980).

Before ``allowance_waived`` existed, an upload the keep-source setting let through was charged when it
finished, often weeks after it was recorded. ``find_charges`` finds those charges and ``check_charge`` proves
each one against the usage documents; both only read. ``give_back`` undoes one charge in one transaction
together with a receipt on its content ledger, so a second run finds nothing left to return.

A charge that cannot be proven exactly is left alone and counted, never estimated.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database.batch_pipeline_backfill_usage import publish
from database.batch_pipeline_projection import ProjectionStore
from database.batch_pipeline_projection_protocol import ProjectionBlocked, normalized_binding
from database.batch_pipeline_projection_usage import ALLOWANCE_WAIVED
from database.monthly_usage_totals import month_ref, queue_increment
from database.sync_ledger import sync_content_ledger_ref
from utils.batch_pipeline.contracts import text_written_at

RETURNED_SECONDS = 'allowance_returned_seconds'
RETURNED_AT = 'allowance_returned_at'
# An ordinary upload is charged minutes after its text is saved. A longer wait means it was stuck.
ORDINARY_SECONDS = 3600
COUNTERS = ('transcription_seconds', 'speech_seconds')
# Only times, states and counts: no text and no audio address is ever read.
_LEDGER_FIELDS = [
    'status',
    'usage_committed_at',
    'allowance_billed_seconds',
    'batch_pipeline.segment_ids',
    ALLOWANCE_WAIVED,
    RETURNED_AT,
]
_RESULT_FIELDS = [
    'projection_state',
    'backlog_release',
    'projection.state',
    'projection.disposition',
    'projection.speech_seconds',
    'projection.persisted_at',
    'projection.conversation_id',
]
_BATCH = 300


@dataclass(frozen=True)
class Charge:
    ledger_ref: Any
    committed_at: datetime
    hours: dict[str, int]  # hourly usage document -> whole seconds charged there

    @property
    def seconds(self) -> int:
        return sum(self.hours.values())


def _read(client: Any, refs: list[Any], fields: list[str]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for start in range(0, len(refs), _BATCH):
        for snapshot in client.get_all(refs[start : start + _BATCH], field_paths=fields):
            if snapshot.exists:
                found[snapshot.id] = snapshot.to_dict() or {}
    return found


def _owed(row: dict, entries: list[dict], marked: set[str], since: datetime) -> str | None:
    """Why this row is owed nothing (a count label), '' when it is owed, None when the setting never touched it."""
    if not any((entry.get('projection') or {}).get('conversation_id') in marked for entry in entries):
        return None
    if row.get(RETURNED_AT) is not None:
        return 'already_returned'
    written = [stamp for stamp in map(text_written_at, entries) if stamp is not None]
    if not written:
        return 'unproven'
    waited = row['usage_committed_at'].timestamp() - max(written)
    if max(written) >= since.timestamp() and waited <= ORDINARY_SECONDS:
        return 'ordinary'
    if row.get('allowance_billed_seconds') == 0:
        return 'charged_nothing'
    return ''


def find_charges(store: ProjectionStore, uid: str, since: datetime) -> tuple[list[Charge], Counter]:
    """The owner's charges since the setting went live that only a kept source explains. Reads only."""
    client = store.client
    user = client.collection('users').document(uid)
    # The stage decides the collection's name, so take it from the ledger's own address.
    ledger = sync_content_ledger_ref(client, uid, 'any').parent
    query = ledger.where(filter=FieldFilter('usage_committed_at', '>=', since))
    ledgers = {row.id: row.to_dict() or {} for row in query.select(_LEDGER_FIELDS).stream()}
    pieces = {key: (row.get('batch_pipeline') or {}).get('segment_ids') or [] for key, row in ledgers.items()}
    segments = sorted({sid for ids in pieces.values() for sid in ids})
    results = _read(client, [store.ref('results', sid) for sid in segments], _RESULT_FIELDS)
    targets = {(entry.get('projection') or {}).get('conversation_id') for entry in results.values()} - {None}
    conversations = user.collection('conversations')
    pending = _read(
        client, [conversations.document(key) for key in sorted(targets)], ['sync_bridge_pending.expires_at']
    )
    marked = {key for key, row in pending.items() if row.get('sync_bridge_pending')}
    found: list[Charge] = []
    counts: Counter = Counter()
    for key, row in ledgers.items():
        entries = {sid: results.get(sid, {}) for sid in pieces[key]}
        reason = _owed(row, list(entries.values()), marked, since)
        if reason is None:
            continue
        charge = None if reason else _charge(store, uid, key, row, entries)
        if charge is not None:
            found.append(charge)
        else:
            counts[reason or 'unproven'] += 1
    return found, counts


def _charge(store: ProjectionStore, uid: str, key: str, row: dict, entries: dict[str, dict]) -> Charge | None:
    """The hours this charge went to, by the accounting that charged it; None unless it adds up to the second."""
    billed, committed_at = row.get('allowance_billed_seconds'), row['usage_committed_at']
    if row.get('status') != 'completed' or type(billed) is not int or billed <= 0 or not all(entries.values()):
        return None
    job = store.ref('jobs', next(iter(entries))).get(field_paths=['projection_binding']).to_dict() or {}
    if not job.get('projection_binding'):
        return None
    binding = normalized_binding(job['projection_binding'])
    ledger_ref = sync_content_ledger_ref(store.client, uid, binding.content_id)
    if binding.owner_id != uid or ledger_ref.id != key or set(binding.segment_ids) != set(entries):
        return None
    try:
        accounting = store.prepare_accounting(binding, committed_at.timestamp(), result_entries=entries)
    except ProjectionBlocked:
        return None
    hours = (accounting or {}).get('charged_hours') or {}
    return Charge(ledger_ref, committed_at, hours) if sum(hours.values()) == billed else None


def _covers(counts: Any, seconds: int) -> bool:
    return isinstance(counts, dict) and all(
        type(counts.get(name)) in (int, float) and counts[name] >= seconds for name in COUNTERS
    )


def _plans(client: Any, uid: str, charge: Charge, transaction: Any = None) -> dict[str, str] | None:
    """The plan bucket of each hour, or None when a counter could not give the seconds back without going below zero."""
    user = client.collection('users').document(uid)
    plans: dict[str, str] = {}
    for hour, seconds in charge.hours.items():
        day = datetime.strptime(hour, '%Y-%m-%d-%H')
        row = user.collection('hourly_usage').document(hour)
        usage = row.get(field_paths=[*COUNTERS, 'plan_usage'], transaction=transaction).to_dict() or {}
        holders = [plan for plan, counts in (usage.get('plan_usage') or {}).items() if _covers(counts, seconds)]
        if not _covers(usage, seconds) or len(holders) != 1:
            return None
        month = month_ref(user, day).get(transaction=transaction).to_dict() or {}
        # A total that is not ready is rebuilt from the hourly rows before anything reads it.
        if month.get('ready') is True and not (
            _covers(month.get('totals'), seconds) and _covers((month.get('days') or {}).get(f'{day.day:02d}'), seconds)
        ):
            return None
        plans[hour] = holders[0]
    return plans


def check_charge(client: Any, uid: str, charge: Charge) -> bool:
    """Whether ``give_back`` would return this charge now. Reads only."""
    return _plans(client, uid, charge) is not None


def give_back(client: Any, uid: str, charge: Charge) -> bool:
    """Undo one charge once. False when it changed since it was found or no longer adds up; nothing is written then."""
    user = client.collection('users').document(uid)

    def write(transaction: Any) -> bool:
        row = charge.ledger_ref.get(field_paths=_LEDGER_FIELDS, transaction=transaction).to_dict() or {}
        if (
            row.get(RETURNED_AT) is not None
            or row.get('status') != 'completed'
            or row.get('usage_committed_at') != charge.committed_at
            or row.get('allowance_billed_seconds') != charge.seconds
        ):
            return False
        plans = _plans(client, uid, charge, transaction)
        if plans is None:
            return False
        now = datetime.now(timezone.utc)
        for hour, seconds in charge.hours.items():
            less: dict[str, Any] = {name: firestore.Increment(-seconds) for name in COUNTERS}
            update = {**less, 'plan_usage': {plans[hour]: less}, 'last_updated': now}
            transaction.set(user.collection('hourly_usage').document(hour), update, merge=True)
            queue_increment(transaction, user, datetime.strptime(hour, '%Y-%m-%d-%H'), less)
        # The charge itself stays on record. The waiver keeps a later correction from charging it again.
        transaction.update(
            charge.ledger_ref, {RETURNED_SECONDS: charge.seconds, RETURNED_AT: now, ALLOWANCE_WAIVED: True}
        )
        return True

    return publish(client, uid, write)
