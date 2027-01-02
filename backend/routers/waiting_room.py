"""Authenticated account markers for the mobile Waiting Room."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from database import waiting_room
from utils.email.waiting_room import enabled
from utils.other import endpoints as auth

router = APIRouter()


class WaitingRoomVisit(BaseModel):
    action: Literal['entered', 'ordered', 'have_omi']


@router.post('/v1/users/waiting-room', tags=['users'])
def record_waiting_room_visit(body: WaitingRoomVisit, uid: str = Depends(auth.get_current_user_uid)) -> dict[str, str]:
    waiting_room.record_visit(uid, body.action, enroll=body.action == 'entered' and enabled(uid))
    return {'status': 'ok'}
