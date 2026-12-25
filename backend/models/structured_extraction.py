import logging
from datetime import datetime
from typing import Any, ClassVar, Dict, List, Literal, Optional, Tuple, Type

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from config.action_item_counts import TaskChangeReason, TaskDropReason, count_changed, count_dropped
from models.task_due import ReminderIntent
from models.conversation_emoji import fallback_emoji
from models.conversation_enums import CategoryEnum
from models.structured import ActionItem, Event, Insight, MeetingType, Participant, Section, Structured

logger = logging.getLogger(__name__)

CAPTURE_OWNERS: Tuple[str, ...] = ('user', 'other', 'unknown')

# The extractor is asked for a fixed vocabulary on these fields, but it answers outside of it often
# enough to matter: on 2026-08-19 it returned a speaker's name for capture_owner on three items of
# one conversation, pydantic raised literal_error, and the whole StructuredExtraction failed to
# parse — so conversation processing returned HTTP 500 and the user got no summary at all. One
# out-of-vocabulary token must never cost the conversation; an unusable value is worth exactly as
# much as the field being absent, which is what these Optionals already model.
_OPTIONAL_LITERAL_VOCABULARIES: Dict[str, Tuple[str, ...]] = {
    'capture_kind': ('explicit_command', 'clear_commitment', 'direct_request', 'inferred_next_step'),
    'capture_owner': CAPTURE_OWNERS,
    'due_certainty': ('confirmed', 'tentative'),
    'candidate_action': ('create', 'update', 'complete'),
}

# The same principle applies one level up. Every list on the extraction is optional detail --
# `default_factory=list` already says an empty one is a valid conversation -- but pydantic fails the
# WHOLE model when a single element is unusable, so one malformed item costs the user their title,
# summary and every other item. That is what shipped: on 2026-08-17/18 the extractor answered
# `duration: 0` for an event, value_error propagated out of `_get_structured`, and the conversation
# came back HTTP 500 with no summary at all; 30 more `Conversation processing failed: ValidationError`
# 500s on POST /v1/dev/user/conversations followed on 2026-08-20. Drop the element the extractor made
# unusable and keep the conversation, and log which field it was -- the prod signature carried no
# traceback, so there was no way to tell one of these apart from the next.
_DEFAULTED_SCALARS: Tuple[str, ...] = ('title', 'overview', 'emoji', 'gist')

# The one-line row label: a hard word bound keeps a chatty model from turning it
# into a second overview. The server clips rather than rejecting the note.
GIST_MAX_WORDS = 12


def clip_gist(value: Any) -> str:
    """Collapse whitespace and keep at most ``GIST_MAX_WORDS`` words."""
    text = ' '.join(str(value or '').split())
    if not text:
        return ''
    return ' '.join(text.split(' ')[:GIST_MAX_WORDS])


def usable_elements(values: Any, element_model: Type[BaseModel], field: str) -> Any:
    if not isinstance(values, list):
        return values

    usable: List[Any] = []
    for element in values:
        if isinstance(element, element_model):
            usable.append(element)
            continue
        try:
            usable.append(element_model.model_validate(element))
        except ValidationError as error:
            # `include_input=False` is what keeps the extractor's text -- the user's own words --
            # out of the log; location and error type are all that is needed to name the field.
            logger.warning(
                'Dropping unusable %s element from conversation extraction: %s',
                field,
                [
                    f"{'.'.join(str(part) for part in item['loc'])}: {item['type']}"
                    for item in error.errors(include_input=False)
                ],
            )
            if element_model is ExtractedActionItem:
                count_dropped(TaskDropReason.MALFORMED)
    return usable


def _keep_usable_content(data: Any, element_models: Dict[str, Type[BaseModel]]) -> Any:
    if not isinstance(data, dict):
        return data

    coerced = dict(data)
    for field in _DEFAULTED_SCALARS:
        if coerced.get(field, '') is None:
            del coerced[field]
    for field, element_model in element_models.items():
        if field not in coerced:
            continue
        if coerced[field] is None:
            del coerced[field]
            continue
        coerced[field] = usable_elements(coerced[field], element_model, field)
    return coerced


# The model translates the phrase and never calculates; ``utils.conversations.spoken_due`` holds the rules.
DUE_AT_DESCRIPTION = (
    'When it is due, translated and never calculated: today, tomorrow, friday, next week friday, next week, '
    'end of week, end of month, next month, in 2 hours, in 3 days or YYYY-MM-DD; add HH:MM only if an hour was said'
)
DUE_WORDS_DESCRIPTION = 'Exact source words for due_at'


