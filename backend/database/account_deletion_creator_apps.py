"""Creator-owned ``plugins_data`` enumeration shared by account-deletion holdback and wipe paths.

Resolves the exact Firestore plane used by ``users.delete_user_data`` so the wipe entry gate
and ``purge_user_subtree`` never disagree on split-plane deployments.
"""

from __future__ import annotations

from typing import Any

from google.cloud.firestore_v1.base_query import FieldFilter

from database._client import get_data_plane_firestore_client, get_firestore_client
from database.apps import apps_collection
from database.batch_account_authority import account_authority_writer_enabled


def creator_owned_apps_firestore_client(*, client: Any | None = None) -> Any:
    """Resolve the Firestore client that owns ``plugins_data`` during account deletion."""
    if client is not None:
        return client
    return get_data_plane_firestore_client() if account_authority_writer_enabled() else get_firestore_client()


def creator_owned_apps(uid: str, client: Any) -> list[tuple[str, dict[str, Any]]]:
    """Enumerate creator-owned marketplace apps on ``client`` with authoritative document IDs."""
    query = client.collection(apps_collection).where(filter=FieldFilter('uid', '==', uid))
    rows: list[tuple[str, dict[str, Any]]] = []
    for snapshot in query.stream():
        raw: object = snapshot.to_dict()
        data: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}
        rows.append((snapshot.id, data))
    return rows


def creator_owned_app_ids(uid: str, *, client: Any | None = None) -> frozenset[str]:
    """Return authoritative ``plugins_data`` document IDs created by ``uid``."""
    target = creator_owned_apps_firestore_client(client=client)
    return frozenset(doc_id for doc_id, _ in creator_owned_apps(uid, target))


__all__ = [
    'creator_owned_app_ids',
    'creator_owned_apps',
    'creator_owned_apps_firestore_client',
]
