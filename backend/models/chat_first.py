"""Strict contracts for chat-first structured-block and proactive-intent admission."""

from datetime import datetime
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from models.task_intelligence import StableId


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


class ChatFirstSubject(_StrictModel):
    kind: Literal['task', 'goal', 'capture', 'cold_start']
    id: StableId


class QuestionOption(_StrictModel):
    option_id: StableId
    label: str = Field(min_length=1, max_length=80)
    prepared_answer: str = Field(min_length=1, max_length=500)
    defer: bool = False


class ColdStartSequence(_StrictModel):
    """Explicit local-only identity for the fixed sparse cold-start script."""

    sequence_id: StableId
    step: int = Field(ge=1, le=3)


class QuestionCardSpec(_StrictModel):
    type: Literal['questionCard']
    question_id: StableId
    text: str = Field(min_length=1, max_length=300)
    subject: ChatFirstSubject
    options: list[QuestionOption] = Field(min_length=1, max_length=4)
    cold_start_sequence: ColdStartSequence | None = None

    @model_validator(mode='after')
    def validate_options(self):
        option_ids = [option.option_id for option in self.options]
        if len(option_ids) != len(set(option_ids)):
            raise ValueError('question option IDs must be unique')
        if sum(option.defer for option in self.options) > 1:
            raise ValueError('question card may contain at most one defer option')
        is_cold_start = self.subject.kind == 'cold_start'
        if is_cold_start != (self.cold_start_sequence is not None):
            raise ValueError('cold-start subject and sequence descriptor must be paired')
        if self.cold_start_sequence is not None:
            if self.subject.id != self.cold_start_sequence.sequence_id:
                raise ValueError('cold-start subject must match sequence identity')
            if self.cold_start_sequence.step != 1:
                raise ValueError('server cold-start intent must begin at sequence step one')
        return self


class TaskCardSpec(_StrictModel):
    type: Literal['taskCard']
    task_id: StableId


class GoalLinkSpec(_StrictModel):
    type: Literal['goalLink']
    goal_id: StableId
    summary: str = Field(min_length=1, max_length=200)


class CaptureLinkSpec(_StrictModel):
    type: Literal['captureLink']
    conversation_id: StableId
    moment_timestamp_ms: int | None = Field(default=None, ge=0)
    summary: str = Field(min_length=1, max_length=200)


class ConversationLinkActionItemSpec(_StrictModel):
    description: str = Field(min_length=1, max_length=300)
    task_id: StableId | None = None


class ConversationLinkSpec(_StrictModel):
    type: Literal['conversationLink']
    conversation_id: StableId
    summary: str = Field(min_length=1, max_length=200)
    recommended_action_items: list[ConversationLinkActionItemSpec] = Field(default_factory=list, max_length=8)


class MemoryLinkSpec(_StrictModel):
    type: Literal['memoryLink']
    memory_id: StableId
    summary: str = Field(min_length=1, max_length=200)


ChatFirstBlockSpec = Annotated[
    Union[
        QuestionCardSpec,
        TaskCardSpec,
        GoalLinkSpec,
        CaptureLinkSpec,
        ConversationLinkSpec,
        MemoryLinkSpec,
    ],
    Field(discriminator='type'),
]

ProactiveIntentSource = Literal[
    'daily_opener',
    'capture_arrival',
    'deferral_reraise',
    'agent_judgment',
    'cold_start_rich',
    'cold_start_sparse',
]
ProactiveIntentDeliveryState = Literal['ready', 'pending_kernel_receipt', 'delivered', 'dead_letter']
ColdStartSequenceTerminalState = Literal['completed', 'abandoned']


