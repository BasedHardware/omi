"""``hold`` commands: place, release, inspect and list legal holds.

A hold blocks Omi's destructive paths for one account (account wipe, cascade
and single-conversation deletes, memory deletes, purges); it never blocks the
user's product access (P7 Decision 4). Placement and release go through
``database.legal_holds.place_legal_hold`` so they contend on the same gate as
deletion and record ticket, actor, agent and reason on the hold and its event
history.

The batch staging bucket deletes every object at day 60 by lifecycle rule, which
a Firestore hold cannot stop. ``place`` therefore also sets a GCS temporary hold
and ``legal_hold_*`` custom metadata (the markers
``account_deletion_operational_holds.assert_no_protected_object_hold`` protects)
on the account's live staging objects; ``release`` clears only objects carrying
this hold's marker and restores an operational hold that was there first.
Re-running ``place`` on an active hold is the idempotent backfill. Objects
staged after a ``place`` are not covered until ``place`` runs again.
"""

from __future__ import annotations

import argparse
import os
from datetime import datetime, time, timedelta, timezone
from typing import Any

from google.cloud import storage

from database import legal_holds
from database.account_deletion_marker import account_deletion_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key
from database.support_actions import ActionContext, ActionRecord, digest

HOLD_ISSUER = "admin"
DEFAULT_REVIEW_DAYS = 180
MAX_REVIEW_DAYS = 730
_EVENTS_SHOWN = 20
# Place and release are a handful a year per account; this bound is never reached in practice.
_EVENTS_SCAN = 2000
# Paged by document id; an operator read of one account, at most this many tombstones.
_TOMBSTONE_SCAN_LIMIT = 50000
_TOMBSTONE_PAGE = 500
_HOLD_SCAN_LIMIT = 2000
STAGING_BUCKET_ENV = "BUCKET_BATCH_PIPELINE"
DEFAULT_STAGING_BUCKET = "based-hardware-batch-pipeline-staging"
# Both namespaces' owner prefixes; one account's live staging objects only (no versions).
STAGING_NAMESPACES = ("batch_pipeline_prod", "batch_pipeline_dev")
# One account's staged audio; far above any real backlog. A capped scan refuses to report success.
STAGING_SCAN_LIMIT = 50000
STAGING_MARKER_KEY = "legal_hold_owner"
STAGING_MARKER = "support_legal_hold"
STAGING_PRIOR_HOLD_KEY = "legal_hold_prior_temporary_hold"
STAGING_METADATA_KEYS = (
    STAGING_MARKER_KEY,
    "legal_hold_uid",
    "legal_hold_ticket",
    "legal_hold_placed_at",
    STAGING_PRIOR_HOLD_KEY,
)


class HoldCommandError(RuntimeError):
    pass


def _firestore_client() -> Any:
    return account_deletion_firestore_client()


def _storage_client() -> Any:
    return storage.Client()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _review_by(value: str | None, now: datetime) -> datetime:
    if value is None:
        return now + timedelta(days=DEFAULT_REVIEW_DAYS)
    try:
        day = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HoldCommandError("--review-by must be YYYY-MM-DD") from exc
    review = datetime.combine(day, time(0, 0), tzinfo=timezone.utc)
    if review <= now:
        raise HoldCommandError("--review-by must be in the future")
    if review > now + timedelta(days=MAX_REVIEW_DAYS):
        raise HoldCommandError(f"--review-by must be within {MAX_REVIEW_DAYS} days")
    return review


def _document_dict(client: Any, path: str) -> dict[str, Any] | None:
    snapshot = client.document(path).get()
    return (snapshot.to_dict() or {}) if snapshot.exists else None


def _events(client: Any, uid: str) -> list[dict[str, Any]]:
    # Literal segments keep the path visible to the Firestore collection-budget scanner.
    collection = client.collection(f"legal_holds/{uid}/events")
    # Event ids are timestamp-prefixed, so the default (ascending) id order is time order.
    # A descending order by id needs a composite index on the events collection group
    # that does not exist; read a bounded page in the default order and keep the newest.
    rows = [{"id": snapshot.id, **(snapshot.to_dict() or {})} for snapshot in collection.limit(_EVENTS_SCAN).stream()]
    return sorted(rows, key=lambda row: row["id"])[-_EVENTS_SHOWN:]


