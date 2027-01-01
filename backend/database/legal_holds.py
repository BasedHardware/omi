"""Server-owned legal-hold and destructive-operation coordination.

Every supported destructive path and the legal-hold writer contend on the
same per-account gate document. This gives the system a real linearization
point: either an active hold is committed first and deletion cannot start, or
deletion owns the gate and a later hold placement is rejected until its
outcome is known. User-facing routes never write either authority document.
"""

from __future__ import annotations

import hashlib
import logging
import random
import time
from collections.abc import Set as AbstractSet
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator
from uuid import uuid4

from google.api_core.exceptions import Aborted, GoogleAPICallError
from google.cloud.firestore_v1 import transactional

from database import rpc_deadline
from database.account_deletion_marker import account_deletion_firestore_client
from database.account_deletion_policy import (
    account_deletion_blocks_access,
    account_deletion_marker_blocks_access,
    normalize_account_deletion_status,
)
from database.fsr_read_cache import cache_writer
from database import privacy_check_metrics as metrics
from database import live_privacy_lease
from database.privacy_negative_cache import decide

logger = logging.getLogger(__name__)

LEGAL_HOLDS_COLLECTION = "legal_holds"
LEGAL_HOLD_DELETION_GATES_COLLECTION = "legal_hold_deletion_gates"
# Go workers and Python background cleanup hold this gate for a few seconds while they erase data.
# Only hold placement reads it, so it never blocks a user's writes (backend-go docstore/erase_gate.go).
GO_SESSION_ERASE_GATES_COLLECTION = "go_session_erase_gates"
_ERASE_GATE_MAX_SECONDS = 60
# Same life as Go's EraseGateLife. Every erase renews it.
_ERASE_GATE_SECONDS = 20.0
# Connect and read each get this long, so one erase call fits twice inside the gate.
ERASE_RPC_SECONDS = 5.0
# The server refused the request, so it cannot land later. A timeout or cancellation proves nothing.
_REFUSED_ERASE_CODES = frozenset({400, 401, 403, 404, 409, 412, 429})
LEGAL_HOLD_SCHEMA_VERSION = "legal_hold.v1"
LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION = "legal_hold_deletion_gate.v1"
_AUTHORIZED_ISSUERS = frozenset({"admin", "legal_hold_service"})
_GATE_STATES = frozenset({"running", "failed", "completed"})
_DREAM_RETRYABLE_GATE_KINDS = frozenset(
    {"explicit_memory_deletion", "retention_cleanup", "audio_conversation_deletion"}
)
# A gate row whose holder crashed before finishing would otherwise block that
# account forever. Except for recoverable audio purges, a "running" gate
# older than this bound is treated as abandoned — acquire may take it over and
# fences stop honoring it. Real destructive operations finish in minutes; the
# bound is deliberately generous so it can never race a live wipe.
GATE_STALE_AFTER_SECONDS = 6 * 60 * 60
AUDIO_GATE_KIND = "audio_conversation_deletion"
# A due time for transactional recovery, never permission to ignore a live gate.
AUDIO_RECOVERY_DELAY = timedelta(seconds=90)
_AUDIO_PARENT: ContextVar[UnitAuthority | None] = ContextVar("audio_prefix_parent", default=None)
_AUDIO_PURGE: ContextVar[UnitAuthority | None] = ContextVar("audio_prefix_purge", default=None)
# Historical kind written by provider-write paths in earlier builds of this
# branch. Writers now use ``external_write_fence`` and never own the gate, so
# a lingering "running" row of this kind is always an abandoned artifact.
_OBSOLETE_WRITER_GATE_KIND = "external_data_write"
_ACTIVE_GATE: ContextVar[tuple[str, str, str] | None] = ContextVar("active_legal_hold_deletion_gate", default=None)
# The account wipe's acquired gate, visible only to journal erasure (``journal_erasure_unit``) so
# every other ``_ACTIVE_GATE`` consumer keeps its behaviour inside the wipe.
_ACCOUNT_WIPE_GATE: ContextVar[tuple[str, str] | None] = ContextVar("account_wipe_deletion_gate", default=None)
# Backoff between acquisition attempts while a same-kind peer holds the gate.
_GATE_WAIT_BACKOFF_SECONDS = (0.1, 0.2, 0.4, 0.5)
# Bounded destructive units (background purges): body RPC deadline, total hold incl.
# release, and the gate document's own expiry, all from the winning attempt's start.
# The expiry leaves 2 s for clock skew and stays far inside the 20 s foreground wait.
UNIT_BODY_SECONDS = 5.0
UNIT_HOLD_SECONDS = 8.0
UNIT_EXPIRY_SECONDS = 10.0
UNIT_RELEASE_RETRY_SECONDS = 0.2
# Settling a remote erasure whose outcome is unknown, and clearing its mark, after the body deadline.
UNIT_REMOTE_RESOLVE_ATTEMPTS = 2
UNIT_REMOTE_RESOLVE_SECONDS = 3.0
UNIT_REMOTE_CLEAR_SECONDS = 3.0
# A gate held this long by an unknown remote outcome is settled by the next run.
UNIT_REMOTE_STUCK_SECONDS = 60.0
_gate_wait_sleep = time.sleep
_gate_wait_clock = time.monotonic
_RELEASE_CONTENTION_ATTEMPTS = 5


def _gate_wait_jitter() -> float:
    return random.uniform(0.0, 0.1)


_EXTERNAL_TRANSACTION: ContextVar[tuple[str, Any, Any] | None] = ContextVar("external_write_transaction", default=None)


class LegalHoldAuthorityUnavailable(RuntimeError):
    """The server cannot prove that destructive deletion is permitted."""


class LegalHoldActive(RuntimeError):
    """A server/admin-owned active legal hold blocks destructive deletion."""


class DestructiveOperationInProgress(RuntimeError):
    """Another destructive operation owns the account gate."""


class DestructiveGateTakeover(RuntimeError):
    """The active holder lost its authority and must stop destructive work."""


def _document(client: Any, path: str) -> Any:
    collection_name, document_id = path.split("/", 1)
    document = getattr(client, "document", None)
    if callable(document):
        return document(path)
    collection = getattr(client, "collection", None)
    if callable(collection):
        collection_ref: Any = collection(collection_name)
        return collection_ref.document(document_id)
    raise LegalHoldAuthorityUnavailable("Firestore document authority is unavailable")


def _snapshot_payload(snapshot: Any, *, label: str) -> dict[str, Any] | None:
    exists = getattr(snapshot, "exists", None)
    if not isinstance(exists, bool):
        raise LegalHoldAuthorityUnavailable(f"{label} existence state is malformed")
    if not exists:
        return None
    try:
        payload = snapshot.to_dict() or {}
    except Exception as exc:  # noqa: BLE001 - authority reads fail closed
        raise LegalHoldAuthorityUnavailable(f"{label} is unreadable") from exc
    if not isinstance(payload, dict):
        raise LegalHoldAuthorityUnavailable(f"{label} is malformed")
    return payload


def validate_legal_hold_snapshot(snapshot: Any) -> dict[str, Any] | None:
    payload = _snapshot_payload(snapshot, label="legal-hold authority")
    if payload is None:
        return None
    if payload.get("schema_version") != LEGAL_HOLD_SCHEMA_VERSION:
        raise LegalHoldAuthorityUnavailable("legal-hold authority schema is unsupported")
    if payload.get("issuer") not in _AUTHORIZED_ISSUERS:
        raise LegalHoldAuthorityUnavailable("legal-hold authority issuer is not trusted")
    if not isinstance(payload.get("active"), bool):
        raise LegalHoldAuthorityUnavailable("legal-hold authority active state is malformed")
    return payload


def _validated_gate(snapshot: Any) -> dict[str, Any] | None:
    payload = _snapshot_payload(snapshot, label="legal-hold deletion gate")
    if payload is None:
        return None
    if payload.get("schema_version") != LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION:
        raise LegalHoldAuthorityUnavailable("legal-hold deletion gate schema is unsupported")
    if payload.get("state") not in _GATE_STATES:
        raise LegalHoldAuthorityUnavailable("legal-hold deletion gate state is malformed")
    for key in ("uid", "kind", "token"):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise LegalHoldAuthorityUnavailable(f"legal-hold deletion gate {key} is malformed")
    started_at = payload.get("started_at")
    if not isinstance(started_at, datetime) or started_at.tzinfo is None or started_at.utcoffset() is None:
        raise LegalHoldAuthorityUnavailable("legal-hold deletion gate timestamp is malformed")
    expires_at = payload.get("expires_at")
    if expires_at is not None and (
        not isinstance(expires_at, datetime) or expires_at.tzinfo is None or expires_at.utcoffset() is None
    ):
        raise LegalHoldAuthorityUnavailable("legal-hold deletion gate expiry is malformed")
    return payload


