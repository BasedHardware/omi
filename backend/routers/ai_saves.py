"""The user's side of what connected AIs save: see, approve, undo, and decide who may."""

from datetime import datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from utils.memory import ai_saves
from utils.other import endpoints as auth

router = APIRouter()


class AiSave(BaseModel):
    id: str
    memory_id: Optional[str] = None
    text: str
    quote: Optional[str] = None
    chat_topic: Optional[str] = None
    agent: str
    connection_id: Optional[str] = None
    state: Literal['saved', 'waiting', 'undone', 'replaced']
    can_change: bool
    created_at: datetime


class AiSavesPage(BaseModel):
    saves: List[AiSave]
    next_cursor: Optional[str] = None


class AiConnection(BaseModel):
    id: str
    agent: str
    name: Optional[str] = None
    can_read: bool
    can_save: bool
    last_read_at: Optional[datetime] = None


class AiConnections(BaseModel):
    connections: List[AiConnection]


class AiConnectionUpdate(BaseModel):
    can_save: bool


class AiSaveApproval(BaseModel):
    text: Optional[str] = Field(default=None, max_length=ai_saves.TEXT_MAX_CHARS)


@router.get('/v1/ai-saves', tags=['memories'], response_model=AiSavesPage)
def list_ai_saves(
    cursor: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=100),
    uid: str = Depends(auth.get_current_user_uid),
):
    return ai_saves.list_saves(uid, limit=limit, cursor=cursor)


@router.post('/v1/ai-saves/{save_id}/undo', tags=['memories'], response_model=AiSave)
def undo_ai_save(save_id: str, uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'memories:modify'))):
    return ai_saves.undo(uid, save_id)


@router.post('/v1/ai-saves/{save_id}/restore', tags=['memories'], response_model=AiSave)
def restore_ai_save(
    save_id: str, uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'memories:modify'))
):
    return ai_saves.restore(uid, save_id)


@router.post('/v1/ai-saves/{save_id}/approve', tags=['memories'], response_model=AiSave)
def approve_ai_save(
    save_id: str,
    approval: AiSaveApproval,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'memories:modify')),
):
    return ai_saves.approve(uid, save_id, approval.text)


@router.get('/v1/ai-connections', tags=['memories'], response_model=AiConnections)
def list_ai_connections(uid: str = Depends(auth.get_current_user_uid)):
    return {'connections': ai_saves.connections(uid)}


@router.put('/v1/ai-connections/{connection_id}', tags=['memories'], response_model=AiConnections)
def update_ai_connection(connection_id: str, update: AiConnectionUpdate, uid: str = Depends(auth.get_current_user_uid)):
    return {'connections': ai_saves.set_can_save(uid, connection_id, update.can_save)}
