"""Canonical goal contracts with released-client compatibility fields."""

import math
from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from models.action_item import EvidenceRef
from models.task_intelligence import StableId


class GoalType(str, Enum):
    boolean = 'boolean'
    scale = 'scale'
    numeric = 'numeric'


class GoalStatus(str, Enum):
    background = 'background'
    focused = 'focused'
    paused = 'paused'
    achieved = 'achieved'
    abandoned = 'abandoned'


class GoalSource(str, Enum):
    user = 'user'
    ai_suggested = 'ai_suggested'
    imported = 'imported'


class GoalRelationshipDisposition(str, Enum):
    retain = 'retain'
    detach = 'detach'


class GoalMetric(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)

    type: GoalType
    current: float
    target: float
    min: Optional[float] = None
    max: Optional[float] = None
    unit: Optional[str] = Field(default=None, max_length=64)

    @model_validator(mode='after')
    def validate_bounds(self):
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError('metric min must not exceed max')
        return self


class GoalProgressEventKind(str, Enum):
    evidence = 'evidence'
    metric_update = 'metric_update'
    milestone = 'milestone'
    status_change = 'status_change'


class GoalProgressEventCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    kind: GoalProgressEventKind
    summary: str = Field(min_length=1, max_length=1000)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list, max_length=50)
    metric: Optional[GoalMetric] = None


class GoalProgressEvent(BaseModel):
    model_config = ConfigDict(extra='forbid')

    event_id: StableId
    goal_id: StableId
    sequence: int = Field(ge=1)
    kind: GoalProgressEventKind
    summary: str = Field(min_length=1, max_length=1000)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list, max_length=50)
    metric: Optional[GoalMetric] = None
    created_at: datetime


class GoalResponse(BaseModel):
    """Canonical response plus non-null aliases required by released clients."""

    id: StableId
    goal_id: StableId
    title: str
    desired_outcome: str
    why_it_matters: Optional[str] = None
    success_criteria: list[str] = Field(default_factory=list)
    horizon_at: Optional[datetime] = None
    status: GoalStatus
    focus_rank: Optional[int] = None
    metric: Optional[GoalMetric] = None
    source: GoalSource
    created_at: datetime
    updated_at: datetime
    ended_at: Optional[datetime] = None
    latest_progress_sequence: int = 0

    # Released response compatibility.
    goal_type: str
    target_value: float
    current_value: float
    min_value: float
    max_value: float
    unit: Optional[str] = None
    is_active: bool
    advice: Optional[str] = None


class GoalHistoryEntryResponse(BaseModel):
    date: str
    value: float
    recorded_at: datetime


def sanitize_suggestion_dict(data: Any) -> dict[str, Any]:
    """Sanitize and clamp a goal suggestion dictionary, ensuring numeric targets and bounds are finite floats."""
    if not isinstance(data, dict):
        return {
            'suggested_title': 'Make progress every day',
            'suggested_type': 'scale',
            'suggested_target': 10.0,
            'suggested_min': 0.0,
            'suggested_max': 10.0,
            'reasoning': 'Start tracking your daily progress!',
        }
    d = dict(data)

    def _safe(val: Any, default: float) -> float:
        if val is None or isinstance(val, bool) or val == '':
            return default
        try:
            f = float(val)
            return f if math.isfinite(f) else default
        except (TypeError, ValueError):
            return default

    d['suggested_title'] = str(d.get('suggested_title') or '').strip() or 'Make progress every day'
    raw_type = str(d.get('suggested_type') or 'scale').lower().strip()
    d['suggested_type'] = raw_type if raw_type in {'scale', 'numeric', 'boolean'} else 'scale'

    target = _safe(d.get('suggested_target'), 10.0)
    min_v = _safe(d.get('suggested_min'), 0.0)
    max_v = _safe(d.get('suggested_max'), max(target, 10.0))
    if min_v > max_v:
        min_v, max_v = max_v, min_v
    elif min_v == max_v:
        max_v = min_v + 10.0

    d['suggested_target'] = target
    d['suggested_min'] = min_v
    d['suggested_max'] = max_v
    d['reasoning'] = str(d.get('reasoning') or '').strip() or 'Start tracking your daily progress!'
    return d


class GoalSuggestionResponse(BaseModel):
    suggested_title: str
    suggested_type: str
    suggested_target: float
    suggested_min: float = 0
    suggested_max: float = 10
    reasoning: str

    @model_validator(mode='before')
    @classmethod
    def sanitize_suggestion(cls, data: Any) -> Any:
        return sanitize_suggestion_dict(data)


class AdviceResponse(BaseModel):
    advice: str


__all__ = [
    'AdviceResponse',
    'GoalHistoryEntryResponse',
    'GoalMetric',
    'GoalProgressEvent',
    'GoalProgressEventCreate',
    'GoalProgressEventKind',
    'GoalRelationshipDisposition',
    'GoalResponse',
    'GoalSource',
    'GoalStatus',
    'GoalSuggestionResponse',
    'GoalType',
    'sanitize_suggestion_dict',
]
