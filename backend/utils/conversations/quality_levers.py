"""Apply owner grounding to notes and filter personal memory candidates before persistence."""

from typing import Any

from config.conversations_v3 import memory_hygiene_enabled, owner_perspective_guard_enabled
from database import memories as memories_db
from database.memory_list_index import memory_passes_list_visibility
from utils.conversations import quality_text
from utils.conversations.v3.policy import field, flag
from utils.summary_quality import valid_title

RECENT_MEMORY_LIMIT = 200


def notes_inputs(conversation: Any) -> dict[str, str]:
    if not owner_perspective_guard_enabled():
        return {}
    segments = field(conversation, 'transcript_segments') or ()
    state = quality_text.owner_state(segments)
    rule = quality_text.notes_owner_rule(state)
    if state == quality_text.OWNER_PRESENT and any(field(segment, 'is_user') is not True for segment in segments):
        # The compact transcript can reuse a cluster label across owner and non-owner turns.
        owner_ids = [str(field(s, 'id')) for s in segments if field(s, 'is_user') is True and field(s, 'id')]
        if owner_ids:
            rule += ' Only these transcript segment IDs carry owner speech: ' + ', '.join(owner_ids) + '.'
        else:
            rule += ' Owner turns have no segment IDs. Use neutral phrasing where attribution is ambiguous.'
    return {'quality_rules': rule}


def synthesized_title(conversation: Any, current: str, proposed: Any) -> str:
    """A specific notes title replaces a placeholder or language-fragment outline title, never a user's title."""
    if (
        not owner_perspective_guard_enabled()
        or not flag(conversation, 'v3_derived')
        or flag(conversation, 'title_locked')
    ):
        return current
    if str(field(conversation, 'user_title') or '').strip() or not quality_text.placeholder_title(current):
        return current
    candidate = valid_title(proposed)
    return candidate if candidate and not quality_text.placeholder_title(candidate) else current


OWNER_SOURCE_ATTRIBUTIONS = frozenset(('user_spoken', 'user_written'))


class MemoryGate:
    """Read recent personal memories once, only for candidates eligible for text comparison."""

    def __init__(self, uid: str, conversation_id: str, db_client: Any):
        self.uid = uid
        self.conversation_id = conversation_id
        self.db_client = db_client
        self.enabled = memory_hygiene_enabled()
        self.pool: list[set[str]] | None = None

    def drop(self, memory: Any, persisted_subject: Any) -> bool:
        if not self.enabled:
            return False
        source_attributions = (
            field(memory, 'attribution'),
            field(field(memory, 'capture_context'), 'attribution'),
        )
        owner_sourced = any(attr in OWNER_SOURCE_ATTRIBUTIONS for attr in source_attributions) or (
            quality_text.refers_to_the_user(field(memory, 'content'))
        )
        if not owner_sourced and 'third_party' in (
            persisted_subject,
            field(memory, 'subject_attribution'),
            *source_attributions,
        ):
            return True
        words = set(quality_text.tokens(field(memory, 'content')))
        if len(words) < quality_text.MEMORY_MIN_TOKENS:
            return False
        if self.pool is None:
            self.pool = []
            # One created_at-descending page, including older documents without updated_at.
            for row in memories_db.get_non_filtered_memories(
                self.uid, limit=RECENT_MEMORY_LIMIT, firestore_client=self.db_client
            ):
                source = row.get('conversation_id') or (
                    row.get('source_id') if row.get('source_type') in (None, 'conversation') else None
                )
                if (
                    not source
                    or source == self.conversation_id
                    or not memory_passes_list_visibility(row, include_invalidated=False)
                ):
                    continue
                other = set(quality_text.tokens(row.get('content')))
                if len(other) >= quality_text.MEMORY_MIN_TOKENS:
                    self.pool.append(other)
        if any(quality_text.similarity(words, other) >= quality_text.NEAR_DUPLICATE for other in self.pool):
            return True
        self.pool.append(words)
        return False
