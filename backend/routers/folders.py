from utils.conversations.retry_unreadable import retry_if_unreadable
from utils.conversations.layer import read_live_product, read_product as read_product_conversation
import logging

from utils.conversations import history_gate

from fastapi import APIRouter, Depends, HTTPException
from typing import List
from pydantic import ValidationError

import database.folders as folders_db
import database.conversations as conversations_db
from models.folder import (
    Folder,
    MoveConversationRequest,
)
from models.conversation import ConversationMutationResponse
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
    if not fresh_conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"status": "ok", "conversation": fresh_conversation}
