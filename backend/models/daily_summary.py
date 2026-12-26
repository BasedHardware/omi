from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from models.daily_summary_payload import LearnedMemoryRef


class DailySummaryActionItem(BaseModel):
    description: Optional[str] = None
    priority: Optional[str] = None
    source_conversation_id: Optional[str] = None
    completed: Optional[bool] = None


class DailySummaryTopicHighlight(BaseModel):
    topic: Optional[str] = None
    emoji: Optional[str] = None
    summary: Optional[str] = None
    conversation_ids: Optional[List[str]] = None


class DailySummaryUnresolvedQuestion(BaseModel):
    question: Optional[str] = None
    conversation_id: Optional[str] = None


class DailySummaryDecisionMade(BaseModel):
    decision: Optional[str] = None
    conversation_id: Optional[str] = None


class DailySummaryKnowledgeNugget(BaseModel):
    insight: Optional[str] = None
    conversation_id: Optional[str] = None


class DailySummaryHourMinutes(BaseModel):
    hour: Optional[datetime] = None
    minutes: Optional[int] = None


class DailySummaryConversationRef(BaseModel):
    """One conversation the recap summarized, enough to list it without another read."""

    id: Optional[str] = None
    title: Optional[str] = None
    emoji: Optional[str] = None
    started_at: Optional[datetime] = None
    duration_seconds: Optional[int] = None


class DailySummaryDayStats(BaseModel):
    total_conversations: Optional[int] = None
    total_duration_minutes: Optional[int] = None
    action_items_count: Optional[int] = None
    memories_created: Optional[int] = None
    action_items_created: Optional[int] = None
    watching_minutes: Optional[int] = None
    proactive_moments: Optional[int] = None
    memories_learned_count: Optional[int] = None
    summarized_conversations: Optional[int] = None
    watching_minutes_unit: str = 'minutes'
    watching_minutes_basis: Optional[str] = None
    watching_coverage: Optional[str] = None
    reported_device_watching_minutes: Optional[int] = None
    # Screen estimate per clock hour of the recap window: [{hour: ISO UTC, minutes}].
    watching_by_hour: Optional[List[DailySummaryHourMinutes]] = None


class DailySummaryLocationPin(BaseModel):
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    address: Optional[str] = None
    conversation_id: Optional[str] = None
    time: Optional[str] = None


class DailySummaryResponse(BaseModel):
    model_config = ConfigDict(extra='allow')

    id: Optional[str] = None
    date: Optional[str] = None
    created_at: Optional[datetime] = None
    headline: Optional[str] = None
    overview: Optional[str] = None
    day_emoji: Optional[str] = None
    # 'shared' while anyone with the link can open the recap; absent or 'private' otherwise.
    visibility: Optional[str] = None
    stats: Optional[DailySummaryDayStats] = None
    highlights: Optional[List[DailySummaryTopicHighlight]] = None
    action_items: Optional[List[DailySummaryActionItem]] = None
    unresolved_questions: Optional[List[DailySummaryUnresolvedQuestion]] = None
    decisions_made: Optional[List[DailySummaryDecisionMade]] = None
    knowledge_nuggets: Optional[List[DailySummaryKnowledgeNugget]] = None
    # Memories the day actually produced, addressed by canonical memory id, so a
    # shell can render a native review card. Older summaries have no field;
    # clients prefer this over `knowledge_nuggets` when it is non-empty.
    memories_learned: List[LearnedMemoryRef] = Field(default_factory=list)
    locations: Optional[List[DailySummaryLocationPin]] = None
    # What the recap covers: [window_start, window_end) since the previous recap, and the
    # conversations it summarized. Older recaps have neither (one calendar day).
    window_start: Optional[datetime] = None
    window_end: Optional[datetime] = None
    conversation_refs: Optional[List[DailySummaryConversationRef]] = None

    @model_validator(mode='before')
    @classmethod
    def _without_bookkeeping(cls, data: Any) -> Any:
        """Which conversations stood behind an earlier recap is for the deletion check, not for clients."""
        return without_bookkeeping(data) if isinstance(data, dict) else data


def without_bookkeeping(recap: dict) -> dict:
    return {key: value for key, value in recap.items() if key != 'earlier_recap_refs'}


class DailySummariesResponse(BaseModel):
    summaries: List[DailySummaryResponse] = Field(default_factory=list)
