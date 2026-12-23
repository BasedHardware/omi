"""``hold`` commands: place, release, inspect and list legal holds.

A hold blocks Omi's destructive paths for one account (account wipe, cascade
and single-conversation deletes, memory deletes, purges); it never blocks the
user's product access (P7 Decision 4). Placement and release go through
``database.legal_holds.place_legal_hold`` so they contend on the same gate as
deletion and record ticket, actor, agent and reason on the hold and its event
history.

Lifecycle rules expire playback and session-staging objects. The temporal
sync bucket deletes objects with a
``custom_time`` at ``daysSinceCustomTime: 0``, none of which a Firestore hold
can stop. ``place`` therefore also sets a GCS temporary hold and
``legal_hold_*`` custom metadata (the markers
``account_deletion_operational_holds.assert_no_protected_object_hold`` protects)
on staging, playback and ``syncing-local`` objects; ``release`` clears
only objects carrying this hold's marker and restores an operational hold that
was there first. Re-running ``place`` on an active hold is the idempotent
backfill. Objects staged after a ``place`` are not covered until ``place`` runs
again.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import os
from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable, Iterator

from google.api_core.exceptions import PreconditionFailed
from google.cloud import storage

from config.audio_archive import derived_audio_bucket
from config.record_wal_storage import private_archive_bucket
from database import legal_holds
from database.account_deletion_marker import account_deletion_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key
from database.support_actions import ActionContext, ActionRecord, digest
from utils.support import hold_objects
from utils.support.hold_objects import HoldCommandError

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
SYNCING_LOCAL_BUCKET_ENV = "BUCKET_TEMPORAL_SYNC_LOCAL"
DEFAULT_SYNCING_LOCAL_BUCKET = "syncing-local"
# Both namespaces' owner prefixes; one account at a time.
STAGING_NAMESPACES = ("batch_pipeline_prod", "batch_pipeline_dev")
# Paginated GCS listing and bounded concurrent metadata patching for large accounts.
STAGING_PAGE_SIZE = 1000
STAGING_PATCH_WORKERS = 32
# Unlimited by default (paginated); setting a positive int enforces a scan cap that refuses silent success.
STAGING_SCAN_LIMIT: int | None = None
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


def _playback_buckets() -> tuple[str, ...]:
    private = private_archive_bucket().strip()
    if not private:
        raise HoldCommandError("missing private archive bucket")
    derived = derived_audio_bucket()
    if not derived or derived == private:
        raise HoldCommandError("configure a distinct BUCKET_AUDIO_DERIVED before managing playback holds")
    prod = (
        _staging_bucket() == DEFAULT_STAGING_BUCKET,
        private == "omi-private-cloud-sync",
        derived == "omi-audio-derived-uc1",
    )
    if any(prod) and not all(prod):
        raise HoldCommandError("production playback bucket configuration mismatch")
    return private, derived


def _exact(prefix: str) -> bool:
    return prefix.startswith(("playback/", "batch-pipeline/batch_pipeline_prod/session-staging/owners/"))


def _firestore_client() -> Any:
    return account_deletion_firestore_client()


def _storage_client() -> Any:
    client = storage.Client()
    http = getattr(client, "_http", None)
    get_adapter = getattr(http, "get_adapter", None)
    mount = getattr(http, "mount", None)
    if callable(get_adapter) and callable(mount):
        adapter_cls: Any = type(get_adapter("https://"))
        mount("https://", adapter_cls(pool_connections=STAGING_PATCH_WORKERS, pool_maxsize=STAGING_PATCH_WORKERS))
    return client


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


def _syncing_local_bucket() -> str:
    return (os.getenv(SYNCING_LOCAL_BUCKET_ENV) or "").strip() or DEFAULT_SYNCING_LOCAL_BUCKET


def _session_staging_prefixes(uid: str) -> tuple[str, ...]:
    owner = privacy_owner_key(uid)
    return tuple(f"batch-pipeline/{namespace}/session-staging/owners/{owner}/" for namespace in STAGING_NAMESPACES)


def _owner_staging_prefixes(uid: str) -> tuple[str, ...]:
    owner = privacy_owner_key(uid)
    return tuple(f"batch-pipeline/{namespace}/owners/{owner}/" for namespace in STAGING_NAMESPACES)


def _staging_prefixes(uid: str) -> tuple[str, ...]:
    # Session staging expires before regular owner objects.
    return _session_staging_prefixes(uid) + _owner_staging_prefixes(uid)


def _syncing_local_prefixes(uid: str) -> tuple[str, ...]:
    return (
        f"syncing/{uid}/",
        f"_incident-hold-1022/syncing/{uid}/",
        f"/tmp/{uid}_",
    )


def _syncing_local_blob_owned(name: str, uid: str) -> bool:
    """Exact owner boundary check for ``syncing-local`` (prevents ``/tmp/{uid}_`` prefix collisions)."""
    if name.startswith(f"syncing/{uid}/") or name.startswith(f"_incident-hold-1022/syncing/{uid}/"):
        return True
    parts = str(name).replace("\\", "/").split("/")
    if len(parts) >= 3 and parts[:2] == ["", "tmp"]:
        owner_uid, separator, filename = parts[2].rpartition("_")
        if separator and owner_uid == uid and filename:
            return True
    return False


def _ours(blob: Any, uid: str) -> bool:
    metadata = getattr(blob, "metadata", None) or {}
    return metadata.get(STAGING_MARKER_KEY) == STAGING_MARKER and metadata.get("legal_hold_uid") == uid


def _iter_blob_pages(client: Any, bucket: str, prefix: str, *, page_size: int) -> Iterator[list[Any]]:
    """Yield GCS blobs one page at a time without loading an entire account into memory."""
    iterator = client.list_blobs(
        bucket, prefix=prefix, page_size=page_size, **({"versions": True} if _exact(prefix) else {})
    )
    pages = getattr(iterator, "pages", None)
    if pages is not None:
        for page in pages:
            batch = list(page)
            if batch:
                yield batch
        return
    batch: list[Any] = []
    for blob in iterator:
        batch.append(blob)
        if len(batch) >= page_size:
            yield batch
            batch = []
    if batch:
        yield batch


def _iter_limited_pages(
    client: Any,
    bucket: str,
    prefixes: tuple[str, ...],
    *,
    page_size: int,
    scan_limit: int | None,
    blob_allowed: Callable[[str], bool] | None = None,
) -> Iterator[tuple[list[Any], bool]]:
    """Stream pages across ``prefixes``, enforcing an optional ``scan_limit`` without silent truncation."""
    seen = 0
    for prefix in prefixes:
        for page in _iter_blob_pages(client, bucket, prefix, page_size=page_size):
            if any(not blob.name.startswith(prefix) for blob in page):
                raise HoldCommandError("storage listing crossed the account prefix")
            if blob_allowed is not None:
                page = [blob for blob in page if blob_allowed(blob.name)]
                if not page:
                    continue
            if scan_limit is None:
                seen += len(page)
                yield page, False
                continue
            remaining = scan_limit - seen
            if remaining <= 0:
                yield [], True
                return
            if len(page) > remaining:
                seen += remaining
                yield page[:remaining], True
                return
            seen += len(page)
            yield page, False


def _empty_bucket_counts(bucket: str, *, include_custom_time: bool = False) -> dict[str, Any]:
    counts: dict[str, Any] = {
        "bucket": bucket,
        "objects": 0,
        "bytes": 0,
        "legal_held": 0,
        "marked_without_hold": 0,
        "operational_temporary_holds": 0,
        "capped": False,
    }
    if include_custom_time:
        counts["custom_time_objects"] = 0
    return counts


def _accumulate_counts(
    counts: dict[str, Any], uid: str, blobs: list[Any], *, include_custom_time: bool = False
) -> None:
    for blob in blobs:
        counts["objects"] += 1
        counts["bytes"] += int(getattr(blob, "size", 0) or 0)
        held = bool(getattr(blob, "temporary_hold", False))
        if _ours(blob, uid):
            if held:
                counts["legal_held"] += 1
            else:
                counts["marked_without_hold"] += 1
        elif held:
            counts["operational_temporary_holds"] += 1
        if include_custom_time and getattr(blob, "custom_time", None) is not None:
            counts["custom_time_objects"] += 1


def _marker_valid(client: Any, uid: str, bucket: str, blob: Any) -> bool:
    metadata: dict[str, Any] = blob.metadata or {}
    if not _ours(blob, uid):
        # An unrelated holder may reuse its own owner key. Never treat our damaged case as unrelated.
        return not (
            metadata.get(STAGING_MARKER_KEY) == STAGING_MARKER
            or any(key in metadata for key in STAGING_METADATA_KEYS[2:])
            or ("legal_hold_uid" in metadata and STAGING_MARKER_KEY not in metadata)
        )
    marker = {key: metadata.get(key) for key in STAGING_METADATA_KEYS}
    if _exact(blob.name):
        return hold_objects.verified(client, uid, bucket, blob, marker)
    return blob.temporary_hold is True and all(marker.values()) and marker[STAGING_PRIOR_HOLD_KEY] in ("True", "False")


def _scan_bucket_counts(
    client: Any,
    uid: str,
    bucket: str,
    prefixes: tuple[str, ...],
    *,
    proof_client: Any,
    guard: hold_objects.Guard | None = None,
    include_custom_time: bool = False,
    blob_allowed: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    counts = _empty_bucket_counts(bucket, include_custom_time=include_custom_time)
    counts["unverified"] = 0
    for page, capped in _iter_limited_pages(
        client,
        bucket,
        prefixes,
        page_size=STAGING_PAGE_SIZE,
        scan_limit=STAGING_SCAN_LIMIT,
        blob_allowed=blob_allowed,
    ):
        if guard is not None:
            guard.check()
        if page:
            _accumulate_counts(counts, uid, page, include_custom_time=include_custom_time)
            with _patch_pool() as pool:
                _, failures = _run_patch_batch(page, lambda b: _marker_valid(proof_client, uid, bucket, b), pool)
            counts["unverified"] += len(failures)
        if capped:
            counts["capped"] = True
            break
    return counts


def _patch_blob(
    blob: Any,
    uid: str,
    bucket: str,
    guard: hold_objects.Guard,
    *,
    placement: tuple[ActionContext, datetime] | None = None,
) -> bool:
    metadata: dict[str, Any] = blob.metadata or {}
    try:
        if placement:
            ctx, now = placement
            if any(key in metadata for key in STAGING_METADATA_KEYS) and not _ours(blob, uid):
                return False
            prior = metadata.get(STAGING_PRIOR_HOLD_KEY) if _ours(blob, uid) else str(bool(blob.temporary_hold))
            marker = {
                STAGING_MARKER_KEY: STAGING_MARKER,
                "legal_hold_uid": uid,
                "legal_hold_ticket": ctx.ticket,
                "legal_hold_placed_at": now.isoformat(),
                STAGING_PRIOR_HOLD_KEY: prior,
            }
        else:
            marker = {key: metadata.get(key) for key in STAGING_METADATA_KEYS}
        if _exact(blob.name):
            return hold_objects.patch(guard, bucket, blob, marker, release=placement is None)
        blob.metadata = marker if placement else {key: None for key in STAGING_METADATA_KEYS}
        blob.temporary_hold = True if placement else marker[STAGING_PRIOR_HOLD_KEY] == "True"
        guard.begin_writes()
        try:
            blob.patch(
                if_generation_match=blob.generation, if_metageneration_match=blob.metageneration, retry=None, timeout=30
            )
        except PreconditionFailed:
            return False
        except BaseException:
            guard.uncertain = True
            raise
    except Exception:  # noqa: BLE001 - fail the action after protecting independent objects
        return False
    return True


def _run_patch_batch(
    blobs: list[Any], fn: Callable[[Any], bool], pool: ThreadPoolExecutor | None
) -> tuple[int, list[str]]:
    """Patch a bounded page of blobs using ``pool``; return ``(succeeded, failed_blob_names)``."""
    if not blobs:
        return 0, []
    if pool is None or len(blobs) == 1:
        results = [fn(blob) for blob in blobs]
    else:
        results = list(pool.map(fn, blobs))
    ok = 0
    failed_names: list[str] = []
    for blob, succeeded in zip(blobs, results):
        if succeeded:
            ok += 1
        else:
            failed_names.append(blob.name)
    return ok, failed_names


def _patch_pool() -> Any:
    if STAGING_PATCH_WORKERS <= 1:
        return nullcontext(None)
    return ThreadPoolExecutor(max_workers=STAGING_PATCH_WORKERS)


def _hold_prefixes_into(
    client: Any,
    uid: str,
    ctx: ActionContext,
    bucket: str,
    prefixes: tuple[str, ...],
    now: datetime,
    guard: hold_objects.Guard,
    *,
    state: dict[str, Any],
    remaining_limit: int | None,
    urgent_only: bool = False,
    skip_names: set[str] | None = None,
    count_scan: bool = True,
    include_custom_time: bool = False,
    blob_allowed: Callable[[str], bool] | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[bool, set[str]]:
    """Stream ``prefixes`` and patch unheld objects into mutable ``state``; returns ``(has_deferred, failed_names)``."""
    has_deferred = False
    failed_names_all: set[str] = set()
    with _patch_pool() as pool:
        try:
            for page, capped in _iter_limited_pages(
                client,
                bucket,
                prefixes,
                page_size=STAGING_PAGE_SIZE,
                scan_limit=remaining_limit,
                blob_allowed=blob_allowed,
            ):
                guard.check()
                if page:
                    if count_scan:
                        _accumulate_counts(state, uid, page, include_custom_time=include_custom_time)
                    to_patch: list[Any] = []
                    marked: list[Any] = []
                    for blob in page:
                        if skip_names and blob.name in skip_names:
                            continue
                        if _ours(blob, uid) and getattr(blob, "temporary_hold", False):
                            if count_scan:
                                marked.append(blob)
                            continue
                        if urgent_only:
                            if getattr(blob, "custom_time", None) is not None:
                                to_patch.append(blob)
                            else:
                                has_deferred = True
                        else:
                            to_patch.append(blob)
                    verified, missing = _run_patch_batch(
                        marked, lambda b: _marker_valid(guard.client, uid, bucket, b), pool
                    )
                    state["already_held"] += verified
                    state["failed"] += len(missing)
                    state["unverified"] = state.get("unverified", 0) + len(missing)
                    ok, failed_names = _run_patch_batch(
                        to_patch,
                        lambda b: _patch_blob(b, uid, bucket, guard, placement=(ctx, now)),
                        pool,
                    )
                    state["held"] += ok
                    state["failed"] += len(failed_names)
                    if not count_scan:
                        # Pass 2 may encounter blobs uploaded or altered after Pass 1; keep counts coherent.
                        state["objects"] = max(
                            state["objects"], state["held"] + state["already_held"] + state["failed"]
                        )
                    failed_names_all.update(failed_names)
                if capped:
                    state["capped"] = True
                    break
        finally:
            if on_progress is not None:
                on_progress(state)
    return has_deferred, failed_names_all


def _release_bucket_prefixes(
    client: Any,
    uid: str,
    bucket: str,
    prefixes: tuple[str, ...],
    guard: hold_objects.Guard,
    *,
    state: dict[str, Any] | None = None,
    include_custom_time: bool = False,
    blob_allowed: Callable[[str], bool] | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Paginate ``prefixes`` and clear only this hold's markers; operational holds stay intact."""
    if state is None:
        state = {
            **_empty_bucket_counts(bucket, include_custom_time=include_custom_time),
            "released": 0,
            "failed": 0,
        }
    with _patch_pool() as pool:
        try:
            for page, capped in _iter_limited_pages(
                client,
                bucket,
                prefixes,
                page_size=STAGING_PAGE_SIZE,
                scan_limit=STAGING_SCAN_LIMIT,
                blob_allowed=blob_allowed,
            ):
                guard.check()
                if page:
                    _accumulate_counts(state, uid, page, include_custom_time=include_custom_time)
                    to_release: list[Any] = []
                    for blob in page:
                        owned = _ours(blob, uid)
                        # Exact releases verify their manifest inside patch(), immediately before writing.
                        if not (owned and _exact(blob.name)) and not _marker_valid(guard.client, uid, bucket, blob):
                            state["failed"] += 1
                        elif owned:
                            to_release.append(blob)
                    ok, failed_names = _run_patch_batch(to_release, lambda b: _patch_blob(b, uid, bucket, guard), pool)
                    state["released"] += ok
                    state["failed"] += len(failed_names)
                if capped:
                    state["capped"] = True
                    break
        finally:
            if on_progress is not None:
                on_progress(state)
    return state