def _gate_blocks(gate: dict[str, Any] | None, now: datetime, *, kind: str | None = None) -> bool:
    """Block live work of a different kind; untyped fences stay conservative."""

    if gate is None or gate["state"] != "running":
        return False
    if gate["kind"] == _OBSOLETE_WRITER_GATE_KIND:
        return False
    age_seconds = (now - gate["started_at"]).total_seconds()
    if gate.get("remote_inflight"):
        # An erasure whose outcome is unknown may still land: no expiry and no
        # stale bound ever transfers authority; only settlement clears it.
        if age_seconds >= GATE_STALE_AFTER_SECONDS:
            logger.error(
                "event=destructive_gate_remote_unresolved owner_hash=%s kind=%s age_seconds=%d",
                hashlib.sha256(gate["uid"].encode()).hexdigest()[:12],
                gate["kind"],
                int(age_seconds),
            )
        return True
    expires_at = gate.get("expires_at")
    if expires_at is not None and now >= expires_at:
        # Past a bounded unit's expiry its Firestore erasures are fenced by token, so a successor is safe.
        return False
    return age_seconds < GATE_STALE_AFTER_SECONDS


def _erase_gate_live(snapshot: Any, now: datetime) -> bool:
    """A live gate only. An expired, malformed or far-future one must never block a hold for good."""

    if not snapshot.exists:
        return False
    gate = snapshot.to_dict() or {}
    expires_at = gate.get("expires_at")
    if gate.get("state") != "running" or not isinstance(expires_at, datetime) or expires_at.utcoffset() is None:
        return False
    return 0 < (expires_at - now).total_seconds() <= _ERASE_GATE_MAX_SECONDS


def _gate_owned_by_this_context(gate: dict[str, Any] | None, uid: str) -> bool:
    """The running gate is the one this request acquired: its own cleanup is not a rival writer."""

    active = _ACTIVE_GATE.get()
    return gate is not None and gate["uid"] == uid and active == (uid, gate["kind"], gate["token"])


def _assert_hold_inactive(snapshot: Any) -> None:
    hold = validate_legal_hold_snapshot(snapshot)
    if hold is not None and hold["active"] is True:
        raise LegalHoldActive("destructive deletion is blocked by an active legal hold")


@dataclass
class _BackgroundErase:
    uid: str
    token: str
    client: Any
    unanswered: bool = False


_BACKGROUND_ERASE: ContextVar[_BackgroundErase | None] = ContextVar("background_erase_gate", default=None)


@transactional
def _background_erase_transaction(tx: Any, client: Any, uid: str, token: str, now: datetime, renew: bool) -> None:
    gate_ref = _document(client, f"{GO_SESSION_ERASE_GATES_COLLECTION}/{uid}")
    _assert_hold_inactive(_document(client, f"{LEGAL_HOLDS_COLLECTION}/{uid}").get(transaction=tx))
    account = _validated_gate(_document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}").get(transaction=tx))
    current = gate_ref.get(transaction=tx)
    if _gate_blocks(account, now):
        raise DestructiveOperationInProgress("another destructive operation owns the account gate")
    live = _erase_gate_live(current, now)
    ours = live and (current.to_dict() or {}).get("token") == token
    if renew and not ours:
        raise DestructiveGateTakeover("background erase gate expired or changed owner")
    if live and not ours:
        raise DestructiveOperationInProgress("another session or background erase is running")
    tx.set(
        gate_ref,
        {
            "schema_version": LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
            "uid": uid,
            "kind": "background_erase",
            "token": token,
            "state": "running",
            "started_at": now,
            "finished_at": None,
            "expires_at": now + timedelta(seconds=_ERASE_GATE_SECONDS),
        },
    )


@transactional
def _release_background_erase_transaction(tx: Any, client: Any, uid: str, token: str) -> None:
    gate_ref = _document(client, f"{GO_SESSION_ERASE_GATES_COLLECTION}/{uid}")
    if (_snapshot_payload(gate_ref.get(transaction=tx), label="erase gate") or {}).get("token") == token:
        tx.delete(gate_ref)


def _hold_background_erase_gate(uid: str, token: str, client: Any, *, renew: bool) -> None:
    started = time.monotonic()
    _background_erase_transaction(client.transaction(), client, uid, token, datetime.now(timezone.utc), renew)
    if time.monotonic() - started > _ERASE_GATE_SECONDS - 2 * ERASE_RPC_SECONDS:
        raise DestructiveOperationInProgress("background erase gate has too little time left")


@contextmanager
def background_erase_gate(uid: str, *, firestore_client: Any | None = None) -> Iterator[None]:
    """Keep a new hold out during background cleanup without refusing the owner's writes.

    ``destructive_operation_gate`` also refuses live audio, so only an erase the
    owner asked for may take it. Call ``assert_background_erase_permitted``
    before each erase and send it inside ``background_erase_request``.
    """
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    erase = _BackgroundErase(uid, uuid4().hex, client)
    _hold_background_erase_gate(uid, erase.token, client, renew=False)
    reset = _BACKGROUND_ERASE.set(erase)
    try:
        yield
    finally:
        _BACKGROUND_ERASE.reset(reset)
        # A refusal must not keep the owner's other cleanup waiting for the gate to expire.
        if not erase.unanswered:
            with suppress(Exception):
                _release_background_erase_transaction(client.transaction(), client, uid, erase.token)


@contextmanager
def background_erase_request(uid: str) -> Iterator[None]:
    """Send one erase. Without an answer it may still land, so its gate is left to expire."""
    erase = _BACKGROUND_ERASE.get()
    if erase is None or erase.uid != uid:
        yield
        return
    erase.unanswered = True
    try:
        yield
    except GoogleAPICallError as error:
        erase.unanswered = error.code not in _REFUSED_ERASE_CODES
        raise
    erase.unanswered = False


def background_erase_active(uid: str) -> bool:
    erase = _BACKGROUND_ERASE.get()
    return erase is not None and erase.uid == uid


def assert_background_erase_permitted(uid: str) -> None:
    """Recheck the hold and this gate, and renew the gate, right before one erase."""
    erase = _BACKGROUND_ERASE.get()
    if erase is None or erase.uid != uid:
        raise LegalHoldAuthorityUnavailable("background erase gate is not active in this context")
    _hold_background_erase_gate(uid, erase.token, erase.client, renew=True)


def assert_account_deletion_permitted(uid: str, *, firestore_client: Any | None = None) -> None:
    """Point preflight for admission; irreversible work uses the transaction gate."""

    if not uid:
        raise LegalHoldAuthorityUnavailable("account deletion legal-hold lookup requires a uid")
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    try:
        snapshot = _document(client, f"{LEGAL_HOLDS_COLLECTION}/{uid}").get()
        _assert_hold_inactive(snapshot)
    except (LegalHoldActive, LegalHoldAuthorityUnavailable):
        raise
    except Exception as exc:  # noqa: BLE001 - fail closed on authority outage
        raise LegalHoldAuthorityUnavailable("legal-hold authority unavailable") from exc


# Optional audit fields an operator path records on the hold and on its event
# history. ``legal_hold.v1`` documents without them stay valid: the fence reads
# only ``schema_version``, ``issuer`` and ``active``.
LEGAL_HOLD_EVENTS_SUBCOLLECTION = "events"
_HOLD_AUDIT_FIELDS = frozenset({"ticket", "reason", "actor", "agent", "review_by"})


def _hold_audit_fields(audit: dict[str, Any] | None) -> dict[str, Any]:
    if not audit:
        return {}
    unknown = set(audit) - _HOLD_AUDIT_FIELDS
    if unknown:
        raise LegalHoldAuthorityUnavailable(f"legal-hold audit fields are unsupported: {sorted(unknown)}")
    clean: dict[str, Any] = {}
    for key, value in audit.items():
        if value is None:
            continue
        if key == "review_by":
            if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
                raise LegalHoldAuthorityUnavailable("legal-hold review_by must be a timezone-aware datetime")
        elif not isinstance(value, str) or not value.strip() or len(value) > 500:
            raise LegalHoldAuthorityUnavailable(f"legal-hold {key} must be a non-empty string")
        clean[key] = value
    return clean


