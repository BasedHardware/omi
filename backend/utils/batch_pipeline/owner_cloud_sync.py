"""Whether a batch unit may keep playback audio: its binding's cloud sync AND the owner's, read now (SCA-9622).

The binding's ``private_cloud_sync_enabled`` is a snapshot from admission. A unit admitted while
sync was on can project after the owner turned it off. David (2026-12-17): the toggle means "store
audio on cloud to play back later", not "stop transcribing", so such a unit is still transcribed,
but neither its receipt asks for playback audio nor its new conversation row claims cloud sync.
"""

from __future__ import annotations

from typing import Any

from database.batch_account_authority_schema import account_recording_policy_denies


def owner_cloud_sync(client: Any, binding: Any, transaction: Any = None) -> bool:
    """The binding's and the owner's live cloud sync; inside ``transaction`` when given.

    Read in the assignment transaction, an opt-out that commits first is seen and one that
    commits later aborts the assignment. A binding without sync reads nothing.
    """
    return bool(binding.private_cloud_sync_enabled) and owner_allows(client, binding.owner_id, transaction)


def owner_allows(client: Any, uid: str, transaction: Any = None) -> bool:
    user = (
        client.collection('users')
        .document(uid)
        .get(field_paths=['private_cloud_sync_enabled'], transaction=transaction)
    )
    return bool(user.exists) and not account_recording_policy_denies(user.to_dict() or {})
