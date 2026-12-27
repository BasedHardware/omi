"""Drive the production memory extractor on a labeled conversation.

This calls the same functions canonical conversation intake uses: the owner-safe transcript renderer and the L1
extractor with its real prompt builder, output parser and in-batch dedupe. Only the model client is injected, and
route-outcome persistence is off, so nothing touches Firestore, the LLM gateway or any account.
"""

from __future__ import annotations

from typing import Any, Protocol, Sequence

from config.conversations_v3 import quality_guards_enabled
from config.llm_spend import memory_l1_prompt_schema_trim_enabled
from evals.memory_accuracy.contracts import OWNER, Conversation, Day
from models.other import Person as ProductionPerson
from models.transcript_segment import TranscriptSegment
from utils.conversations.owner_attribution import quote_source_attribution
from utils.conversations.transcript_for_llm import memory_transcript_from_segments
from utils.llm.working_observations import extract_l1_memory_archive_items_from_text

EVAL_UID = 'memory-accuracy-eval'
ENGLISH = 'Write all extracted memories/learnings in English.'


class Invoker(Protocol):
    def invoke(self, messages: Sequence[Any]) -> object: ...


def production_flags() -> dict[str, bool]:
    """Flags that change the extractor's prompt; recorded with every result so a run can be reproduced."""
    return {
        'quality_guards_enabled': quality_guards_enabled(),
        'memory_l1_prompt_schema_trim_enabled': memory_l1_prompt_schema_trim_enabled(),
    }


def transcript_segments(day: Day, conversation: Conversation) -> list[TranscriptSegment]:
    """Owner turns carry a positive voice match, contacts carry their person id, unknown voices carry neither."""
    speaker_ids: dict[str, int] = {}
    segments = []
    for segment in conversation.segments:
        speaker_id = speaker_ids.setdefault(segment.speaker, len(speaker_ids))
        is_owner = segment.speaker == OWNER
        person = day.person(segment.speaker)
        fields: dict[str, Any] = {
            'id': segment.id,
            'text': segment.text,
            'is_user': is_owner,
            'person_id': person.id if person else None,
            'start': segment.start,
            'end': segment.end,
        }
        if is_owner:
            fields['speaker_identity_status'] = 'user'
            fields['speaker_match_source'] = 'conversation_voice'
        segment = TranscriptSegment(**fields)
        # The production path for a conversation-wide diarization id; it also sets the storage label.
        segment.assign_resolved_speaker(speaker_id, f'conversation:{conversation.id}')
        segments.append(segment)
    return segments


def production_people(day: Day) -> list[ProductionPerson]:
    return [ProductionPerson(id=person.id, name=person.name) for person in day.people]


def render(day: Day, conversation: Conversation) -> str:
    return memory_transcript_from_segments(
        transcript_segments(day, conversation), user_name=day.owner_name, people=production_people(day)
    )


def extract_memories(day: Day, conversation: Conversation, llm: Invoker) -> list[dict[str, Any]]:
    """One production L1 extraction. Raises on invoke or parse failure so a broken run is never scored as empty."""
    segments = transcript_segments(day, conversation)
    text = memory_transcript_from_segments(segments, user_name=day.owner_name, people=production_people(day))
    items = extract_l1_memory_archive_items_from_text(
        uid=EVAL_UID,
        source_id=conversation.id,
        source_type='voice_transcript',
        text=text,
        user_name=day.owner_name,
        language_instruction=ENGLISH,
        persist_route_outcomes=False,
        llm=llm,
        strict=True,
    )
    return [
        {
            'text': item.text,
            'about': item.about,
            'subject_scope': item.subject_scope,
            'evidence_quotes': list(item.evidence_quotes),
            'speaker_label': item.speaker_label,
            'archive_class': str(getattr(item.archive_class, 'value', item.archive_class)),
            'attribution': quote_source_attribution(list(item.evidence_quotes), segments),
        }
        for item in items
    ]
