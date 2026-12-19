"""Atomic monthly usage counters; hourly documents remain the reconciliation source.

Maintenance is unconditional, including while the reader lever is disabled.
Enable readers only after every hourly writer has this contract (see docs).
"""

import calendar
from contextlib import contextmanager
from datetime import datetime, timezone
import math
from typing import Any, Callable, Iterator

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.firestore_read_levers import lever_enabled
from config.monthly_usage import FIELDS as FIELDS, usage_month_epoch as usage_month_epoch
from database._client import get_firestore_client
from database.firestore_read_origin import read_origin
from database.legal_holds import DestructiveOperationInProgress, external_write_fence
from database.monthly_usage_observation import observe_monthly_usage
from utils.observability.fallback import record_fallback

SCHEMA_VERSION = 1


class UsagePublicationRootMissing(DestructiveOperationInProgress):
    """Usage must not recreate children after the account root disappears."""


class UsageBaselineNotReady(ValueError):
    """A baseline must be proved from hourly sources, never defaulted to zero."""


@contextmanager
def publication_fence(user_ref: Any, transaction: Any, *, firestore_client: Any) -> Iterator[None]:
    """Hold erasure authorities and the user root through aggregate publication."""
    with external_write_fence(user_ref.id, firestore_client=firestore_client, transaction=transaction):
        if not user_ref.get(transaction=transaction).exists:
            raise UsagePublicationRootMissing('usage publication requires an existing user')
        yield


def commit_fenced(user_ref: Any, write: Callable[[Any], None], *, firestore_client: Any) -> None:
    """Retry one bounded source/aggregate commit after fresh authority reads.

    The callback must only queue Firestore writes, so retries cannot duplicate
    external side effects. Previously unfenced writers pay three point reads.
    """

    @firestore.transactional
    def commit(transaction: Any) -> None:
        with publication_fence(user_ref, transaction, firestore_client=firestore_client):
            write(transaction)

    commit(firestore_client.transaction())


def month_ref(user_ref: Any, date: datetime) -> Any:
    return user_ref.collection('monthly_usage_totals').document(f'{date.year}-{date.month:02d}')


def queue_increment(writer: Any, user_ref: Any, date: datetime, update_doc: dict) -> None:
    """Reuse source transforms and once receipts under the caller's publication fence."""
    increments = {key: update_doc[key] for key in FIELDS if key in update_doc}
    if increments:
        writer.set(
            month_ref(user_ref, date),
            {'totals': increments, 'days': {f'{date.day:02d}': increments}},
            merge=True,
        )


def queue_invalidation(writer: Any, user_ref: Any, date: datetime) -> None:
    """Overwrite/reset/delete sources and invalidate their total in ONE commit."""
    writer.set(month_ref(user_ref, date), {'ready': False}, merge=True)


def _numeric_stats(value: Any) -> bool:
    return isinstance(value, dict) and all(
        type(value.get(key, 0)) in (int, float) and math.isfinite(value.get(key, 0)) for key in FIELDS
    )


def _ready(data: dict, epoch: str, date: datetime) -> bool:
    days = data.get('days')
    return (
        data.get('ready') is True
        and data.get('schema_version') == SCHEMA_VERSION
        and data.get('epoch') == epoch
        and _numeric_stats(data.get('totals'))
        and isinstance(days, dict)
        and all(
            day in {f'{i:02d}' for i in range(1, calendar.monthrange(date.year, date.month)[1] + 1)}
            and _numeric_stats(stats)
            for day, stats in days.items()
        )
    )


@read_origin('job:free_allowance_watch')
def read_verified_transcription_seconds(uid: str, now: datetime, *, firestore_client: Any = None) -> float:
    """Read a verified billing baseline without cohort gates, scans, or zero fallbacks.

    Observation only: missing/unready projections raise, including new accounts.
    This is not a reservation and must not authorize concurrent provider spend.
    """
    now = now.astimezone(timezone.utc)
    client = firestore_client if firestore_client is not None else get_firestore_client()
    data = month_ref(client.collection('users').document(uid), now).get(timeout=2, retry=None).to_dict()
    return verified_transcription_seconds(data, now)


