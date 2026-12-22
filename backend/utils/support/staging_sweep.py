"""Refresh only live session staging. Never write the legal-hold authority or its events."""

from dataclasses import replace
from datetime import timedelta
from typing import Any, Iterator
from uuid import uuid4

from database import legal_holds
from database.support_actions import ActionContext, ActionRecord
from utils.support import holds


def _documents(collection: Any) -> Iterator[Any]:
    # Materialize one page before doing any GCS work. A Firestore stream can expire mid-scan.
    query = collection.order_by("__name__").limit(200)
    while page := list(query.stream()):
        yield from page
        if len(page) < 200:
            break
        query = collection.order_by("__name__").start_after(page[-1]).limit(200)


def _pages(storage: Any, uid: str) -> Iterator[list[Any]]:
    for prefix in holds._session_staging_prefixes(uid):
        yield from holds._iter_blob_pages(storage, holds._staging_bucket(), prefix, page_size=holds.STAGING_PAGE_SIZE)


def _active(db: Any, uid: str) -> bool:
    hold = legal_holds.read_legal_hold(uid, firestore_client=db)
    if hold is None:
        raise legal_holds.LegalHoldAuthorityUnavailable("missing authority after staging scan")
    return hold["active"]


def _settle(db: Any, storage: Any, uid: str, pending: Any, token: str) -> int:
    """Read authority again even after partial writes. Unknown authority leaves protection and intent intact."""
    failed = 0
    if not _active(db, uid):
        # Re-list, including writes whose PATCH response was lost. Normal release may already
        # have cleared some or all of them. Never clear another run's or generation's marks.
        with holds._patch_pool() as pool:
            for page in _pages(storage, uid):
                ours = []
                for blob in page:
                    marker = (blob.metadata or {}).get(holds.STAGING_SWEEP_KEY, "")
                    if not marker.startswith(f"{token}:"):
                        continue
                    if not holds._ours(blob, uid) or marker != f"{token}:{blob.generation}":
                        failed += 1
                        continue
                    ours.append(blob)
                if not ours:
                    continue
                try:
                    _, errors = holds._release_patch_batch(db, uid, ours, pool)
                except legal_holds.LegalHoldActive:
                    # Placement won the transaction. The new hold still needs these marks.
                    break
                failed += len(errors)
    if not failed:
        pending.delete()
    return failed


def _sweep_owner(db: Any, storage: Any, uid: str, ctx: ActionContext, record: ActionRecord) -> None:
    counts = record.summary
    token = uuid4().hex
    pending = db.collection("support_staging_pending").document(token)
    now = holds._now()
    # A release can finish listing before our PATCH commits. Persist the recovery handle
    # first so that a crash, failed reread or failed rollback survives into the next run.
    pending.set({"uid": uid, "action": record.action_id, "started_at": now})
    try:
        with holds._patch_pool() as pool:
            for page in _pages(storage, uid):
                targets = []
                for blob in page:
                    if blob.temporary_hold:
                        continue
                    if not holds._ours(blob, uid) and any(
                        k in (blob.metadata or {}) for k in holds.STAGING_METADATA_KEYS
                    ):
                        counts["failed"] += 1
                        continue
                    targets.append(blob)
                ok, errors = holds._run_patch_batch(
                    targets, lambda b: holds._patch_hold_blob(b, uid, ctx, now, sweep_id=token), pool
                )
                counts["newly_marked"] += ok
                counts["failed"] += len(errors)
    finally:
        counts["failed"] += _settle(db, storage, uid, pending, token)


def _recover(db: Any, storage: Any, counts: dict[str, Any]) -> None:
    pending = db.collection("support_staging_pending")
    for snapshot in _documents(pending):
        try:
            row = snapshot.to_dict()
            action = db.document(f"support_actions/{row['action']}").get().to_dict() or {}
            # Do not retire a concurrent writer's recovery handle. The service deadline is one hour.
            if action.get("outcome") == "started" and holds._now() - row["started_at"] < timedelta(hours=2):
                counts["failed"] += 1
                continue
            counts["failed"] += _settle(db, storage, row["uid"], pending.document(snapshot.id), snapshot.id)
        except Exception:
            counts["failed"] += 1


class SweepFailed(Exception):
    """Count-only failure, raised inside record_action so the audit also fails."""

    def __init__(self, counts: dict[str, Any]):
        self.counts = counts


def sweep(_args: Any, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    counts = record.summary
    counts.update(held=0, newly_marked=0, failed=0)
    if not ctx.apply:
        raise holds.HoldCommandError("explicit apply required")
    try:
        db = holds._firestore_client()
        storage = holds._storage_client()
        _recover(db, storage, counts)
        for snapshot in _documents(db.collection("legal_holds")):
            try:
                hold = legal_holds.validate_legal_hold_snapshot(snapshot)
                if hold and hold["active"]:
                    counts["held"] += 1
                    owner_ctx = replace(ctx, ticket=hold.get("ticket") or ctx.ticket)
                    _sweep_owner(db, storage, snapshot.id, owner_ctx, record)
            except Exception:
                counts["failed"] += 1
    except Exception:
        counts["failed"] += 1
    if counts["failed"]:
        raise SweepFailed(counts)
    return counts
