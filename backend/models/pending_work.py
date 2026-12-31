"""Wire contracts for the owner-scoped processing projection and recovery API."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class AttentionRetryStatus(BaseModel):
    state: Literal['none', 'in_progress', 'succeeded', 'failed']
    operation_id: str | None


class AttentionItem(BaseModel):
    id: str
    kind: Literal['conversation_summary_failed']
    conversation_id: str
    title: str | None
    started_at: datetime | None
    duration_seconds: float
    failure_code: str
    retryable: bool
    created_at: datetime
    seen: bool
    retry: AttentionRetryStatus


class AttentionRetryResponse(BaseModel):
    operation_id: str
    state: Literal['in_progress', 'succeeded', 'failed']


class AttentionRetryAllOperation(AttentionRetryResponse):
    id: str


class AttentionRetryAllResponse(BaseModel):
    operations: list[AttentionRetryAllOperation]
    # Retryable items past this batch's bound, within one bounded read; they stay retryable for the next tap.
    remaining: int = 0


class RetryAllRequest(BaseModel):
    idempotency_key: str = Field(min_length=1, max_length=200)
