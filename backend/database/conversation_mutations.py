"""Durable, idempotent conversation mutations for offline-capable clients."""

from database import conversation_markers
import copy
import hashlib
import json
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from google.cloud import firestore

from ._client import get_firestore_client, run_transactional
from .conversation_disclosure import CLEANED_AT, CLEAN_OF
from .conversation_revisions import ensure_timezone_aware, firestore_revision_datetime
from .conversations import conversations_collection
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.media_disclosure import without_named_lines

_RECEIPTS_COLLECTION = 'mutation_receipts'


class ConversationMutationNotFoundError(LookupError):
    """The target conversation disappeared before its mutation committed."""


class ConversationMutationLockedError(PermissionError):
    """A new mutation cannot change a plan-locked conversation."""


class ConversationMutationConflictError(RuntimeError):
    """A durable typed conflict for a mutation that cannot be applied."""

    def __init__(self, response: Dict[str, Any]):
        super().__init__(str(response.get('code', 'conversation mutation conflict')))
        self.response = response


class ConversationMutationReceiptUnavailableError(RuntimeError):
    """A committed receipt could not be read back into a canonical response."""


def _normalized_revision(value: Any) -> Optional[datetime]:
    revision = firestore_revision_datetime(value)
    return revision.astimezone(timezone.utc) if revision is not None else None


def _sync_state(data: Dict[str, Any], revision: Any) -> Dict[str, Any]:
    """Build the bounded user-owned projection stored in mutation receipts."""
    structured = data.get('structured')
    generated_title = structured.get('title') if isinstance(structured, Mapping) else None
    user_title = data.get('user_title')
    title = user_title if isinstance(user_title, str) else generated_title if isinstance(generated_title, str) else None
    return {
        'revision': revision,
        'title': title,
        'starred': bool(data.get('starred', False)),
        'folder_id': data.get('folder_id'),
        'visibility': data.get('visibility') or 'private',
    }


def _precedes_cleaning(receipt: Any, current: Dict[str, Any]) -> bool:
    """Whether the title of the receipt may retell a line that was since taken out of the conversation."""
    if not current.get(CLEAN_OF) and not current.get(CLEANED_AT):
        return False
    cleaned, answered = current.get(CLEANED_AT), _normalized_revision(getattr(receipt, 'update_time', None))
    return not isinstance(cleaned, datetime) or answered is None or answered <= cleaned


def _fingerprint(base_revision: datetime, operation: Dict[str, Any]) -> str:
    revision = ensure_timezone_aware(base_revision).astimezone(timezone.utc).isoformat()
    intent = json.dumps(
        {'base_revision': revision, 'operation': operation},
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=True,
    )
    return hashlib.sha256(intent.encode('utf-8')).hexdigest()


def _receipt_id(client_mutation_id: str) -> str:
    """Keep arbitrary released-client identifiers out of Firestore paths."""
    return hashlib.sha256(client_mutation_id.encode('utf-8')).hexdigest()


def _apply_operation(current: Dict[str, Any], operation: Dict[str, Any]) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """Project one validated user-owned operation into state and Firestore patch."""
    operation_type = operation.get('type')
    next_state = copy.deepcopy(current)
    if operation_type == 'set_title':
        title = operation.get('title')
        if not isinstance(title, str):
            raise ValueError('set_title requires title')
        structured = next_state.get('structured')
        current_structured_title = structured.get('title') if isinstance(structured, Mapping) else None
        patch = (
            {'structured.title': title, 'user_title': title, 'summary_due_at': None}
            if current.get('user_title') != title or current_structured_title != title
            else {}
        )
        if patch:
            next_state['summary_due_at'] = None
        next_state['user_title'] = title
        if not isinstance(structured, dict):
            structured = {}
            next_state['structured'] = structured
        structured['title'] = title
        return next_state, patch

    if operation_type == 'set_starred':
        starred = operation.get('starred')
        if not isinstance(starred, bool):
            raise ValueError('set_starred requires starred')
        patch = {'starred': starred} if bool(current.get('starred', False)) != starred else {}
        next_state['starred'] = starred
        return next_state, patch

    raise ValueError(f'unsupported conversation mutation: {operation_type}')


