"""Compatibility for shipped clients that probe the retired journal."""

from fastapi import APIRouter, Depends, HTTPException

from utils.executors import db_executor, run_blocking
from utils.other import endpoints as auth

router = APIRouter()


def limit(uid):
    from database.redis_db import check_rate_limit

    try:
        allowed, _, retry = check_rate_limit(uid, 'pendant_journal:v1', 240, 60)
    except Exception as error:
        raise HTTPException(503, 'journal_unavailable') from error
    if not allowed:
        raise HTTPException(429, 'journal_capacity', headers={'Retry-After': str(retry)})


@router.get('/v1/pendant-journal/capabilities', deprecated=True)
@router.post('/v1/pendant-journal/epochs', deprecated=True)
async def unavailable(uid: str = Depends(auth.get_current_user_uid)):
    await run_blocking(db_executor, limit, uid)
    raise HTTPException(status_code=403, detail='journal_unavailable')
