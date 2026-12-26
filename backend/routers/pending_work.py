"""Filter-independent processing projection and owner-only recovery endpoints."""

from __future__ import annotations
from utils.conversations import recording_retry
from utils.conversations.layer import read_product as read_product_conversation
from utils.conversations.media_disclosure import refuse_deleted_text

from contextlib import contextmanager
import hashlib
import logging
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from fastapi.responses import JSONResponse, Response
from google.cloud import firestore

from config.app_channel import APP_CHANNEL_HEADER
from config.home import home_step_projection_enabled
from config.home_processing import ownership_enabled
from database import processing_attention as store
from database import sync_jobs
from database._client import db, run_transactional
from utils.other.request_deadline import (
    REPROCESS_REQUEST_BUDGET_SECONDS,
    request_deadline_absolute,
    reset_request_deadline,
    set_request_deadline,
)
from models.pending_work import (
    AttentionItemsPage,
    AttentionRetryAllResponse,
    AttentionRetryResponse,
    PendingWorkSnapshot,
    RetryAllRequest,
    SeenRequest,
)
from utils.other import endpoints as auth

router = APIRouter(tags=['processing'])

# Released apps still send these headers. Episodes are retired (SCA-5535), so no live
# episode owns a recording and both are ignored; they stay declared so the spec is unchanged.
OWNERSHIP_HEADER = 'X-Omi-Home-Ownership'


@router.get('/v1/pending-work', response_model=PendingWorkSnapshot, response_model_exclude_unset=True)
def pending_work(
    uid: str = Depends(auth.get_current_user_uid),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    home_ownership: Optional[str] = Header(None, alias=OWNERSHIP_HEADER),
):
    attention = store.list_items(uid, scan_limit=store.LIMIT)
    conversations = store.pending_conversations(uid)
    if ownership_enabled(uid):
        represented = {cid for item in conversations for cid in item['conversation_ids']}
        syncs = sync_jobs.pending_sync_jobs(uid, listed_conversation_ids=represented)
    else:
        syncs = sync_jobs.pending_sync_jobs(uid)
    return {
        'enabled': True,
        'home_processing_today': home_step_projection_enabled(),
        'items': conversations + syncs,
        'attention_unseen_count': sum(not item['seen'] for item in attention),
    }


@router.get('/v1/attention-items', response_model=AttentionItemsPage)
def attention_items(uid: str = Depends(auth.get_current_user_uid)):
    items = store.list_items(uid)
    return {'enabled': True, 'items': items, 'unseen_count': sum(not item['seen'] for item in items)}


def _operation_response(operation: dict[str, Any]) -> dict[str, Any]:
    return {'operation_id': operation['operation_id'], 'state': operation['state']}


@contextmanager
def _retry_deadline():
    # Reuse the caller's budget when the sweep already set one.
    deadline = (
        None if request_deadline_absolute() is not None else set_request_deadline(REPROCESS_REQUEST_BUDGET_SECONDS)
    )
    try:
        yield
    finally:
        if deadline is not None:
            reset_request_deadline(deadline)