def _usable_intent(value: Any) -> Any:
    """A misspelled reminder tag costs the tag at most, never the task."""
    if not isinstance(value, dict):
        kept = value if isinstance(value, ReminderIntent) else None
    else:
        spoken = value.get('due_expression')
        spoken = spoken if isinstance(spoken, str) and len(spoken) <= 512 else None
        try:
            kept = ReminderIntent(kind=value.get('kind'), due_expression=spoken)
        except ValidationError:
            kept = None
    if value is not None and kept is None:
        count_changed(TaskChangeReason.REMINDER_AS_TASK)
    return kept


class ExtractedActionItem(BaseModel):
    reminder_intent: Optional[ReminderIntent] = None
    description: str = Field(description="The action item to be completed")
    due_at: Optional[str] = Field(default=None, description=DUE_AT_DESCRIPTION)
    due_words: Optional[str] = Field(default=None, description=DUE_WORDS_DESCRIPTION)
    capture_kind: Optional[Literal['explicit_command', 'clear_commitment', 'direct_request', 'inferred_next_step']] = (
        None
    )
    capture_confidence: Optional[float] = Field(default=None, ge=0, le=1)
    ownership_confidence: Optional[float] = Field(default=None, ge=0, le=1)
    capture_owner: Optional[Literal['user', 'other', 'unknown']] = None
    owner_name: Optional[str] = None
    context: Optional[str] = None
    due_certainty: Optional[Literal['confirmed', 'tentative']] = None
    concrete_deliverable: Optional[bool] = Field(
        default=None,
        description='True only when the commitment names a concrete deliverable or outcome',
    )
    candidate_action: Optional[Literal['create', 'update', 'complete']] = Field(
        default=None, description='update/complete: only a task in open_tasks, copying its description'
    )
    # Not asked for: the server finds the task itself. Kept parseable for answers that still carry it.
    target_task_id: SkipJsonSchema[Optional[str]] = None
    source_segment_ids: List[str] = Field(
        default_factory=list,
        description='Transcript segment IDs that directly support this action item',
    )

    @model_validator(mode='before')
    @classmethod
    def drop_out_of_vocabulary_literals(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        coerced = dict(data)
        for field in ('due_at', 'due_words'):  # an odd date must cost the date at most, never the task
            if isinstance(coerced.get(field), datetime):
                coerced[field] = coerced[field].isoformat()
            elif not isinstance(coerced.get(field), str):
                coerced[field] = None
        coerced['reminder_intent'] = _usable_intent(coerced.get('reminder_intent'))
        for field, vocabulary in _OPTIONAL_LITERAL_VOCABULARIES.items():
            value = coerced.get(field)
            if value is None or value in vocabulary:
                continue
            normalized = value.strip().lower() if isinstance(value, str) else None
            if normalized in vocabulary:
                coerced[field] = normalized
                continue
            # A name where an owner class belongs still says the owner is somebody other than the
            # user, and owner_name is where that name is meant to live.
            if field == 'capture_owner' and normalized:
                coerced[field] = 'other'
                if not coerced.get('owner_name'):
                    coerced['owner_name'] = value.strip()
                continue
            coerced[field] = None
        return coerced

    def _said(self) -> Optional[Dict[str, Any]]:
        """The unresolved answer, carried in ``due`` until the notes finisher reads it against the transcript."""
        token = (self.due_at or '').strip()
        if not token:
            return None
        return {'kind': 'unresolved', 'expression': (self.due_words or '')[:512], 'reason': f'said:{token[:100]}'}

    def to_action_item(self) -> ActionItem:
        return ActionItem(
            description=self.description,
            reminder_intent=self.reminder_intent.model_dump(mode='python') if self.reminder_intent else None,
            due=self._said(),
            capture_kind=self.capture_kind,
            capture_confidence=self.capture_confidence,
            ownership_confidence=self.ownership_confidence,
            capture_owner=self.capture_owner,
            owner_name=self.owner_name,
            context=self.context,
            due_certainty=self.due_certainty,
            concrete_deliverable=self.concrete_deliverable,
            candidate_action=self.candidate_action,
            target_task_id=self.target_task_id,
            source_segment_ids=self.source_segment_ids,
        )


class ActionItemsExtraction(BaseModel):
    action_items: List[ExtractedActionItem] = Field(
        description="A list of action items from the conversation",
        default_factory=list,
    )

    @model_validator(mode='before')
    @classmethod
    def keep_usable_content(cls, data: Any) -> Any:
        return _keep_usable_content(data, {'action_items': ExtractedActionItem})

    def to_action_items(self) -> List[ActionItem]:
        return [item.to_action_item() for item in self.action_items]


class ConversationStructureExtraction(BaseModel):
    title: str = Field(description="A title/name for this conversation", default='')
    overview: str = Field(
        description="A brief overview of the conversation, highlighting the key details from it",
        default='',
    )
    emoji: str = Field(description="An emoji to represent the conversation", default='🧠')
    category: CategoryEnum = Field(description="A category for this conversation", default=CategoryEnum.other)

    @field_validator('category', mode='before')
    @classmethod
    def set_category_default_on_error(cls, v: Any) -> CategoryEnum:
        if isinstance(v, CategoryEnum):
            return v
        try:
            return CategoryEnum(v)
        except ValueError:
            return CategoryEnum.other


class ExtractedEvent(BaseModel):
    title: str = Field(description="The title of the event")
    description: str = Field(description="A brief description of the event", default='')
    start: datetime = Field(description="The start date and time of the event")
    duration: int = Field(description="The duration of the event in minutes", default=30)

    @model_validator(mode='before')
    @classmethod
    def default_unusable_duration(cls, data: Any) -> Any:
        """Fall back to the documented default instead of rejecting the event.

        A non-positive or unparseable duration still leaves a real event on the calendar; the field
        already declares 30 minutes as its answer for "the extractor did not say", which is exactly
        what a `0` means here.
        """
        if not isinstance(data, dict) or 'duration' not in data:
            return data

        try:
            minutes = int(data['duration'])
        except (TypeError, ValueError):
            minutes = 0

        coerced = dict(data)
        if minutes > 0:
            coerced['duration'] = minutes
        else:
            del coerced['duration']
        return coerced

    def to_event(self) -> Event:
        return Event(
            title=self.title,
            description=self.description,
            start=self.start,
            duration=self.duration,
            created=False,
        )


class ExtractedSection(BaseModel):
    # Near-miss keys a model writes for the body; the agent harness normalizes them before
    # validation (utils.llm.shaped_agent.normalize_output). Not part of the JSON schema.
    output_aliases: ClassVar[dict[str, tuple[str, ...]]] = {
        'body_markdown': ('body', 'content', 'markdown', 'bullets', 'text'),
    }

    heading: str = Field(description='A descriptive heading chosen for this conversation')
    body_markdown: str = Field(description='Free-form markdown containing the section details')
    source_segment_ids: List[str] = Field(
        default_factory=list,
        description='Transcript segment IDs that directly support this section',
    )

    def to_section(self) -> Section:
        return Section(
            heading=self.heading,
            body_markdown=self.body_markdown,
            source_segment_ids=self.source_segment_ids,
        )


class ExtractedRichSection(ExtractedSection):
    kind: Literal['main', 'side_notes'] = Field(
        default='main', description='Whether the section is primary recap or the closing side-notes section'
    )

    def to_section(self) -> Section:
        return Section(
            heading=self.heading,
            body_markdown=self.body_markdown,
            source_segment_ids=self.source_segment_ids,
            kind=self.kind,
        )


class ExtractedParticipant(BaseModel):
    name: Optional[str] = Field(default=None, description="Participant's display name")
    email: Optional[str] = Field(default=None, description="Participant's email address")
    organization: Optional[str] = Field(default=None, description="Participant's organization when known")
    role: Optional[str] = Field(default=None, description="Participant's role or relationship when known")
    is_ai_agent: bool = Field(default=False, description='True for AI notetakers and assistants, never people')
    alias: Optional[str] = Field(
        default=None, description='Short alias explicitly asserted for this person; never derive it'
    )
    speaker_bindings: List[int] = Field(
        default_factory=list,
        description='Exact numeric spk keys the notes model binds to this non-owner participant; omit when uncertain',
    )
    source: str = Field(description="Identity evidence source: roster, transcript, screen, or background")

    @field_validator('speaker_bindings', mode='before')
    @classmethod
    def keep_numeric_bindings(cls, value):
        if not isinstance(value, list):
            return []
        return list(dict.fromkeys(v for v in value if type(v) is int and v >= 0))[:8]

    def to_participant(self) -> Participant:
        return Participant(
            name=self.name,
            email=self.email,
            organization=self.organization,
            role=self.role,
            is_ai_agent=self.is_ai_agent,
            source=self.source,
            alias=self.alias,
            speaker_bindings=self.speaker_bindings,
        )


class ExtractedInsight(BaseModel):
    text: str = Field(description='One insight connecting background context to this conversation')
    kind: Literal['prior_meeting', 'goal', 'memory', 'person'] = Field(
        description='Which background source the insight draws on'
    )

    def to_insight(self) -> Insight:
        return Insight(text=self.text, kind=self.kind)


Salience = Literal['highlight', 'background']
SALIENCE_DESCRIPTION = (
    "'highlight' for owner-engaged back-and-forth with another person, whatever the topic, including chores "
    "and casual home conversations, or meetings, calls, plans, ideas and tasks. 'background' only when the owner "
    "is not engaged: media/TV, ambient chatter, other people talking or an isolated passing remark. "
    "Uncertain owner engagement stays 'highlight'."
)


def _salience(value: Any) -> Optional[str]:
    """An out-of-vocabulary salience answer is dropped, never the whole note."""
    normalized = value.strip().lower() if isinstance(value, str) else None
    return normalized if normalized in Salience.__args__ else None


class StructuredExtraction(BaseModel):
    title: str = Field(description="A title/name for this conversation", default='')
    overview: str = Field(
        description="A brief overview of the conversation, highlighting the key details from it",
        default='',
    )
    gist: str = Field(
        description='One line of at most 12 words saying what this conversation was about',
        default='',
    )
    emoji: str = Field(description="An emoji to represent the conversation", default='🧠')
    category: CategoryEnum = Field(description="A category for this conversation", default=CategoryEnum.other)
    sections: List[ExtractedSection] = Field(
        description='Detailed, free-form note sections in the model-chosen structure', default_factory=list
    )
    action_items: List[ExtractedActionItem] = Field(
        description="A list of action items from the conversation",
        default_factory=list,
    )
    events: List[ExtractedEvent] = Field(
        description="A list of events extracted from the conversation, that the user must have on his calendar.",
        default_factory=list,
    )

    @model_validator(mode='before')
    @classmethod
    def keep_usable_content(cls, data: Any) -> Any:
        return _keep_usable_content(
            data,
            {'sections': ExtractedSection, 'action_items': ExtractedActionItem, 'events': ExtractedEvent},
        )

    @field_validator('category', mode='before')
    @classmethod
    def set_category_default_on_error(cls, v: Any) -> CategoryEnum:
        if isinstance(v, CategoryEnum):
            return v
        try:
            return CategoryEnum(v)
        except ValueError:
            return CategoryEnum.other

    @field_validator('gist', mode='before')
    @classmethod
    def clip_gist_words(cls, value: Any) -> str:
        return clip_gist(value)

    def to_structured(self) -> Structured:
        structured = Structured(
            title=self.title,
            overview=self.overview,
            # The schema default (🧠) means the model never chose; persist the
            # category's emoji instead, exactly like the v2 NotesOutput path.
            emoji=fallback_emoji(self.emoji, self.category),
            category=self.category,
            sections=[section.to_section() for section in self.sections],
            action_items=[item.to_action_item() for item in self.action_items],
            events=[event.to_event() for event in self.events],
        )
        if self.gist:
            structured.gist = self.gist
        return structured


class RichStructuredExtraction(StructuredExtraction):
    """Notes-v2 schema extension parsed only when rich meeting context is on.

    The base ``StructuredExtraction`` format instructions are embedded in the
    shared static prompt prefix, so the flag-off prompt stays byte-identical
    only while this richer schema lives on a subclass the legacy path never
    parses.
    """

    sections: List[ExtractedRichSection] = Field(
        description='Detailed, free-form note sections in the model-chosen structure', default_factory=list
    )
    meeting_type: Optional[MeetingType] = Field(
        default=None, description='The kind of meeting, when the capture is a meeting'
    )
    participants: List[ExtractedParticipant] = Field(
        default_factory=list,
        description='People and AI agents evidenced by the supplied notes context, including screen evidence; never the account owner',
    )
    salience: Optional[Salience] = Field(default=None, description=SALIENCE_DESCRIPTION)
    insights: List[ExtractedInsight] = Field(
        default_factory=list,
        description='Insights connecting supplied background context to this conversation; empty without background',
    )

    @model_validator(mode='before')
    @classmethod
    def keep_usable_rich_content(cls, data: Any) -> Any:
        data = _keep_usable_content(
            data,
            {
                'sections': ExtractedRichSection,
                'action_items': ExtractedActionItem,
                'events': ExtractedEvent,
                'participants': ExtractedParticipant,
                'insights': ExtractedInsight,
            },
        )
        if not isinstance(data, dict):
            return data
        coerced = dict(data)
        # meeting_type has a fixed vocabulary like the other optional literals;
        # an out-of-vocabulary answer must not cost the whole note.
        value = coerced.get('meeting_type')
        if value is not None and value not in MeetingType.__args__:
            normalized = value.strip().lower() if isinstance(value, str) else None
            coerced['meeting_type'] = normalized if normalized in MeetingType.__args__ else None
        if coerced.get('salience') is not None:
            coerced['salience'] = _salience(coerced['salience'])
        return coerced

    def to_structured(self) -> Structured:
        structured = Structured(
            title=self.title,
            overview=self.overview,
            emoji=fallback_emoji(self.emoji, self.category),
            category=self.category,
            sections=[section.to_section() for section in self.sections],
            action_items=[item.to_action_item() for item in self.action_items],
            events=[event.to_event() for event in self.events],
        )
        if self.gist:
            structured.gist = self.gist
        # Only mark the rich fields as set when the model actually answered
        # them — unset fields serialize away, so non-meeting notes keep the
        # baseline document shape even with the flag on.
        if self.meeting_type is not None:
            structured.meeting_type = self.meeting_type
        if self.salience is not None:
            structured.salience = self.salience
        if self.participants:
            structured.participants = [participant.to_participant() for participant in self.participants]
        if self.insights:
            structured.insights = [insight.to_insight() for insight in self.insights]
        return structured


AgentEvidenceKind = Literal['transcript', 'calendar', 'screen', 'people', 'memory', 'past_meeting']


class AgentNotesParticipant(BaseModel):
    """A participant the notes agent identified, with the evidence that names them."""

    name: str = Field(description='Display name, spelled as the strongest evidence spells it')
    speaker: Optional[str] = Field(default=None, description='Transcript speaker key this person maps to, if any')
    organization: Optional[str] = Field(default=None, description='Organization when evidenced')
    is_ai_agent: bool = Field(default=False, description='True for AI notetakers and assistants, never people')
    evidence_kind: Optional[AgentEvidenceKind] = Field(default=None, description='Strongest evidence source')
    evidence: str = Field(description='One short line naming the evidence')

    @field_validator('evidence', mode='before')
    @classmethod
    def clip_evidence(cls, value: Any) -> Any:
        return value.strip()[:300] if isinstance(value, str) else value

    @field_validator('evidence_kind', mode='before')
    @classmethod
    def drop_unknown_kind(cls, value: Any) -> Any:
        if value is None or value in AgentEvidenceKind.__args__:
            return value
        normalized = value.strip().lower() if isinstance(value, str) else None
        return normalized if normalized in AgentEvidenceKind.__args__ else None

    def to_participant(self) -> Participant:
        return Participant(
            name=self.name,
            organization=self.organization,
            is_ai_agent=self.is_ai_agent,
            source='transcript' if self.evidence_kind in (None, 'transcript') else 'roster',
            evidence=self.evidence,
        )


class ExtractedOpenLoop(BaseModel):
    """One checkable deliverable owed around the owner's work or errands.

    ``who`` is the person/role as named in the source, or ``unknown`` for a
    passive/unattributed request; never an invented name.
    """

    who: str = Field(default='unknown', description="The person/role as named in the source, or 'unknown'")
    what: str = Field(description='Short verb phrase of the deliverable, at most 12 words')
    by_when: Optional[str] = Field(
        default=None,
        description="ISO 8601 date in the user's timezone or a quoted phrase ('Monday'); null when unstated",
    )
    evidence: str = Field(default='', description='Quote or close paraphrase from the source, at most 20 words')
    work_related: Optional[bool] = Field(
        default=None, description='True when it concerns the owner\u2019s job, product, codebase or company'
    )

    @field_validator('who', 'what', 'evidence', mode='before')
    @classmethod
    def clip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()[:300]
        return value


class ExtractedObservedIssue(BaseModel):
    """At most one narrow observed defect or errand blocker per conversation."""

    kind: Literal['work_defect', 'errand_blocker']
    what: str = Field(
        description='Imperative verb-led phrase, at most 12 words (e.g. "File the login-screen crash bug")'
    )
    by_when: Optional[str] = Field(default=None, description="ISO 8601 date or quoted phrase; null when unstated")
    evidence: str = Field(default='', description='Quote or close paraphrase from the source, at most 20 words')
    work_related: Optional[bool] = None

    @field_validator('what', 'evidence', mode='before')
    @classmethod
    def clip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()[:300]
        return value


_OPEN_LOOP_LIST_FIELDS: Dict[str, Type[BaseModel]] = {
    'delegated_by_user': ExtractedOpenLoop,
    'commitments_by_others': ExtractedOpenLoop,
}


def scrub_open_loop_fields(data: Any) -> Any:
    """Drop unusable open-loop values the same way the base schemas drop theirs.

    One malformed entry or issue must never cost the note; an out-of-vocabulary
    issue kind becomes null rather than failing the extraction. Shared by the
    flag-gated subclasses of StructuredExtraction and NotesOutput.
    """
    if isinstance(data, dict):
        data = dict(data)
        for field in _OPEN_LOOP_LIST_FIELDS:
            value = data.get(field)
            # A model that answers with one object or a word instead of an array must
            # not cost the whole note: wrap a lone object, drop anything else.
            if isinstance(value, dict):
                data[field] = [value]
            elif value is not None and not isinstance(value, list):
                data[field] = []
    data = _keep_usable_content(data, _OPEN_LOOP_LIST_FIELDS)
    if not isinstance(data, dict):
        return data
    coerced = dict(data)
    issue = coerced.get('observed_issue_or_blocker')
    if issue is None:
        return coerced
    try:
        coerced['observed_issue_or_blocker'] = ExtractedObservedIssue.model_validate(issue)
    except ValidationError as error:
        logger.warning(
            'Dropping unusable observed_issue_or_blocker from conversation extraction: %s',
            ['.'.join(str(part) for part in item['loc']) for item in error.errors(include_input=False)],
        )
        coerced['observed_issue_or_blocker'] = None
    return coerced


class OpenLoopStructuredExtraction(StructuredExtraction):
    """StructuredExtraction plus the OPEN_LOOPS_ENABLED open-loop fields.

    The base schema's format instructions are embedded in the shared static
    prompt prefix, so the flag-off prompt stays byte-identical only while these
    fields live on a subclass the flag-off path never parses — the same rule
    RichStructuredExtraction follows.
    """

    delegated_by_user: List[ExtractedOpenLoop] = Field(
        default_factory=list,
        description='Deliverables the account owner asked or instructed someone else to do',
    )
    commitments_by_others: List[ExtractedOpenLoop] = Field(
        default_factory=list,
        description="Deliverables others said they would do for the owner or the owner's project",
    )
    observed_issue_or_blocker: Optional[ExtractedObservedIssue] = Field(
        default=None,
        description='At most one observed work defect or errand blocker; null for most conversations',
    )

    @model_validator(mode='before')
    @classmethod
    def keep_usable_open_loops(cls, data: Any) -> Any:
        return scrub_open_loop_fields(data)


class AgentNotesSubmission(StructuredExtraction):
    """The terminal ``submit_notes`` payload: a StructuredExtraction plus evidenced participants.

    A subclass, so the one-shot notes parser schema (and its prompt bytes) stays unchanged.
    """

    participants: List[AgentNotesParticipant] = Field(default_factory=list)
    salience: Optional[Salience] = Field(default=None, description=SALIENCE_DESCRIPTION)

    @model_validator(mode='before')
    @classmethod
    def keep_usable_participants(cls, data: Any) -> Any:
        data = _keep_usable_content(data, {'participants': AgentNotesParticipant})
        if isinstance(data, dict) and data.get('salience') is not None:
            data = {**data, 'salience': _salience(data['salience'])}
        return data

    def to_structured(self) -> Structured:
        structured = super().to_structured()
        if self.participants:
            structured.participants = [participant.to_participant() for participant in self.participants]
        if self.salience is not None:
            structured.salience = self.salience
        return structured


class OpenLoopAgentNotesSubmission(AgentNotesSubmission):
    """AgentNotesSubmission that also parses the open-loop fields when enabled.

    The agentic submit tool does not request these fields yet; they default
    empty there. Subclassing keeps the flag-off agent contract unchanged.
    """

    delegated_by_user: List[ExtractedOpenLoop] = Field(default_factory=list)
    commitments_by_others: List[ExtractedOpenLoop] = Field(default_factory=list)
    observed_issue_or_blocker: Optional[ExtractedObservedIssue] = Field(default=None)

    @model_validator(mode='before')
    @classmethod
    def keep_usable_open_loops(cls, data: Any) -> Any:
        return scrub_open_loop_fields(data)
