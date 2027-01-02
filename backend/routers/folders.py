from utils.conversations.retry_unreadable import retry_if_unreadable
from utils.conversations.layer import read_live_product, read_product as read_product_conversation
import logging
from datetime import datetime, timezone

from utils.observability import transcript_omissions
from utils.conversations import history_gate, search_disclosure, transcribing_hold

from fastapi import APIRouter, Depends, HTTPException, Query
from typing import List, Optional
from pydantic import ValidationError

import database.folders as folders_db
from database import conversation_markers
from database.conversation_markers import ConversationMarkersUnavailable, marker_ids
from database.ports.folders import FolderUpdate
import database.conversations as conversations_db
from models.folder import (
    Folder,
    CreateFolderRequest,
    UpdateFolderRequest,
    MoveConversationRequest,
    BulkMoveConversationsRequest,
    ReorderFoldersRequest,
    FolderMutationResponse,
    BulkMoveConversationsResponse,
)
from models.conversation import Conversation, ConversationMutationResponse
from utils.conversations.render import redact_conversation_for_list
from utils.other import endpoints as auth

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get('/v1/folders', response_model=List[Folder], tags=['folders'])
def get_folders(uid: str = Depends(auth.get_current_user_uid)):
    """
    Get all folders for the current user.
    Initializes system folders if this is the first access.
    """
    folders = folders_db.get_folders(uid)
    if not folders:
        folders = folders_db.initialize_system_folders(uid)

    valid_folders = []
    for f in folders:
        if not f or not f.id:
            continue
        try:
            Folder.model_validate(f.model_dump(exclude_unset=True))
            valid_folders.append(f.model_dump(exclude_unset=True))
        except ValidationError as e:
            invalid_fields = [err['loc'][0] for err in e.errors() if err.get('loc')]
            logger.warning(
                f"Skipping malformed folder doc {f.id} for uid {uid}: " f"missing/invalid fields {invalid_fields}"
            )
            continue
    return valid_folders


@router.post('/v1/folders', response_model=Folder, tags=['folders'])
def create_folder(request: CreateFolderRequest, uid: str = Depends(auth.get_current_user_uid)):
    """Create a new custom folder."""
    # Check folder limit (50 custom folders)
    existing = folders_db.get_folders(uid)
    custom_count = len([f for f in existing if not f.is_system])
    if custom_count >= 50:
        raise HTTPException(status_code=400, detail="Maximum folder limit reached (50 custom folders)")

    folder = folders_db.create_folder(
        uid,
        name=request.name,
        description=request.description,
        color=request.color,
        icon=request.icon,
    )
    return folder.model_dump(exclude_unset=True)