def run_claimed_retry(
    uid: str,
    item_id: str | None,
    operation: dict[str, Any],
    background_tasks: BackgroundTasks,
    *,
    first_party_only: bool = False,
    automatic: bool = False,
) -> None:
    """Run one owned claim and finish it; the attention Retry and the automatic retry share it.

    ``automatic`` says nobody asked for this run, so an old conversation gets no new tasks.

    Existing reprocess is synchronous. Share its implementation, preserving speaker learning.
    """
    from routers.conversations import execute_reprocess, read_card
    from database import conversations as conversations_db
    from database.conversations_v3_fence import summary_source
    from utils.conversations.v3 import Conflict
    from utils.conversations.factory import deserialize_conversation

    try:
        raw = read_product_conversation(conversations_db.get_conversation, uid, operation['conversation_id'])
        if not raw or conversations_db.is_soft_deleted(raw) or store.generation(raw) != operation['generation']:
            store.finish(uid, operation, 'failed', item_id)
            operation['state'] = 'failed'
            return
        if not store.unresolved(raw):
            store.finish(uid, operation, 'succeeded', item_id)
            operation['state'] = 'succeeded'
            return
        if raw.get('has_transcript_corrections'):
            from database.conversations_v3_processing import summary_projection_ready

            if not summary_projection_ready(raw):
                if not automatic:
                    from utils.llm.gateway_error_contract import retryable_processing_response

                    raise retryable_processing_response('transcript_edits_unavailable')
                store.finish(uid, operation, 'failed', item_id)
                operation['state'] = 'failed'
                return
        conversation = deserialize_conversation(raw)
        card = read_card(uid, conversation.id, raw)
        if card.view is None or card.holds_deleted or not store.owns_live_claim(uid, operation):
            store.finish(uid, operation, 'failed', item_id)
            operation['state'] = 'failed'
            return
        with _retry_deadline(), summary_source(uid, conversation.id, raw):
            result = execute_reprocess(
                uid,
                conversation.id,
                conversation,
                conversation.language or 'en',
                None,
                None,
                bool(raw.get('discarded')),
                background_tasks,
                None,
                first_party_only=first_party_only,
                automatic_retry=automatic,
                before_persist=refuse_deleted_text(uid, conversation.id, raw),
            )
        state = 'failed' if not result.structured.overview else 'succeeded'
    except Exception as error:
        store.finish(uid, operation, 'failed', item_id)
        stage = (
            {
                'summary_edit_changed': 'reprocess_input_changed',
                'summary_owner_cleared': 'reprocess_input_changed',
                'summary_edit_unavailable': 'transcript_edits_unavailable',
                'summary_empty': 'summary_empty',
            }.get(str(error))
            if isinstance(error, Conflict)
            else None
        )
        if stage:
            logging.getLogger(__name__).warning('event=summary_retry_refused stage=%s', stage)
            operation['state'] = 'failed'
            return
        raise
    store.finish(uid, operation, state, item_id)
    operation['state'] = state


def _claim_item(uid: str, item_id: str, idempotency_key: str | None = None) -> tuple[dict[str, Any], bool]:
    snapshot = store.items_ref(uid).document(item_id).get()
    if not snapshot.exists:
        raise HTTPException(status_code=404, detail='Attention item not found')
    try:
        return store.claim(
            uid,
            (snapshot.to_dict() or {})['conversation_id'],
            item_id,
            idempotency_key=idempotency_key,
            recording_release=recording_retry.release,
        )
    except store.ClaimRejected as error:
        if str(error) == 'not_found':
            raise HTTPException(status_code=404, detail='Attention item not found') from error
        raise HTTPException(status_code=409, detail='not_retryable') from error


# Each claimed retry runs inline and serially under its own 165 s reprocess budget, and this POST has
# no path override of the 600 s HTTP_POST_TIMEOUT, so one Retry All claims at most three (495 s); the
# rest are counted in `remaining` and stay retryable for the next tap.
RETRY_ALL_LIMIT = 3


