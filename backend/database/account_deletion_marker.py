"""Single Firestore plane for the account_deletions/{uid} marker.

Writers (the deletion executor) and readers (the auth fence) must resolve the
same database. The marker is stored on the customer data plane; a compute-plane
default on desktop-backend is a clean miss that reopens a deleting account.
"""

from __future__ import annotations

from typing import Any

from database.batch_account_authority_schema import ACCOUNT_DELETION_COLLECTION as ACCOUNT_DELETION_COLLECTION
from database.mcp_auth_read import mcp_auth_client, mcp_auth_rpc_options


def account_deletion_firestore_client(*, firestore_client: Any | None = None) -> Any:
    """The Firestore client that owns account_deletions/{uid}.

    Injected clients are for tests. Production always pins the data plane so a
    compute-plane fallback cannot silently miss the marker. If the data plane
    cannot be resolved, this raises and the auth fence maps that to HTTP 503.
    """
    if firestore_client is not None:
        return firestore_client
    from database._client import get_data_plane_firestore_client

    return get_data_plane_firestore_client()


def account_deletion_collection(*, firestore_client: Any | None = None) -> Any:
    return account_deletion_firestore_client(firestore_client=firestore_client).collection(ACCOUNT_DELETION_COLLECTION)


def account_deletion_document(uid: str, *, firestore_client: Any | None = None) -> Any:
    return account_deletion_collection(firestore_client=firestore_client).document(uid)


def get_user_deletion_wipe_status(uid: str, *, firestore_client: Any | None = None, fresh: bool = False) -> str | None:
    """Status cache, generation-fenced by every marker writer; ``fresh`` reads past it.

    Absent markers are always cacheable. Found statuses (allow and deny) are cacheable too
    while ``DELETION_MARKER_FOUND_CACHE`` is on (SCA-3508 L2); both share the 30 s cap.
    """
    from config.deletion_marker_found_cache import found_status_cache_enabled
    from database import privacy_check_metrics as metrics
    from database.account_deletion_policy import account_deletion_blocks_access
    from database.fsr_read_cache import cached_read, plane_id, ttl

    metrics.called('deletion_marker')
    try:
        client = account_deletion_firestore_client(firestore_client=firestore_client)

        def fetch() -> str | None:
            # Keep the cache key on the original plane. Only a miss needs a channel.
            reader = client if firestore_client is not None else mcp_auth_client() or client
            return _s4_read_deletion_status(uid, firestore_client=reader)

        if fresh:
            status = fetch()
        else:
            keep_found = found_status_cache_enabled()
            # The variant keeps its historical name so revisions share entries: a revision with the
            # switch off rejects a found status on hit and never publishes one.
            status = cached_read(
                'deletion_marker_cache',
                uid,
                'absent:' + plane_id(client),
                fetch,
                seconds=ttl('FSR_DELETION_NEGATIVE_TTL_SECONDS', 30),
                cacheable=lambda status: status is None or (keep_found and _is_status(status)),
            )
    except Exception:
        metrics.decision('deletion_marker', 'authority_unavailable', uid=uid)
        raise
    metrics.decision(
        'deletion_marker', 'account_deleted' if account_deletion_blocks_access(status) else 'allow', uid=uid
    )
    return status


def _is_status(value: Any) -> bool:
    # Mirrors normalize_account_deletion_status: a found marker is a stripped, non-empty string.
    return isinstance(value, str) and bool(value) and value == value.strip()


def account_deletion_blocks_user_work(uid: str, *, firestore_client: Any | None = None, fresh: bool = False) -> bool:
    """Shared fail-closed predicate for per-user background and public work.

    Keep this aligned with the normal account access fence: only explicitly
    restored/pre-acceptance statuses permit work. An unavailable authority
    raises so callers cannot silently process a deleting account. ``fresh``
    skips the negative cache, for a check that gates sending user content out.
    """
    if not uid or not uid.strip():
        raise ValueError('uid is required')
    from database.account_deletion_policy import account_deletion_blocks_access

    return account_deletion_blocks_access(
        get_user_deletion_wipe_status(uid, firestore_client=firestore_client, fresh=fresh)
    )


def _s4_read_deletion_status(uid: str, *, firestore_client: Any | None = None) -> str | None:
    from database.privacy_check_metrics import read_snapshot
    from database.account_deletion_policy import normalize_account_deletion_status
    from database.firestore_read_metrics import FirestoreReadOutcome, FirestoreReadSite, record_document_read

    client = account_deletion_firestore_client(firestore_client=firestore_client)
    snapshot = read_snapshot(
        'deletion_marker', account_deletion_document(uid, firestore_client=client), uid=uid, **mcp_auth_rpc_options()
    )
    record_document_read(
        FirestoreReadSite.USER_DELETION_WIPE_STATUS,
        FirestoreReadOutcome.HIT if snapshot.exists else FirestoreReadOutcome.MISS,
    )
    if not snapshot.exists:
        return None
    status = (snapshot.to_dict() or {}).get("wipe_status")
    status = normalize_account_deletion_status(marker_exists=True, raw_status=status)
    return status


def read_account_deletion_marker(uid: str, *, firestore_client: Any | None = None) -> dict[str, Any] | None:
    """Full marker payload for the owner-facing deletion-status surface.

    Uncached direct read: it is a cold, owner-initiated endpoint and the
    grace window fields (``wipe_due_at``) must be exact at read time.
    """
    from database.firestore_read_metrics import FirestoreReadOutcome, FirestoreReadSite, record_document_read

    client = account_deletion_firestore_client(firestore_client=firestore_client)
    snapshot = account_deletion_document(uid, firestore_client=client).get()
    record_document_read(
        FirestoreReadSite.USER_DELETION_WIPE_STATUS,
        FirestoreReadOutcome.HIT if snapshot.exists else FirestoreReadOutcome.MISS,
    )
    if not snapshot.exists:
        return None
    return dict(snapshot.to_dict() or {})


__all__ = [
    "ACCOUNT_DELETION_COLLECTION",
    "account_deletion_collection",
    "account_deletion_document",
    "account_deletion_firestore_client",
    "account_deletion_blocks_user_work",
    "get_user_deletion_wipe_status",
    "read_account_deletion_marker",
]
