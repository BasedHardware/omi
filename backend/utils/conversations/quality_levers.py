"""Apply owner grounding to notes and filter personal memory candidates before persistence."""

import json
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
    segments = list(field(conversation, 'transcript_segments') or ())
    authorized = quality_text.authorized_owner_segments(segments)
    state = quality_text.OWNER_PRESENT if authorized else quality_text.OWNER_UNIDENTIFIED
    rule = quality_text.notes_owner_rule(state)
    if authorized and len(authorized) < len(segments):
        # The compact transcript can reuse a cluster label across owner and non-owner turns.
        owner_ids = [str(field(s, 'id')) for s in authorized if field(s, 'id')]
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


def _structured_key(item: Any) -> tuple[str, str, str] | None:
    """Value-aware structured identity for a memory with a predicate and arguments."""
    predicate = str(field(item, 'predicate') or '').strip().casefold()
    if not predicate:
        return None
    subject = str(field(item, 'subject_entity_id') or '').strip()
    arguments = field(item, 'arguments')
    serialized = json.dumps(arguments if isinstance(arguments, dict) else {}, sort_keys=True, default=str)
    return (subject, predicate, serialized)


class MemoryGate:
    """Read recent personal memories once, only for candidates eligible for duplicate comparison."""

    def __init__(self, uid: str, conversation_id: str, db_client: Any):
        self.uid = uid
        self.conversation_id = conversation_id
        self.db_client = db_client
        self.enabled = memory_hygiene_enabled()
        self.text_pool: set[str] | None = None
        self.structured_pool: set[tuple[str, str, str]] | None = None

    def _load_pool(self) -> None:
        if self.text_pool is not None:
            return
        self.text_pool = set()
        self.structured_pool = set()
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
            other = quality_text.normalized_text(row.get('content'))
            if len(other.split()) >= quality_text.MEMORY_MIN_TOKENS:
                self.text_pool.add(other)
            skey = _structured_key(row)
            if skey is not None:
                self.structured_pool.add(skey)

    def drop(self, memory: Any, persisted_subject: Any) -> bool:
        if not self.enabled:
            return False
        capture_attr = field(field(memory, 'capture_context'), 'attribution')
        owner_sourced = capture_attr in OWNER_SOURCE_ATTRIBUTIONS or quality_text.refers_to_the_user(
            field(memory, 'content')
        )
        if not owner_sourced and 'third_party' in (
            persisted_subject,
            field(memory, 'subject_attribution'),
            capture_attr,
        ):
            return True
        norm = quality_text.normalized_text(field(memory, 'content'))
        skey = _structured_key(memory)
        if len(norm.split()) < quality_text.MEMORY_MIN_TOKENS and skey is None:
            return False
        self._load_pool()
        assert self.text_pool is not None and self.structured_pool is not None
        if skey is not None and skey in self.structured_pool:
            return True
        if len(norm.split()) >= quality_text.MEMORY_MIN_TOKENS and norm in self.text_pool:
            return True
        if len(norm.split()) >= quality_text.MEMORY_MIN_TOKENS:
            self.text_pool.add(norm)
        if skey is not None:
            self.structured_pool.add(skey)
        return False
