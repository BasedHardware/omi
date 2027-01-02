"""Owner-scoped decrypted reads; no writes or fixed planner retrieval."""

from utils.action_item_visibility import task_visible, task_sources
from database.conversation_sources import memory_conversation_ids, withheld_sources
from database.conversation_disclosure import WITHDRAWAL_FIELDS
from utils.conversations import recording_intervals, search_disclosure
from utils.conversations.layer import read_product as read_product_conversation
from datetime import datetime, timezone
import copy
import zlib
from typing import Any

from fastapi import HTTPException
from database.conversation_sources import ConversationMarkersUnavailable, visible_records
from database import conversation_markers, conversations, action_items, users, candidates, transcript_multipart
from utils.entity_pages import _facts, resolve_entity  # pyright: ignore[reportPrivateUsage]
from utils.memory.canonical_memory_adapter import read_canonical_memory_item, memory_item_to_memorydb
from utils.memory.memory_service import MemoryService
from models.product_memory import MemoryAccessPolicy, MemoryTier, MemoryItemStatus
from models.memory_evidence import SourceState
from utils.memory.canonical_visibility_filter import filter_canonical_default_visible_items
from database.task_intelligence_control import get_task_workflow_control
from utils.agent_capabilities.errors import AgentRecordUnavailable
from utils.other.list_budget import ListReadBudgetExhausted

READ_COLLECTIONS = {
    'conversations',
    'memory_items',
    'memories',
    'action_items',
    'people',
    'knowledge_nodes',
    'workstreams',
    'candidates',
}

# Snippet and visibility fields only. Transcript bytes stay out of search hydration
# unless a speaker filter needs person ids or the capture has no title to show.
_CONVERSATION_PREVIEW_FIELDS = (
    'v3_recording_ids',
    *WITHDRAWAL_FIELDS,
    'claims',
    'deleted_spans',
    'send_blocked_spans',
    'sync_content_revision',
    'sync_live_target',
    'has_sync_speech',
    'has_sync_speech_revision',
    'capture_time_trust',
    'id',
    'created_at',
    'status',
    'discarded',
    'deleted',
    'dream_duplicate_of',
    'is_locked',
    'structured.title',
    'structured.overview',
    'user_title',
    'starred',
    'folder_user_set',
    'has_photos',
    'sync_relevance_user_kept',
    'relevance_decision',
    'home_hidden',
    'home_hidden_reason',
    'pre_pairing_quarantined',
)


class AgentTranscriptReadError(RuntimeError):
    """A stored speech blob cannot be verified; never mistake it for empty speech."""


def unavailable_is_transient(error=None):
    if error is None:
        return False
    if isinstance(error, HTTPException) and error.status_code in {402, 404}:
        return False
    if type(error) is ValueError and str(error) == 'Invalid dream read reference':
        return False
    return True


def search_hydration_unavailable(error):
    """A missing, hidden, or locked row is skipped during search hydration.

    HTTP 423 is the locked-conversation response from `read_record`. A direct
    read records that lock as transient so settlement can retry it.
    """
    if isinstance(error, HTTPException) and error.status_code == 423:
        return True
    return not unavailable_is_transient(error)


def _marked(uid, key, raw, checked, budget=None):
    ids = [item for item in conversation_markers.marker_ids(key, raw.get('id')) if item not in checked]
    return _marked_sources(uid, ids, budget, derivative=False)


def _marked_sources(uid, ids, budget, task=None, *, derivative=True):
    ids = list(ids)
    merged = set() if task is not None else None
    try:
        removed = (
            conversation_markers.deleted_ids(uid, ids, budget=budget, batch_get=True, merged=merged) if ids else set()
        )
        if derivative and withheld_sources(uid, set(ids) - removed, budget=budget):
            return True
        return bool(removed) if task is None else not task_visible(task, removed, merged)
    except conversation_markers.ConversationMarkersUnavailable as error:
        if budget is None or not error.budget_or_timeout:
            raise
        # A list with a request budget returns the rows it already has.
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline') from error


