"""Owner-scoped gateway ledger cleanup for newly admitted deletion jobs."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from google.api_core.exceptions import DeadlineExceeded
from google.cloud import firestore

from database import go_queue_erase
from database._client import run_transactional
from database.account_deletion_marker import account_deletion_document, account_deletion_firestore_client
from database.account_deletion_recheck import is_aware_datetime, is_ledger_wipe_job
from database.legal_holds import assert_destructive_operation_transaction
from database.llm_gateway_accounting import (
    ATTEMPTS_COLLECTION,
    ATTEMPTS_TTL_FIELD,
    USER_DAYS_COLLECTION,
    user_day_uid_hash,
)

logger = logging.getLogger(__name__)
_PAGE_SIZE = 450
_MAX_PAGES = 256
_EXPIRY_GRACE = timedelta(days=3)


class LedgerScanIncomplete(RuntimeError):
    """An unexamined suffix must never look like an empty store."""


class LedgerBudgetReached(LedgerScanIncomplete):
    """Only a page or time boundary is resumable without spending an error attempt."""


class LedgerAuthorityChanged(RuntimeError):
    """A stale worker must leave the current job and its gate alone."""


class LedgerExpiryOverdue(RuntimeError):
    """A stamped attempt outlived the TTL deletion allowance."""


def _pages(
    client: Any,
    uid: str,
    field: str,
    *,
    after: str | None = None,
    remaining_seconds: Callable[[], float] | None = None,
) -> Iterator[list[Any]]:
    if not uid or uid != uid.strip():
        raise ValueError('expected a canonical owner uid')
    days = field == 'uid_hash'
    attempts = field == 'user_uid'
    probe = remaining_seconds is not None
    size = 1 if probe and not attempts else _PAGE_SIZE
    collection = client.collection(USER_DAYS_COLLECTION) if days else client.collection(ATTEMPTS_COLLECTION)
    query = (
        collection.where(filter=firestore.FieldFilter(field, '==', user_day_uid_hash(uid) if days else uid))
        .order_by('__name__')
        .select([ATTEMPTS_TTL_FIELD] if attempts else [])
    )
    if after:
        query = query.start_after({'__name__': collection.document(after)})
    # A single lookahead distinguishes an exact multiple at the cap from an unfinished scan.
    for index in range(_MAX_PAGES + 1):
        timeout = min(15.0, remaining_seconds()) if remaining_seconds else 15.0
        if timeout <= 0:
            raise LedgerBudgetReached('gateway ledger check deadline reached')
        limit = 1 if index == _MAX_PAGES else size
        try:
            page = list(query.limit(limit).stream(timeout=timeout, retry=None))
        except DeadlineExceeded:
            if index > 0 and remaining_seconds and remaining_seconds() <= 0:
                raise LedgerBudgetReached('gateway ledger check deadline reached') from None
            raise
        if not page:
            return
        if index == _MAX_PAGES:
            if not probe:
                logger.error(
                    'event=account_deletion_recheck_failed stage=wipe field=%s reason=ledger_page_limit', field
                )
            raise LedgerBudgetReached('gateway ledger page limit reached')
        # Advance past *every* row. A document reference stays a valid cursor after deletion.
        query = query.start_after({'__name__': page[-1].reference})
        yield page
        if len(page) < size:
            return


def _expiry(row: Any) -> datetime | None:
    # Notes v2 are handled by keyed_notes_owner. Their claim deadline (expires_at) never qualifies.
    stamp = (row.to_dict() or {}).get(ATTEMPTS_TTL_FIELD)
    return stamp if is_aware_datetime(stamp) else None


@dataclass(frozen=True)
class LedgerWipe:
    """Only a scan that reached EOF returns its authority to the completion transaction."""

    job_id: str
    protected: bool
    claim: str | None
    auth_deleted_at: datetime
    cursor: dict[str, Any] | None

    def require_running(self, marker: dict) -> None:
        if (
            not is_ledger_wipe_job(marker)
            or marker.get('wipe_job_id') != self.job_id
            or marker.get('wipe_status') != 'running'
            or marker.get('wipe_auth_deleted_at') != self.auth_deleted_at
            or marker.get('gateway_ledger_wipe_cursor') != self.cursor
            or (not self.protected and marker.get(go_queue_erase.ARMED_AT) is not None)
            or marker.get(go_queue_erase.CLAIM) != self.claim
        ):
            raise LedgerAuthorityChanged('gateway ledger wipe authority changed')

    def check_transaction(self, transaction, client, ref, marker: dict) -> None:
        assert_destructive_operation_transaction(
            transaction, client, uid=ref.id, kind='account_deletion', token=f'account-deletion:{ref.id}'
        )
        self.require_running(marker)


@firestore.transactional
def _write_page(transaction, client, ref, wipe: LedgerWipe, rows, checkpoint=None):
    wipe.check_transaction(transaction, client, ref, ref.get(transaction=transaction).to_dict() or {})
    if any(getattr(row, 'update_time', None) is None for row in rows):
        raise RuntimeError('missing gateway ledger row version')
    for row in rows:
        # A concurrent stamp, TTL deletion or rollup change invalidates the page. Reclassify on replay.
        transaction.delete(row.reference, option=client.write_option(last_update_time=row.update_time))
    if checkpoint:
        transaction.update(ref, {'gateway_ledger_wipe_cursor': checkpoint})


def purge_gateway_ledger(
    uid: str,
    *,
    before_page: Callable[[], None],
    expected_job_id: str | None,
    claim: str | None,
    firestore_client: Any = None,
) -> LedgerWipe | None:
    """Run last, even when the user root was already gone."""
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    ref = account_deletion_document(uid, firestore_client=client)
    marker = ref.get().to_dict()
    if not marker:
        raise RuntimeError('missing gateway ledger wipe authority')
    job_id = marker.get('wipe_job_id')
    if expected_job_id is not None and expected_job_id != job_id:
        raise LedgerAuthorityChanged('gateway ledger wipe generation changed')
    if not is_ledger_wipe_job(marker):
        return None  # A retry or re-wipe of a pre-policy job must not opt it in.
    auth_deleted_at = marker.get('wipe_auth_deleted_at')
    if not isinstance(job_id, str) or not is_aware_datetime(auth_deleted_at):
        raise RuntimeError('missing gateway ledger wipe generation')
    cursor = marker.get('gateway_ledger_wipe_cursor')
    # Billing can fail before arming. A legacy retry may see that old claim, but must stop if it changes.
    wipe = LedgerWipe(
        job_id=job_id,
        protected=claim is not None,
        claim=claim if claim is not None else marker.get(go_queue_erase.CLAIM),
        auth_deleted_at=auth_deleted_at,
        cursor=cursor,
    )
    wipe.require_running(marker)
    for field in ('uid_hash', 'user_uid'):
        after = None
        if isinstance(cursor, dict) and cursor.get('job_id') == job_id and cursor.get('field') == field:
            position = cursor.get('after')
            if isinstance(position, str) and '/' not in position:
                after = position
        try:
            for page in _pages(client, uid, field, after=after):
                before_page()
                rows = [row for row in page if field == 'uid_hash' or _expiry(row) is None]
                if rows:
                    run_transactional(client, _write_page, client, ref, wipe, rows)
                after = page[-1].reference.id
        except LedgerBudgetReached:
            # The lookahead is unprocessed. Persist only the last fully handled page, including retained rows.
            before_page()
            checkpoint = {'job_id': job_id, 'field': field, 'after': after}
            run_transactional(client, _write_page, client, ref, wipe, [], checkpoint)
            raise
    return wipe


@dataclass
class LedgerProbe:
    """The earliest expiry also remembers that a prior page contained retained rows."""

    after: str | None = None
    earliest_expiry: datetime | None = None

    def overdue(self, now: datetime) -> bool:
        return self.earliest_expiry is not None and self.earliest_expiry < now - _EXPIRY_GRACE


def probe_gateway_ledger(
    uid: str,
    *,
    remaining_seconds: Callable[[], float],
    firestore_client: Any = None,
    now: datetime | None = None,
    progress: LedgerProbe | None = None,
) -> tuple[list[str], bool]:
    """Return a confirmed leftover or whether the complete scan saw only stamped attempts."""
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    ts = now or datetime.now(timezone.utc)
    progress = progress or LedgerProbe()
    for field, name in (('keyed_notes_owner', ATTEMPTS_COLLECTION), ('uid_hash', USER_DAYS_COLLECTION)):
        if next(_pages(client, uid, field, remaining_seconds=remaining_seconds), None):
            return [f'/{name}'], False
    if progress.overdue(ts):
        # A saved expiry crossed the threshold while paused. TTL may already have removed
        # that row. Recheck the prefix under the same budget before reporting a failure.
        progress.after = None
        progress.earliest_expiry = None
    for page in _pages(client, uid, 'user_uid', after=progress.after, remaining_seconds=remaining_seconds):
        for row in page:
            expiry = _expiry(row)
            if expiry is None:
                return [f'/{ATTEMPTS_COLLECTION}'], False
            if progress.earliest_expiry is None or expiry < progress.earliest_expiry:
                progress.earliest_expiry = expiry
        if progress.overdue(ts):
            logger.error('event=account_deletion_recheck_failed stage=t7 reason=ledger_expiry_overdue')
            raise LedgerExpiryOverdue('gateway ledger expiry overdue')
        progress.after = page[-1].reference.id
    return [], progress.earliest_expiry is not None
