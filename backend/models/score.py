"""Scores — daily, weekly, and overall productivity scores computed from action items.

Response wire shape for /v1/daily-score (apid serves /v1/scores). Source of truth for the
score response schema; the database layer (database.action_items) constructs dicts
matching these fields.
"""

from pydantic import BaseModel, Field


class DailyScore(BaseModel):
    """Single-day productivity score (`get_daily_score`)."""

    date: str = Field(description='Calendar date the score covers, `YYYY-MM-DD` (UTC).')
    score: int = Field(ge=0, le=100, description='Completion percentage for the day, 0..100 (rounded).')
    completed_tasks: int = Field(ge=0, description='Number of completed, non-deleted tasks due that day.')
    total_tasks: int = Field(ge=0, description='Total non-deleted tasks due that day.')
