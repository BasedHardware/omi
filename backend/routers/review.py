"""Default-off Review and entity corrections. All storage is scoped to the auth uid."""

import os
import re
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response

from config.open_loops import open_loops_enabled
from database import candidates, review_changes, review_store
from database.canonical_apply_errors import CanonicalApplyStateUnavailable
from database.conversation_markers import ConversationMarkersUnavailable
from database.open_loops import get_cards as get_open_loop_cards
from models.entity_pages import EntityCorrection
from models.memory_apply import WriterAdmissionError
from models.open_loops import (
    OPEN_LOOP_ANSWER_STATE,
    OpenLoopAnswerRequest,
    OpenLoopAnswerResponse,
)
from models.review import (
    ReviewAnswer,
    ReviewAnswerReceipt,
    ReviewChange,
    ReviewItemsResponse,
    ReviewItemsResponseV2,
    ReviewAnswerV2,
)
from utils import entity_pages, review
from utils.observability.speaker_edits import observe_edit
from utils.open_loops import service as open_loops_service
from utils.other import endpoints as auth
from utils.speaker_tag_prompts.service import TagPromptInvalid
from utils.task_intelligence.task_links import TaskLinkValidationError


def require_review_surface():
    if os.environ.get('REVIEW_SURFACE_MODE', 'off').strip().lower() != 'on':
        raise HTTPException(status_code=404, detail='review_surface_disabled')


router = APIRouter(dependencies=[Depends(require_review_surface)])
ReadUser = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'review:read'))
WriteUser = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'review:write'))


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ConversationMarkersUnavailable as error:
        raise HTTPException(status_code=503, detail='Review temporarily unavailable') from error
    except (review_store.ReviewNotFound, candidates.CandidateNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (
        review_store.ReviewConflict,
        candidates.CandidateStoreError,
        TagPromptInvalid,
        TaskLinkValidationError,
    ) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get('/v1/review/items', response_model=ReviewItemsResponse, tags=['review'])
def get_review_items(response: Response, uid: str = ReadUser):
    page = _call(review.get_items, uid)
    if page.incomplete:
        response.headers['Cache-Control'] = 'no-store'
    return page


@router.post(
    '/v1/review/items/{item_id}/answer',
    response_model=ReviewAnswerReceipt,
    tags=['review'],
    dependencies=[Depends(observe_edit)],
)
def answer_review_item(item_id: str, answer: ReviewAnswer, background_tasks: BackgroundTasks, uid: str = WriteUser):
    if item_id.startswith('agent_proposal:'):
        raise HTTPException(status_code=409, detail='Agent proposals require Review v2')
    return _call(review.answer_item, uid, item_id, answer, schedule=background_tasks.add_task)


@router.get('/v2/review/items', response_model=ReviewItemsResponseV2, tags=['review'])
def get_review_items_v2(response: Response, uid: str = ReadUser):
    page = _call(review.get_items, uid, include_agent_proposals=True)
    if page.incomplete:
        response.headers['Cache-Control'] = 'no-store'
    return page


@router.post(
    '/v2/review/items/{item_id}/answer',
    response_model=ReviewAnswerReceipt,
    tags=['review'],
    dependencies=[Depends(observe_edit)],
)
def answer_review_item_v2(
    item_id: str, answer: ReviewAnswerV2, background_tasks: BackgroundTasks, uid: str = WriteUser
):
    return _call(review.answer_item, uid, item_id, answer, schedule=background_tasks.add_task)


# The cards documents are keyed by the pass's ISO local day, and card ids are
# loop ids: 'ol-<16 hex>' (store.stable_key) or 'task-<task id>' (a task-born
# loop). Malformed values are rejected here, before any Firestore read, instead
# of surfacing as a store error.
_OPEN_LOOP_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_OPEN_LOOP_CARD_ID = re.compile(r'^(ol-[0-9a-f]{16}|task-[A-Za-z0-9_-]{1,64})$')


def _valid_open_loop_date(value: str) -> bool:
    if not _OPEN_LOOP_DATE.fullmatch(value):
        return False
    try:
        datetime.strptime(value, '%Y-%m-%d')
    except ValueError:
        return False
    return True


@router.post('/v1/review/open-loops/{date}/{card_id}/answer', response_model=OpenLoopAnswerResponse, tags=['review'])
def answer_review_open_loop(date: str, card_id: str, request: OpenLoopAnswerRequest, uid: str = WriteUser):
    if not open_loops_enabled():
        raise HTTPException(status_code=404, detail='open_loops_disabled')
    if not _valid_open_loop_date(date):
        raise HTTPException(status_code=422, detail='invalid_open_loop_date')
    if not _OPEN_LOOP_CARD_ID.fullmatch(card_id):
        raise HTTPException(status_code=422, detail='invalid_open_loop_card_id')
    card = open_loops_service.answer_card(uid, card_id, request.action, date_str=date)
    if card is None:
        day_cards = get_open_loop_cards(uid, date) or []
        existing = next((c for c in day_cards if str(c.get('id')) == str(card_id)), None)
        if existing is not None and existing.get('state') != open_loops_service.PENDING_STATE:
            raise HTTPException(status_code=409, detail='open_loop_card_already_answered')
        raise HTTPException(status_code=404, detail='open_loop_card_not_found')
    return OpenLoopAnswerResponse(card_id=str(card.get('id')), date=date, state=OPEN_LOOP_ANSWER_STATE[request.action])


@router.post('/v1/review/changes/{change_id}/undo', response_model=ReviewChange, tags=['review'])
def undo_review_change(change_id: str, uid: str = WriteUser):
    return _call(review_changes.set_undone, uid, change_id, True)


@router.post('/v1/review/changes/{change_id}/redo', response_model=ReviewChange, tags=['review'])
def redo_review_change(change_id: str, uid: str = WriteUser):
    return _call(review_changes.set_undone, uid, change_id, False)


@router.post(
    '/v1/entities/{entity_id}/corrections',
    status_code=204,
    tags=['entity_pages'],
    responses={
        503: {'description': 'No correction writer is available (detail: entity_correction_writer_unavailable).'}
    },
)
def correct_entity(entity_id: str, correction: EntityCorrection, uid: str = WriteUser):
    try:
        _call(entity_pages.correct_entity, uid, entity_id, correction.text)
    except (WriterAdmissionError, CanonicalApplyStateUnavailable) as exc:
        raise HTTPException(status_code=503, detail='entity_correction_writer_unavailable') from exc
    return Response(status_code=204)