@router.patch('/v1/folders/{folder_id}', response_model=Folder, tags=['folders'])
def update_folder(folder_id: str, request: UpdateFolderRequest, uid: str = Depends(auth.get_current_user_uid)):
    """Update folder metadata (name, description, color, icon, order)."""
    update_data = request.model_dump(exclude_unset=True)
    # Released clients serialize an omitted field as null, not absent. The Folder model requires
    # name, color, icon, and order, so writing a null over the stored value would make every
    # Folder(**doc) read raise ValidationError (breaking GET /v1/folders and GET /v1/folders/{id})
    # with no un-poisoning path. A null for these required fields means "not sent".
    for field in ('name', 'color', 'icon', 'order'):
        if update_data.get(field) is None and field in update_data:
            update_data.pop(field)

    folder = folders_db.get_folder(uid, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")

    # Check the folder as the update would leave it, before writing: one that stays malformed cannot
    # be returned, and one the update repairs must go through. A write always stamps updated_at.
    candidate = {**folder.model_dump(exclude_unset=True), **update_data}
    if update_data:
        candidate['updated_at'] = datetime.now(timezone.utc)
    try:
        Folder.model_validate(candidate)
    except ValidationError as e:
        invalid_fields = [err['loc'][0] for err in e.errors() if err.get('loc')]
        logger.warning(f"Malformed folder doc {folder_id} for uid {uid}: missing/invalid fields {invalid_fields}")
        raise HTTPException(status_code=404, detail="Folder not found")
    if not update_data:
        return candidate

    updated = folders_db.update_folder(uid, folder_id, FolderUpdate(**update_data))
    if updated is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    return {**updated.model_dump(exclude_unset=True), **update_data}


@router.delete('/v1/folders/{folder_id}', status_code=204, tags=['folders'])
def delete_folder(
    folder_id: str,
    move_to_folder_id: Optional[str] = Query(None, description="Target folder for conversations (defaults to 'Other')"),
    uid: str = Depends(auth.get_current_user_uid),
):
    """Delete a folder and move its conversations to another folder."""
    folder = folders_db.get_folder(uid, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")

    if folder.is_system:
        raise HTTPException(status_code=400, detail="Cannot delete system folder")

    if move_to_folder_id:
        if move_to_folder_id == folder_id:
            raise HTTPException(status_code=400, detail="Cannot move conversations to the folder being deleted")
        if not folders_db.get_folder(uid, move_to_folder_id):
            raise HTTPException(status_code=404, detail="Target folder not found")

    folders_db.delete_folder(uid, folder_id, move_to_folder_id)


@router.post('/v1/folders/reorder', response_model=FolderMutationResponse, tags=['folders'])
def reorder_folders(request: ReorderFoldersRequest, uid: str = Depends(auth.get_current_user_uid)):
    """Reorder folders by providing an ordered list of folder IDs."""
    existing_ids = {folder.id for folder in folders_db.get_folders(uid)}
    unknown_ids = [folder_id for folder_id in request.folder_ids if folder_id not in existing_ids]
    if unknown_ids:
        raise HTTPException(status_code=422, detail={"message": "Unknown folder IDs", "folder_ids": unknown_ids})

    folders_db.reorder_folders(uid, request.folder_ids)
    return {"status": "ok"}


@router.get('/v1/folders/{folder_id}/conversations', response_model=List[Conversation], tags=['folders'])
@transcript_omissions.reader('folder')
def get_folder_conversations(
    folder_id: str,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    include_discarded: bool = Query(False),
    uid: str = Depends(auth.get_current_user_uid),
) -> List[Conversation]:
    """Get all conversations in a folder with pagination."""
    folder = folders_db.get_folder(uid, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")

    try:
        conversations = folders_db.get_conversations_in_folder(
            uid, folder_id, limit=limit, offset=offset, include_discarded=include_discarded
        )
    except ConversationMarkersUnavailable as error:
        raise HTTPException(status_code=503, detail='Conversation list temporarily unavailable') from error
    # Validate each record individually so one malformed/legacy conversation doesn't fail the whole list
    # with a 500.
    valid_conversations: List[Conversation] = []
    history = history_gate.HistoryGate(uid)
    with retry_if_unreadable('conversation_visibility'):
        prepared = [
            row
            for conv in conversations
            if (
                row := conversations_db.prepare_listed_conversation(
                    conv, uid, verify_source=True, defer_home_title=True
                )
            )
            is not None
        ]
        cards = search_disclosure.cards(uid, prepared, preserve_owner_title=True)
    for card in cards:
        try:
            projected = history.row(transcribing_hold.project(card))
            valid_conversations.append(Conversation.model_validate(redact_conversation_for_list(projected)))
        except ValidationError as e:
            transcript_omissions.record_invalid_row('folder', e)
    return valid_conversations


@router.patch(
    '/v1/conversations/{conversation_id}/folder', response_model=ConversationMutationResponse, tags=['folders']
)
def move_conversation_to_folder(
    conversation_id: str, request: MoveConversationRequest, uid: str = Depends(auth.get_current_user_uid)
):
    """Move a conversation to a different folder."""
    conversation = read_product_conversation(conversations_db.get_conversation, uid, conversation_id)
    if not conversation or conversation.get('deleted', False):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")
    history_gate.require_readable(uid, conversation)

    if request.folder_id:
        folder = folders_db.get_folder(uid, request.folder_id)
        if not folder:
            raise HTTPException(status_code=404, detail="Folder not found")

    with retry_if_unreadable('conversation_visibility'):
        moved = folders_db.move_conversation_to_folder(uid, conversation_id, request.folder_id)
    if moved is False:
        raise HTTPException(status_code=404, detail="Conversation not found")
    with retry_if_unreadable('conversation_visibility'):
        fresh_conversation = read_live_product(conversations_db.get_conversation, uid, conversation_id)
        cards = search_disclosure.cards(uid, [fresh_conversation]) if fresh_conversation else []
    if not cards:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if cards[0].get('is_locked'):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")
    history_gate.require_readable(uid, cards[0])
    return {"status": "ok", "conversation": cards[0]}


@router.post(
    '/v1/folders/{folder_id}/conversations/bulk-move',
    response_model=BulkMoveConversationsResponse,
    tags=['folders'],
)
def bulk_move_conversations(
    folder_id: str, request: BulkMoveConversationsRequest, uid: str = Depends(auth.get_current_user_uid)
):
    """Move multiple conversations to a folder."""
    ids = list(dict.fromkeys(request.conversation_ids))
    folder = folders_db.get_folder(uid, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")

    # Validate none of the conversations are locked or deleted
    history = history_gate.HistoryGate(uid)
    rows = [(cid, read_product_conversation(conversations_db.get_conversation, uid, cid)) for cid in ids]
    with retry_if_unreadable('conversation_visibility'):
        removed = conversation_markers.deleted_ids(
            uid, (key for cid, row in rows if row for key in marker_ids(cid, row.get('id'))), compact=True
        )
    for conv_id, conv in rows:
        if not conv or conv.get('deleted', False) or not removed.isdisjoint(marker_ids(conv_id, conv.get('id'))):
            raise HTTPException(status_code=404, detail=f"Conversation {conv_id} not found")
        if conv.get('is_locked', False):
            raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")
        if history.hides(conv):
            raise history_gate.locked_error()

    with retry_if_unreadable('conversation_visibility'):
        # Each move may also write its old folder's count, so a part stays below 500 writes.
        moved = sum(
            folders_db.bulk_move_conversations_to_folder(uid, ids[start : start + 240], folder_id)
            for start in range(0, len(ids), 240)
        )
    if moved != len(ids):
        # The apps apply the folder to the whole selection on success.
        raise HTTPException(status_code=404, detail='Some conversations were not found')
    return {"status": "ok", "moved_count": moved}