def _playback_counts(
    storage_client: Any, uid: str, *, proof_client: Any, guard: hold_objects.Guard | None = None
) -> dict[str, Any]:
    counts = _empty_bucket_counts("playback")
    counts["unverified"] = 0
    for bucket in _playback_buckets():
        part = _scan_bucket_counts(
            storage_client, uid, bucket, (f"playback/{uid}/",), proof_client=proof_client, guard=guard
        )
        counts["unverified"] += part["unverified"]
        for key in ("objects", "bytes", "legal_held", "marked_without_hold", "operational_temporary_holds"):
            counts[key] += part[key]
        counts["capped"] |= part["capped"]
    return counts


def _apply_playback(
    storage_client: Any,
    guard: hold_objects.Guard,
    uid: str,
    ctx: ActionContext,
    record: ActionRecord,
    errors: list[str],
    *,
    placement: datetime | None = None,
) -> dict[str, Any]:
    counts = {**_empty_bucket_counts("playback"), "failed": 0, "released": 0, "held": 0, "already_held": 0}
    for bucket in _playback_buckets():
        try:
            prefixes = (f"playback/{uid}/",)
            if placement is not None:
                _hold_prefixes_into(
                    storage_client,
                    uid,
                    ctx,
                    bucket,
                    prefixes,
                    placement,
                    guard,
                    state=counts,
                    remaining_limit=STAGING_SCAN_LIMIT,
                )
            else:
                _release_bucket_prefixes(storage_client, uid, bucket, prefixes, guard, state=counts)
        except Exception as exc:  # noqa: BLE001 - independent lifecycle roots must still run
            errors.append(f"playback ({type(exc).__name__})")
            record.summary["playback_error"] = type(exc).__name__
    if placement is not None:
        _record_place_bucket_summary(record, "playback", counts)
    else:
        _record_release_bucket_summary(record, "playback", counts)
    return counts