@transactional
def _place_legal_hold_transaction(
    transaction: Any,
    client: Any,
    uid: str,
    issuer: str,
    active: bool,
    now: datetime,
    audit: dict[str, Any] | None = None,
    event_id: str | None = None,
) -> None:
    hold_ref = _document(client, f"{LEGAL_HOLDS_COLLECTION}/{uid}")
    gate_ref = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    account_ref = _document(client, f"account_deletions/{uid}")
    gate = _validated_gate(gate_ref.get(transaction=transaction))
    account = _snapshot_payload(account_ref.get(transaction=transaction), label="account deletion authority")
    if active and (_gate_blocks(gate, now) or (account is not None and account.get("wipe_status") == "running")):
        raise DestructiveOperationInProgress("legal hold cannot overtake deletion already in progress")
    if active:
        erase_ref = _document(client, f"{GO_SESSION_ERASE_GATES_COLLECTION}/{uid}")
        if _erase_gate_live(erase_ref.get(transaction=transaction), now):
            raise DestructiveOperationInProgress("session cleanup is running for this account; try again in a minute")
    payload: dict[str, Any] = {
        "schema_version": LEGAL_HOLD_SCHEMA_VERSION,
        "issuer": issuer,
        "active": active,
        "updated_at": now,
    }
    if audit:
        if active:
            payload.update({"ticket": audit.get("ticket"), "reason": audit.get("reason")})
            payload.update({"placed_by": audit.get("actor"), "placed_at": now})
            payload["review_by"] = audit.get("review_by")
        else:
            payload.update({"released_by": audit.get("actor"), "released_at": now})
            payload["release_reason"] = audit.get("reason")
    transaction.set(hold_ref, payload, merge=True)
    if audit and event_id:
        event_path = f"{LEGAL_HOLDS_COLLECTION}/{uid}/{LEGAL_HOLD_EVENTS_SUBCOLLECTION}/{event_id}"
        transaction.set(
            _document(client, event_path),
            {"action": "place" if active else "release", "issuer": issuer, "at": now, **audit},
        )


@cache_writer('legal_hold_fence_cache')
def place_legal_hold(
    uid: str,
    *,
    issuer: str,
    active: bool = True,
    firestore_client: Any | None = None,
    now: datetime | None = None,
    audit: dict[str, Any] | None = None,
) -> None:
    """Server/admin-only legal-hold writer coordinated with destructive work.

    ``audit`` (operator paths) records who placed or released the hold, for
    which ticket and why, on the hold document and as an append-only
    ``legal_holds/{uid}/events/{id}`` entry in the same transaction.
    """

    if not uid or issuer not in _AUTHORIZED_ISSUERS:
        raise LegalHoldAuthorityUnavailable("legal-hold placement authority is invalid")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise LegalHoldAuthorityUnavailable("legal-hold placement timestamp must be timezone-aware")
    clean_audit = _hold_audit_fields(audit)
    event_id = f"{current.strftime('%Y%m%dT%H%M%S%fZ')}-{uuid4().hex[:8]}" if clean_audit else None
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    _place_legal_hold_transaction(
        client.transaction(), client, uid, issuer, active, current, clean_audit or None, event_id
    )


def read_legal_hold(
    uid: str, *, firestore_client: Any | None = None, timeout: float | None = None, transaction: Any | None = None
) -> dict[str, Any] | None:
    """The validated hold document for ``uid``, or None when no hold was ever written.

    ``timeout`` makes it one attempt, for a caller that a person waits on.
    """

    if not uid:
        raise LegalHoldAuthorityUnavailable("legal-hold lookup requires a uid")
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    limits: dict[str, Any] = {} if timeout is None else {"timeout": timeout, "retry": None}
    if transaction is not None:
        limits["transaction"] = transaction
    return validate_legal_hold_snapshot(_document(client, f"{LEGAL_HOLDS_COLLECTION}/{uid}").get(**limits))


def list_legal_holds(
    *, active_only: bool = True, limit: int = 500, firestore_client: Any | None = None
) -> list[dict[str, Any]]:
    """Hold documents with their uid, for operator review (bounded by ``limit``)."""

    # The collection holds a handful of documents; a bounded scan keeps this an
    # operator-only read with no serving query or index to register.
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    holds: list[dict[str, Any]] = []
    for snapshot in client.collection(LEGAL_HOLDS_COLLECTION).limit(limit).stream():
        payload = snapshot.to_dict() or {}
        if active_only and payload.get("active") is not True:
            continue
        holds.append({"uid": snapshot.id, **payload})
    return holds


@transactional
def _acquire_destructive_operation_transaction(
    transaction: Any,
    client: Any,
    uid: str,
    kind: str,
    token: str,
    now: datetime,
    expires_at: datetime | None = None,
    recoverable_audio: bool = False,
) -> None:
    hold_ref = _document(client, f"{LEGAL_HOLDS_COLLECTION}/{uid}")
    gate_ref = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    if kind == "external_data_write":
        account_ref = _document(client, f"account_deletions/{uid}")
        account_snapshot = account_ref.get(transaction=transaction)
        account_payload = _snapshot_payload(account_snapshot, label="account deletion authority")
        account_status = normalize_account_deletion_status(
            marker_exists=account_payload is not None,
            raw_status=account_payload.get("wipe_status") if account_payload is not None else None,
        )
        if account_deletion_blocks_access(account_status):
            raise DestructiveOperationInProgress("external data write blocked by account deletion")
    else:
        _assert_hold_inactive(hold_ref.get(transaction=transaction))
    gate = _validated_gate(gate_ref.get(transaction=transaction))
    if gate is not None and gate["state"] == "running":
        if gate["uid"] == uid and gate["kind"] == kind and gate["token"] == token:
            return
        if _gate_blocks(gate, now):
            # ANY fresh running gate blocks — including same-kind. A replacing
            # token would let a peer's check-then-delete chunks run after a
            # legal hold lands (the original holder keeps deleting post-takeover
            # and post-hold). Same-kind overlap waits like every other kind;
            # abandoned (stale) and obsolete-kind gates still allow takeover.
            raise DestructiveOperationInProgress("another destructive operation owns the account gate")
    transaction.set(
        gate_ref,
        {
            "schema_version": LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
            "uid": uid,
            "kind": kind,
            "token": token,
            "state": "running",
            "started_at": now,
            "finished_at": None,
            **({"audio_recover_at": now + AUDIO_RECOVERY_DELAY} if recoverable_audio else {}),
            **({"expires_at": expires_at} if expires_at is not None else {}),
        },
    )


@cache_writer('legal_hold_fence_cache')
def acquire_destructive_operation(
    uid: str,
    *,
    kind: str,
    token: str,
    firestore_client: Any | None = None,
    now: datetime | None = None,
    expires_at: datetime | None = None,
    max_attempts: int | None = None,
    recoverable_audio: bool = False,
) -> None:
    if recoverable_audio and (kind != AUDIO_GATE_KIND or expires_at is not None):
        raise ValueError("only a fenced audio prefix purge permits recovery")
    if not uid or not kind.strip() or not token.strip():
        raise LegalHoldAuthorityUnavailable("destructive operation identity is invalid")
    current = now or datetime.now(timezone.utc)
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    transaction = client.transaction(max_attempts=max_attempts) if max_attempts else client.transaction()
    _acquire_destructive_operation_transaction(
        transaction, client, uid, kind, token, current, expires_at, recoverable_audio
    )


@transactional
def _finish_destructive_operation_transaction(
    transaction: Any,
    client: Any,
    uid: str,
    kind: str,
    token: str,
    outcome: str,
    now: datetime,
) -> None:
    gate_ref = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    gate = _validated_gate(gate_ref.get(transaction=transaction))
    if gate is None or gate["uid"] != uid or gate["kind"] != kind:
        raise LegalHoldAuthorityUnavailable("destructive operation gate ownership changed")
    if gate["token"] != token:
        # A same-kind peer owns this row now: only the stale-takeover path can
        # reach here, and the original holder must not exit reporting success
        # (or record its outcome on the peer's row). Preserve the peer's row
        # and fail the caller so it re-maps to the account-gate response.
        logger.warning("destructive operation finish aborted after same-kind takeover")
        raise DestructiveGateTakeover("destructive operation gate was taken over by a same-kind peer")
    if gate["state"] != "running":
        if gate["state"] == outcome:
            logger.info("destructive operation finish already recorded")
            return
        raise LegalHoldAuthorityUnavailable("destructive operation gate is already terminal")
    if kind == "account_deletion" and gate.get("remote_inflight"):
        raise LegalHoldAuthorityUnavailable("account deletion remote outcome is unresolved")
    if kind == AUDIO_GATE_KIND and (gate.get("remote_unit") or "audio_recover_at" in gate):
        if gate.get("remote_inflight"):
            raise LegalHoldAuthorityUnavailable("audio deletion remote outcome is unresolved")
        gate.pop("audio_recover_at", None)
    transaction.set(gate_ref, {**gate, "state": outcome, "finished_at": now})


@cache_writer('legal_hold_fence_cache')
def finish_destructive_operation(
    uid: str,
    *,
    kind: str,
    token: str,
    outcome: str,
    firestore_client: Any | None = None,
    now: datetime | None = None,
) -> None:
    if outcome not in {"failed", "completed"}:
        raise ValueError("destructive operation outcome must be failed or completed")
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    _finish_destructive_operation_transaction(
        client.transaction(), client, uid, kind, token, outcome, now or datetime.now(timezone.utc)
    )