def _held_deferred_deletes(client: Any, uid: str) -> dict[str, Any]:
    """Conversations the user deleted while held: hidden and retained, erasure owed after release."""

    collection = client.collection(f"users/{uid}/deleted_conversations")
    scanned = 0
    held: list[dict[str, Any]] = []
    last = None
    while scanned < _TOMBSTONE_SCAN_LIMIT:
        query = collection.order_by("__name__").limit(min(_TOMBSTONE_PAGE, _TOMBSTONE_SCAN_LIMIT - scanned))
        if last is not None:
            query = query.start_after(last)
        page = list(query.stream())
        for snapshot in page:
            scanned += 1
            payload = snapshot.to_dict() or {}
            if payload.get("legal_hold_deferred") is True:
                held.append({"conversation_id": snapshot.id, "erasure_armed": payload.get("erasure_armed") is True})
        if len(page) < _TOMBSTONE_PAGE:
            break
        last = page[-1]
    return {
        "count": len(held),
        "without_armed_erasure": sum(1 for row in held if not row["erasure_armed"]),
        "conversations": held,
        "tombstones_scanned": scanned,
        "capped": scanned >= _TOMBSTONE_SCAN_LIMIT,
    }


def held_deferred_deletes(client: Any, uid: str) -> dict[str, Any]:
    """Public wrapper around ``_held_deferred_deletes`` for support-tool callers."""

    return _held_deferred_deletes(client, uid)


def _state(client: Any, uid: str) -> dict[str, Any]:
    return {
        "hold": legal_holds.read_legal_hold(uid, firestore_client=client),
        "deletion_gate": _document_dict(client, f"{legal_holds.LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}"),
        "account_deletion_exists": _document_dict(client, f"account_deletions/{uid}") is not None,
        "events": _events(client, uid),
        "held_deferred_deletes": _held_deferred_deletes(client, uid),
    }


def _staging_bucket() -> str:
    return (os.getenv(STAGING_BUCKET_ENV) or "").strip() or DEFAULT_STAGING_BUCKET


def _staging_prefixes(uid: str) -> tuple[str, ...]:
    owner = privacy_owner_key(uid)
    return tuple(
        prefix
        for namespace in STAGING_NAMESPACES
        for prefix in (
            f"batch-pipeline/{namespace}/owners/{owner}/",
            f"batch-pipeline/{namespace}/session-staging/owners/{owner}/",
        )
    )


def _ours(blob: Any, uid: str) -> bool:
    metadata = getattr(blob, "metadata", None) or {}
    return metadata.get(STAGING_MARKER_KEY) == STAGING_MARKER and metadata.get("legal_hold_uid") == uid


def _staging_scan(uid: str) -> dict[str, Any]:
    """The account's live staging objects, by owner prefix, at most ``STAGING_SCAN_LIMIT``."""

    client = _storage_client()
    bucket = _staging_bucket()
    blobs: list[Any] = []
    capped = False
    for prefix in _staging_prefixes(uid):
        remaining = STAGING_SCAN_LIMIT - len(blobs)
        page = list(client.list_blobs(bucket, prefix=prefix, max_results=remaining + 1))
        if len(page) > remaining:
            blobs.extend(page[:remaining])
            capped = True
            break
        blobs.extend(page)
    return {"bucket": bucket, "blobs": blobs, "capped": capped}


def _staging_counts(uid: str, scan: dict[str, Any]) -> dict[str, Any]:
    blobs = scan["blobs"]
    ours = [blob for blob in blobs if _ours(blob, uid)]
    return {
        "bucket": scan["bucket"],
        "objects": len(blobs),
        "bytes": sum(int(getattr(blob, "size", 0) or 0) for blob in blobs),
        "legal_held": sum(1 for blob in ours if getattr(blob, "temporary_hold", False)),
        "marked_without_hold": sum(1 for blob in ours if not getattr(blob, "temporary_hold", False)),
        "operational_temporary_holds": sum(
            1 for blob in blobs if getattr(blob, "temporary_hold", False) and not _ours(blob, uid)
        ),
        "capped": scan["capped"],
    }