def _audit(ctx: ActionContext, review_by: datetime | None) -> dict[str, Any]:
    return {"ticket": ctx.ticket, "reason": ctx.reason, "actor": ctx.actor, "agent": ctx.agent, "review_by": review_by}


def status(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    storage_client = _storage_client()
    state = _state(client, args.uid)
    hold = state["hold"] or {}
    staging = _scan_bucket_counts(
        storage_client, args.uid, _staging_bucket(), _staging_prefixes(args.uid), proof_client=client
    )
    syncing_local = _scan_bucket_counts(
        storage_client,
        args.uid,
        _syncing_local_bucket(),
        _syncing_local_prefixes(args.uid),
        proof_client=client,
        include_custom_time=True,
        blob_allowed=lambda name: _syncing_local_blob_owned(name, args.uid),
    )
    playback = _playback_counts(storage_client, args.uid, proof_client=client)
    record.summary = {
        "playback_objects": playback["objects"],
        "playback_legal_held": playback["legal_held"],
        "playback_capped": playback["capped"],
        "hold_exists": state["hold"] is not None,
        "active": hold.get("active") is True,
        "staging_objects": staging["objects"],
        "staging_legal_held": staging["legal_held"],
        "staging_capped": staging["capped"],
        "syncing_local_objects": syncing_local["objects"],
        "syncing_local_legal_held": syncing_local["legal_held"],
        "syncing_local_capped": syncing_local["capped"],
    }
    return {"uid": args.uid, **state, "playback": playback, "staging": staging, "syncing_local": syncing_local}


def _record_place_bucket_summary(
    record: ActionRecord, prefix: str, state: dict[str, Any], *, include_custom_time: bool = False
) -> None:
    record.summary[f"{prefix}_objects"] = state["objects"]
    record.summary[f"{prefix}_already_held"] = state["already_held"]
    record.summary[f"{prefix}_unverified"] = state.get("unverified", 0)
    record.summary[f"{prefix}_held"] = state["held"]
    record.summary[f"{prefix}_failed"] = state["failed"]
    record.summary[f"{prefix}_capped"] = state["capped"]
    if include_custom_time:
        record.summary[f"{prefix}_custom_time"] = state["custom_time_objects"]


def _record_release_bucket_summary(record: ActionRecord, prefix: str, state: dict[str, Any]) -> None:
    record.summary[f"{prefix}_marked"] = state["legal_held"] + state["marked_without_hold"]
    record.summary[f"{prefix}_released"] = state["released"]
    record.summary[f"{prefix}_failed"] = state["failed"]
    record.summary[f"{prefix}_capped"] = state["capped"]


def _write_fence(guard: hold_objects.Guard, ctx: ActionContext, now: datetime, *, review_by: datetime | None) -> None:
    guard.begin_writes()
    try:
        legal_holds.place_legal_hold(
            guard.uid,
            issuer=HOLD_ISSUER,
            active=not guard.releasing,
            firestore_client=guard.client,
            now=now,
            audit=_audit(ctx, review_by),
        )
    except legal_holds.DestructiveOperationInProgress:
        raise
    except BaseException:
        guard.uncertain = True
        raise


def place(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    if not args.uid or "/" in args.uid:
        raise HoldCommandError("invalid hold owner")
    _playback_buckets()
    with hold_objects.serialize(client, args.uid, record.action_id) if ctx.apply else nullcontext() as guard:
        return _place(args, ctx, record, client, guard)


def _place(
    args: argparse.Namespace, ctx: ActionContext, record: ActionRecord, client: Any, guard: hold_objects.Guard | None
) -> dict[str, Any]:
    storage_client = _storage_client()
    now = _now()
    review_by = _review_by(args.review_by, now)
    before = _state(client, args.uid)
    record.before_digest = digest(before["hold"])
    sync_allowed: Callable[[str], bool] = lambda name: _syncing_local_blob_owned(name, args.uid)  # noqa: E731
    if not ctx.apply:
        playback = _playback_counts(storage_client, args.uid, proof_client=client)
        staging = _scan_bucket_counts(
            storage_client, args.uid, _staging_bucket(), _staging_prefixes(args.uid), proof_client=client
        )
        syncing_local = _scan_bucket_counts(
            storage_client,
            args.uid,
            _syncing_local_bucket(),
            _syncing_local_prefixes(args.uid),
            proof_client=client,
            include_custom_time=True,
            blob_allowed=sync_allowed,
        )
        record.summary = {
            "already_active": (before["hold"] or {}).get("active") is True,
            "review_days": (review_by - now).days,
            "playback_objects": playback["objects"],
            "playback_already_held": playback["legal_held"],
            "playback_capped": playback["capped"],
            "staging_objects": staging["objects"],
            "staging_already_held": staging["legal_held"],
            "staging_capped": staging["capped"],
            "syncing_local_objects": syncing_local["objects"],
            "syncing_local_already_held": syncing_local["legal_held"],
            "syncing_local_custom_time": syncing_local["custom_time_objects"],
            "syncing_local_capped": syncing_local["capped"],
        }
        return {
            "uid": args.uid,
            "dry_run": True,
            "playback": {**playback, "would_hold": playback["objects"] - playback["legal_held"]},
            "would_place": {"issuer": HOLD_ISSUER, "review_by": review_by},
            "staging": {**staging, "would_hold": staging["objects"] - staging["legal_held"]},
            "syncing_local": {**syncing_local, "would_hold": syncing_local["objects"] - syncing_local["legal_held"]},
            **before,
        }

    record.summary = {
        "already_active": (before["hold"] or {}).get("active") is True,
        "review_days": (review_by - now).days,
    }
    assert guard is not None
    _write_fence(guard, ctx, now, review_by=review_by)
    record.summary["hold_written"] = True
    after = _state(client, args.uid)
    record.after_digest = digest(after["hold"])
    _assert_fence(args.uid, client, expect_active=True)
    record.summary["fence_verified"] = True

    syncing_bucket = _syncing_local_bucket()
    staging_bucket = _staging_bucket()
    syncing_applied: dict[str, Any] = {
        **_empty_bucket_counts(syncing_bucket, include_custom_time=True),
        "held": 0,
        "already_held": 0,
        "failed": 0,
    }
    staging_applied: dict[str, Any] = {
        **_empty_bucket_counts(staging_bucket),
        "held": 0,
        "already_held": 0,
        "failed": 0,
    }
    bucket_errors: list[str] = []
    has_regular_syncing = False
    failed_urgent_syncing: set[str] = set()

    # Urgency order:
    # 1. syncing-local custom_time != None (daysSinceCustomTime: 0 Delete)
    # 2. session-staging and playback (including noncurrent generations)
    # 3. syncing-local regular objects (custom_time is None)
    # 4. staging owners/ (60-day Coldline / pipeline cleanup)
    try:
        has_regular_syncing, failed_urgent_syncing = _hold_prefixes_into(
            storage_client,
            args.uid,
            ctx,
            syncing_bucket,
            _syncing_local_prefixes(args.uid),
            now,
            guard,
            state=syncing_applied,
            remaining_limit=STAGING_SCAN_LIMIT,
            urgent_only=True,
            count_scan=True,
            include_custom_time=True,
            blob_allowed=sync_allowed,
            on_progress=lambda st: _record_place_bucket_summary(record, "syncing_local", st, include_custom_time=True),
        )
    except Exception as exc:  # noqa: BLE001 - continue protecting staging; audit + fail loudly afterwards
        bucket_errors.append(f"syncing-local ({type(exc).__name__})")
        record.summary["syncing_local_error"] = type(exc).__name__

    try:
        _hold_prefixes_into(
            storage_client,
            args.uid,
            ctx,
            staging_bucket,
            _session_staging_prefixes(args.uid),
            now,
            guard,
            state=staging_applied,
            remaining_limit=STAGING_SCAN_LIMIT,
            count_scan=True,
            on_progress=lambda st: _record_place_bucket_summary(record, "staging", st),
        )
    except Exception as exc:  # noqa: BLE001 - audit committed progress and report failure
        bucket_errors.append(f"staging session-staging ({type(exc).__name__})")
        record.summary["staging_error"] = type(exc).__name__

    playback = _apply_playback(storage_client, guard, args.uid, ctx, record, bucket_errors, placement=now)

    if has_regular_syncing and "syncing_local_error" not in record.summary:
        try:
            _hold_prefixes_into(
                storage_client,
                args.uid,
                ctx,
                syncing_bucket,
                _syncing_local_prefixes(args.uid),
                now,
                guard,
                state=syncing_applied,
                remaining_limit=STAGING_SCAN_LIMIT,
                urgent_only=False,
                skip_names=failed_urgent_syncing,
                count_scan=False,
                include_custom_time=True,
                blob_allowed=sync_allowed,
                on_progress=lambda st: _record_place_bucket_summary(
                    record, "syncing_local", st, include_custom_time=True
                ),
            )
        except Exception as exc:  # noqa: BLE001 - continue protecting staging owners; audit + fail loudly
            bucket_errors.append(f"syncing-local ({type(exc).__name__})")
            record.summary["syncing_local_error"] = type(exc).__name__

    if not staging_applied["capped"] and "staging_error" not in record.summary:
        remaining_staging = (
            None if STAGING_SCAN_LIMIT is None else max(0, STAGING_SCAN_LIMIT - staging_applied["objects"])
        )
        try:
            _hold_prefixes_into(
                storage_client,
                args.uid,
                ctx,
                staging_bucket,
                _owner_staging_prefixes(args.uid),
                now,
                guard,
                state=staging_applied,
                remaining_limit=remaining_staging,
                count_scan=True,
                on_progress=lambda st: _record_place_bucket_summary(record, "staging", st),
            )
        except Exception as exc:  # noqa: BLE001 - audit committed progress and report failure
            bucket_errors.append(f"staging owners ({type(exc).__name__})")
            record.summary["staging_error"] = type(exc).__name__

    total_failed = staging_applied["failed"] + syncing_applied["failed"] + playback["failed"]
    any_capped = staging_applied["capped"] or syncing_applied["capped"] or playback["capped"]
    if total_failed or any_capped or bucket_errors:
        if any(record.summary.get(f"{label}_unverified") for label in ("staging", "playback", "syncing_local")):
            raise HoldCommandError("unverified existing markers or missing manifest; reconcile before retry")
        if guard.uncertain:
            raise HoldCommandError("uncertain storage hold outcome; reconcile before retry")
        err_suffix = f" and storage errors on {', '.join(bucket_errors)}" if bucket_errors else ""
        raise HoldCommandError(
            f"the account hold is placed but {playback['failed']} playback, {staging_applied['failed']} staging and "
            f"{syncing_applied['failed']} syncing-local object(s) could not be held"
            f"{' and a storage scan hit its cap' if any_capped else ''}{err_suffix}; rerun hold place (idempotent)"
        )
    return {
        "uid": args.uid,
        "placed": True,
        "playback": playback,
        "staging": staging_applied,
        "syncing_local": syncing_applied,
        **after,
    }


def release(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    if not args.uid or "/" in args.uid:
        raise HoldCommandError("invalid hold owner")
    _playback_buckets()
    with hold_objects.serialize(client, args.uid, record.action_id) if ctx.apply else nullcontext() as guard:
        return _release(args, ctx, record, client, guard)


def _release(
    args: argparse.Namespace, ctx: ActionContext, record: ActionRecord, client: Any, guard: hold_objects.Guard | None
) -> dict[str, Any]:
    storage_client = _storage_client()
    before = _state(client, args.uid)
    hold = before["hold"]
    active = bool(hold) and hold.get("active") is True
    record.before_digest = digest(hold)
    sync_allowed: Callable[[str], bool] = lambda name: _syncing_local_blob_owned(name, args.uid)  # noqa: E731

    try:
        playback = _playback_counts(storage_client, args.uid, proof_client=client, guard=guard)
        staging = _scan_bucket_counts(
            storage_client, args.uid, _staging_bucket(), _staging_prefixes(args.uid), proof_client=client, guard=guard
        )
        syncing_local = _scan_bucket_counts(
            storage_client,
            args.uid,
            _syncing_local_bucket(),
            _syncing_local_prefixes(args.uid),
            include_custom_time=True,
            blob_allowed=sync_allowed,
            proof_client=client,
            guard=guard,
        )
    except Exception as exc:
        record.summary["precheck_error"] = type(exc).__name__
        raise HoldCommandError("release precheck incomplete; account hold unchanged") from None
    playback_marked = playback["legal_held"] + playback["marked_without_hold"]
    staging_marked = staging["legal_held"] + staging["marked_without_hold"]
    syncing_marked = syncing_local["legal_held"] + syncing_local["marked_without_hold"]
    any_capped = staging["capped"] or syncing_local["capped"] or playback["capped"]
    if playback["unverified"] or staging["unverified"] or syncing_local["unverified"]:
        record.summary.update(
            playback_unverified=playback["unverified"],
            staging_unverified=staging["unverified"],
            syncing_local_unverified=syncing_local["unverified"],
        )
        raise HoldCommandError(
            f"unverified hold evidence for {playback['unverified']} playback, {staging['unverified']} staging and "
            f"{syncing_local['unverified']} syncing-local object(s); reconcile before release"
        )
    if not ctx.apply:
        # A released hold whose storage cleanup did not finish (or was capped) can be released again for cleanup alone.
        if not active and not (staging_marked + syncing_marked + playback_marked) and not any_capped:
            raise HoldCommandError("no active legal hold to release")
        record.summary = {
            "was_active": active,
            "playback_marked": playback_marked,
            "playback_capped": playback["capped"],
            "staging_marked": staging_marked,
            "staging_capped": staging["capped"],
            "syncing_local_marked": syncing_marked,
            "syncing_local_capped": syncing_local["capped"],
        }
        return {
            "uid": args.uid,
            "dry_run": True,
            "would_release": active,
            "playback": {**playback, "would_release": playback_marked},
            "staging": {**staging, "would_release": staging_marked},
            "syncing_local": {**syncing_local, "would_release": syncing_marked},
            **before,
        }

    if any_capped:
        raise HoldCommandError("release precheck hit its scan cap; account hold unchanged")
    if not active and (not hold or not hold.get("released_at")):
        raise HoldCommandError("no active legal hold to release")
    assert guard is not None
    guard.authorize_release()
    record.summary = {"was_active": active}
    if active:
        _write_fence(guard, ctx, _now(), review_by=None)
        record.summary["hold_written"] = True
        after = _state(client, args.uid)
    else:
        after = before
    record.after_digest = digest(after["hold"])
    _assert_fence(args.uid, client, expect_active=False)
    record.summary["fence_verified"] = True

    # Account fence first: a storage object is never released while the account hold still stands.
    staging_cleared: dict[str, Any] = {**_empty_bucket_counts(_staging_bucket()), "released": 0, "failed": 0}
    syncing_cleared: dict[str, Any] = {
        **_empty_bucket_counts(_syncing_local_bucket(), include_custom_time=True),
        "released": 0,
        "failed": 0,
    }
    bucket_errors: list[str] = []

    try:
        _release_bucket_prefixes(
            storage_client,
            args.uid,
            _staging_bucket(),
            _staging_prefixes(args.uid),
            guard,
            state=staging_cleared,
            on_progress=lambda st: _record_release_bucket_summary(record, "staging", st),
        )
    except Exception as exc:  # noqa: BLE001 - continue releasing syncing-local; audit committed counts
        bucket_errors.append(f"staging ({type(exc).__name__})")
        record.summary["staging_error"] = type(exc).__name__

    try:
        _release_bucket_prefixes(
            storage_client,
            args.uid,
            _syncing_local_bucket(),
            _syncing_local_prefixes(args.uid),
            guard,
            state=syncing_cleared,
            include_custom_time=True,
            blob_allowed=sync_allowed,
            on_progress=lambda st: _record_release_bucket_summary(record, "syncing_local", st),
        )
    except Exception as exc:  # noqa: BLE001 - audit committed counts and report failure
        bucket_errors.append(f"syncing-local ({type(exc).__name__})")
        record.summary["syncing_local_error"] = type(exc).__name__

    playback = _apply_playback(storage_client, guard, args.uid, ctx, record, bucket_errors)
    total_marked = (
        playback["legal_held"]
        + playback["marked_without_hold"]
        + staging_cleared["legal_held"]
        + staging_cleared["marked_without_hold"]
        + syncing_cleared["legal_held"]
        + syncing_cleared["marked_without_hold"]
    )
    total_failed = staging_cleared["failed"] + syncing_cleared["failed"] + playback["failed"]
    any_capped = staging_cleared["capped"] or syncing_cleared["capped"] or playback["capped"]

    if total_marked != playback_marked + staging_marked + syncing_marked:
        bucket_errors.append("marker count changed after precheck")
    if not active and total_marked == 0 and not any_capped and not bucket_errors:
        raise HoldCommandError("no active legal hold to release")
    if total_failed or any_capped or bucket_errors:
        if guard.uncertain:
            raise HoldCommandError("uncertain storage hold outcome; reconcile before retry")
        err_suffix = f" and storage errors on {', '.join(bucket_errors)}" if bucket_errors else ""
        raise HoldCommandError(
            f"the account hold is released but {playback['failed']} playback, {staging_cleared['failed']} staging and "
            f"{syncing_cleared['failed']} syncing-local object(s) kept the legal hold"
            f"{' and a storage scan hit its cap' if any_capped else ''}{err_suffix}; rerun hold release (idempotent)"
        )
    deferred = after["held_deferred_deletes"]
    record.summary["held_deferred_without_erasure"] = deferred["without_armed_erasure"]
    notes: list[str] = []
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
    return {
        "uid": args.uid,
        "released": True,
        "follow_up": follow_up,
        "playback": playback,
        "staging": staging_cleared,
        "syncing_local": syncing_cleared,
        **after,
    }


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
