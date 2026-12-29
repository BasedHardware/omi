"""Accounts whose owner asked for deletion and which wait for it: ``deletion_requests/{uid}``.

Support sets and clears the mark by hand (``scripts/support/ops.py deletion-request``). It erases
nothing and blocks no access; mass and marketing sends leave a marked account out
(``utils/mass_sends.py``). It is not the deletion itself (``account_deletions``) and never touches
a legal hold. Server-only: no API returns it, and the account wipe erases it
(``config/storage_retention_registry.yaml``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import transactional

from database.account_deletion_marker import account_deletion_document, account_deletion_firestore_client
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.firestore_retry import FIRESTORE_NO_RETRY

COLLECTION = 'deletion_requests'
READ_TIMEOUT_SECONDS = 10.0


class DeletionRequestRefused(RuntimeError):
    """The mark was not changed. The message names no account."""


def marked_uids(*, firestore_client: Any | None = None) -> frozenset[str]:
    """Every account a mass send leaves out: marked, or with a mark that does not say it was cleared."""
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    # A handful of documents set by hand, so one plain scan: no filter, no index, one attempt.
    rows = client.collection(COLLECTION).stream(retry=FIRESTORE_NO_RETRY, timeout=READ_TIMEOUT_SECONDS)
    return frozenset(row.id for row in rows if (row.to_dict() or {}).get('active') is not False)


@transactional
def _change(transaction: Any, client: Any, uid: str, new: dict[str, Any], apply: bool) -> dict[str, Any]:
    reference = client.collection(COLLECTION).document(uid)
    before = reference.get(transaction=transaction).to_dict()
    if new['active']:
        deletion = account_deletion_document(uid, firestore_client=client).get(transaction=transaction)
        status = (deletion.to_dict() or {}).get('wipe_status')
        if account_deletion_marker_blocks_access(marker_exists=deletion.exists, raw_status=status):
            raise DeletionRequestRefused('the deletion of this account has already started')
        # Also keeps a mark from outliving its account: the wipe erases the user document.
        if not client.collection('users').document(uid).get(transaction=transaction).exists:
            raise DeletionRequestRefused('no such account')
    elif before is None or before.get('active') is False:
        raise DeletionRequestRefused('this account has no active mark')
    changed = not (new['active'] and before is not None and before.get('active') is True)
    # A second set keeps the first date and case number.
    after = {**(before or {}), **new} if changed else before
    if changed and apply:
        transaction.set(reference, after)
    return {'changed': changed, 'before': before, 'after': after}


def set_mark(
    uid: str, *, set_by: str, case: str, now: datetime, apply: bool, firestore_client: Any | None = None
) -> dict[str, Any]:
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    mark = {'active': True, 'set_at': now, 'set_by': set_by, 'case': case, 'cleared_at': None}
    return _change(client.transaction(), client, uid, mark, apply)


def clear_mark(uid: str, *, now: datetime, apply: bool, firestore_client: Any | None = None) -> dict[str, Any]:
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    return _change(client.transaction(), client, uid, {'active': False, 'cleared_at': now}, apply)
