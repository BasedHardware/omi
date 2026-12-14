"""Apply owner grounding to notes and filter personal memory candidates before persistence."""

import json
from typing import Any, Callable, Iterable

from config.conversations_v3 import memory_hygiene_enabled, owner_perspective_guard_enabled
from database import memories as memories_db
from database.memory_list_index import memory_passes_list_visibility
from utils.conversations import followups_section, quality_text
from utils.conversations.v3 import retitle
from utils.conversations.v3.word_floor import MIN_HOME_WORDS, text_word_count
from utils.conversations.v3.policy import field, flag
from utils.summary_quality import valid_title

RECENT_MEMORY_LIMIT = 200


def notes_inputs(conversation: Any) -> dict[str, str]:
    if not owner_perspective_guard_enabled():
        return {}
    segments = list(field(conversation, 'transcript_segments') or ())
    authorized = quality_text.authorized_owner_segments(segments)
    if authorized:
        state = quality_text.OWNER_PRESENT
    elif _self_note(conversation, segments):
        state = quality_text.OWNER_SELF_NOTE
    else:
        state = quality_text.OWNER_UNIDENTIFIED
    rule = quality_text.notes_owner_rule(state)
    if authorized and len(authorized) < len(segments):
        # The compact transcript can reuse a cluster label across owner and non-owner turns.
        owner_ids = [str(field(s, 'id')) for s in authorized if field(s, 'id')]
        if owner_ids:
            rule += ' Only these transcript segment IDs carry owner speech: ' + ', '.join(owner_ids) + '.'
        else:
            rule += ' Owner turns have no segment IDs. Use neutral phrasing where attribution is ambiguous.'
    extra = followups_section.rules(conversation)
    return {'quality_rules': rule + ' ' + extra if extra else rule}


def _self_note(conversation: Any, segments: list) -> bool:
    """A short manual Finish with one voice and no explicit non-owner label: a voiceprint miss on a few seconds
    of speech is no reason to write the owner's own note in the third person."""
    if not flag(conversation, 'manual_end') or not segments:
        return False
    if any(field(s, 'speaker_identity_status') == 'not_user' for s in segments):
        return False
    voices = {field(s, 'speaker_id') if field(s, 'speaker_id') is not None else field(s, 'speaker') for s in segments}
    words = sum(text_word_count(str(field(s, 'text') or '')) for s in segments)
    return len(voices) == 1 and words < MIN_HOME_WORDS


def synthesized_title(conversation: Any, current: str, proposed: Any) -> str:
    """A specific notes title replaces a placeholder or language-fragment outline title, never a user's title.

    A locked title changes only on the card's first settling notes pass, and only when stale or compound
    (``retitle.polishes``); a compound title takes only a single-subject notes title.
    """
    if not owner_perspective_guard_enabled() or not flag(conversation, 'v3_derived'):
        return current
    if str(field(conversation, 'user_title') or '').strip():
        return current
    if not (
        retitle.polishes(conversation, current) if flag(conversation, 'title_locked') else retitle.stale_title(current)
    ):
        return current
    candidate = valid_title(proposed)
    if not candidate or retitle.stale_title(candidate):
        return current
    return current if retitle.compound_title(candidate) and not retitle.stale_title(current) else candidate


OWNER_SOURCE_ATTRIBUTIONS = frozenset(('user_spoken', 'user_written'))


def _subject_id(item: Any, fallback: Any = None) -> str:
    raw = field(item, 'subject_entity_id')
    if raw is None or not str(raw).strip():
        raw = fallback
    return str(raw or '').strip()


def _structured_key(item: Any, subject_entity_id: Any = None) -> tuple[str, str, str] | None:
    """Value-aware structured identity for a memory with a predicate and arguments."""
    predicate = str(field(item, 'predicate') or '').strip().casefold()
    if not predicate:
        return None
    subject = _subject_id(item, subject_entity_id)
    arguments = field(item, 'arguments')
    serialized = json.dumps(arguments if isinstance(arguments, dict) else {}, sort_keys=True, default=str)
    return (subject, predicate, serialized)


def _enum_str(value: Any) -> str:
    return str(getattr(value, 'value', value) or '')


def _canonical_item_visible(item: Any, conversation_id: str) -> bool:
    if (
        _enum_str(field(item, 'status')) != 'active'
        or _enum_str(field(item, 'source_state')) != 'active'
        or str(field(item, 'superseded_by') or '').strip()
        or str(field(item, 'canonical_memory_id') or '').strip()
        or field(item, 'visibility') == 'deleted'
    ):
        return False
    promotion = field(item, 'promotion')
    if isinstance(promotion, dict) and (promotion.get('user_review') is False or promotion.get('is_dismissed') is True):
        return False
    evidence = field(item, 'evidence') or ()
    other_conversations = {
        str(field(ev, 'source_id'))
        for ev in evidence
        if field(ev, 'source_type') == 'conversation' and field(ev, 'source_id')
    } - {conversation_id}
    return bool(other_conversations)


class MemoryGate:
    """Read recent personal memories once, only for candidates eligible for duplicate comparison."""

    def __init__(
        self,
        uid: str,
        conversation_id: str,
        db_client: Any,
        *,
        canonical_reader: Callable[..., Iterable[Any]] | None = None,
    ):
        self.uid = uid
        self.conversation_id = conversation_id
        self.db_client = db_client
        self.canonical_reader = canonical_reader
        self.enabled = memory_hygiene_enabled()
        self.text_pool: set[tuple[str, str]] | None = None
        self.structured_pool: set[tuple[str, str, str]] | None = None

    def _index_pool_item(self, item: Any) -> None:
        assert self.text_pool is not None and self.structured_pool is not None
        skey = _structured_key(item)
        if skey is not None:
            self.structured_pool.add(skey)
            return
        other = quality_text.normalized_text(field(item, 'content'))
        if len(other.split()) >= quality_text.MEMORY_MIN_TOKENS:
            self.text_pool.add((_subject_id(item), other))

    def _load_pool(self) -> None:
        if self.text_pool is not None:
            return
        self.text_pool = set()
        self.structured_pool = set()
        if self.db_client is not None and self.canonical_reader is not None:
            for item in self.canonical_reader(self.uid, db_client=self.db_client, limit=RECENT_MEMORY_LIMIT):
                if _canonical_item_visible(item, self.conversation_id):
                    self._index_pool_item(item)
        # Include legacy rows during migration compatibility, one created_at-descending page.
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
            self._index_pool_item(row)

    def drop(self, memory: Any, persisted_subject: Any, subject_entity_id: Any = None) -> bool:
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
        skey = _structured_key(memory, subject_entity_id=subject_entity_id)
        if skey is not None:
            self._load_pool()
            assert self.structured_pool is not None
            if skey in self.structured_pool:
                return True
            self.structured_pool.add(skey)
            return False
        norm = quality_text.normalized_text(field(memory, 'content'))
        if len(norm.split()) < quality_text.MEMORY_MIN_TOKENS:
            return False
        self._load_pool()
        assert self.text_pool is not None
        tkey = (_subject_id(memory, subject_entity_id), norm)
        if tkey in self.text_pool:
            return True
        self.text_pool.add(tkey)
        return False
