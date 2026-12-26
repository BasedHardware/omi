"""Commit-time authority for effects planned from a conversation snapshot."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import (
    account_deletion_blocks_access,
    account_deletion_restorable,
    normalize_account_deletion_status,
)
from database.conversation_revisions import firestore_revision_datetime
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from models.finalization_owner import ENGINE_FIELD, EPOCH_FIELD, python_owns_finalization

_SOURCE_FIELDS = ['deleted', 'discarded', 'sync_merged_into', 'sync_content_revision', ENGINE_FIELD, EPOCH_FIELD]


class ConversationEffectFenced(RuntimeError):
    """An effect lost its source or account authority before commit."""


class AccountUnavailable(ConversationEffectFenced):
    """The account is in deletion, so nothing may be written for it."""

    def __init__(self, message: str, *, status: str | None = None):
        super().__init__(message)
        self.status = status


class ConversationEffectSourceChanged(ConversationEffectFenced):
    """The conversation snapshot used to authorize or generate the effect changed."""


@dataclass(frozen=True)
class ConversationEffectSource:
    conversation_id: str
    revision: int | None
    owner_epoch: int | None

    def validate(self, transaction, client, uid: str) -> None:
        snapshot = _read_current_conversation(transaction, client, uid, self.conversation_id)
        row = snapshot.to_dict() or {}
        if (
            not python_owns_finalization(row)
            or row.get(EPOCH_FIELD) != self.owner_epoch
            or not _revision_matches(row, self.revision)
        ):
            raise ConversationEffectSourceChanged('conversation effect source changed')


@dataclass(frozen=True)
class GoConversationEffectSource(ConversationEffectSource):
    """Commit authority for a serving effect routed through the Go receiver."""

    job_id: str
    finalization_revision: int

    def validate(self, transaction, client, uid: str) -> None:
        snapshot = _read_current_conversation(
            transaction,
            client,
            uid,
            self.conversation_id,
            field_paths=[*_SOURCE_FIELDS, 'finalization_job_id', 'finalization_revision'],
        )
        row = snapshot.to_dict() or {}
        epoch, finalization_revision = row.get(EPOCH_FIELD), row.get('finalization_revision')
        if (
            row.get(ENGINE_FIELD) != 'go'
            or type(epoch) is not int
            or epoch != self.owner_epoch
            or row.get('finalization_job_id') != self.job_id
            or type(finalization_revision) is not int
            or finalization_revision != self.finalization_revision
            or not _revision_matches(row, self.revision)
        ):
            raise ConversationEffectSourceChanged('Go conversation effect source changed')


@dataclass(frozen=True)
class UndeletedConversation(ConversationEffectSource):
    """Authority that only a deletion takes away. Later speech, an edit or a merge does not."""

    revision: int | None = None
    owner_epoch: int | None = None

    def validate(self, transaction, client, uid: str) -> None:
        require_conversation_not_tombstoned(transaction, client, uid, self.conversation_id)


def _revision_matches(row: Mapping[str, Any], expected: int | None) -> bool:
    revision = row.get('sync_content_revision')
    return (revision is None or type(revision) is int) and revision == expected


@dataclass(frozen=True)
class ProfileConversationInput:
    conversation_id: str
    revision: int | None
    updated_at: datetime

    def validate(self, transaction, client, uid: str) -> None:
        snapshot = _read_current_conversation(transaction, client, uid, self.conversation_id)
        if not _revision_matches(snapshot.to_dict() or {}, self.revision) or (
            firestore_revision_datetime(snapshot.update_time) != self.updated_at
        ):
            raise ConversationEffectSourceChanged('profile conversation input changed')


def conversation_tombstoned(transaction, client, uid: str, conversation_id: str) -> bool:
    """A delete writes this marker first and can fail before it flags the row, so the row alone proves nothing."""
    user = client.collection('users').document(uid)
    return user.collection(TOMBSTONES).document(conversation_id).get(transaction=transaction).exists


def require_conversation_not_tombstoned(transaction, client, uid: str, conversation_id: str) -> None:
    if conversation_tombstoned(transaction, client, uid, conversation_id):
        raise ConversationEffectSourceChanged('conversation effect source unavailable')


def _read_current_conversation(transaction, client, uid: str, conversation_id: str, *, field_paths=None):
    require_conversation_not_tombstoned(transaction, client, uid, conversation_id)
    snapshot = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .document(conversation_id)
        .get(transaction=transaction, field_paths=_SOURCE_FIELDS if field_paths is None else field_paths)
    )
    row = snapshot.to_dict() or {}
    if not snapshot.exists or row.get('deleted') or row.get('discarded') or row.get('sync_merged_into'):
        raise ConversationEffectSourceChanged('conversation effect source unavailable')
    return snapshot


def _deletion_status(snapshot) -> str | None:
    raw_status = (snapshot.to_dict() or {}).get('wipe_status')
    return normalize_account_deletion_status(marker_exists=snapshot.exists, raw_status=raw_status)


def require_active_account(transaction, client, uid: str) -> None:
    snapshot = account_deletion_document(uid, firestore_client=client).get(transaction=transaction)
    status = _deletion_status(snapshot)
    if account_deletion_blocks_access(status):
        raise AccountUnavailable('conversation effect account unavailable', status=status)


def require_account_not_erasing(transaction, client, uid: str) -> None:
    """Refuse once the owner can no longer cancel the deletion.

    For work that was already running when the deletion was requested. A write committed before the erasure is
    claimed is removed by it, and is kept if the owner cancels instead.
    """
    snapshot = account_deletion_document(uid, firestore_client=client).get(transaction=transaction)
    status = _deletion_status(snapshot)
    if account_deletion_blocks_access(status) and not account_deletion_restorable(status):
        raise AccountUnavailable('account is being erased', status=status)