def assert_destructive_gate_still_ours(
    uid: str,
    kind: str,
    *,
    token: str | None = None,
    firestore_client: Any | None = None,
) -> None:
    """Re-read gate authority immediately before each destructive chunk.

    A caller that does not currently hold the gate in this context (legacy
    helpers, test seams, sync-bridge paths that never claimed it) has nothing
    to revalidate: this check is a takeover abort signal, not an authority
    grant, so absence of an active gate is a no-op rather than a failure.
    Callers that require held authority assert it separately with
    ``current_destructive_operation_token``.
    """
    if token is None:
        active = _ACTIVE_GATE.get()
        if active is None or active[0] != uid or active[1] != kind:
            return
        token = active[2]
    if not uid or not kind.strip() or not token.strip():
        raise LegalHoldAuthorityUnavailable("destructive operation identity is invalid")
    try:
        client = account_deletion_firestore_client(firestore_client=firestore_client)
        gate = _validated_gate(_document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}").get())
        if gate is None or gate["uid"] != uid:
            raise LegalHoldAuthorityUnavailable("destructive operation gate is missing or mismatched")
        if gate["kind"] != kind or gate["token"] != token or gate["state"] != "running":
            raise DestructiveGateTakeover("destructive operation gate was taken over or finished")
    except (DestructiveGateTakeover, LegalHoldAuthorityUnavailable):
        raise
    except Exception as exc:
        raise LegalHoldAuthorityUnavailable("destructive operation gate authority unavailable") from exc


def assert_destructive_operation_transaction(
    transaction: Any,
    client: Any,
    *,
    uid: str,
    kind: str,
    token: str,
) -> None:
    """Revalidate hold plus matching gate inside an irreversible transaction."""

    hold_ref = _document(client, f"{LEGAL_HOLDS_COLLECTION}/{uid}")
    gate_ref = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    _assert_hold_inactive(hold_ref.get(transaction=transaction))
    _assert_gate_owner(gate_ref.get(transaction=transaction), uid, kind, token)


def read_under_audio_gate(transaction: Any, client: Any, uid: str, token: str, refs: list[Any]) -> dict[str, Any]:
    """Read authorization and the protected documents in the same transactional batch."""
    hold = _document(client, f"{LEGAL_HOLDS_COLLECTION}/{uid}")
    gate = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    docs = {d.reference.path: d for d in client.get_all([hold, gate, *refs], transaction=transaction)}
    _assert_hold_inactive(docs[hold.path])
    _assert_gate_owner(docs[gate.path], uid, AUDIO_GATE_KIND, token)
    return docs


def _assert_gate_owner(snapshot: Any, uid: str, kind: str, token: str) -> None:
    gate = _validated_gate(snapshot)
    if (
        gate is None
        or gate["state"] != "running"
        or gate["uid"] != uid
        or gate["kind"] != kind
        or gate["token"] != token
        or (
            kind == AUDIO_GATE_KIND
            and "audio_recover_at" in gate
            and not _gate_blocks(gate, datetime.now(timezone.utc))
        )
    ):
        raise LegalHoldAuthorityUnavailable("destructive operation transaction lacks gate authority")


def assert_legal_hold_inactive_transaction(transaction: Any, client: Any, *, uid: str) -> None:
    """Refuse an erase that runs without the exclusive gate once a hold has landed."""
    hold_ref = _document(client, f"{LEGAL_HOLDS_COLLECTION}/{uid}")
    _assert_hold_inactive(hold_ref.get(transaction=transaction))


def assert_no_destructive_operation_transaction(
    transaction: Any,
    client: Any,
    *,
    uid: str,
) -> None:
    """Fence non-destructive writes against an in-flight destructive operation.

    Reading the account gate in the same transaction as a canonical write
    prevents that write from committing between a privacy tombstone and its
    mandatory derived-data cleanup.  Completed/failed gates are historical
    receipts and do not block later writes; malformed authority fails closed.
    """

    gate_ref = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    gate = _validated_gate(gate_ref.get(transaction=transaction))
    if _gate_blocks(gate, datetime.now(timezone.utc)):
        raise DestructiveOperationInProgress("canonical mutation blocked by destructive operation")


def dream_gate_contention_retry_allowed(
    uid: str,
    *,
    firestore_client: Any | None = None,
    now: datetime | None = None,
) -> bool:
    """Allow Dream to retry only around short destructive operations, never account deletion."""

    if not uid:
        return False
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        return False
    try:
        client = account_deletion_firestore_client(firestore_client=firestore_client)
        account_payload = _snapshot_payload(
            _document(client, f"account_deletions/{uid}").get(), label="account deletion authority"
        )
        status = normalize_account_deletion_status(
            marker_exists=account_payload is not None,
            raw_status=account_payload.get("wipe_status") if account_payload is not None else None,
        )
        if account_deletion_blocks_access(status):
            return False
        gate = _validated_gate(_document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}").get())
    except Exception as exc:  # noqa: BLE001 - failed authority reads must disable retry
        logger.warning("Dream gate retry authority read failed: %s", type(exc).__name__)
        return False
    if gate is None:
        return True
    if gate["uid"] != uid:
        return False
    if not _gate_blocks(gate, current):
        return True
    return gate["kind"] in _DREAM_RETRYABLE_GATE_KINDS


def _blocking_gate_kind(client: Any, uid: str) -> str | None:
    """Kind of the fresh running gate for ``uid``; None when free; "" when unreadable."""

    try:
        gate = _validated_gate(_document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}").get())
    except Exception:  # noqa: BLE001 - an unreadable gate never earns a wait
        return ""
    if gate is None or not _gate_blocks(gate, datetime.now(timezone.utc)):
        return None
    return gate["kind"] if gate["uid"] == uid else ""


def _is_transaction_contention(error: BaseException) -> bool:
    if isinstance(error, Aborted):
        return True
    return isinstance(error, ValueError) and str(error).startswith('Failed to commit transaction')


def same_kind_gate_running(
    uid: str,
    *,
    kind: str,
    firestore_client: Any | None = None,
    peer_kinds: AbstractSet[str] = frozenset(),
) -> bool:
    """Lock-free read: a fresh running gate of ``kind`` (or transient ``peer_kinds``) holds the account."""

    if peer_kinds & {"account_deletion", ""}:
        raise ValueError("an account wipe or unreadable gate is never a transient peer")
    return _blocking_gate_kind(account_deletion_firestore_client(firestore_client=firestore_client), uid) in {
        kind,
        *peer_kinds,
    }


def wait_out_running_erase(uid: str, *, until: float, firestore_client: Any | None = None) -> bool:
    """Wait until the erase that refused a person's own write lets go; False when the refusal stands.

    ``until`` is on the ``rpc_deadline`` clock. Reads take no lock, so waiting never delays the
    erase's own release. An account wipe or an unreadable gate is never waited for.
    """

    client = account_deletion_firestore_client(firestore_client=firestore_client)
    waits = 0
    while (remaining := until - rpc_deadline.now()) > 0:
        try:
            marker = _document(client, f"account_deletions/{uid}").get()
        except Exception:  # noqa: BLE001 - the caller answers with its own refusal
            return False
        if account_deletion_marker_blocks_access(
            marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get("wipe_status")
        ):
            return False
        kind = _blocking_gate_kind(client, uid)
        if kind in {"", "account_deletion"}:
            return False
        if kind is None:
            logger.info("account write waited for a running erase waits=%d", waits)
            _gate_wait_sleep(min(_gate_wait_jitter(), remaining))
            return True
        _gate_wait_sleep(min(_GATE_WAIT_BACKOFF_SECONDS[min(waits, len(_GATE_WAIT_BACKOFF_SECONDS) - 1)], remaining))
        waits += 1
    return False


def gate_busy_with_peer(
    error: BaseException,
    uid: str,
    *,
    kind: str,
    firestore_client: Any | None = None,
    peer_kinds: AbstractSet[str] = frozenset(),
) -> bool:
    """Whether a failed acquisition of ``kind`` only lost to a same-kind peer (or contention on the gate).

    ``peer_kinds`` names other kinds the caller also treats as transient peers.
    Any other kind (account wipe by default), a legal hold, or an unreadable
    gate is never "busy with a peer".
    """

    if not isinstance(error, DestructiveOperationInProgress) and not _is_transaction_contention(error):
        return False
    if peer_kinds & {"account_deletion", ""}:
        raise ValueError("an account wipe or unreadable gate is never a transient peer")
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    return _blocking_gate_kind(client, uid) in {None, kind, *peer_kinds}