def verified_transcription_seconds(data: Any, now: datetime) -> float:
    """Validate a transaction's billing snapshot without a second, racy read."""
    if data is None or isinstance(data, dict) and data.get('ready') is not True:
        raise UsageBaselineNotReady('unverified monthly usage')
    epoch = usage_month_epoch()
    if not epoch or not isinstance(data, dict):
        raise ValueError('unverified monthly usage')
    if not _ready(data, epoch, now):
        other = data.get('epoch')
        if isinstance(other, str) and other != epoch and _ready(data, other, now):
            # Ready under another service's epoch: the fenced source scan can
            # re-prove it under ours, so this is a missing baseline, not corruption.
            raise UsageBaselineNotReady('monthly usage ready under another epoch')
        raise ValueError('unverified monthly usage')
    value = data['totals'].get('transcription_seconds')
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('invalid monthly seconds')
    return float(value)


def establish_verified_month(uid: str, date: datetime, *, firestore_client: Any = None) -> None:
    """Prove a missing/new-month baseline using the existing fenced source scan.

    Only a successful complete query can prove a genuine zero. Query errors,
    malformed sources, missing roots and invalid epochs remain unavailable.
    There is no rollout/cohort gate on this accounting initialization.
    """
    epoch = usage_month_epoch()
    if not epoch:
        raise ValueError('invalid usage epoch')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    date = date.astimezone(timezone.utc)
    data, read_time = _rebuild(
        client.transaction(), client.collection('users').document(uid), date, epoch, firestore_client=client
    ) or (None, None)
    verified_transcription_seconds(data, date)
    observe_verified_month(uid, date, data, read_time, client)


def observe_verified_month(uid: str, date: datetime, data: Any, read_time: Any, firestore_client: Any) -> None:
    observe_monthly_usage('free_allowance', uid, date, None, data['totals'], firestore_client, read_time, data['epoch'])


def _month_rows(user_ref: Any, date: datetime, transaction: Any) -> Any:
    return (
        user_ref.collection('hourly_usage')
        .where(filter=FieldFilter('year', '==', date.year))
        .where(filter=FieldFilter('month', '==', date.month))
        .stream(transaction=transaction)
    )


@firestore.transactional
@read_origin('job:usage_month_total_rebuild')
def _rebuild(
    transaction: Any, user_ref: Any, date: datetime, epoch: str, *, firestore_client: Any
) -> tuple[dict, datetime | None] | None:
    """Source scan and publication share a snapshot and conflict with ALL writers."""
    # A read now materializes derived user data. Use the existing transaction
    # fence so deletion cannot inventory the subtree before this write lands.
    # Read authorities before the counter, matching fenced source writers.
    with external_write_fence(user_ref.id, firestore_client=firestore_client, transaction=transaction):
        if not user_ref.get(transaction=transaction).exists:
            return None
        ref = month_ref(user_ref, date)
        snapshot = ref.get(transaction=transaction)
        current = snapshot.to_dict() or {}
        read_time = getattr(snapshot, 'read_time', None)
        if _ready(current, epoch, date):
            return current, read_time
        totals = dict.fromkeys(FIELDS, 0)
        days: dict[str, dict] = {}
        for snap in _month_rows(user_ref, date, transaction):
            row = snap.to_dict() or {}
            # The original since query filters on the stored id, not the document
            # name or day field. Refuse anomalies rather than silently omit them.
            try:
                stamp = datetime.strptime(snap.id, '%Y-%m-%d-%H')
            except (TypeError, ValueError):
                return None
            if (
                snap.id != stamp.strftime('%Y-%m-%d-%H')
                or row.get('id') != snap.id
                or stamp.year != date.year
                or stamp.month != date.month
                or not _numeric_stats(row)
            ):
                return None
            day = days.setdefault(f'{stamp.day:02d}', dict.fromkeys(FIELDS, 0))
            for key in FIELDS:
                totals[key] += row.get(key, 0)
                day[key] += row.get(key, 0)
        data = {
            'schema_version': SCHEMA_VERSION,
            'epoch': epoch,
            'ready': True,
            'totals': totals,
            'days': days,
            'rebuilt_at': datetime.now(timezone.utc),
        }
        # Replace: a reset may have invalidated stale daily fields, and concurrent
        # increments must conflict/retry rather than merge into an old baseline.
        transaction.set(ref, data)
        return data, read_time


