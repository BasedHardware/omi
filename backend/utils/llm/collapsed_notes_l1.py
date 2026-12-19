"""LLM-3 collapsed one-shot notes + L1 memory candidate extraction (SCA-9685).

Owns the additive ``memory_candidates`` output schema, prompt addendum, sink capture,
and owner/conversation-scoped handoff from one-shot background notes into canonical
Short-term L1 intake so eligible conversations pay 1 full-transcript model call
instead of 2 while keeping ``notes_agent``, foreground streaming, and INV-MEM-4
Short-term -> L2 consolidation unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any, Literal, Optional

from prometheus_client import Counter
from pydantic import BaseModel, Field, ValidationError, create_model, model_validator

from config.llm_spend import collapsed_notes_l1_enabled
from models.conversation_enums import ConversationSource
from models.memory_contracts import L1MemoryArchiveClass
from models.transcript_segment import TranscriptSegment
from utils.conversations.owner_attribution import (
    owner_spoken_for_quotes,
    quote_source_attribution,
    speaker_role_projection,
)

COLLAPSED_L1_MAX_CANDIDATES = 16

COLLAPSED_L1_COUNTER = Counter(
    'omi_llm3_collapsed_l1_total',
    'LLM-3 collapsed notes + L1 memory extraction outcomes',
    ['outcome'],
)

COLLAPSED_L1_INSTRUCTIONS = """\
MEMORY CANDIDATES (memory_candidates):
In the same JSON response, populate `memory_candidates` (max 16 items; `[]` when none) with durable personal facts,
preferences, relationships, health details, ongoing projects, or explicit commitments about the account owner or
named people from the transcript.
- Every item MUST include at least one verbatim quote in `evidence_quotes` copied word-for-word from the transcript.
- Set `about` to who/what the fact is about (e.g. "the user", a named person, or a named project).
- Set `speaker_label` to the speaker label from the transcript when known.
- Set `archive_class` to `"sensitive"` for medical, financial, legal, intimate, or credential/secret details, else `"general"`.
- Omit transient small talk, recap filler, meeting logistics already covered in notes, and anything without a verbatim quote.
- Return `[]` if the conversation contains no durable personal memory facts."""


class CollapsedMemoryCandidate(BaseModel):
    """Compact inline L1 candidate emitted alongside one-shot background notes."""

    text: str = Field(min_length=1, max_length=600)
    evidence_quotes: list[str] = Field(default_factory=list, max_length=4)
    archive_class: L1MemoryArchiveClass = L1MemoryArchiveClass.general
    about: str = Field(default='', max_length=160)
    speaker_label: Optional[str] = Field(default=None, max_length=120)
    speaker_scope: str = Field(default='session-local', max_length=64)
    predicate: Optional[str] = Field(default=None, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    confidence: Literal['high', 'medium', 'low'] = 'medium'
    risk_flags: list[str] = Field(default_factory=list, max_length=8)


def _scrub_memory_candidates(data: Any) -> Any:
    """Keep valid candidates and drop malformed entries so notes parsing never fails."""
    if not isinstance(data, dict):
        return data
    raw = data.get('memory_candidates')
    if raw is None:
        data.pop('memory_candidates', None)
        return data
    if not isinstance(raw, list):
        data['memory_candidates'] = []
        return data
    kept: list[CollapsedMemoryCandidate] = []
    for entry in raw[:COLLAPSED_L1_MAX_CANDIDATES]:
        try:
            kept.append(CollapsedMemoryCandidate.model_validate(entry))
        except ValidationError:
            continue
    data['memory_candidates'] = kept
    return data


@lru_cache(maxsize=16)
def schema_with_memory_candidates(base_schema: type[BaseModel]) -> type[BaseModel]:
    """Return a cached subclass adding ``memory_candidates`` without mutating ``base_schema``."""

    class _MemoryCandidatesMixin(BaseModel):
        memory_candidates: list[CollapsedMemoryCandidate] = Field(
            default_factory=list,
            description=(
                'At most 16 durable personal facts/preferences/relationships grounded by verbatim '
                'evidence_quotes from the transcript; [] when none.'
            ),
        )

        @model_validator(mode='before')
        @classmethod
        def keep_usable_memory_candidates(cls, data: Any) -> Any:
            return _scrub_memory_candidates(data)

    return create_model(
        f'{base_schema.__name__}WithMemoryCandidates',
        __base__=(_MemoryCandidatesMixin, base_schema),
    )


def capture_memory_candidates(output: Any, sink: Optional[dict[str, Any]]) -> None:
    """Record parsed inline L1 candidates on the pipeline sink when the collapsed schema ran."""
    if sink is None or not hasattr(output, 'memory_candidates'):
        return
    raw = getattr(output, 'memory_candidates', None) or []
    kept: list[CollapsedMemoryCandidate] = []
    for item in raw[:COLLAPSED_L1_MAX_CANDIDATES]:
        if isinstance(item, CollapsedMemoryCandidate):
            kept.append(item)
        else:
            try:
                kept.append(CollapsedMemoryCandidate.model_validate(item))
            except ValidationError:
                continue
    sink['captured'] = True
    sink['candidates'] = kept


def eligible_for_inline_collapse(
    *,
    conversation: Any,
    defer_memory: bool,
    historical: bool,
    live_recap: bool = False,
) -> bool:
    """Whether inline background notes may emit L1 candidates for this conversation."""
    if not collapsed_notes_l1_enabled() or defer_memory or historical or live_recap:
        return False
    if getattr(conversation, 'source', None) == ConversationSource.external_integration:
        return False
    segments = getattr(conversation, 'transcript_segments', None) or ()
    return any((getattr(seg, 'text', None) or '').strip() for seg in segments)


_captured_l1_scope: ContextVar[tuple[str, str, dict[str, Any]] | None] = ContextVar(
    'llm3_captured_l1_scope', default=None
)


@contextmanager
def captured_scope(uid: str, conversation_id: Optional[str], sink: Optional[dict[str, Any]]):
    """Bind captured inline L1 candidates strictly to ``(uid, conversation_id)``."""
    scope = (uid, conversation_id, sink) if (conversation_id and sink is not None) else None
    token = _captured_l1_scope.set(scope)
    try:
        yield
    finally:
        _captured_l1_scope.reset(token)


def to_canonical_l1_candidates(
    *,
    source_id: str,
    segments: Sequence[TranscriptSegment],
    raw_candidates: Sequence[CollapsedMemoryCandidate],
) -> list[Any]:
    """Translate compact collapsed candidates into the exact canonical L1 boundary shape."""
    from utils.llm.memories import CanonicalL1MemoryCandidate
    from utils.llm.working_observations import MAX_WORKING_OBSERVATION_ITEMS, normalize_scoped_claim_arguments

    seg_list = list(segments)
    has_role_projection = speaker_role_projection(seg_list) is not None
    candidates: list[CanonicalL1MemoryCandidate] = []
    for item in raw_candidates[:MAX_WORKING_OBSERVATION_ITEMS]:
        quotes = [q.strip() for q in (item.evidence_quotes or []) if isinstance(q, str) and q.strip()]
        attribution = (
            quote_source_attribution(quotes, seg_list)
            if has_role_projection
            else ('user_spoken' if owner_spoken_for_quotes(quotes, seg_list) else None)
        )
        candidates.append(
            CanonicalL1MemoryCandidate(
                content=item.text,
                archive_class=item.archive_class,
                source_refs=[],
                source_id=source_id,
                source_type='conversation',
                source_signal='transcription',
                lineage_id=source_id,
                independence_group=source_id,
                attribution=attribution,
                evidence_quotes=quotes,
                speaker_label=item.speaker_label,
                speaker_scope=item.speaker_scope,
                about=item.about,
                subject_scope=None,
                valid_to=None,
                predicate=item.predicate,
                arguments=normalize_scoped_claim_arguments(item.arguments),
                confidence=item.confidence,
                risk_flags=list(item.risk_flags or []),
            )
        )
    return candidates


def consume_captured_candidates(
    uid: str,
    conversation_id: str,
    segments: Sequence[TranscriptSegment],
) -> tuple[list[Any] | None, bool]:
    """Consume inline L1 candidates bound to ``(uid, conversation_id)``, or return ``(None, False)``."""
    if not collapsed_notes_l1_enabled():
        COLLAPSED_L1_COUNTER.labels('disabled').inc()
        return None, False
    scope = _captured_l1_scope.get()
    if scope is None:
        return None, False
    bound_uid, bound_cid, sink = scope
    if bound_uid != uid or bound_cid != conversation_id:
        return None, False
    if not sink.get('captured'):
        COLLAPSED_L1_COUNTER.labels('fallback_empty_sink').inc()
        return None, False
    raw = sink.get('candidates') or []
    candidates = to_canonical_l1_candidates(source_id=conversation_id, segments=segments, raw_candidates=raw)
    COLLAPSED_L1_COUNTER.labels('reused').inc()
    return candidates, True


def record_ungrounded_fallback() -> None:
    COLLAPSED_L1_COUNTER.labels('fallback_ungrounded').inc()
