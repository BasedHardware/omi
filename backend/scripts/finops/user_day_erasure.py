"""One bounded erase after a user-day load. No authority is wired into the FinOps image.

The short join key loses ownership before the rows reach BigQuery. No flag, list of
deletion markers or users snapshot can supply the missing independent proof.
"""

from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import os
import sys
from typing import Any, Callable, NamedTuple
from uuid import uuid4

from finops_uid import uid_hash

_MARKER_LIFE = timedelta(days=90)  # storage_retention_registry.yaml, not a guarantee that a marker survives
_MAX_MARKERS = 10_000
_MAX_BYTES = 2 * 1024**3


class Authority(NamedTuple):
    activated_at: datetime  # immutable approved cutover, never supplied by a reload
    db: Any  # account_deletion_firestore_client() on the customer plane
    holds: Any  # database.legal_holds
    sign_in_exists: Callable[[str], bool]
    # Independent, exhaustive prefix -> (sole UID, wipe generation) for this table.
    # Must cover live and historical owners and fence reuse, reopen and concurrent
    # writes until this job settles. Never derive ownership from the marker list.
    exclusive_owners: Callable[[str, str, tuple[str, ...]], dict[str, tuple[str, str]]]
    bigquery: Any
    writer: Any


def _recheck_allows_erasure(row: dict) -> bool:
    if "post_delete_t0_check" in row and row["post_delete_t0_check"].get("clean") is not True:
        return False
    status = row.get("post_delete_t7_status")
    if "post_delete_t7_check" not in row:
        return status == "pending"
    check = row["post_delete_t7_check"]
    if check.get("residual") is not False or check.get("probe_errors") != []:
        return False
    if status == "retained_expiring":
        # Stamped attempts stay under TTL while the linked daily allocation must go.
        return check.get("gateway_ledger_retention") == status
    return status == "clean" and check.get("clean") is True


def _eligible(doc, since: datetime, now: datetime) -> bool:
    if doc.exists is not True or not doc.id or doc.id.strip() != doc.id:
        return False
    row = doc.to_dict()
    intent, auth, done = (row.get(k) for k in ("wipe_intent_at", "wipe_auth_deleted_at", "wipe_completed_at"))
    stamps = (doc.create_time, doc.update_time, intent, auth, done)
    if not all(isinstance(t, datetime) and t.utcoffset() is not None for t in stamps):
        return False
    return (
        row.get("wipe_status") == "completed"
        and row.get("uid", doc.id) == doc.id
        and isinstance(row.get("wipe_job_id"), str)
        and bool(row["wipe_job_id"].strip())
        and since <= doc.create_time <= doc.update_time <= now
        and since <= intent <= auth <= done <= now < done + _MARKER_LIFE
        and ("expires_at" not in row or now < row["expires_at"])
        and not any(
            k in row for k in ("wipe_cancelled_at", "wipe_restored_at", "wipe_failed_at", "post_delete_rewiped")
        )
        and not row.get("late_agent_vm_cleanup")
        and not row.get("pending_chat_provider_files")
        and _recheck_allows_erasure(row)
    )


def _erase(a: Authority, table: str, location: str) -> None:
    now = datetime.now(timezone.utc)
    cutoff = max(a.activated_at, now - _MARKER_LIFE)
    query = a.db.collection("account_deletions").where("wipe_completed_at", ">=", cutoff)
    docs = list(query.limit(_MAX_MARKERS + 1).stream())
    if len(docs) > _MAX_MARKERS or a.activated_at > now:
        raise ValueError
    candidates = {doc.id: doc for doc in docs if _eligible(doc, a.activated_at, now)}
    job_id = "finops_erase_" + uuid4().hex
    outcome: str | None = "failed"
    marked = set()

    def release(uid, gate):
        if outcome is None:
            return  # Even a timeout at submission can leave a live job. Keep every gate fenced.
        if uid in marked:
            a.holds.mark_remote_erasure(uid, **gate, inflight=False, unit=job_id)
        a.holds.finish_destructive_operation(uid, **gate, outcome=outcome)

    with ExitStack() as gates:
        selected = {}
        for uid in sorted(candidates):
            gate = dict(kind=a.holds.FINOPS_GATE_KIND, token=uuid4().hex, firestore_client=a.db)
            try:
                # Transactional point check for every candidate. An unreadable hold aborts the whole pass.
                a.holds.acquire_destructive_operation(uid, **gate)
            except a.holds.LegalHoldActive:
                continue
            gates.callback(release, uid, gate)
            selected[uid] = gate
        if not selected:
            return
        owners = {uid_hash(uid): (uid, candidates[uid].to_dict()["wipe_job_id"]) for uid in selected}
        if len(owners) != len(selected):
            raise ValueError
        evidence = a.exclusive_owners(table, job_id, tuple(owners))
        if not isinstance(evidence, dict) or evidence != owners:
            raise ValueError
        config = a.bigquery.QueryJobConfig(
            use_legacy_sql=False,
            maximum_bytes_billed=_MAX_BYTES,
            query_parameters=[a.bigquery.ArrayQueryParameter("owners", "STRING", list(owners))],
        )
        for uid, gate in selected.items():
            marked.add(uid)
            a.holds.mark_remote_erasure(uid, **gate, inflight=True, target=a.holds.FINOPS_GATE_KIND, unit=job_id)
        for uid in selected:
            original = candidates[uid]
            fresh = original.reference.get()
            if (
                fresh.id != uid
                or fresh.update_time != original.update_time
                or not _eligible(fresh, a.activated_at, datetime.now(timezone.utc))
                or fresh.to_dict()["wipe_job_id"] != original.to_dict()["wipe_job_id"]
                or a.sign_in_exists(uid) is not False
            ):
                raise ValueError
        outcome = None
        job = a.writer.query(
            f"DELETE FROM `{table}` WHERE uid_hash IN UNNEST(@owners)",
            location=location,
            job_config=config,
            job_id=job_id,
            retry=None,
            job_retry=None,
            timeout=30,
        )
        if job.job_id != job_id or job.location != location or job.project != a.writer.project:
            raise ValueError
        try:
            job.result(timeout=300, job_retry=None)
        except Exception:
            if job.state == "DONE":
                outcome = "failed"
            raise
        if job.state != "DONE":
            raise ValueError
        outcome = "completed" if job.error_result is None else "failed"
        if outcome == "failed":
            raise ValueError


def after_load(project: str, dataset: str, location: str, *, authority: Authority | None = None) -> None:
    """Keep the existing publication order. Cloud Run forwards WARNING lines on successful loads."""
    enabled = os.environ.get("FINOPS_USER_DAY_ERASE", "0")
    if enabled == "0":
        return
    reason = "authority_unavailable"
    if enabled == "1" and authority is not None:
        try:
            if authority.writer.project != project:
                raise ValueError
            _erase(authority, f"{project}.{dataset}.unit_cost_user_day", location)
            return
        except Exception:
            reason = "verification_or_job_failed"  # Never forward SDK exceptions or parameter values.
    sys.stderr.write(f"WARNING: event=finops_user_day_erase_skipped reason={reason}\n")
