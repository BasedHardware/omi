"""Owner-scoped gateway ledger cleanup for newly admitted deletion jobs."""

from collections.abc import Callable, Iterator
import logging
from typing import Any

from google.cloud import firestore

from database import go_queue_erase
from database._client import run_transactional
from database.account_deletion_marker import account_deletion_document, account_deletion_firestore_client
from database.account_deletion_recheck import is_aware_datetime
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


class LedgerScanIncomplete(RuntimeError):
    """An unexamined suffix must never look like an empty store."""


def _pages(
    client: Any,
    uid: str,
    field: str,
    *,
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
    # A single lookahead distinguishes an exact multiple at the cap from an unfinished scan.
    for index in range(_MAX_PAGES + 1):
        timeout = min(15.0, remaining_seconds()) if remaining_seconds else 15.0
        if timeout <= 0:
            logger.error('event=account_deletion_recheck_failed stage=t7 reason=ledger_deadline')
            raise LedgerScanIncomplete('gateway ledger check deadline reached')
        limit = 1 if index == _MAX_PAGES else size
        page = list(query.limit(limit).stream(timeout=timeout, retry=None))
        if not page:
            return
        if index == _MAX_PAGES:
            logger.error(
                'event=account_deletion_recheck_failed stage=%s field=%s reason=ledger_page_limit',
                't7' if probe else 'wipe',
                field,
            )
            raise LedgerScanIncomplete('gateway ledger page limit reached')
        # Advance past *every* row. A document reference stays a valid cursor after deletion.
        query = query.start_after({'__name__': page[-1].reference})
        yield page
        if len(page) < size:
            return


def _retained(row: Any) -> bool:
    # Notes v2 are handled by keyed_notes_owner. Their claim deadline (expires_at) never qualifies.
    return is_aware_datetime((row.to_dict() or {}).get(ATTEMPTS_TTL_FIELD))


def _require_running(marker: dict, job_id: str, claim: str | None) -> None:
    if (
        not job_id
        or marker.get('gateway_ledger_wipe_job_id') != job_id
        or marker.get('wipe_job_id') != job_id
        or marker.get('wipe_status') != 'running'
        or not is_aware_datetime(marker.get('wipe_auth_deleted_at'))
        or (claim is None and marker.get(go_queue_erase.ARMED_AT) is not None)
        or (claim is not None and marker.get(go_queue_erase.CLAIM) != claim)
    ):
        raise RuntimeError('gateway ledger wipe authority changed')


@firestore.transactional
def _delete_page(transaction, client, ref, job_id, claim, rows):
    assert_destructive_operation_transaction(
        transaction, client, uid=ref.id, kind='account_deletion', token=f'account-deletion:{ref.id}'
    )
    _require_running(ref.get(transaction=transaction).to_dict() or {}, job_id, claim)
    for row in rows:
        # A concurrent stamp, TTL deletion or rollup change invalidates the page. Reclassify on replay.
        transaction.delete(row.reference, option=client.write_option(last_update_time=row.update_time))


def purge_gateway_ledger(
    uid: str,
    *,
    before_page: Callable[[], None],
    expected_job_id: str | None,
    claim: str | None,
    firestore_client: Any = None,
) -> None:
    """Run after the existing keyed-notes sweep, even when the user root was already gone."""
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    ref = account_deletion_document(uid, firestore_client=client)
    marker = ref.get().to_dict()
    if not marker:
        raise RuntimeError('missing gateway ledger wipe authority')
    if 'gateway_ledger_wipe_job_id' not in marker:
        return  # A retry or re-wipe of a pre-policy job must not opt it in.
    job_id = expected_job_id if expected_job_id is not None else marker.get('wipe_job_id')
    if not isinstance(job_id, str):
        raise RuntimeError('missing gateway ledger wipe generation')
    _require_running(marker, job_id, claim)
    for field in ('uid_hash', 'user_uid'):
        for page in _pages(client, uid, field):
            before_page()
            rows = [row for row in page if field == 'uid_hash' or not _retained(row)]
            if rows:
                run_transactional(client, _delete_page, client, ref, job_id, claim, rows)


def probe_gateway_ledger(
    uid: str, *, remaining_seconds: Callable[[], float], firestore_client: Any = None
) -> tuple[list[str], bool]:
    """Return a first confirmed leftover or whether a complete scan saw only stamped attempts."""
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    for field, name in (('keyed_notes_owner', ATTEMPTS_COLLECTION), ('uid_hash', USER_DAYS_COLLECTION)):
        if next(_pages(client, uid, field, remaining_seconds=remaining_seconds), None):
            return [f'/{name}'], False
    retained = False
    for page in _pages(client, uid, 'user_uid', remaining_seconds=remaining_seconds):
        if not all(_retained(row) for row in page):
            return [f'/{ATTEMPTS_COLLECTION}'], False
        retained = True
    return [], retained