def _acquire_with_same_kind_wait(
    uid: str,
    *,
    kind: str,
    token: str,
    client: Any,
    wait_seconds: float,
    expires_in: float | None = None,
    max_attempts: int | None = None,
    peer_kinds: AbstractSet[str] = frozenset(),
    recoverable_audio: bool = False,
) -> float:
    """Acquire, waiting out a running gate of the same kind (or transient ``peer_kinds``) for at most ``wait_seconds``.

    Same-account deletes arrive in bursts (multi-select, client retries) and each
    holds the gate for seconds, so a peer of the same kind (or an explicitly named
    transient peer such as ``explicit_memory_deletion`` / ``audio_conversation_deletion``)
    is waited for instead of answered with an immediate 409. An account wipe, any
    unnamed kind, a legal hold, or an unreadable gate still fails at once.
    """

    if peer_kinds & {"account_deletion", ""}:
        raise ValueError("an account wipe or unreadable gate is never a transient peer")
    waitable_kinds = {None, kind, *peer_kinds}
    deadline = _gate_wait_clock() + max(0.0, wait_seconds)
    waits = 0
    while True:
        # A bounded unit measures its deadlines from the start of the attempt that wins.
        attempt_started = rpc_deadline.now()
        try:
            options: dict[str, Any] = {}
            if expires_in is not None:
                attempt_wall = datetime.now(timezone.utc)
                options.update(now=attempt_wall, expires_at=attempt_wall + timedelta(seconds=expires_in))
            elif max_attempts:
                # One transaction attempt makes contention an immediate answer, without SDK backoff.
                options["max_attempts"] = max_attempts
            if recoverable_audio:
                options["recoverable_audio"] = True
            acquire_destructive_operation(uid, kind=kind, token=token, firestore_client=client, **options)
        except (Aborted, ValueError) as error:
            # A same-account burst can exhaust the transaction's own retries on the
            # gate document; that is contention, not a verdict, so it shares the wait.
            remaining = deadline - _gate_wait_clock()
            if not _is_transaction_contention(error) or remaining <= 0:
                raise
            _gate_wait_sleep(
                min(_GATE_WAIT_BACKOFF_SECONDS[min(waits, len(_GATE_WAIT_BACKOFF_SECONDS) - 1)], remaining)
            )
            waits += 1
            continue
        except DestructiveOperationInProgress:
            # Wait on plain (lock-free) reads: a transactional retry per poll would lock the
            # gate document and delay the holder's own release write.
            while True:
                remaining = deadline - _gate_wait_clock()
                blocking_kind = _blocking_gate_kind(client, uid) if remaining > 0 else ""
                if blocking_kind not in waitable_kinds:
                    if waits:
                        logger.warning("destructive operation gate wait exhausted kind=%s waits=%d", kind, waits)
                    raise
                if blocking_kind is None:
                    # Released: retry the transactional acquire, de-synchronised from other waiters.
                    jitter = _gate_wait_jitter()
                    if jitter > 0:
                        _gate_wait_sleep(min(jitter, max(remaining, 0.0)))
                    break
                backoff = _GATE_WAIT_BACKOFF_SECONDS[min(waits, len(_GATE_WAIT_BACKOFF_SECONDS) - 1)]
                _gate_wait_sleep(min(backoff, remaining))
                waits += 1
            continue
        if waits:
            logger.info("destructive operation gate acquired after waiting kind=%s waits=%d", kind, waits)
        return attempt_started


@contextmanager
def destructive_operation_gate(
    uid: str,
    *,
    kind: str = "explicit_memory_deletion",
    firestore_client: Any | None = None,
    wait_seconds: float = 0.0,
    max_attempts: int | None = None,
    peer_kinds: AbstractSet[str] = frozenset(),
    recoverable_audio: bool = False,
    delegate_audio_prefixes: bool = False,
) -> Iterator[str]:
    """Acquire one account-wide gate, reusing it for nested deletion layers.

    ``wait_seconds`` bounds how long acquisition waits behind a running gate of
    the same kind (or transient ``peer_kinds``); zero keeps the fail-fast contract
    for every other caller. ``max_attempts`` caps the acquisition transaction's
    own contention retries. Only prefix purges that fence every mutation may
    opt into recovery. Nested gates inherit the outer policy. A synchronous
    conversation delete can delegate just its prefix sweep to a separate token.
    """

    if peer_kinds & {"account_deletion", ""}:
        raise ValueError("an account wipe or unreadable gate is never a transient peer")
    active = _ACTIVE_GATE.get()
    if active is not None:
        active_uid, active_kind, active_token = active
        if active_uid != uid or active_kind != kind:
            raise DestructiveOperationInProgress("nested destructive operation changed gate identity")
        yield active_token
        return
    token = uuid4().hex
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    _acquire_with_same_kind_wait(
        uid,
        kind=kind,
        token=token,
        client=client,
        wait_seconds=wait_seconds,
        max_attempts=max_attempts,
        peer_kinds=peer_kinds,
        recoverable_audio=recoverable_audio,
    )
    reset = _ACTIVE_GATE.set((uid, kind, token))
    owner = UnitAuthority(uid, kind, token, client, None) if recoverable_audio or delegate_audio_prefixes else None
    audio_reset = _AUDIO_PURGE.set(owner if recoverable_audio else None)
    parent_reset = _AUDIO_PARENT.set(owner if delegate_audio_prefixes else None)
    try:
        yield token
    except BaseException:
        # Preserve the original error. An unresolved remote outcome stays fenced.
        with suppress(Exception):
            _finish_through_contention(uid, kind, token, "failed", client)
        raise
    else:
        _finish_through_contention(uid, kind, token, "completed", client)
    finally:
        _AUDIO_PARENT.reset(parent_reset)
        _AUDIO_PURGE.reset(audio_reset)
        _ACTIVE_GATE.reset(reset)