class ProactiveIntent(_StrictModel):
    """A server-side instruction, not a Chat transcript row.

    The local desktop kernel is the sole writer of the visible assistant turn.
    This record remains deliverable until that kernel has committed and
    acknowledged its stable ``intent_id``; cold-start intents make that
    explicit as ``pending_kernel_receipt``.
    """

    intent_id: StableId
    continuity_key: StableId
    account_generation: int = Field(ge=0)
    source: ProactiveIntentSource
    subject: ChatFirstSubject | None = None
    blocks: list[ChatFirstBlockSpec] = Field(min_length=1, max_length=8)
    delivery_state: ProactiveIntentDeliveryState = 'ready'
    created_at: datetime
    delivered_at: datetime | None = None
    materialization_receipt_id: StableId | None = None
    materialization_attempts: int = Field(default=0, ge=0)
    last_rejection_code: str | None = Field(default=None, min_length=1, max_length=64, pattern=r'^[a-z0-9_]+$')
    last_rejection_at: datetime | None = None
    fetch_count: int = Field(default=0, ge=0)
    last_fetched_at: datetime | None = None
    first_deferred_at: datetime | None = None
    last_deferral_at: datetime | None = None
    dead_letter_reason: str | None = Field(default=None, min_length=1, max_length=128, pattern=r'^[a-z0-9_:.-]+$')
    requeue_count: int = Field(default=0, ge=0, le=1)
    # This is a terminal local-journal receipt on the same sparse cold-start
    # intent, never an operator-owned completion switch. It is the bounded
    # server projection needed to stop suppressing agent-tier turns once the
    # sequence has actually ended in the canonical transcript.
    cold_start_sequence_terminal_state: ColdStartSequenceTerminalState | None = None
    cold_start_sequence_terminal_receipt_id: StableId | None = None

    # Firestore documents outlive individual backend revisions.  Stored-state
    # readers must tolerate fields written by newer revisions during rolling
    # deploys; request/response models remain strict.
    model_config = ConfigDict(extra='ignore', frozen=True)

    @field_validator('delivery_state', mode='before')
    @classmethod
    def unknown_delivery_states_are_terminal_on_read(cls, value):
        return value if value in {'ready', 'pending_kernel_receipt', 'delivered', 'dead_letter'} else 'dead_letter'

    @model_validator(mode='after')
    def validate_cold_start_sequence_state(self):
        has_terminal_receipt = self.cold_start_sequence_terminal_receipt_id is not None
        has_terminal_state = self.cold_start_sequence_terminal_state is not None
        if has_terminal_receipt != has_terminal_state:
            raise ValueError('cold-start terminal state and receipt must be paired')
        if self.source == 'cold_start_sparse':
            if self.subject is None or self.subject.kind != 'cold_start':
                raise ValueError('sparse cold-start intent requires a cold-start subject')
        elif has_terminal_receipt:
            raise ValueError('only sparse cold-start intents may carry a terminal receipt')
        return self

    @property
    def consumes_turn_budget(self) -> bool:
        return self.source == 'agent_judgment'


class DeadLetteredProactiveIntent(ProactiveIntent):
    """Full terminal record stored outside the rolling reader's collection."""

    delivery_state: Literal['dead_letter'] = 'dead_letter'  # pyright: ignore[reportIncompatibleVariableOverride]
    dead_letter_reason: str = Field(  # pyright: ignore[reportIncompatibleVariableOverride]
        default='unknown', min_length=1, max_length=128, pattern=r'^[a-z0-9_:.-]+$'
    )


class ProactiveBudgetReservation(_StrictModel):
    intent_id: StableId
    expires_at: datetime


class ProactiveBudgetState(_StrictModel):
    """Private server accounting for proactive agent turns only."""

    account_generation: int = Field(ge=0)
    materialized_at: list[datetime] = Field(default_factory=list, max_length=64)
    reservations: list[ProactiveBudgetReservation] = Field(default_factory=list, max_length=16)


class ProactiveDeferral(_StrictModel):
    """Durable, server-side record delivered by the kernel's deferral outbox."""

    deferral_id: StableId
    continuity_key: StableId
    account_generation: int = Field(ge=0)
    subject: ChatFirstSubject
    question: QuestionCardSpec
    created_at: datetime
    due_at: datetime
    state: Literal['pending', 'released'] = 'pending'
    released_intent_id: StableId | None = None


class DeferralReceipt(_StrictModel):
    deferral_id: StableId
    due_at: datetime
    state: Literal['pending', 'released']


__all__ = [
    'CaptureLinkSpec',
    'ConversationLinkSpec',
    'ChatFirstBlockSpec',
    'ChatFirstSubject',
    'ColdStartSequenceTerminalState',
    'ColdStartSequence',
    'DeferralReceipt',
    'GoalLinkSpec',
    'MemoryLinkSpec',
    'ProactiveBudgetReservation',
    'ProactiveBudgetState',
    'ProactiveDeferral',
    'ProactiveIntent',
    'QuestionCardSpec',
    'QuestionOption',
    'TaskCardSpec',
]
