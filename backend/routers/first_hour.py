"""Internal iPhone first-hour QA. No public enrollment or control of paywall traffic."""

import os
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from database import first_hour
from utils.other.endpoints import get_current_user_uid

router = APIRouter()


class FirstHourRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['read', 'assign', 'start', 'decline', 'return']
    paywall: str | None = Field(default=None, pattern=r'^[A-Za-z0-9_.:-]{1,80}$')
    device_id: str | None = Field(default=None, min_length=1, max_length=128)
    session_started_at: AwareDatetime | None = None


class FirstHourState(BaseModel):
    assigned_at: AwareDatetime
    first_paired_at: AwareDatetime
    device_hash: str
    arm: Literal['usualHome', 'invitation']
    paywall: str
    baseline: bool
    decision: Literal['pending', 'started', 'declined']
    started_at: AwareDatetime | None
    returned_at: AwareDatetime | None


class FirstHourResponse(BaseModel):
    state: FirstHourState | None


@router.post('/v1/users/me/first-hour', include_in_schema=False, response_model=FirstHourResponse)
def first_hour_state(body: FirstHourRequest, uid: str = Depends(get_current_user_uid)):
    mode = os.getenv('OMI_FIRST_HOUR_QA_MODE', 'baseline')
    allowed = (entry.strip() for entry in os.getenv('OMI_FIRST_HOUR_QA_UIDS', '').split(','))
    if mode not in ('baseline', 'trial') or not uid or uid not in allowed:
        raise HTTPException(status_code=404)
    if body.action in ('assign', 'return') and not (body.device_id or '').strip():
        raise HTTPException(status_code=422, detail='Missing pendant')
    if body.action == 'assign' and not body.paywall:
        raise HTTPException(status_code=422, detail='Missing paywall stratum')
    if body.action == 'return' and body.session_started_at is None:
        raise HTTPException(status_code=422, detail='Missing session start')
    return {'state': first_hour.apply(uid, baseline=mode == 'baseline', **body.model_dump())}
