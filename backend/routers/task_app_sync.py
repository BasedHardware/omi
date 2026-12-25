"""Scheduler and webhook entrypoints that keep tasks in step with Todoist and Google Tasks."""

import base64
import hashlib
import hmac
import json
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Request

from config.task_app_sync import task_app_sync_enabled
from database.firestore_read_origin import read_origin
from utils.cloud_tasks import verify_cloud_tasks_oidc
from utils.executors import db_executor, run_blocking
from utils.task_app_sync import note_todoist_event, sync_due_connections

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post('/v2/task-integrations/sync', include_in_schema=False)
@read_origin('job:task_app_sync')
async def sync_task_apps(_retry_count: int = Depends(verify_cloud_tasks_oidc)):
    counts = await sync_due_connections()
    logger.info('event=task_app_sync %s', ' '.join(f'{key}={value}' for key, value in sorted(counts.items())))
    return counts


def _signed_by_todoist(body: bytes, signature: str) -> bool:
    secret = os.getenv('TODOIST_CLIENT_SECRET')
    if not secret:
        return False
    expected = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest())
    return hmac.compare_digest(expected, signature.encode())


@router.post('/v2/integrations/todoist/webhook', include_in_schema=False)
async def todoist_webhook(request: Request):
    """Only makes the person's connection due; the event's own contents are never applied."""
    body = await request.body()
    if not _signed_by_todoist(body, request.headers.get('x-todoist-hmac-sha256', '')):
        raise HTTPException(status_code=401, detail='Invalid signature')
    if not task_app_sync_enabled():
        return {'status': 'ok'}
    try:
        event = json.loads(body)
    except ValueError as error:
        raise HTTPException(status_code=400, detail='Invalid JSON') from error
    if isinstance(event, dict):
        await run_blocking(db_executor, note_todoist_event, event)
    return {'status': 'ok'}