def apply_conversation_sync_mutation(
    uid: str,
    conversation_id: str,
    *,
    client_mutation_id: str,
    base_revision: datetime,
    operation: Dict[str, Any],
    firestore_client: Any = None,
) -> tuple[Dict[str, Any], bool]:
    """Apply one user mutation exactly once against a canonical revision.

    The conversation write and its compact receipt share one Firestore commit.
    For a real state change, the receipt document's own ``update_time`` is the
    commit revision returned on both the first response and every retry. A no-op
    stores the conversation's existing revision because Firestore may preserve
    a document's old ``update_time`` when an update changes no values.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    owner = client.collection('users').document(uid)
    conversation_ref = owner.collection(conversations_collection).document(conversation_id)
    receipt_ref = conversation_ref.collection(_RECEIPTS_COLLECTION).document(_receipt_id(client_mutation_id))
    fingerprint = _fingerprint(base_revision, operation)
    replayed = False
    retitled: Optional[Dict[str, Any]] = None

    @firestore.transactional
    def _apply(transaction) -> None:
        nonlocal replayed, retitled
        # Firestore requires every read to finish before the first write.
        receipt_snapshot = receipt_ref.get(transaction=transaction)
        conversation_snapshot = conversation_ref.get(transaction=transaction)
        current = (conversation_snapshot.to_dict() or {}) if getattr(conversation_snapshot, 'exists', False) else {}
        # Before the receipt: an earlier answer holds the title too.
        if conversation_markers.deleted_in(transaction, owner, conversation_id, current.get('id')):
            raise ConversationMutationNotFoundError(conversation_id)
        if not current or current.get('deleted') or is_pre_pairing_quarantined(current):
            raise ConversationMutationNotFoundError(conversation_id)
        shown = without_named_lines(current)
        retitled = _sync_state(shown, None) if shown is not current else None

        if getattr(receipt_snapshot, 'exists', False):
            receipt = receipt_snapshot.to_dict() or {}
            if receipt.get('client_mutation_id') != client_mutation_id or receipt.get('fingerprint') != fingerprint:
                raise ConversationMutationConflictError(
                    {
                        'status': 'conflict',
                        'code': 'mutation_id_reused',
                        'client_mutation_id': client_mutation_id,
                        'conversation_id': conversation_id,
                        'conversation': None,
                    }
                )
            replayed = True
            if retitled is None and _precedes_cleaning(receipt_snapshot, current):
                retitled = _sync_state(current, None)
            return

        if current.get('is_locked', False):
            raise ConversationMutationLockedError(conversation_id)
        current_revision = _normalized_revision(getattr(conversation_snapshot, 'update_time', None))
        requested_revision = ensure_timezone_aware(base_revision).astimezone(timezone.utc)

        if current_revision is None:
            response = {
                'status': 'conflict',
                'code': 'revision_unavailable',
                'client_mutation_id': client_mutation_id,
                'conversation_id': conversation_id,
                'conversation': None,
            }
            transaction.create(
                receipt_ref,
                {
                    'schema_version': 1,
                    'client_mutation_id': client_mutation_id,
                    'fingerprint': fingerprint,
                    'response': response,
                },
            )
            return

        if requested_revision != current_revision:
            response = {
                'status': 'conflict',
                'code': 'base_revision_mismatch',
                'client_mutation_id': client_mutation_id,
                'conversation_id': conversation_id,
                'conversation': _sync_state(current, current_revision),
            }
            transaction.create(
                receipt_ref,
                {
                    'schema_version': 1,
                    'client_mutation_id': client_mutation_id,
                    'fingerprint': fingerprint,
                    'response': response,
                },
            )
            return

        next_state, patch = _apply_operation(current, operation)
        response_state = _sync_state(next_state, current_revision)
        revision_source = 'stored'
        if patch:
            # Both writes use one atomic commit, so the receipt metadata carries
            # the exact post-write conversation revision without timestamp loss.
            response_state.pop('revision')
            revision_source = 'receipt_update_time'
        response = {
            'status': 'ok',
            'client_mutation_id': client_mutation_id,
            'conversation_id': conversation_id,
            'conversation': response_state,
        }
        if patch:
            transaction.update(conversation_ref, patch)
        transaction.create(
            receipt_ref,
            {
                'schema_version': 1,
                'client_mutation_id': client_mutation_id,
                'fingerprint': fingerprint,
                'revision_source': revision_source,
                'response': response,
            },
        )

    run_transactional(client, _apply)

    receipt_snapshot = receipt_ref.get()
    if not getattr(receipt_snapshot, 'exists', False):
        raise ConversationMutationReceiptUnavailableError('conversation mutation receipt was not readable after commit')
    receipt = receipt_snapshot.to_dict() or {}
    if receipt.get('client_mutation_id') != client_mutation_id or receipt.get('fingerprint') != fingerprint:
        raise ConversationMutationConflictError(
            {
                'status': 'conflict',
                'code': 'mutation_id_reused',
                'client_mutation_id': client_mutation_id,
                'conversation_id': conversation_id,
                'conversation': None,
            }
        )
    response = receipt.get('response')
    if not isinstance(response, dict):
        raise ConversationMutationReceiptUnavailableError('conversation mutation receipt has no response')
    if retitled is not None and isinstance(response.get('conversation'), dict):
        # As in the lists, and also in an answer from before the deletion.
        response = {**response, 'conversation': {**response['conversation'], 'title': retitled['title']}}
    if response.get('status') == 'conflict':
        raise ConversationMutationConflictError(response)
    result = copy.deepcopy(response)
    conversation = result.get('conversation')
    if receipt.get('revision_source') == 'receipt_update_time' and isinstance(conversation, dict):
        revision = _normalized_revision(getattr(receipt_snapshot, 'update_time', None))
        if revision is None:
            raise ConversationMutationReceiptUnavailableError('conversation mutation receipt has no revision')
        conversation['revision'] = revision
    return result, replayed
