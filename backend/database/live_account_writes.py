"""Owns single-document writes to a person's data.

Each write reads the account's deletion state in its own transaction and is refused once the account may no
longer be written.
"""

from collections.abc import Callable
from typing import Any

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
    read_first: Callable[[Any], dict[str, Any]] | None = None,
) -> None:
    """Write ``ref`` unless the account is in deletion.

    ``during_grace`` is for work that was already running when the owner asked for the deletion. It still
    lands while the owner can cancel, so that a cancelled deletion loses nothing.
    ``first_write`` holds fields added only when ``ref`` does not exist yet.
    ``read_first`` reads in the same transaction. It returns fields that replace the given ones, or raises to refuse
    the write.
    """
    check = require_account_not_erasing if during_grace else require_active_account

    @transactional
    def write(transaction):
        check(transaction, client, uid)
        data = fields
        if first_write and not ref.get(transaction=transaction).exists:
            data = {**fields, **first_write}
        if read_first is not None:
            data = {**data, **read_first(transaction)}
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


def write_projected_user_row(client: Any, uid: str, patch: dict[str, Any], *, merge: bool | None = None) -> None:
    """Write the user row and its Go projection together unless the account is in deletion."""
    write_user_with_projection(client, uid, patch, account_check=require_active_account, merge=merge)
