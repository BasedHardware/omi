"""Owns single-document writes to a person's data.

Each write reads the account's deletion state in its own transaction and is refused once the account may no
longer be written.
"""

from typing import Any, Callable

from google.cloud.firestore_v1 import transactional

from database._client import run_transactional
from database.batch_go_privacy import write_user_with_projection
from database.conversation_effect_fence import require_account_not_erasing, require_active_account


def set_for_account(
    uid: str,
    ref: Any,
    fields: dict[str, Any],
    *,
    client: Any,
    merge: Any = False,
    create: bool = False,
    during_grace: bool = False,
    first_write: dict[str, Any] | None = None,
    attempts: int = 3,
) -> None:
    """Write ``ref`` unless the account is in deletion.

    ``during_grace`` is for work that was already running when the owner asked for the deletion. It still
    lands while the owner can cancel, so that a cancelled deletion loses nothing.
    ``first_write`` holds fields added only when ``ref`` does not exist yet.
    """
    check = require_account_not_erasing if during_grace else require_active_account

    @transactional
    def write(transaction):
        check(transaction, client, uid)
        data = fields
        if first_write and not ref.get(transaction=transaction).exists:
            data = {**fields, **first_write}
        if create:
            transaction.create(ref, data)
        else:
            transaction.set(ref, data, merge=merge)

    # A replayed create can meet its own first commit, so only the merges and sets restart on a throttle.
    run_transactional(client, write, attempts=attempts, transient=not create)


def merge_user_row(uid: str, fields: dict[str, Any], *, client: Any, merge: Any = True, attempts: int = 3) -> None:
    """Merge fields into ``users/{uid}`` unless the account is in deletion."""
    set_for_account(
        uid, client.collection('users').document(uid), fields, client=client, merge=merge, attempts=attempts
    )


def change_user_row(uid: str, change: Callable[[dict[str, Any]], dict[str, Any]], *, client: Any) -> None:
    """Merge what ``change`` makes of the stored ``users/{uid}`` row, unless the account is in deletion.

    The read and the write are one transaction, so ``change`` can run again. An empty result writes nothing.
    """
    ref = client.collection('users').document(uid)

    @transactional
    def write(transaction):
        require_active_account(transaction, client, uid)
        fields = change(ref.get(transaction=transaction).to_dict() or {})
        if fields:
            transaction.set(ref, fields, merge=True)

    run_transactional(client, write, transient=True)


def write_projected_user_row(client: Any, uid: str, patch: dict[str, Any], *, merge: bool | None = None) -> None:
    """Write the user row and its Go projection together unless the account is in deletion."""
    write_user_with_projection(client, uid, patch, account_check=require_active_account, merge=merge)
