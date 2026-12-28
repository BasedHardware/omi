"""Read-only task presence and cursor-paged task-bearing conversations."""

from fastapi import APIRouter, Depends, HTTPException, Request
from google.api_core.exceptions import GoogleAPICallError

from database import conversation_task_links, conversations
from database.conversation_markers import ConversationMarkersUnavailable
from models.conversation import SearchRequest
from models.conversation_tasks import (
    ConversationTaskPresenceRequest,
    ConversationTaskPresenceResponse,
    TaskConversationPageRequest,
    TaskConversationPageResponse,
)
from routers.conversations import search_task_conversation_candidates
from utils.conversations import history_gate, media_disclosure, paid_lock_recovery, transcribing_hold
from utils.conversations.render import redact_conversations_for_list
from utils.conversations.task_filter import TaskFilterCursorError, TaskFilterUnavailable, task_conversation_page
from utils.executors import db_executor, run_blocking
from utils.other import endpoints as auth
from utils.other.list_budget import ListReadBudgetExhausted, list_read_budget_for_request

router = APIRouter()


@router.post('/v1/conversations/task-presence', response_model=ConversationTaskPresenceResponse, tags=['conversations'])
async def task_presence(
    data: ConversationTaskPresenceRequest,
    request: Request,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'conversations:task-presence')),
):
    budget = list_read_budget_for_request(request, route='conversation-task-presence')
    try:
        presence = await run_blocking(
            db_executor,
            lambda: conversation_task_links.visible_task_presence(uid, data.conversation_ids, budget=budget),
        )
    except (ListReadBudgetExhausted, GoogleAPICallError) as error:
        raise HTTPException(
            status_code=503, detail='Task presence is temporarily unavailable. Please retry.'
        ) from error
    budget.observe('complete')
    return {'presence': presence}


@router.post('/v1/conversations/with-tasks/page', response_model=TaskConversationPageResponse, tags=['conversations'])
async def conversations_with_tasks(
    data: TaskConversationPageRequest,
    request: Request,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'conversations:search')),
):
    budget = list_read_budget_for_request(request, route='conversations-with-tasks')

    recovery = paid_lock_recovery.PaidLockRecovery(uid)
    history = history_gate.HistoryGate(uid)

    def readable_page(after, scope):
        rows, more = conversation_task_links.browse_candidate_page(uid, data, after=after, scope=scope, budget=budget)
        for index, (_, row) in enumerate(rows):
            if history.hides(row):
                # Newest first: every later row is older, so the readable list ends here.
                return rows[:index], False
        return rows, more

    async def browse(after, scope):
        return await run_blocking(db_executor, readable_page, after, scope)

    async def search(page):
        return await search_task_conversation_candidates(
            SearchRequest(
                query=data.query,
                page=page,
                per_page=50,
                include_discarded=data.include_discarded,
                start_date=data.start_date.isoformat() if data.start_date else None,
                end_date=data.end_date.isoformat() if data.end_date else None,
            ),
            uid=uid,
            budget=budget,
        )

    async def presence(ids):
        return await run_blocking(
            db_executor, lambda: conversation_task_links.linked_task_presence(uid, ids, budget=budget)
        )

    try:
        with budget.reserve_time(1.0):
            result = await task_conversation_page(
                uid,
                data,
                budget=budget,
                browse_page=browse,
                search_page=search,
                presence=presence,
                can_recover_locked=recovery.can_recover,
            )

        def review():
            marked = [row['id'] for row in result['items'] if row.get('v3_list_review')]
            if marked:
                checked = media_disclosure.ListReview(uid, budget)
                full = conversations.get_conversations_by_id_without_photos(
                    uid, marked, include_discarded=data.include_discarded, read_budget=checked.budget
                )
                by_id = {row['id']: row for row in full}
                result['items'] = checked.rows(result['items'], lambda row: by_id.get(row['id']))
            recovery.heal(result['items'])

        await run_blocking(db_executor, review)
    except TaskFilterCursorError as error:
        raise HTTPException(status_code=400, detail='Invalid task-filter cursor. Refresh this list.') from error
    except (
        TaskFilterUnavailable,
        ConversationMarkersUnavailable,
        ListReadBudgetExhausted,
        GoogleAPICallError,
        paid_lock_recovery.RecoveryUnavailable,
    ) as error:
        raise HTTPException(
            status_code=503, detail='Conversations with tasks are temporarily unavailable. Please retry.'
        ) from error
    if budget.visibility_incomplete:
        result['incomplete'] = True
    result['items'] = [transcribing_hold.project(row) for row in result['items']]
    redact_conversations_for_list(result['items'])
    budget.observe('truncated' if result['partial'] else 'complete')
    return result