@transactional
def _handoff_audio_gate(tx: Any, owner: UnitAuthority, successor: str, recoverable: bool) -> None:
    """Change owners without opening a gap for a write or hold between phases."""
    ref = _document(owner.client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{owner.uid}")
    gate = _validated_gate(ref.get(transaction=tx))
    now = datetime.now(timezone.utc)
    if not gate or (gate["uid"], gate["kind"], gate["token"]) != (owner.uid, AUDIO_GATE_KIND, owner.token):
        raise DestructiveGateTakeover("audio gate owner changed")
    if not _gate_blocks(gate, now):
        raise DestructiveGateTakeover("audio gate is no longer available for handoff")
    if gate.get("remote_inflight"):
        raise LegalHoldAuthorityUnavailable("audio deletion remote outcome is unresolved")
    if recoverable:
        gate["audio_recover_at"] = now + AUDIO_RECOVERY_DELAY
    else:
        del gate["audio_recover_at"]
    tx.set(ref, {**gate, "token": successor})


@contextmanager
def delegated_audio_prefixes(uid: str) -> Iterator[None]:
    """Only the replayable prefix phase may be reclaimed, never packs or frames."""
    parent = _AUDIO_PARENT.get()
    if parent is None or _AUDIO_PURGE.get() is not None:
        yield
        return
    if _ACTIVE_GATE.get() != (uid, AUDIO_GATE_KIND, parent.token):
        raise DestructiveGateTakeover("audio prefix owner changed")
    child = UnitAuthority(uid, AUDIO_GATE_KIND, uuid4().hex, parent.client, None)
    _handoff_audio_gate(parent.client.transaction(), parent, child.token, True)
    reset = _ACTIVE_GATE.set((uid, AUDIO_GATE_KIND, child.token))
    audio_reset = _AUDIO_PURGE.set(child)
    try:
        yield
    except BaseException:
        # Let the outer gate record failure unless a DELETE still needs recovery.
        with suppress(Exception):
            _handoff_audio_gate(child.client.transaction(), child, parent.token, False)
        raise
    else:
        _handoff_audio_gate(child.client.transaction(), child, parent.token, False)
    finally:
        _AUDIO_PURGE.reset(audio_reset)
        _ACTIVE_GATE.reset(reset)


def audio_purge_authority() -> UnitAuthority | None:
    return _AUDIO_PURGE.get()


def _finish_through_contention(uid: str, kind: str, token: str, outcome: str, client: Any) -> None:
    """Release the gate; a release lost to waiter contention would otherwise pin it until stale."""
    for attempt in range(_RELEASE_CONTENTION_ATTEMPTS):
        try:
            finish_destructive_operation(uid, kind=kind, token=token, outcome=outcome, firestore_client=client)
            return
        except (Aborted, ValueError) as error:
            if not _is_transaction_contention(error) or attempt + 1 == _RELEASE_CONTENTION_ATTEMPTS:
                raise
            _gate_wait_sleep(0.05 * (attempt + 1) + _gate_wait_jitter())


@transactional
def _mark_remote_erasure_transaction(
    transaction: Any,
    client: Any,
    uid: str,
    kind: str,
    token: str,
    inflight: bool,
    now: datetime,
    target: str | None = None,
    unit: str | None = None,
) -> None:
    hold_ref = _document(client, f"{LEGAL_HOLDS_COLLECTION}/{uid}")
    gate_ref = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    if inflight:
        _assert_hold_inactive(hold_ref.get(transaction=transaction))
    gate = _validated_gate(gate_ref.get(transaction=transaction))
    if gate is None or gate["state"] != "running" or gate["uid"] != uid or gate["kind"] != kind:
        raise DestructiveGateTakeover("remote erasure no longer owns the account gate")
    if gate["token"] != token:
        raise DestructiveGateTakeover("remote erasure no longer owns the account gate")
    if inflight and gate.get("expires_at") is not None and now >= gate["expires_at"]:
        raise DestructiveGateTakeover("unit gate expired before its remote erasure was sent")
    if gate.get("remote_inflight") and (unit is not None or gate.get("remote_unit") is not None):
        if inflight:
            # An unresolved erasure (identified, or one an identified unit would overwrite) must be
            # settled before another unit may mark: overwriting it would lose its only record.
            raise DestructiveGateTakeover("an unresolved remote erasure still holds the gate")
        if gate.get("remote_unit") != unit:
            return  # Only a unit's own mark is cleared; another unit's stays for its settlement.
        if gate.get("remote_recovery_claim") or gate.get("remote_recovery_reason"):
            # Recovery has claimed (or tried) this unit and may have its own request out: only a
            # claimed settlement clears it now, so the gate stays held.
            raise DestructiveGateTakeover("remote erasure is already under recovery")
    identity = {}
    if kind == AUDIO_GATE_KIND and "audio_recover_at" in gate:
        now = datetime.now(timezone.utc)
        if inflight and (gate.get("remote_inflight") or not _gate_blocks(gate, now)):
            raise DestructiveGateTakeover("audio purge cannot start another erasure")
        gate["audio_recover_at"] = now + AUDIO_RECOVERY_DELAY
    if unit is not None or "remote_unit" in gate:
        # Identified units (journal erasure) let recovery claim and settle one exact unit.
        identity = {
            "remote_unit": unit if inflight else None,
            "remote_recovery_claim": None,
            "remote_recovery_claimed_at": None,
            "remote_recovery_reason": None,
        }
    transaction.set(
        gate_ref,
        {
            **gate,
            "remote_inflight": inflight,
            "remote_inflight_at": now if inflight else None,
            "remote_target": target if inflight else None,
            **identity,
        },
    )


def begin_controlled_erasure(client: Any, uid: str, token: str) -> Any:
    """Pin the owner gate. Only the exact mark may be cleared together with the receipt."""
    tx = client.transaction()
    _mark_remote_erasure_transaction(
        tx, client, uid, AUDIO_GATE_KIND, token, True, datetime.now(timezone.utc), "receipt", "controlled"
    )
    (mark,) = tx.write_results
    if not mark.update_time:
        raise LegalHoldAuthorityUnavailable("missing remote erasure mark version")
    batch = client.batch()
    batch.update(
        _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}"),
        {"remote_inflight": False, "remote_inflight_at": None, "remote_target": None, "remote_unit": None},
        option=client.write_option(last_update_time=mark.update_time),
    )
    return batch


def mark_remote_erasure(
    uid: str,
    *,
    kind: str,
    token: str,
    inflight: bool,
    firestore_client: Any,
    target: str | None = None,
    unit: str | None = None,
) -> None:
    """Record (or clear) that this unit has an irreversible remote erasure whose outcome is unknown."""
    extra = {} if unit is None else {"unit": unit}
    _mark_remote_erasure_transaction(
        firestore_client.transaction(),
        firestore_client,
        uid,
        kind,
        token,
        inflight,
        datetime.now(timezone.utc),
        target,
        **extra,
    )


@transactional
def claim_due_audio_purge(tx: Any, client: Any, snapshot: Any, now: datetime, token: str) -> str | None:
    """Fail an idle sweep or take sole ownership of its unresolved generation."""
    # Poll results can already be stale. Token rotation serializes against every
    # mark, clear, transactional route delete and finalizer, including a resumed worker.
    uid, ref = snapshot.id, snapshot.reference
    gate = _validated_gate(ref.get(transaction=tx))
    if not gate or gate['uid'] != uid or gate['kind'] != AUDIO_GATE_KIND or gate['state'] != 'running':
        return None
    if gate['token'] != snapshot.to_dict()['token']:
        return None
    if 'audio_recover_at' not in gate or gate['audio_recover_at'] > now:
        return None
    if not gate.get('remote_inflight'):
        del gate['audio_recover_at']
        tx.set(ref, {**gate, 'state': 'failed', 'finished_at': now})
        return None
    hold = client.collection(LEGAL_HOLDS_COLLECTION).document(uid)
    _assert_hold_inactive(hold.get(transaction=tx))
    tx.set(ref, {**gate, 'token': token, 'audio_recover_at': now + AUDIO_RECOVERY_DELAY})
    return gate['remote_target']


