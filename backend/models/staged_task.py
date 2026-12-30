"""Staged tasks — AI-generated tasks awaiting user promotion to action items.

Response wire shapes for /v1/staged-tasks*. Source of truth for the staged-task
response schema; routers/database construct dicts matching these fields.

Collection: users/{uid}/staged_tasks.
"""

from datetime import datetime
from models.visibility_response import VisibilityResponse
from typing import Optional

from pydantic import BaseModel, Field


class StagedTask(BaseModel):
    """A single staged task awaiting promotion to an action item."""

    id: str = Field(description='Unique staged-task identifier.')
    description: str = Field(description='Task description text.')
    completed: bool = Field(description='Whether the staged task has been closed or promoted.')
    created_at: datetime = Field(description='Creation timestamp (UTC).')
    updated_at: datetime = Field(description='Last update timestamp (UTC).')
    due_at: Optional[datetime] = Field(default=None, description='Optional due date for the task.')
    source: Optional[str] = Field(default=None, description='Origin of the task, e.g. a screenshot extraction.')
    priority: Optional[str] = Field(default=None, description='Task priority, e.g. "high", "medium", "low".')
    metadata: Optional[str] = Field(default=None, description='Opaque metadata associated with the task.')
    category: Optional[str] = Field(default=None, description='Task category.')
    relevance_score: Optional[int] = Field(
        default=None, description='Relevance score (0-1000) used for promotion ordering.'
    )


class StagedTaskListResponse(VisibilityResponse):
    """Paginated list of staged tasks."""

    items: list[StagedTask] = Field(description='Staged tasks for the current page.')
    has_more: bool = Field(description='Whether additional pages of staged tasks exist beyond this result.')


class PromoteStagedTaskResponse(BaseModel):
    """Outcome of promoting the top-relevance staged task to an action item."""

    promoted: bool = Field(description='Whether a staged task was promoted to an action item.')
    reason: Optional[str] = Field(
        default=None, description='Why promotion was skipped, e.g. "No staged tasks available".'
    )
    # `promoted_task` is an action_item document owned by the action_items domain
    # (canonical response model: ActionItemResponse in routers/action_items.py, which
    # intentionally omits staged-enrichment fields like source/priority/category).
    # It is kept as an opaque dict here so every stored field survives serialization
    # without duplicating the action_item schema in the staged-task domain.
    promoted_task: Optional[dict] = Field(default=None, description='The promoted action_item document, if any.')


class MigrateConversationItemsResponse(BaseModel):
    """Compatibility response for the retired conversation migration route.

    The released ``migrated``/``deleted`` fields stay response-compatible for
    older desktop clients; the route now reports restoration of explicitly
    marked legacy rows instead of moving live action items.
    """

    status: str = Field(default='ok', description='Ack status, e.g. "ok".')
    migrated: int = Field(default=0, description='Retained compatibility field; always zero for the retired migration.')
    deleted: int = Field(default=0, description='Retained compatibility field; always zero for the retired migration.')
    restored: int = Field(
        default=0, description='Number of legacy action items restored by the retired migration route.'
    )
    skipped_existing: int = Field(
        default=0,
        description='Marked rows left staged because a current action item with that identity already exists.',
    )
    has_more: bool = Field(
        default=False,
        description='Always false: the released single-call route completes recovery before acknowledging success.',
    )
    next_cursor: Optional[str] = Field(
        default=None,
        description='Always absent on the released single-call compatibility route.',
    )


class RestoreLegacyConversationItemsResponse(BaseModel):
    """Outcome of the safe action-items recovery endpoint."""

    status: str = Field(default='ok', description='Ack status, e.g. "ok".')
    restored: int = Field(default=0, description='Number of action items safely restored.')
    skipped_existing: int = Field(
        default=0,
        description='Rows left staged because an action item with that identity already exists.',
    )
    has_more: bool = Field(
        default=False,
        description='Whether more marked legacy rows remain after this recovery page.',
    )
    next_cursor: Optional[str] = Field(
        default=None,
        description='Exclusive recovery cursor for the next page, present only when has_more is true.',
    )
