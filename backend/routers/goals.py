"""
Goal tracking API endpoints.
Handles user goals with AI-powered suggestions and advice.
"""

from utils.generated_compute import require_generated_compute

from typing import Optional, List

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from database import goals as goals_db
from utils.other import endpoints as auth
from utils.subscription import enforce_chat_quota
from utils.llm.goals import (
    suggest_goal as suggest_goal_llm,
    get_goal_advice as get_goal_advice_llm,
    extract_and_update_goal_progress,
)
from models.goal import (
    AdviceResponse,
    GoalSuggestionResponse,
)

router = APIRouter()


@router.get('/v1/goals/suggest', tags=['goals'], response_model=GoalSuggestionResponse)
def suggest_goal(uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "goals:suggest"))) -> dict:
    """Generate an AI-suggested goal based on user's memories and conversations."""
    require_generated_compute(uid, 'goals')
    return suggest_goal_llm(uid)


@router.get('/v1/goals/{goal_id}/advice', tags=['goals'], response_model=AdviceResponse)
def get_goal_advice(
    goal_id: str, uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "goals:advice"))
) -> dict:
    """Get AI-generated actionable advice for achieving a goal."""
    require_generated_compute(uid, 'goals_advice')
    try:
        advice = get_goal_advice_llm(uid, goal_id)
        return {'advice': advice}
    except ValueError:
        raise HTTPException(status_code=404, detail="Goal not found")


@router.get('/v1/goals/advice', tags=['goals'], response_model=AdviceResponse)
def get_current_goal_advice(
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "goals:advice"))
) -> dict:
    """Get AI-generated advice for the current active goal."""
    goal = goals_db.get_user_goal(uid)
    if not goal or not goal.get('id'):
        return {'advice': 'Set a goal to get personalized advice!'}

    try:
        return get_goal_advice(goal_id=goal['id'], uid=uid)
    except ValueError:
        raise HTTPException(status_code=404, detail="Goal not found")


class ProgressExtractRequest(BaseModel):
    """Request to extract progress from text."""

    text: str


class ProgressExtractUpdateResponse(BaseModel):
    goal_id: str | None = None
    goal_title: str | None = None
    previous_value: float | int | str | None = None
    new_value: float | int | str | None = None
    reasoning: str = ''


class ProgressExtractResponse(BaseModel):
    updated: bool
    reason: str | None = None
    updates: List[ProgressExtractUpdateResponse] = Field(default_factory=list)


@router.post('/v1/goals/extract-progress', tags=['goals'], response_model=ProgressExtractResponse)
def extract_and_update_progress(
    request: ProgressExtractRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "goals:extract")),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
) -> dict:
    """
    Extract goal progress from conversation/chat text and update if found.
    Uses LLM to understand context and extract numeric progress.
    """
    require_generated_compute(uid, 'goals')
    # User-initiated LLM extraction — same free-tier gate as chat (402 past cap).
    enforce_chat_quota(uid, platform=x_app_platform)
    result = extract_and_update_goal_progress(uid, request.text)
    if result is None:
        return {'updated': False, 'reason': 'No active goal'}

    if result.get('status') == 'updated':
        updates = result.get('updates', [])
        return {
            'updated': True,
            'updates': [
                {
                    'goal_id': u.get('goal_id'),
                    'goal_title': u.get('goal_title'),
                    'previous_value': u.get('old_value'),
                    'new_value': u.get('new_value'),
                    'reasoning': str(u.get('reasoning') or ''),
                }
                for u in updates
            ],
        }

    return {'updated': False, 'reason': result.get('message', 'No progress found in text')}