def _stats_since(data: dict, date: datetime, start_date: datetime | None) -> dict:
    if start_date is None or (start_date.year, start_date.month) < (date.year, date.month):
        stats = {key: data['totals'].get(key, 0) for key in FIELDS}
    else:
        stats = dict.fromkeys(FIELDS, 0)
        if (start_date.year, start_date.month) == (date.year, date.month):
            for day, values in data['days'].items():
                if int(day) >= start_date.day:
                    for key in FIELDS:
                        stats[key] += values.get(key, 0)
    return stats


def ready_candidate(uid, date, start_date, client, epoch):
    """Point read only. Never initialize a baseline from a shadow or allowance check."""
    if not epoch or epoch == 'v1' or epoch != usage_month_epoch():
        return None
    ref = month_ref(client.collection('users').document(uid), date)
    snapshot = ref.get(timeout=1, retry=None)
    data = snapshot.to_dict() or {}
    if not _ready(data, epoch, date):
        return None
    # A partial projection must never silently grant additional processing.
    for key in FIELDS:
        total = data['totals'].get(key)
        parts = [day.get(key, 0) for day in data['days'].values()]
        if total is None or total < 0 or any(value < 0 for value in parts):
            return None
        if not math.isclose(total, sum(parts), rel_tol=1e-12, abs_tol=1e-6):
            return None
    return _stats_since(data, date, start_date), getattr(snapshot, 'read_time', None)


@read_origin('job:usage_month_total_read')
def funded_month(uid, date, launch, client):
    if not lever_enabled('funded_usage_month_total', uid) or not lever_enabled('usage_month_total', uid):
        return None
    try:
        epoch = usage_month_epoch()
        result = ready_candidate(uid, date, launch, client, epoch)
        if result is not None:
            stats, read_time = result
            observe_monthly_usage('funded_total', uid, date, launch, stats, client, read_time, epoch)
            return stats
    except Exception:
        pass  # A projection failure must leave the authoritative hourly reader available.
    return None


def _observe_total(uid, date, start_date, stats, client, read_time, epoch, metadata):
    if metadata is not None and isinstance(read_time, datetime):
        metadata.update(read_time=read_time, epoch=epoch)
    observe_monthly_usage('total_uncached', uid, date, start_date, stats, client, read_time, epoch)


@read_origin('job:usage_month_total_read')
def read_monthly_totals(
    uid: str,
    date: datetime,
    *,
    firestore_client: Any = None,
    start_date: datetime | None = None,
    ready_only: bool = False,
    shadow_metadata: dict | None = None,
) -> dict | None:
    """One warm document read, including arbitrary day-cutoff and late updates.

    None requests the unchanged hourly query. Redis and reader cohort selection
    do not participate in accounting or maintenance. A speculative intake read
    uses only an already-verified document and leaves misses to the spend gate.
    """
    if not lever_enabled('usage_month_total', uid) or not (epoch := usage_month_epoch()):
        return None
    try:
        firestore_client = firestore_client if firestore_client is not None else get_firestore_client()
        user_ref = firestore_client.collection('users').document(uid)
        ref = month_ref(user_ref, date)
        options = {'timeout': 1, 'retry': None} if ready_only else {}
        snapshot = ref.get(**options)
        data = snapshot.to_dict() or {}
        read_time = getattr(snapshot, 'read_time', None)
        if not _ready(data, epoch, date):
            if ready_only:
                return None
            data, read_time = _rebuild(
                firestore_client.transaction(), user_ref, date, epoch, firestore_client=firestore_client
            ) or (None, None)
        if data is not None:
            stats = _stats_since(data, date, start_date)
            _observe_total(uid, date, start_date, stats, firestore_client, read_time, epoch, shadow_metadata)
            return stats
    except Exception:
        # Do not retain a stale total on transaction/read failure.
        pass
    if ready_only:
        return None
    record_fallback(
        component='firestore_read',
        from_mode='monthly_total',
        to_mode='hourly_query',
        reason='unavailable',
        outcome='recovered',
    )
    return None
