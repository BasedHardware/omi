"""Erase the source copies that a person's delete released, ahead of the slow rotation.

``database/held_copy_deletions.py`` owns the durable rows. Every erase goes through ``cap_hold_recovery`` and
``cap_hold_erasure``, so it rechecks the legal hold and keeps the owner's live audio writable.
"""

from datetime import timedelta
import logging
import time
from typing import Any

from database import held_copy_deletions as owed, legal_holds
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.executors import db_executor, run_blocking, storage_executor
from utils.observability.held_content import publish_copy_deletion_oldest, record_copy_deletion
from utils.other import storage
from utils.sync import cap_hold, cap_hold_recovery, owner_cancel_legacy

logger = logging.getLogger(__name__)

# Most people who delete something hold no copy, and owe no row.
ROWS_PER_SWEEP = 100
COPIES_PER_PASS = 100
SWEEP_BUDGET_SECONDS = 60.0
HOLD_RETRY = timedelta(hours=1)


class ResumedEraser(owner_cancel_legacy.FirestoreLegacyEraser):
    """Finish a cancelled upload without the account gate, which would refuse the owner's live audio."""

    def erase_archives(self, uid: str, job_id: str, paths: tuple[str, ...]) -> None:
        def erase(blob: Any) -> bool:
            with legal_holds.background_erase_gate(uid), legal_holds.background_erase_request(uid):
                return storage.delete_archive_generation(blob, timeout=legal_holds.ERASE_RPC_SECONDS, retry=None)

        storage.delete_unlinked_upload_archives(uid, job_id, paths, erase=erase)


def _resume_cancel(uid: str, job_id: str) -> str | None:
    """What this pass did. None when the cancelling request had already erased the upload."""
    store = owner_cancel_legacy.FirestoreLegacyStore()
    if not owner_cancel_legacy.erasure_unfinished(uid, job_id, store=store):
        return None
    result = owner_cancel_legacy.cancel_legacy_upload(uid, job_id, store=store, eraser=ResumedEraser(), now=time.time())
    return 'erased' if result.erasure == 'complete' else 'failed'


def _unfinished(client: Any, uid: str, upload_job: str | None) -> bool:
    if upload_job:
        return owner_cancel_legacy.erasure_unfinished(uid, upload_job, store=owner_cancel_legacy.FirestoreLegacyStore())
    return owed.undone(client, uid)


async def _erase_copies(uid: str, after: owed.Place | None, deadline: float) -> tuple[owed.Place | None, bool]:
    """One page of the owner's copies: where the next page starts, and whether any copy could not be checked.

    One slow receipt can take half a minute, so the page ends early when the sweep's time is up.
    """
    client, failed = cap_hold.get_firestore_client(), False
    page, more = await run_blocking(db_executor, owed.copies, client, uid, after=after, limit=COPIES_PER_PASS)
    for place, snapshot in page:
        try:
            if await cap_hold_recovery.finish_handoff(uid, snapshot, after_delete=True):
                record_copy_deletion('erased')
        except Exception as error:
            failed = True
            record_copy_deletion('failed')
            logger.warning('event=held_copy_deletion outcome=failed exception_type=%s', type(error).__name__)
        if time.monotonic() >= deadline and place != page[-1][0]:
            return place, failed
    return page[-1][0] if page and more else None, failed


async def _run(row: dict[str, Any], deadline: float) -> dict[str, Any]:
    """One pass over one row. Returns when it runs again."""
    client = cap_hold.get_firestore_client()
    uid, upload_job = row[owed.OWNER], row.get(owed.UPLOAD)
    try:
        if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
            # The account wipe erases the whole prefix. A restored account still owes this row.
            return (
                {'retry': HOLD_RETRY} if await run_blocking(db_executor, _unfinished, client, uid, upload_job) else {}
            )
        await run_blocking(db_executor, legal_holds.assert_account_deletion_permitted, uid)
        if upload_job:
            outcome = await run_blocking(storage_executor, _resume_cancel, uid, upload_job)
            if outcome:
                record_copy_deletion(outcome)
            return {'overdue': outcome == 'failed'}
        more, failed = await _erase_copies(uid, row.get(owed.AFTER), deadline)
        if not failed and not more and await run_blocking(db_executor, owed.undone, client, uid):
            failed = True
            record_copy_deletion('failed')  # Storage refused. The copy keeps its obligation.
        return {'after': more, 'overdue': failed}
    except legal_holds.LegalHoldActive:
        record_copy_deletion('held')
        return {'retry': HOLD_RETRY}
    except Exception as error:
        record_copy_deletion('failed')
        logger.warning('event=held_copy_deletion outcome=deferred exception_type=%s', type(error).__name__)
        return {'overdue': True}


async def sweep() -> None:
    """Run the due rows, oldest first."""
    client = cap_hold.get_firestore_client()
    deadline = time.monotonic() + SWEEP_BUDGET_SECONDS
    for snapshot in await run_blocking(db_executor, owed.due, client, ROWS_PER_SWEEP):
        if time.monotonic() >= deadline:
            break
        if row := await run_blocking(db_executor, owed.claim, client, snapshot):
            following = await _run(row, deadline)
            await run_blocking(db_executor, owed.settle, client, snapshot.reference, row, **following)
    publish_copy_deletion_oldest(await run_blocking(db_executor, owed.oldest_pending, client))
