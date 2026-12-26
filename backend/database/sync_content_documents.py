"""Canonical owner-scoped sync receipt address and retention shared by intake writers."""

from typing import Any

from utils.sync.stage import collection_name

LEDGER_RETENTION_DAYS = 45


def sync_content_document(client: Any, uid: str, content_id: str) -> Any:
    collection = collection_name('sync_content_ledger')
    return client.collection('users').document(uid).collection(collection).document(content_id)