def _hold_staging(uid: str, ctx: ActionContext, scan: dict[str, Any], now: datetime) -> dict[str, int]:
    """Set the temporary hold and markers; skips objects this hold already holds (idempotent backfill)."""

    held = already = failed = 0
    for blob in scan["blobs"]:
        ours = _ours(blob, uid)
        if ours and getattr(blob, "temporary_hold", False):
            already += 1
            continue
        metadata = getattr(blob, "metadata", None) or {}
        prior = metadata.get(STAGING_PRIOR_HOLD_KEY) if ours else str(bool(getattr(blob, "temporary_hold", False)))
        blob.metadata = {
            STAGING_MARKER_KEY: STAGING_MARKER,
            "legal_hold_uid": uid,
            "legal_hold_ticket": ctx.ticket,
            "legal_hold_placed_at": now.isoformat(),
            STAGING_PRIOR_HOLD_KEY: prior or "False",
        }
        blob.temporary_hold = True
        try:
            blob.patch(if_metageneration_match=blob.metageneration)
        except Exception:  # noqa: BLE001 - counted and reported; a rerun of place retries it
            failed += 1
            continue
        held += 1
    return {"held": held, "already_held": already, "failed": failed}


def _release_staging(uid: str, scan: dict[str, Any]) -> dict[str, int]:
    """Clear only this hold's markers; an operational hold that predates it stays."""

    released = failed = 0
    for blob in scan["blobs"]:
        if not _ours(blob, uid):
            continue
        prior = (getattr(blob, "metadata", None) or {}).get(STAGING_PRIOR_HOLD_KEY) == "True"
        blob.metadata = {key: None for key in STAGING_METADATA_KEYS}
        blob.temporary_hold = prior
        try:
            blob.patch(if_metageneration_match=blob.metageneration)
        except Exception:  # noqa: BLE001 - counted and reported; a rerun of release retries it
            failed += 1
            continue
        released += 1
    return {"released": released, "failed": failed}


def _audit(ctx: ActionContext, review_by: datetime | None) -> dict[str, Any]:
    return {"ticket": ctx.ticket, "reason": ctx.reason, "actor": ctx.actor, "agent": ctx.agent, "review_by": review_by}