@router.post('/v1/attention-items/retry-all', response_model=AttentionRetryAllResponse)
def retry_all(
    request: RetryAllRequest, background_tasks: BackgroundTasks, uid: str = Depends(auth.get_current_user_uid)
):
    # Read the same full active set as GET /v1/attention-items so >100 failing rows cannot hide later items.
    listed = store.list_items(uid)
    retryable = [item for item in listed if item['retryable']]
    # Never-tried rows first, the rest rotated by the tap's key: rows that keep failing cannot hold the
    # front of the list, so `remaining` rows reach a later tap. A replayed key picks the same rows.
    if retryable:
        offset = int(hashlib.sha256(request.idempotency_key.encode()).hexdigest(), 16) % len(retryable)
        retryable = retryable[offset:] + retryable[:offset]
        retryable.sort(key=lambda item: bool(item.get('retry')))
    items, deferred = retryable[:RETRY_ALL_LIMIT], retryable[RETRY_ALL_LIMIT:]
    request_ref = (
        db.collection('users')
        .document(uid)
        .collection('processing_retry_batches')
        .document(hashlib.sha256(request.idempotency_key.encode()).hexdigest())
    )

    @firestore.transactional
    def reserve(transaction):
        snapshot = request_ref.get(transaction=transaction)
        if snapshot.exists:
            return snapshot.to_dict()['response'], []
        # Stage writes until every claim read has completed (Firestore ordering rule).
        writes = []

        claims = []
        for item in items:
            conv_ref = (
                db.collection('users').document(uid).collection('conversations').document(item['conversation_id'])
            )
            claims.append((item, conv_ref))
        # Snapshot all documents first, then execute the shared decision using cached reads.
        owned = []
        operations = []
        for item, conv_ref in claims:
            try:
                operation, is_owner = store.claim_in_transaction(
                    transaction,
                    conv_ref,
                    uid,
                    store.items_ref(uid).document(item['id']),
                    staged_writes=writes,
                    recording_release=recording_retry.release,
                    idempotency_key='batch:' + request.idempotency_key,
                )
            except store.ClaimRejected:
                continue
            operations.append({'id': item['id'], **_operation_response(operation)})
            if is_owner:
                owned.append((item['id'], operation))
        for method, args, kwargs in writes:
            getattr(transaction, method)(*args, **kwargs)
        response = {'operations': operations, 'remaining': len(deferred)}
        transaction.set(request_ref, {'response': response})
        return response, owned

    response, owned = run_transactional(db, reserve)
    if not owned:
        return response
    by_id = {entry['id']: entry for entry in response['operations']}
    for item_id, operation in owned:
        try:
            run_claimed_retry(uid, item_id, operation, background_tasks)
        except Exception:
            logging.getLogger(__name__).error('Attention retry failed operation_id=%s', operation['operation_id'])
            operation['state'] = 'failed'
        by_id[item_id]['state'] = operation['state']

    # Only the reserving request runs work. Persist its terminal receipt without recreating a deleted batch.
    @firestore.transactional
    def complete(transaction):
        transaction.update(request_ref, {'response': response})

    run_transactional(db, complete)
    return response


@router.post('/v1/attention-items/seen', status_code=204, response_class=Response, response_model=None)
def seen(request: SeenRequest, uid: str = Depends(auth.get_current_user_uid)):
    ids = [item['id'] for item in store.list_items(uid)] if request.all else request.ids
    for item_id in ids:
        ref = store.items_ref(uid).document(item_id)
        if ref.get().exists:
            ref.update({'seen': True})
    return Response(status_code=204)


@router.post('/v1/attention-items/{item_id}/retry', response_model=AttentionRetryResponse)
def retry(
    item_id: str,
    background_tasks: BackgroundTasks,
    uid: str = Depends(auth.get_current_user_uid),
    idempotency_key: str | None = Header(default=None, alias='Idempotency-Key'),
):
    try:
        operation, owned = _claim_item(uid, item_id, idempotency_key)
    except HTTPException as error:
        if error.status_code == 409:
            return JSONResponse(status_code=409, content={'state': 'not_retryable'})
        raise
    if owned:
        run_claimed_retry(uid, item_id, operation, background_tasks)
    return _operation_response(operation)


@router.post('/v1/attention-items/{item_id}/dismiss', status_code=204, response_class=Response, response_model=None)
def dismiss(item_id: str, uid: str = Depends(auth.get_current_user_uid)):
    ref = store.items_ref(uid).document(item_id)
    if not ref.get().exists:
        raise HTTPException(status_code=404, detail='Attention item not found')
    ref.update({'active': False, 'dismissed': True})
    return Response(status_code=204)