def stuck_remote_erasure(uid: str, *, kind: str, firestore_client: Any) -> tuple[str, str] | None:
    """(token, target) of a unit gate left held by a remote erasure whose outcome stayed unknown."""
    gate = _validated_gate(_document(firestore_client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}").get())
    if gate is None or gate["state"] != "running" or gate["kind"] != kind or not gate.get("remote_inflight"):
        return None
    if gate.get("remote_unit") is not None:
        return None  # An identified unit settles only through its own claim (stuck_remote_unit).
    since = gate.get("remote_inflight_at")
    target = gate.get("remote_target")
    if not isinstance(since, datetime) or not isinstance(target, str) or not target:
        return None
    if (datetime.now(timezone.utc) - since).total_seconds() < UNIT_REMOTE_STUCK_SECONDS:
        return None
    return gate["token"], target


@transactional
def _settle_remote_erasure_transaction(
    transaction: Any, client: Any, uid: str, kind: str, token: str, now: datetime
) -> bool:
    gate_ref = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    gate = _validated_gate(gate_ref.get(transaction=transaction))
    if gate is None or gate["state"] != "running" or gate["kind"] != kind or gate["token"] != token:
        return False
    if not gate.get("remote_inflight") or gate.get("remote_unit") is not None:
        return False  # Identified units settle only via settle_claimed_remote_erasure.
    if kind == AUDIO_GATE_KIND:
        gate.pop("audio_recover_at", None)
    transaction.set(
        gate_ref,
        {**gate, "state": "failed", "finished_at": now, "remote_inflight": False, "remote_target": None},
    )
    return True


def settle_stuck_remote_erasure(uid: str, *, kind: str, token: str, firestore_client: Any) -> bool:
    """Release a stuck unit gate once its remote erasure is proven settled (same gate token, still in flight)."""
    return _settle_remote_erasure_transaction(
        firestore_client.transaction(), firestore_client, uid, kind, token, datetime.now(timezone.utc)
    )


def stuck_remote_unit(uid: str, *, kind: str, firestore_client: Any, stuck_after: float) -> dict[str, Any] | None:
    """The identified unit (token, target, unit) whose remote erasure outcome stayed unknown past ``stuck_after``."""
    gate = _validated_gate(_document(firestore_client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}").get())
    if gate is None or gate["state"] != "running" or gate["kind"] != kind or not gate.get("remote_inflight"):
        return None
    since, target, unit = gate.get("remote_inflight_at"), gate.get("remote_target"), gate.get("remote_unit")
    if not isinstance(since, datetime) or not all(isinstance(value, str) and value for value in (target, unit)):
        return None
    if (datetime.now(timezone.utc) - since).total_seconds() < stuck_after:
        return None
    return {"token": gate["token"], "target": target, "unit": unit}


def _same_stuck_unit(gate: dict[str, Any] | None, uid: str, kind: str, token: str, target: str, unit: str) -> bool:
    return (
        gate is not None
        and gate["state"] == "running"
        and gate["uid"] == uid
        and gate["kind"] == kind
        and gate["token"] == token
        and bool(gate.get("remote_inflight"))
        and gate.get("remote_target") == target
        and gate.get("remote_unit") == unit
    )


@transactional
def _claim_remote_erasure_transaction(
    transaction: Any, client: Any, uid: str, kind: str, token: str, target: str, unit: str, claim: str, lease: float
) -> bool:
    gate_ref = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    gate = _validated_gate(gate_ref.get(transaction=transaction))
    if gate is None or not _same_stuck_unit(gate, uid, kind, token, target, unit):
        return False
    now = datetime.now(timezone.utc)
    held_at = gate.get("remote_recovery_claimed_at")
    if gate.get("remote_recovery_claim") and isinstance(held_at, datetime) and (now - held_at).total_seconds() < lease:
        return False  # Another recovery holds a live claim on this unit.
    transaction.set(gate_ref, {**gate, "remote_recovery_claim": claim, "remote_recovery_claimed_at": now})
    return True


def claim_stuck_remote_erasure(
    uid: str, *, kind: str, token: str, target: str, unit: str, claim: str, firestore_client: Any, lease: float
) -> bool:
    """Claim one stuck unit for recovery: same token, exact target and unit, and no live claim."""
    return _claim_remote_erasure_transaction(
        firestore_client.transaction(), firestore_client, uid, kind, token, target, unit, claim, lease
    )


@transactional
def _settle_claimed_remote_erasure_transaction(
    transaction: Any,
    client: Any,
    uid: str,
    kind: str,
    token: str,
    target: str,
    unit: str,
    claim: str,
    release: bool,
    reason: str | None,
    proven: bool,
) -> bool:
    gate_ref = _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}")
    gate = _validated_gate(gate_ref.get(transaction=transaction))
    if gate is None or not _same_stuck_unit(gate, uid, kind, token, target, unit):
        return False
    if gate.get("remote_recovery_claim") != claim:
        return False
    if not proven:
        # Unproven replay: the unit stays stuck and held; free the claim so the next run resumes it.
        update = {"remote_recovery_claim": None, "remote_recovery_claimed_at": None, "remote_recovery_reason": reason}
        transaction.set(gate_ref, {**gate, **update})
        return True
    cleared = {
        "remote_inflight": False,
        "remote_inflight_at": None,
        "remote_target": None,
        "remote_unit": None,
        "remote_recovery_claim": None,
        "remote_recovery_claimed_at": None,
        "remote_recovery_reason": None,
    }
    terminal = {"state": "failed", "finished_at": datetime.now(timezone.utc)} if release else {}
    transaction.set(gate_ref, {**gate, **cleared, **terminal})
    return True


def settle_claimed_remote_erasure(
    uid: str,
    *,
    kind: str,
    token: str,
    target: str,
    unit: str,
    claim: str,
    firestore_client: Any,
    release: bool,
) -> bool:
    """After a proven replay, clear the claimed unit's mark, and (``release``) end its abandoned gate as failed."""
    return _settle_claimed_remote_erasure_transaction(
        firestore_client.transaction(), firestore_client, uid, kind, token, target, unit, claim, release, None, True
    )


def release_remote_erasure_claim(
    uid: str, *, kind: str, token: str, target: str, unit: str, claim: str, reason: str, firestore_client: Any
) -> bool:
    """Give back an unproven recovery claim with a bounded reason; the gate stays held and resumable."""
    return _settle_claimed_remote_erasure_transaction(
        firestore_client.transaction(), firestore_client, uid, kind, token, target, unit, claim, False, reason, False
    )


def remote_outcome_known(error: BaseException) -> bool:
    """Whether a failed remote call provably did not leave a request that could still apply.

    Any HTTP response ends that request's server-side processing, and a call we
    refused to send never started. Only a transport failure without a response
    (timeout, reset, refused connection) is unknown.
    """
    if isinstance(error, rpc_deadline.RpcDeadlineExceeded):
        return True  # refused before sending
    if getattr(error, "response", None) is not None and isinstance(getattr(error, "code", None), int):
        return True  # google.api_core HTTP error: the server answered
    return not isinstance(error, (TimeoutError, ConnectionError, OSError)) and not _is_transport_error(error)


def settles_unknown_erasure(call: Callable[[], Any]) -> bool:
    """Re-issue the same generation-pinned delete; True only if it proves the earlier one can no longer act.

    A return means the target is gone now (deleted, or already absent); a 412
    means the pinned generation is no longer the live object. Either way the
    earlier request, pinned to that generation, can only be a no-op. Any other
    outcome (503, 403, timeout, refusal to send) says nothing about the earlier
    request, so the erasure stays unresolved and the gate stays held.
    """
    try:
        call()
        return True
    except BaseException as error:  # noqa: BLE001 - only a precondition miss proves absence
        return getattr(error, "code", None) == 412


def _is_transport_error(error: BaseException) -> bool:
    names = {klass.__name__ for klass in type(error).__mro__}
    return bool(names & {"RequestException", "TransportError", "Timeout", "ConnectionError", "ReadTimeout"})


class UnitAuthority:
    """The account-gate authority of one bounded unit, for the destructive work done under it."""

    def __init__(self, uid: str, kind: str, token: str, client: Any, ceiling: float | None):
        self.uid, self.kind, self.token, self.client = uid, kind, token, client
        self._ceiling = ceiling
        self.unresolved = False
        self.remote_ran = False
        self.retry_seconds = 0.0  # Spent by audio purge retries under this token.

    def fence(self, transaction: Any) -> None:
        """Re-prove, in the caller's erasing transaction, no active hold and this unit's gate token."""
        assert_destructive_operation_transaction(
            transaction, self.client, uid=self.uid, kind=self.kind, token=self.token
        )

    def _after_call(self, seconds: float) -> Any:
        at = rpc_deadline.now() + seconds
        return rpc_deadline.override(at if self._ceiling is None else min(at, self._ceiling))

    def remote(
        self,
        call: Callable[[], Any],
        *,
        target: str | None = None,
        prove: Callable[[], Any] | None = None,
        unit: str | None = None,
    ) -> Any:
        """Run one irreversible remote erasure without letting the gate change hands until its outcome is known.

        The in-flight mark commits before the request is sent and keeps the gate
        blocking (expiry ignored) until a definitive outcome clears it. An outcome
        that stays unknown leaves the gate held: fail closed. ``prove`` (default:
        ``call``) is what settles an unknown outcome; a multi-step erasure passes one
        that returns only when the whole target is gone. ``unit`` identifies this
        erasure on the gate so recovery can claim and settle exactly it.
        """
        identity = {} if unit is None else {"unit": unit}
        self.remote_ran = True
        mark_remote_erasure(
            self.uid,
            kind=self.kind,
            token=self.token,
            inflight=True,
            firestore_client=self.client,
            target=target,
            **identity,
        )
        try:
            result = call()
        except BaseException as error:
            if not remote_outcome_known(error) and not self._resolve(call if prove is None else prove):
                self.unresolved = True
                logger.error("remote erasure outcome unknown; account gate stays held: %s", type(error).__name__)
                raise
            self._clear(identity)
            raise
        self._clear(identity)
        return result

    def _resolve(self, call: Callable[[], Any]) -> bool:
        for _ in range(UNIT_REMOTE_RESOLVE_ATTEMPTS):
            with self._after_call(UNIT_REMOTE_RESOLVE_SECONDS):
                if settles_unknown_erasure(call):
                    return True
        return False

    def _clear(self, identity: dict[str, str] | None = None) -> None:
        with self._after_call(UNIT_REMOTE_CLEAR_SECONDS):
            for attempt in range(_RELEASE_CONTENTION_ATTEMPTS):
                try:
                    mark_remote_erasure(
                        self.uid,
                        kind=self.kind,
                        token=self.token,
                        inflight=False,
                        firestore_client=self.client,
                        **(identity or {}),
                    )
                    return
                except Exception as error:  # noqa: BLE001 - an uncleared mark only keeps the gate held
                    if attempt + 1 == _RELEASE_CONTENTION_ATTEMPTS:
                        self.unresolved = True
                        logger.error(
                            "remote erasure mark not cleared; account gate stays held: %s", type(error).__name__
                        )
                        return
                    _gate_wait_sleep(UNIT_RELEASE_RETRY_SECONDS)


@contextmanager
def journal_erasure_unit(uid: str, *, firestore_client: Any) -> Iterator[UnitAuthority]:
    """Reuse the account wipe's authority, or acquire a bounded unit for standalone recovery."""
    active = bound_journal_authority(uid)
    if active is None:
        with bounded_destructive_unit(uid, kind='pendant_original_erasure', firestore_client=firestore_client) as unit:
            yield unit
        return
    kind, token = active
    yield UnitAuthority(uid, kind, token, firestore_client, rpc_deadline.current())


def bound_journal_authority(uid: str) -> tuple[str, str] | None:
    """(kind, token) of the gate this context already holds for ``uid``, which journal erasure reuses."""
    active = _ACTIVE_GATE.get()
    if active is None:
        wipe = _ACCOUNT_WIPE_GATE.get()
        active = None if wipe is None else (wipe[0], "account_deletion", wipe[1])
    if active is None:
        return None
    owner, kind, token = active
    if owner != uid:
        raise DestructiveOperationInProgress("journal erasure changed account")
    return kind, token


@contextmanager
def account_wipe_gate(uid: str, token: str) -> Iterator[None]:
    """Expose an acquired ``account_deletion`` gate to journal erasure for the rest of the wipe."""
    reset = _ACCOUNT_WIPE_GATE.set((uid, token))
    try:
        yield
    finally:
        _ACCOUNT_WIPE_GATE.reset(reset)


@contextmanager
def bounded_destructive_unit(
    uid: str,
    *,
    kind: str = "explicit_memory_deletion",
    wait_seconds: float = 0.0,
    firestore_client: Any | None = None,
) -> Iterator[UnitAuthority]:
    """Hold the account gate for one short destructive unit.

    Authority, not a timer, decides safety: every Firestore erasure re-proves
    this unit's token and the absence of a hold inside its own transaction
    (``UnitAuthority.fence``), and a remote erasure keeps the gate held until its
    outcome is known (``UnitAuthority.remote``). The timers only bound latency:
    body RPCs on deadline-bound clients get ``UNIT_BODY_SECONDS`` from the
    winning acquisition attempt, the release the rest of ``UNIT_HOLD_SECONDS``,
    and the gate document expires at ``UNIT_EXPIRY_SECONDS`` unless a remote
    erasure is in flight, so a lost release cannot keep a foreground delete
    waiting past its budget.
    """

    if _ACTIVE_GATE.get() is not None:
        raise DestructiveOperationInProgress("bounded unit cannot nest inside another destructive gate")
    token = uuid4().hex
    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client(firestore_client=firestore_client))
    ceiling = rpc_deadline.current()
    started = _acquire_with_same_kind_wait(
        uid, kind=kind, token=token, client=client, wait_seconds=wait_seconds, expires_in=UNIT_EXPIRY_SECONDS
    )
    authority = UnitAuthority(uid, kind, token, client, ceiling)
    reset = _ACTIVE_GATE.set((uid, kind, token))
    outcome = "completed"
    try:
        with rpc_deadline.rpc_deadline(started + UNIT_BODY_SECONDS):
            yield authority
    except BaseException:
        outcome = "failed"
        raise
    finally:
        _ACTIVE_GATE.reset(reset)
        if not authority.unresolved:
            release_by = started + UNIT_HOLD_SECONDS
            if authority.remote_ran:
                # A remote erasure may outlast the hold window; its gate already outlived the expiry
                # through the in-flight mark, so release it now rather than leave it until expiry.
                release_by = max(release_by, rpc_deadline.now() + UNIT_REMOTE_CLEAR_SECONDS)
                if ceiling is not None:
                    release_by = min(release_by, ceiling)
            _release_bounded_unit(uid, kind, token, outcome, client, release_by)