@transcript_multipart.bounded_read_attempt
def read_record(uid, ref, *, control_cache=None, diagnostics=None, require_available=False, budget=None, _checked=()):
    """One owner-scoped record. Multipart conversation speech may also read its child documents.

    With a request ``budget`` the read runs at its per-RPC timeout with no
    retry and is charged to it, so a blocked read stops the caller's sequence
    at the budget deadline instead of holding the route to its cutoff.
    """
    control_cache = {} if control_cache is None else control_cache
    # Unbudgeted callers (Review, direct reads) keep the released call shape, so
    # the seam stays compatible with their fakes; a budget is forwarded only
    # when the Dream path supplies one.
    budget_kwargs: dict[str, Any] = {'budget': budget} if budget is not None else {}
    collection, separator, key = ref.partition('/')
    if not separator or '/' in key or not key or collection not in READ_COLLECTIONS:
        raise ValueError('Invalid dream read reference')
    if collection == 'conversations':
        # One full owner-scoped document read, no photo subcollection and no
        # metadata projection. Verify the blob before the tolerant product
        # decoder can silently replace corrupt/wrong-key speech with [].
        raw = read_product_conversation(conversations.get_conversation_raw_snapshot, uid, key, **budget_kwargs)
        if not raw or not conversations.is_visible_conversation(raw):
            if require_available and conversations.is_visible_conversation(raw, include_discarded=True):
                raise AgentRecordUnavailable('Dream conversation temporarily hidden')
            return None
        if _marked(uid, key, raw, _checked, budget):
            return None
        if raw.get('is_locked'):
            raise HTTPException(423, 'Dream record locked')
        try:
            # A legacy preview can lack sync hints. Check its stored speech if present,
            # but do not synthesize a transcript for a title-only document.
            if 'transcript_segments' in raw:
                with transcript_multipart.use_document_budget(budget):
                    conversations.decode_transcript_segments_verified(
                        uid,
                        copy.deepcopy(raw.get('transcript_segments') or []),
                        bool(raw.get('transcript_segments_compressed')),
                    )
            privacy_kwargs: dict[str, Any] = {'read_budget': budget} if budget is not None else {}
            row = conversations.prepare_conversation_for_read(raw, uid, **privacy_kwargs)
            if row is None or not isinstance(row.get('transcript_segments', []), list):
                raise ValueError('agent_transcript_shape')
        except (TypeError, ValueError, zlib.error) as exc:
            if diagnostics is not None:
                counts = diagnostics.setdefault('input_content_counts', {})
                counts['transcript_decode_failed'] = counts.get('transcript_decode_failed', 0) + 1
            raise AgentTranscriptReadError('Dream transcript unavailable') from exc
        row['id'] = key
        views = search_disclosure.cards(uid, [row], budget=budget)
        if not views and require_available:
            raise AgentRecordUnavailable('Dream conversation temporarily hidden')
        return views[0] if views else None
    if collection in {'memories', 'memory_items'}:
        return _read_memory_record(uid, key, require_available=require_available, **budget_kwargs)
    if collection in {'action_items', 'candidates'}:
        if 'generation' not in control_cache:
            control_cache['generation'] = get_task_workflow_control(uid, **budget_kwargs).account_generation
    if collection == 'action_items':
        row = action_items.get_action_item(uid, key, **budget_kwargs)
        generation = control_cache['generation']
        if row and row.get('account_generation', 0) == generation and not row.get('deleted'):
            return row if not _marked_sources(uid, task_sources(row), budget, row) else None
        return None
    if collection == 'candidates':
        row = candidates.get_candidate(uid, key, **budget_kwargs)
        if row and row.account_generation == control_cache['generation'] and row.status.value == 'pending':
            candidate = row.model_dump(mode='python')
            return candidate if not _marked_sources(uid, task_sources(candidate), budget, candidate) else None
        return None
    if collection == 'people':
        row = users.get_person(uid, key, **budget_kwargs)
        return {**row, 'entity_id': 'person:' + key, 'type': 'person'} if row else None
    if collection in {'knowledge_nodes', 'workstreams'}:
        return resolve_entity(uid, key, **budget_kwargs)
    return None