def status(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    state = _state(client, args.uid)
    hold = state["hold"] or {}
    staging = _staging_counts(args.uid, _staging_scan(args.uid))
    record.summary = {
        "hold_exists": state["hold"] is not None,
        "active": hold.get("active") is True,
        "staging_objects": staging["objects"],
        "staging_legal_held": staging["legal_held"],
    }
    return {"uid": args.uid, **state, "staging": staging}


def place(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    now = _now()
    review_by = _review_by(args.review_by, now)
    before = _state(client, args.uid)
    scan = _staging_scan(args.uid)
    staging = _staging_counts(args.uid, scan)
    record.before_digest = digest(before["hold"])
    record.summary = {
        "already_active": (before["hold"] or {}).get("active") is True,
        "review_days": (review_by - now).days,
        "staging_objects": staging["objects"],
        "staging_already_held": staging["legal_held"],
        "staging_capped": staging["capped"],
    }
    if not ctx.apply:
        return {
            "uid": args.uid,
            "dry_run": True,
            "would_place": {"issuer": HOLD_ISSUER, "review_by": review_by},
            "staging": {**staging, "would_hold": staging["objects"] - staging["legal_held"]},
            **before,
        }
    legal_holds.place_legal_hold(
        args.uid, issuer=HOLD_ISSUER, active=True, firestore_client=client, now=now, audit=_audit(ctx, review_by)
    )
    record.summary["hold_written"] = True
    after = _state(client, args.uid)
    record.after_digest = digest(after["hold"])
    _assert_fence(args.uid, client, expect_active=True)
    record.summary["fence_verified"] = True
    applied = _hold_staging(args.uid, ctx, scan, now)
    record.summary.update({f"staging_{key}": value for key, value in applied.items()})
    if applied["failed"] or scan["capped"]:
        raise HoldCommandError(
            f"the account hold is placed but {applied['failed']} staging object(s) could not be held"
            f"{' and the staging scan hit its cap' if scan['capped'] else ''}; rerun hold place (idempotent)"
        )
    return {"uid": args.uid, "placed": True, "staging": {**staging, **applied}, **after}


def release(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    before = _state(client, args.uid)
    hold = before["hold"]
    active = bool(hold) and hold.get("active") is True
    scan = _staging_scan(args.uid)
    staging = _staging_counts(args.uid, scan)
    marked = staging["legal_held"] + staging["marked_without_hold"]
    # A released hold whose staging cleanup did not finish can be released again for the cleanup alone.
    if not active and not marked:
        raise HoldCommandError("no active legal hold to release")
    record.before_digest = digest(hold)
    record.summary = {"was_active": active, "staging_marked": marked, "staging_capped": staging["capped"]}
    if not ctx.apply:
        return {
            "uid": args.uid,
            "dry_run": True,
            "would_release": active,
            "staging": {**staging, "would_release": marked},
            **before,
        }
    if active:
        legal_holds.place_legal_hold(
            args.uid, issuer=HOLD_ISSUER, active=False, firestore_client=client, now=_now(), audit=_audit(ctx, None)
        )
        record.summary["hold_written"] = True
    after = _state(client, args.uid)
    record.after_digest = digest(after["hold"])
    _assert_fence(args.uid, client, expect_active=False)
    record.summary["fence_verified"] = True
    # Account fence first: a staging object is never released while the account hold still stands.
    cleared = _release_staging(args.uid, scan)
    record.summary.update({f"staging_{key}": value for key, value in cleared.items()})
    if cleared["failed"] or scan["capped"]:
        raise HoldCommandError(
            f"the account hold is released but {cleared['failed']} staging object(s) kept the legal hold"
            f"{' and the staging scan hit its cap' if scan['capped'] else ''}; rerun hold release (idempotent)"
        )
    deferred = after["held_deferred_deletes"]
    record.summary["held_deferred_without_erasure"] = deferred["without_armed_erasure"]
    notes = []
    if deferred["without_armed_erasure"]:
        notes.append(
            f"{deferred['without_armed_erasure']} conversation(s) the user deleted while held have no armed erasure. "
            "File them on the ticket and SCA-3339 per backend/docs/runbooks/support-operator-cli.md "
            "(hold release follow-up); do not erase by hand."
        )
    if deferred["capped"]:
        notes.append(
            f"Tombstone scan stopped at {deferred['tombstones_scanned']}; deferred deletes beyond it are not listed. "
            "Escalate on SCA-3339 before closing the ticket."
        )
    follow_up = " ".join(notes) or None
    return {"uid": args.uid, "released": True, "follow_up": follow_up, "staging": {**staging, **cleared}, **after}


def list_holds(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    now = _now()
    # Scan everything (bounded) and filter here, so a scan that hit the bound is reported.
    scanned = legal_holds.list_legal_holds(active_only=False, limit=_HOLD_SCAN_LIMIT, firestore_client=client)
    capped = len(scanned) >= _HOLD_SCAN_LIMIT
    holds = scanned if args.all else [hold for hold in scanned if hold.get("active") is True]
    for hold in holds:
        review_by = hold.get("review_by")
        hold["review_overdue"] = hold.get("active") is True and isinstance(review_by, datetime) and review_by <= now
        hold["missing_audit"] = not hold.get("ticket")
    record.summary = {
        "holds": len(holds),
        "review_overdue": sum(1 for hold in holds if hold["review_overdue"]),
        "missing_audit": sum(1 for hold in holds if hold["missing_audit"]),
        "capped": capped,
    }
    return {"holds": holds, "scanned": len(scanned), "capped": capped}


def _assert_fence(uid: str, client: Any, *, expect_active: bool) -> None:
    try:
        legal_holds.assert_account_deletion_permitted(uid, firestore_client=client)
    except legal_holds.LegalHoldActive:
        if expect_active:
            return
        raise HoldCommandError("hold release did not take effect: deletion is still fenced")
    if expect_active:
        raise HoldCommandError("hold placement did not take effect: deletion is still permitted")


def register(groups: Any) -> None:
    group = groups.add_parser("hold", help="place, release, inspect and list legal holds")
    actions = group.add_subparsers(dest="action", required=True)

    status_parser = actions.add_parser("status", help="show the hold, deletion gate and hold history")
    status_parser.add_argument("uid")
    status_parser.set_defaults(handler=status)

    place_parser = actions.add_parser("place", help="place (or refresh the audit fields of) a legal hold")
    place_parser.add_argument("uid")
    place_parser.add_argument("--review-by", help=f"YYYY-MM-DD; default {DEFAULT_REVIEW_DAYS} days from now")
    place_parser.set_defaults(handler=place)

    release_parser = actions.add_parser("release", help="release an active legal hold")
    release_parser.add_argument("uid")
    release_parser.set_defaults(handler=release)

    list_parser = actions.add_parser("list", help="list holds; flags overdue reviews and missing audit fields")
    list_parser.add_argument("--all", action="store_true", help="include released holds")
    list_parser.set_defaults(handler=list_holds)