def _release_bounded_unit(uid: str, kind: str, token: str, outcome: str, client: Any, deadline: float) -> None:
    with rpc_deadline.rpc_deadline(deadline):
        while True:
            try:
                finish_destructive_operation(uid, kind=kind, token=token, outcome=outcome, firestore_client=client)
                return
            except (DestructiveGateTakeover, LegalHoldAuthorityUnavailable):
                return  # Expired and taken over, or already terminal: nothing left to release.
            except Exception as error:  # noqa: BLE001 - the gate's expiry is the backstop
                left = rpc_deadline.remaining()
                if left is None or left <= UNIT_RELEASE_RETRY_SECONDS:
                    logger.warning("bounded unit release failed; gate expires on its own: %s", type(error).__name__)
                    return
                _gate_wait_sleep(UNIT_RELEASE_RETRY_SECONDS)


@contextmanager
def external_write_fence(
    uid: str, *, firestore_client: Any | None = None, transaction: Any | None = None
) -> Iterator[None]:
    """Fence one owner-scoped provider write against destructive operations.

    A supplied transaction reads and locks both authorities through its commit;
    nested writes reuse only that exact uid/client/transaction scope.
    Without a transaction this takes no lock and writes
    nothing: it performs two plain reads and raises when the account is being
    deleted or a live destructive operation owns the gate. Concurrent provider
    writes for one account therefore never contend with each other — the
    exclusive gate is reserved for genuinely destructive work. The residual
    race (a write already in flight when deletion begins) is closed by the
    deletion side, which verifies its purges left nothing behind and fails
    closed otherwise.
    """

    metrics.called('external')
    if not uid:
        raise LegalHoldAuthorityUnavailable("external write fence requires a uid")
    active = _EXTERNAL_TRANSACTION.get()
    if active is not None:
        if (
            active[0] != uid
            or (transaction is not None and active[1] is not transaction)
            or (firestore_client is not None and active[2] is not firestore_client)
        ):
            raise DestructiveOperationInProgress("nested external write changed transaction identity")
        metrics.decision('external', uid=uid)
        yield None
        return
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    kwargs = {'transaction': transaction} if transaction is not None else {}
    reusable = False

    def live():
        nonlocal reusable
        account_payload = _snapshot_payload(
            metrics.read_snapshot('external', _document(client, f"account_deletions/{uid}"), uid=uid, **kwargs),
            label="account deletion authority",
        )
        account_status = normalize_account_deletion_status(
            marker_exists=account_payload is not None,
            raw_status=account_payload.get("wipe_status") if account_payload is not None else None,
        )
        if account_deletion_blocks_access(account_status):
            raise DestructiveOperationInProgress("external data write blocked by account deletion")
        gate = _validated_gate(
            metrics.read_snapshot(
                'external', _document(client, f"{LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}"), uid=uid, **kwargs
            )
        )
        if _gate_blocks(gate, datetime.now(timezone.utc)) and not _gate_owned_by_this_context(gate, uid):
            raise DestructiveOperationInProgress("external data write blocked by destructive operation")
        # A backwards clock adjustment can change a stale-running verdict
        # without changing the writer token. Only timeless clears are reusable;
        # a gate-owner pass is running, so it is never cached for other writers.
        reusable = gate is None or gate['state'] != 'running'
        return True

    if transaction is not None:
        # Always enroll both authority reads in the caller's conflict set.
        try:
            live()
        except DestructiveOperationInProgress:
            metrics.decision('external', 'destructive_operation', uid=uid)
            raise
        except Exception:
            metrics.decision('external', 'authority_unavailable', uid=uid)
            raise
        metrics.decision('external', uid=uid)
    else:

        def checked() -> bool:
            decide(
                'external',
                uid,
                client,
                'external',
                live,
                'legal_hold_fence_cache',
                blocked=(DestructiveOperationInProgress,),
                reuse_allowed=lambda: reusable,
            )
            return True

        # Inside a live listen/pusher operation the socket lease may answer (SCA-3508 L1);
        # anywhere else this is exactly checked().
        live_privacy_lease.consult(
            'external_write_fence',
            uid,
            client,
            'external',
            checked,
            reusable=lambda: reusable,
            deny_errors=(DestructiveOperationInProgress,),
        )
    # Transactional reads hold the authorities through provider upload and
    # manifest commit. Nested storage gates reuse this exact synchronous scope;
    # ordinary nontransactional fences retain their fresh-read behavior.
    reset = _EXTERNAL_TRANSACTION.set((uid, transaction, client)) if transaction is not None else None
    try:
        yield None
    finally:
        if reset is not None:
            _EXTERNAL_TRANSACTION.reset(reset)


def destructive_gate_active(uid: str, *, kind: str) -> bool:
    active = _ACTIVE_GATE.get()
    return active is not None and active[:2] == (uid, kind)


def current_destructive_operation_token(uid: str, *, kind: str) -> str:
    active = _ACTIVE_GATE.get()
    if active is None or active[0] != uid or active[1] != kind:
        raise LegalHoldAuthorityUnavailable("destructive operation gate is not active in this context")
    return active[2]


__all__ = [
    "LEGAL_HOLDS_COLLECTION",
    "LEGAL_HOLD_DELETION_GATES_COLLECTION",
    "LEGAL_HOLD_SCHEMA_VERSION",
    "LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION",
    "DestructiveOperationInProgress",
    "DestructiveGateTakeover",
    "LegalHoldActive",
    "LegalHoldAuthorityUnavailable",
    "acquire_destructive_operation",
    "assert_account_deletion_permitted",
    "UnitAuthority",
    "bounded_destructive_unit",
    "mark_remote_erasure",
    "remote_outcome_known",
    "settles_unknown_erasure",
    "settle_stuck_remote_erasure",
    "claim_due_audio_purge",
    "stuck_remote_erasure",
    "assert_destructive_operation_transaction",
    "assert_destructive_gate_still_ours",
    "assert_no_destructive_operation_transaction",
    "current_destructive_operation_token",
    "destructive_operation_gate",
    "external_write_fence",
    "finish_destructive_operation",
    "gate_busy_with_peer",
    "same_kind_gate_running",
    "place_legal_hold",
    "read_legal_hold",
    "validate_legal_hold_snapshot",
    "list_legal_holds",
]