def _read_memory_record(uid, key, *, require_available=False, budget=None):
    """Owner-visible memory, with explicit temporary unavailability for Review.

    Review releases by default. Only the explicit terminal exclusions return None;
    ordinary retrieval continues to omit all unavailable rows.
    Store faults stay exceptions for every caller.

    Under a request ``budget`` the canonical memory document — the one read a
    Dream-eligible owner's memory target takes — runs at the budget's per-RPC
    timeout. The same read also decides whether the pre-canonical fallback is
    admitted, so a canonical miss never re-reads the document; the fallback's
    own receipt, override and historical reads take the budget too.
    """
    budget_check = budget.check if budget is not None else None
    budget_kwargs: dict[str, Any] = {'budget': budget} if budget is not None else {}
    try:
        if budget_check is not None:
            budget_check()
        # One read serves both the item and the absence decision. The default
        # visibility filter below already rejects a non-active row, so an
        # inactive canonical item never admits the historical fallback.
        canonical = read_canonical_memory_item(uid, key, include_inactive=True, **budget_kwargs)
        if canonical:
            # This is the complete terminal allowlist for canonical memory evidence.
            if require_available and (
                canonical.status in {MemoryItemStatus.hidden, MemoryItemStatus.tombstoned}
                or canonical.source_state in {SourceState.tombstoned, SourceState.purged}
                or canonical.tier == MemoryTier.archive
                or (canonical.promotion or {}).get('user_review') is False
            ):
                return None
            sources = [key for key in memory_conversation_ids(canonical) if key]
            if _marked_sources(uid, sources, budget):
                return None
            policy = MemoryAccessPolicy.for_omi_chat(archive_capability=False)
            now = datetime.now(timezone.utc)
            if not filter_canonical_default_visible_items([canonical], policy=policy, now=now):
                if require_available:
                    raise AgentRecordUnavailable('Dream memory temporarily unavailable')
                return None
            # Projection can drop a conversation link on non-conversation evidence.
            try:
                if not visible_records(uid, [canonical], client=None, budget=budget):
                    return None
            except ConversationMarkersUnavailable as exc:
                raise HTTPException(status_code=503, detail='Memory read temporarily unavailable') from exc
        if budget_check is not None:
            budget_check()
        row = (
            memory_item_to_memorydb(canonical)
            if canonical
            else MemoryService().fetch(uid, key, canonical_absent=True, **budget_kwargs)
        )
    except HTTPException as exc:
        if require_available and exc.status_code == 402:
            raise AgentRecordUnavailable('Dream memory locked') from exc
        if not unavailable_is_transient(exc):
            return None
        raise
    if row.user_review is False:
        return None
    if row.visibility != 'private' or row.invalid_at is not None:
        if require_available:
            raise AgentRecordUnavailable('Dream memory temporarily unavailable')
        return None
    if row.is_locked:
        if require_available:
            raise AgentRecordUnavailable('Dream memory locked')
        return None
    return row.model_dump(mode='python')


def preview_record(uid, ref, *, need_speakers=False, _checked=()):
    """Bounded search hydration. Full records stay on `read_record`."""
    collection, separator, key = ref.partition('/')
    if not need_speakers and separator and key and '/' not in key and collection == 'conversations':
        raw = read_product_conversation(
            conversations.get_conversation_raw_snapshot, uid, key, field_paths=list(_CONVERSATION_PREVIEW_FIELDS)
        )
        if not raw or not conversations.is_visible_conversation(raw) or raw.get('is_locked'):
            return None
        if _marked(uid, key, raw, _checked):
            return None
        stored = raw.get('structured')
        structured = stored if isinstance(stored, dict) else {}
        title = structured.get('title') or ''
        overview = structured.get('overview') or ''
        user_title = raw.get('user_title') or ''
        raw['id'] = key
        if (
            (title or overview or user_title)
            and not (
                raw.get('v3_recording_ids')
                or raw.get('claims')
                or recording_intervals.has_sync(raw)
                or search_disclosure.media_disclosure.has_ranges(raw)
            )
            and search_disclosure.cards(uid, [raw])
        ):
            return {
                'id': key,
                'created_at': raw.get('created_at'),
                'user_title': user_title or None,
                'structured': {'title': title, 'overview': overview},
            }
    return read_record(uid, ref, _checked=_checked)


def read_entity_record(uid, entity_id):
    node = resolve_entity(uid, entity_id)
    facts, decisions, _ = _facts(uid, [node['entity_id']], {})
    return {
        **node,
        'facts': [f.model_dump(mode='python') for f in facts],
        'decisions': [f.model_dump(mode='python') for f in decisions],
    }
