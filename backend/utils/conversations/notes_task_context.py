"""Bounded related-task input for conversation notes and deduplication."""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import database.action_items as action_items_db
from config.llm_spend import pinecone_enabled
from database.action_item_dedup import probe_recent_dedup_ids, read_dedup_probe_items
from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids
from database.pinecone_provider_errors import ActionItemQueryThrottled
from database.vector_db import find_similar_action_items
from models.action_item import TASK_SOURCE_FIELDS, source_conversations
from utils.observability.fallback import record_fallback
from utils.retrieval.token_overlap import rank_by_overlap

logger = logging.getLogger(__name__)

# Pinecone Exit dedup: newest open tasks read (projected) and the ranked share kept.
_LEXICAL_DEDUP_SCAN = 50
_LEXICAL_DEDUP_LIMIT = 10


def _dedup_excluded_conversation_ids(conversation: Any) -> set[str]:
    """The conversation's own id plus any merge-source ids. Items from these
    conversations must never be dedup candidates: on reprocess/merge they are
    this conversation's previous items — the LLM would suppress re-extracting
    them, and the save step then deletes them, silently losing the tasks."""
    excluded: set[Any] = {getattr(conversation, 'id', None)}
    external_data: dict[str, Any] = getattr(conversation, 'external_data', None) or {}
    merge_metadata: dict[str, Any] = external_data.get('merge_metadata') or {}
    excluded.update(merge_metadata.get('source_conversation_ids') or [])
    excluded.discard(None)
    return excluded


def _eligible(item: dict[str, Any], excluded: set[str], cutoff: datetime) -> bool:
    last_active = item.get('updated_at') or item.get('created_at')
    return (
        not item.get('completed')
        and item.get('conversation_id') not in excluded
        and isinstance(last_active, datetime)
        and last_active >= cutoff
    )


def _of_living(uid: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``items`` without the tasks of a deleted conversation: such a task can stay, but no new notes are written from it.

    Without a readable deletion marker none is used.
    """
    sources = [source_conversations(item) for item in items]
    try:
        gone = deleted_ids(uid, {cid for named in sources for cid in named})
    except ConversationMarkersUnavailable:
        record_fallback(
            component='conversation_notes',
            from_mode='deletion_markers',
            to_mode='none',
            reason='unavailable',
            outcome='degraded',
        )
        return []
    return [item for item, named in zip(items, sources) if named.isdisjoint(gone)]


def living_tasks(uid: str, ids: list[str]) -> set[str]:
    """Those of ``ids`` that a notes pass may read."""
    return {item['id'] for item in _of_living(uid, action_items_db.get_action_items_by_ids(uid, ids))} if ids else set()


def open_tasks_of(uid: str, conversation_id: str, limit: int) -> list[dict[str, Any]]:
    """Open tasks of a past conversation that a notes pass may read. A deleted one may have reworded any of them."""
    items = action_items_db.get_action_items(
        uid, conversation_id=conversation_id, completed=False, limit=limit, extra_fields=TASK_SOURCE_FIELDS
    )
    return _of_living(uid, items or [])


def _mentioned_tasks(uid: str, ids: list[str], query: str, excluded: set[str]) -> list[dict[str, Any]]:
    # Only pass a complete phrase actually present in the transcript. Arbitrary
    # recent tasks could suppress a new task during deterministic notes repair.
    items = read_dedup_probe_items(uid, ids)
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    transcript = ' ' + ' '.join(re.findall(r'\w+', query[:8000].casefold())) + ' '
    matches: list[dict[str, Any]] = []
    for item in items:
        if item.get('deleted') or item.get('is_locked') or item.get('status', 'active') != 'active':
            continue
        if not _eligible(item, excluded, cutoff):
            continue
        description = item.get('description')
        if not isinstance(description, str) or len(description) > 512:
            continue
        words = re.findall(r'\w+', description.casefold())
        if len(words) >= 2 and ' ' + ' '.join(words) + ' ' in transcript:
            matches.append(item)
    return [{'description': item['description']} for item in _of_living(uid, matches)]


def _lexically_related_tasks(uid: str, query: str, excluded: set[str]) -> list[dict[str, Any]]:
    """Rank the newest open tasks by how much of each title the transcript repeats."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    # created_at >= cutoff gives the indexed newest-first order; legacy rows without
    # `completed` are harvested and completed rows are dropped by _eligible.
    items = action_items_db.get_action_items(
        uid,
        start_date=cutoff,
        limit=_LEXICAL_DEDUP_SCAN,
        probe_filtered_legacy=True,
        extra_fields=TASK_SOURCE_FIELDS,
    )
    eligible = [
        item
        for item in items
        if not item.get('deleted')
        and not item.get('is_locked')
        and item.get('status', 'active') == 'active'
        and _eligible(item, excluded, cutoff)
    ]
    ranked = rank_by_overlap(
        query,
        eligible,
        lambda item: item.get('description'),
        limit=_LEXICAL_DEDUP_LIMIT,
        min_score=0.5,
        min_shared=2,
        coverage='row',
    )
    return _of_living(uid, [item for item, _score in ranked])


def fetch_dedup_candidates_for_query(uid: str, query: str, conversation: Any = None) -> List[Dict[str, Any]]:
    if not query.strip():
        return []

    excluded_conversation_ids: set[str] = _dedup_excluded_conversation_ids(conversation) if conversation else set()

    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        try:
            probe_ids = probe_recent_dedup_ids(uid, cutoff, excluded_conversation_ids)
            if not probe_ids:
                return []
        except Exception:
            probe_ids = []
            # An optional cost optimization must never remove dedup context
            # on a Firestore timeout, index error, or malformed legacy row.
            record_fallback(
                component='conversation_notes',
                from_mode='dedup_eligibility_probe',
                to_mode='pinecone',
                reason='unavailable',
                outcome='recovered',
            )
        if not pinecone_enabled():
            return _lexically_related_tasks(uid, query, excluded_conversation_ids)
        try:
            similar = find_similar_action_items(uid, query, threshold=0.6, limit=10)
        except ActionItemQueryThrottled:
            try:
                candidates = _mentioned_tasks(uid, probe_ids, query, excluded_conversation_ids)
            except Exception as exc:
                logger.warning('Related task recovery failed error_type=%s', type(exc).__name__)
                candidates = []
            record_fallback(
                component='conversation_notes',
                from_mode='pinecone',
                to_mode='dedup_probe' if candidates else 'none',
                reason='provider_429',
                outcome='degraded',
            )
            return candidates
        if not similar:
            return []

        items = action_items_db.get_action_items_by_ids(uid, [s['action_item_id'] for s in similar])
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)

        eligible = _of_living(uid, [item for item in items if _eligible(item, excluded_conversation_ids, cutoff)])

        logger.info(
            f'dedup_candidates uid={uid} similar={len(similar)} '
            f'eligible={len(eligible)} top_score={similar[0]["score"]}'
        )
        return eligible
    except Exception as e:
        logger.exception(f'_fetch_dedup_candidates failed uid={uid}: {e}')
        return []
