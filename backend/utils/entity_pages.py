"""Bounded, owner-scoped entity projections over the existing graph and ledger.

Person identity is person:{people id}; projects use workstream ids verbatim.
Organization already fits knowledge_nodes.node_type (an unrestricted string),
so no migration is needed. Summaries are a derived dream cache only.
"""

from utils.conversations import history_gate
from utils.conversations.layer import read_product as read_product_conversation
import logging
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import uuid4

from fastapi import HTTPException
from google.cloud.firestore_v1.base_query import FieldFilter

from database import action_items, conversations, knowledge_graph, review_queries, review_store as store, users
from database import conversation_markers, transcript_multipart
from database.conversation_sources import memory_conversation_ids, visible_records
from database.firestore_read_scope import request_read_budget
from models.entity_pages import ConversationRef, EntityPage, Fact, FactSource, TaskRef
from models.memory_apply import ApplyStatus, WriterAdmissionError, WriterMode
from models.pre_pairing_quarantine import QUARANTINE_FIELD, is_pre_pairing_quarantined
from models.product_memory import LedgerWriteReason, MemorySubjectScope
from models.review import EntityRef, ReviewItem
from utils.action_item_visibility import visible_action_items
from utils.memory.canonical_memory_adapter import (
    extraction_memory_id,
    mint_direct_user_write_authority,
    write_canonical_external_memory,
)
from utils.memory.knowledge_ledger import LedgerProvenance, evidence_id_for_ledger_provenance, save_fact
from utils.memory.memory_system import ensure_canonical_apply_control_state
from utils.memory.required_promotion import required_processing_payload
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted, budgeted_document_get, budgeted_stream_list

logger = logging.getLogger(__name__)

MAX_RELATED = 30
# Each page considers at most 20 fact IDs and runs at most 20 fact source
# queries. The query cap also bounds empty-query minimum reads for entities
# with many identities and no matching facts.
MAX_FACT_LOOKUP_IDS = 20
MAX_FACT_LOOKUP_QUERIES = 20


def _id(value: str) -> str:
    if not value or '/' in value or len(value) > 128:
        raise store.ReviewNotFound('Invalid entity id')
    return value


def _checkable(kind: str, sources: list) -> bool:
    """One invalid conversation reference leaves out its own row, not the whole page."""
    if all(isinstance(key, str) and key and '/' not in key for key in sources):
        return True
    logger.warning('Entity page skipped a %s with an invalid conversation reference', kind)
    return False


@contextmanager
def _nested_reads(budget):
    # Only readers without explicit budget plumbing use the SDK read scope.
    token = request_read_budget.set(budget)
    try:
        yield
    finally:
        request_read_budget.reset(token)


@dataclass
class _Projection:
    budget: ListReadBudget | None
    nodes: dict[str, dict] = field(default_factory=dict)
    terminals: dict[str, dict | None] = field(default_factory=dict)

    optional: bool = False
    memories: dict[str, bool] = field(default_factory=dict)
    conversations: dict[str, bool] = field(default_factory=dict)

    def batch(self, uid, collection, keys):
        # An ID query charges for matches (one minimum), including on sparse
        # collections such as historical overrides. Never infer absence from a cut.
        ref = store.user(uid).collection(collection)
        snapshots = {}
        ordered = sorted(keys)
        for start in range(0, len(ordered), 30):
            chunk = ordered[start : start + 30]
            refs = [ref.document(key) for key in chunk]
            if len(refs) == 1:
                docs = [budgeted_document_get(refs[0], self.budget)]
            else:
                if self.budget and self.budget.remaining_documents < len(refs):
                    raise ListReadBudgetExhausted('documents')
                query = ref.where(filter=FieldFilter('__name__', 'in', refs)).limit(len(refs))
                docs = budgeted_stream_list(query, self.budget)
            snapshots.update((doc.id, doc) for doc in docs if doc.exists and doc.id in chunk)
        return snapshots

    def prepare(self, uid: str, rows: list[dict[str, Any]], depth: int = 1) -> None:
        # One citation per row settles most of a group. Reading every citation of
        # every row at once can spend the whole request budget before any result.
        memories: set[str] = set()
        sources: set[str] = set()
        for row in rows:
            ids = _source_ids(row, 'memory_ids')
            conversation_ids = _source_ids(row, 'conversation_ids')
            if max(len(ids), len(conversation_ids)) <= MAX_CITATIONS:
                memories.update(ids[:depth])
                sources.update(conversation_ids[:depth])
        memories.difference_update(self.memories)
        if memories:
            live = knowledge_graph.live_memory_ids(memories, lambda name, ids: self.batch(uid, name, ids))
            self.memories.update((key, key in live) for key in memories)
        sources.difference_update(self.conversations)
        if sources:
            visible = {}
            for key, doc in self.batch(uid, 'conversations', sources).items():
                conversation = doc.to_dict()
                if conversations.is_visible_conversation(conversation) and not conversation.get('is_locked'):
                    visible[key] = conversation_markers.marker_ids(key, conversation.get('id'))
            deleted = self.batch(uid, 'deleted_conversations', {k for ids in visible.values() for k in ids})
            for key in sources:
                self.conversations[key] = key in visible and not any(k in deleted for k in visible[key])

    def supported(self, uid: str, row: dict[str, Any]) -> bool:
        memories = _source_ids(row, 'memory_ids')
        sources = _source_ids(row, 'conversation_ids')
        if (not memories and not sources) or max(len(memories), len(sources)) > MAX_CITATIONS:
            return True
        for depth in (1, MAX_CITATIONS):
            try:
                self.prepare(uid, [row], depth)
            except ListReadBudgetExhausted as exc:
                # A batch may not fit even though smaller sibling reads still can.
                if (
                    not self.optional
                    or exc.reason != 'documents'
                    or not self.budget
                    or not self.budget.remaining_documents
                ):
                    raise
                self.budget.mark_partial()
                return False
            if any(self.memories.get(key) for key in memories) or any(self.conversations.get(key) for key in sources):
                return True
        return False

    def node(self, uid, key):
        if self.budget is None or key not in self.nodes:
            kwargs: dict[str, Any] = {'budget': self.budget} if self.budget is not None else {}
            self.nodes[key] = knowledge_graph.get_knowledge_node(uid, key, **kwargs) or {}
        return self.nodes[key]


def resolve_entity(
    uid: str, entity_id: str, *, budget: Optional[ListReadBudget] = None, projection: _Projection | None = None
) -> dict:
    reads = projection or _Projection(budget)
    entity_id = _id(entity_id)
    node = reads.node(uid, entity_id)
    seen = set()
    while node.get('redirect_entity_id'):
        if entity_id in seen or len(seen) >= 8:
            raise store.ReviewStale('Entity redirect cycle')
        seen.add(entity_id)
        entity_id = _id(node['redirect_entity_id'])
        node = reads.node(uid, entity_id)
    # Cache terminal documents, never shortcut the hop check for a shared suffix.
    if entity_id not in reads.terminals:
        try:
            reads.terminals[entity_id] = _terminal(uid, entity_id, node, reads)
        except store.ReviewNotFound:
            reads.terminals[entity_id] = None
            raise
    result = reads.terminals[entity_id]
    if result is None:
        raise store.ReviewNotFound('Entity not found')
    return result


MAX_CITATIONS = 100


def _source_ids(row: dict[str, Any], name: str) -> list[str]:
    ids: dict[str, None] = {}
    for key in row.get(name) or []:
        if knowledge_graph.valid_citation_id(key):
            ids[key] = None
            if len(ids) > MAX_CITATIONS:
                break
    return list(ids)


def _terminal(uid, entity_id, node, reads):
    budget = reads.budget
    budget_kwargs: dict[str, Any] = {'budget': budget} if budget is not None else {}
    if entity_id.startswith('person:'):
        person = users.get_person(uid, entity_id.removeprefix('person:'), **budget_kwargs)
        if not person:
            raise store.ReviewNotFound('Person not found')
        return dict(
            node,
            entity_id=entity_id,
            type='person',
            name=person['name'],
            subtitle=person.get('subtitle') or person.get('role'),
            organization_id=person.get('organization_id') or node.get('organization_id'),
        )
    workstream = budgeted_document_get(store.user(uid).collection('workstreams').document(entity_id), budget).to_dict()
    if workstream and workstream.get('status') not in {'deleted', 'cancelled'}:
        from database.task_intelligence_control import get_task_workflow_control

        if (
            workstream.get('account_generation', 0)
            != get_task_workflow_control(uid, **budget_kwargs).account_generation
        ):
            raise store.ReviewNotFound('Project generation changed')
        return dict(
            node,
            entity_id=entity_id,
            type='project',
            name=workstream['title'],
            subtitle=workstream.get('objective'),
            organization_id=node.get('organization_id'),
        )
    if node.get('node_type') == 'organization' and reads.supported(uid, node):
        return dict(node, entity_id=entity_id, type='organization', name=node.get('label', entity_id))
    raise store.ReviewNotFound('Entity not found')


def entity_ref(uid: str, entity_id: str, projection: _Projection) -> EntityRef:
    node = resolve_entity(uid, entity_id, projection=projection)
    return EntityRef(entity_id=node['entity_id'], type=node['type'], name=node['name'])


def project_refs(uid: str) -> list[EntityRef]:
    from database.task_intelligence_control import get_task_workflow_control

    generation = get_task_workflow_control(uid).account_generation
    result = []
    for row in store.user(uid).collection('workstreams').order_by('__name__').limit(500).stream():
        data = row.to_dict()
        if data.get('account_generation', 0) == generation and data.get('status') not in {'deleted', 'cancelled'}:
            result.append(EntityRef(entity_id=row.id, type='project', name=data['title']))
    return result


def _facts(
    uid: str,
    entity_ids: list[str],
    conversation_cache: dict[str, dict],
    withheld: AbstractSet[str] = frozenset(),
    history: history_gate.HistoryGate | None = None,
) -> tuple[list[Fact], list[Fact], set[str]]:
    ids = set()
    remaining = MAX_FACT_LOOKUP_IDS
    queries_remaining = MAX_FACT_LOOKUP_QUERIES
    for entity_id in entity_ids:
        if remaining <= 0 or queries_remaining <= 0:
            break
        for spec, date in [
            (review_queries.ENTITY_FACTS, 'created_at'),
            (review_queries.CANONICAL_FACTS, 'captured_at'),
        ]:
            if remaining <= 0 or queries_remaining <= 0:
                break
            query = spec.build(
                store.user(uid).collection(spec.collection_group),
                {'entity_id': entity_id},
                field_filter_factory=FieldFilter,
            )
            rows = list(query.order_by(date, direction='DESCENDING').limit(min(MAX_RELATED, remaining)).stream())
            ids.update(s.id for s in rows)
            remaining -= len(rows)
            queries_remaining -= 1
    bounded_ids = sorted(ids)[:MAX_FACT_LOOKUP_IDS]
    from models.product_memory import MemoryAccessPolicy
    from utils.memory.canonical_visibility_filter import filter_canonical_default_visible_items
    from utils.memory.product_memory_read_service import fetch_authoritative_product_memory_items_by_ids
    from utils.memory.canonical_memory_adapter import memory_item_to_memorydb
    from utils.memory.memory_service import MemoryService

    canonical = fetch_authoritative_product_memory_items_by_ids(uid, bounded_ids, db_client=store.client())
    visible = {
        item.memory_id: item
        for item in filter_canonical_default_visible_items(
            canonical, policy=MemoryAccessPolicy.for_omi_chat(archive_capability=False), now=datetime.now(timezone.utc)
        )
    }
    canonical_ids = {item.memory_id for item in canonical}
    service = MemoryService(db_client=store.client())
    rows = {memory_id: memory_item_to_memorydb(item) for memory_id, item in visible.items()}
    for memory_id in bounded_ids:
        if memory_id in canonical_ids:
            continue
        try:
            rows[memory_id] = service.fetch(uid, memory_id)
        except HTTPException as exc:
            if exc.status_code not in {402, 404}:
                raise
        except conversation_markers.InvalidConversationReference:
            logger.warning('Entity page skipped a fact with an invalid conversation reference')
    # A fact stays only while every conversation it came from still exists.
    linked = {}
    for memory_id, row in rows.items():
        sources = [key for key in memory_conversation_ids(row) if key]
        if _checkable('fact', sources) and withheld.isdisjoint(sources):
            linked[memory_id] = row
    kept = {id(row) for row in visible_records(uid, list(linked.values()), client=store.client())}
    rows = {memory_id: row for memory_id, row in linked.items() if id(row) in kept}
    conversation_ids = {row.conversation_id for row in rows.values() if isinstance(row.conversation_id, str)}
    missing_conversations = sorted(conversation_ids - conversation_cache.keys())[:MAX_FACT_LOOKUP_IDS]
    if missing_conversations:
        for conversation in conversations.get_mcp_conversations_by_id(
            uid, missing_conversations, include_transcript=False, firestore_client=store.client()
        ):
            conversation_cache[conversation['id']] = conversation

    facts, decisions, visible_conversation_ids = [], [], set()
    for memory_id in bounded_ids:
        row = rows.get(memory_id)
        if row is None:
            continue
        if row.user_review is False or row.is_locked:
            continue
        if row.subject_entity_id not in entity_ids:
            continue
        data = row.model_dump(mode='python')
        source_id = data.get('conversation_id')
        evidence = data.get('evidence') or []
        if source_id:
            conversation = conversation_cache.get(source_id)
            if not conversation or not conversations.is_visible_conversation(conversation):
                continue
            visible_conversation_ids.add(source_id)
            source = FactSource(
                kind='conversation',
                label=_title(history.row(conversation) if history else conversation),
                conversation_id=source_id,
                at=conversation.get('started_at') or row.created_at,
            )
        else:
            source_type = evidence[0].get('source_type', '') if evidence and isinstance(evidence[0], dict) else ''
            kind = (
                'user'
                if row.manually_added or source_type.startswith('explicit_user')
                else 'screen' if 'screen' in source_type else 'chat'
            )
            source = FactSource(
                kind=kind, label={'user': 'You', 'screen': 'Screen', 'chat': 'Chat'}[kind], at=row.created_at
            )
        fact = Fact(fact_id=memory_id, text=row.content, source=source)
        facts.append(fact)
        if data.get('predicate') == 'decision' or data.get('category') == 'decision':
            decisions.append(fact)
    return facts[:MAX_RELATED], decisions[:MAX_RELATED], visible_conversation_ids


def _title(conversation: dict) -> str:
    return conversation.get('user_title') or (conversation.get('structured') or {}).get('title') or ''


@transcript_multipart.bounded_read_attempt
def _entity_page_conversation_page(uid: str) -> tuple[dict[str, dict], set[str]]:
    """Read a bounded page with speech for speaker links and without photos.

    Also return the ids the page withholds, so no later lookup adds them again.
    """
    fields = [
        'id',
        'recording',
        'created_at',
        'started_at',
        'finished_at',
        'status',
        'discarded',
        'deleted',
        QUARANTINE_FIELD,
        'home_hidden_reason',
        'relevance_decision',
        'sync_relevance_user_kept',
        'has_photos',
        'user_title',
        'starred',
        'folder_user_set',
        'data_protection_level',
        'structured.title',
        'entity_ids',
        'workstream_id',
        'transcript_segments',
        'transcript_segments_compressed',
    ]
    query = store.user(uid).collection('conversations').where(filter=FieldFilter('discarded', '==', False))
    query = query.order_by('created_at', direction='DESCENDING').select(fields).limit(100)
    result, ids, withheld = {}, {}, set()
    for snapshot in query.stream():
        conversation = conversations.document_data_with_revision(snapshot)
        if conversation is None:
            continue
        stored = conversation.get('id') or snapshot.id
        if not _checkable('conversation', [stored]):
            withheld.add(snapshot.id)
            continue
        ids[snapshot.id] = {snapshot.id, stored}
        conversation['id'] = snapshot.id
        conversation = conversations.prepare_conversation_for_read(conversation, uid)
        if conversations.is_visible_conversation(conversation):
            result[snapshot.id] = conversation
    removed = conversation_markers.deleted_ids(uid, [key for cid in result for key in ids[cid]], client=store.client())
    kept = {cid: conversation for cid, conversation in result.items() if removed.isdisjoint(ids[cid])}
    for cid in result.keys() - kept.keys():
        withheld |= ids[cid]
    # A stored id can also be the document id of another conversation that still exists.
    return kept, withheld - kept.keys()


def _entity_ids_for_conversation(conversation: dict) -> list[str]:
    ids = list(conversation.get('entity_ids') or [])
    for segment in conversation.get('transcript_segments') or []:
        if segment.get('person_id'):
            ids.append(f"person:{segment['person_id']}")
    if conversation.get('workstream_id'):
        ids.append(conversation['workstream_id'])
    return list(dict.fromkeys(ids))


def _citation_ids(uid, cid, reads):
    from database import memories

    budget = reads.budget
    memory_ids = set()
    if cid:
        limit = min(101, max(1, budget.remaining_documents // 4))
        rows = memories.get_memory_ids_for_conversation(uid, cid, budget=budget, limit=limit)
        if len(rows) == limit:
            budget.mark_partial()
        memory_ids.update(rows)
    # Leave a quarter of the remaining reads for resolving the selected nodes.
    limit = min(knowledge_graph.MAX_KNOWLEDGE_GRAPH_NODES + 1, max(1, budget.remaining_documents * 3 // 4))
    nodes = knowledge_graph.get_knowledge_nodes(uid, budget=budget, limit=limit, node_cache=reads.nodes)
    if len(nodes) == limit:
        budget.mark_partial()
    for node in nodes[: knowledge_graph.MAX_KNOWLEDGE_GRAPH_NODES]:
        if cid in node.get('conversation_ids', []) or memory_ids.intersection(node.get('memory_ids', [])):
            yield node['id']


def conversation_entities(uid: str, conversation_id: str, *, budget: ListReadBudget) -> list[EntityRef]:
    raw = conversations.get_conversation_raw_snapshot(uid, _id(conversation_id), budget=budget)
    ids = [conversation_id]
    if raw:
        ids.append(raw.get('id') or conversation_id)
        raw['id'] = conversation_id
    with _nested_reads(budget):
        conversation = read_product_conversation(conversations.prepare_conversation_for_read, raw, uid)
        if (
            not conversation
            or not conversations.is_visible_conversation(conversation)
            or conversation_markers.deleted_ids(uid, ids, client=store.client())
        ):
            raise store.ReviewNotFound('Conversation not found')
    history_gate.require_readable(uid, conversation)
    reads = _Projection(budget, optional=True)
    refs = {}
    seen = set()

    def order(ref):
        return (ref.type == 'person', ref.name.casefold(), ref.entity_id)

    # Rank within each source, fill from explicit associations first, then
    # restore the released presentation order across the selected chips.
    for candidates in (
        _entity_ids_for_conversation(conversation),
        _citation_ids(uid, conversation_id, reads),
    ):
        group = {}
        try:
            candidates = list(candidates)
            keys = {
                key
                for key in candidates[:100]
                if isinstance(key, str)
                and key not in reads.nodes
                and len(key) <= 128
                and knowledge_graph.valid_citation_id(key)
            }
            if len(keys) > 1:
                nodes = reads.batch(uid, 'knowledge_nodes', keys)
                reads.nodes.update((key, nodes[key].to_dict() if key in nodes else {}) for key in keys)
            reads.prepare(
                uid,
                [
                    reads.nodes[key]
                    for key in candidates[:100]
                    if reads.nodes.get(key, {}).get('node_type') == 'organization'
                ],
            )
            for entity_id in candidates:
                if entity_id in seen:
                    continue
                if len(seen) >= 100:
                    budget.mark_partial()
                    break
                seen.add(entity_id)
                try:
                    ref = entity_ref(uid, entity_id, reads)
                except store.ReviewNotFound:
                    continue
                if ref.entity_id not in refs:
                    group[ref.entity_id] = ref
        except ListReadBudgetExhausted as exc:
            budget.mark_exhausted(exc.reason)
        refs.update((ref.entity_id, ref) for ref in sorted(group.values(), key=order))
        if len(refs) >= 4 or budget.exhaustion_reason or len(seen) >= 100:
            if len(seen) >= 100 and len(refs) < 4:
                budget.mark_partial()
            break
    return sorted(list(refs.values())[:4], key=order)


def _pending_identity_question(uid: str, identities: list[str]) -> ReviewItem | None:
    from utils.review import dream_visible

    if not store.remaining_today(uid):
        return None
    show_dream = None
    for proposal in store.list_proposals(uid):
        if proposal['item']['kind'] != 'same_person':
            continue
        item = ReviewItem.model_validate(proposal['item'])
        if not item.same_person or not {item.same_person.left.entity_id, item.same_person.right.entity_id}.intersection(
            identities
        ):
            continue
        if store.proposal_record_is_dream_origin(uid, proposal):
            if show_dream is None:
                show_dream = dream_visible(uid)
            if not show_dream:
                continue
        if store.offer_item(uid, item, proposal.get('source', {}), proposal['evidence_version']):
            return item
    return None


def get_entity_page(uid: str, entity_id: str, *, budget: ListReadBudget | None = None) -> EntityPage:
    reads = _Projection(budget)
    node = resolve_entity(uid, entity_id, projection=reads)
    reads.optional = True
    entity_id = node['entity_id']
    identities = [entity_id, *node.get('merged_entity_ids', [])][:10]
    related = {}
    organization = None
    cache = {}
    facts, decisions, open_tasks, recent = [], [], [], []
    pending = None
    try:
        if node['type'] != 'organization' and node.get('organization_id'):
            try:
                organization = entity_ref(uid, node['organization_id'], reads)
            except store.ReviewNotFound:
                pass
        with _nested_reads(budget):
            cache = (
                store.decode_doc(uid, store.user(uid).collection('entity_pages').document(entity_id).get().to_dict())
                or {}
            )
            conversation_cache, withheld = _entity_page_conversation_page(uid)
            history = history_gate.HistoryGate(uid)
            facts, decisions, conversation_ids = _facts(uid, identities, conversation_cache, withheld, history)
            conversation_ids.update(
                key for key in node.get('conversation_ids', [])[:MAX_RELATED] if _checkable('link', [key])
            )
            if node['type'] == 'project':
                query = review_queries.PROJECT_TASKS.build(
                    store.user(uid).collection('action_items'),
                    {'entity_id': entity_id},
                    field_filter_factory=FieldFilter,
                )
                from database.task_intelligence_control import get_task_workflow_control

                tasks = []
                generation = get_task_workflow_control(uid).account_generation
                for snapshot in query.order_by('created_at', direction='DESCENDING').limit(100).stream():
                    task_data = snapshot.to_dict()
                    task = (
                        action_items.prepare_action_item_for_read(task_data | {'id': snapshot.id})
                        if task_data
                        else None
                    )
                    if (
                        not task
                        or is_pre_pairing_quarantined(task)
                        or task.get('status', 'active') != 'active'
                        or task.get('account_generation', 0) != generation
                    ):
                        continue
                    source = task['conversation_id'] = task.get('conversation_id') or None
                    if source is None or (_checkable('task', [source]) and source not in withheld):
                        tasks.append(task)
                try:
                    tasks = visible_action_items(uid, tasks)
                except HTTPException as exc:
                    # Keep the reason, so an ended read budget gives a partial page.
                    cause = exc.__cause__
                    if isinstance(cause, conversation_markers.ConversationMarkersUnavailable):
                        raise cause
                    raise
                open_tasks = [
                    TaskRef(
                        task_id=task['id'],
                        description=task['description'],
                        owner_label=task.get('owner_label') or task.get('owner'),
                        due_at=task.get('due_at'),
                        waiting_on=task.get('waiting_on'),
                    )
                    for task in tasks
                ]
                conversation_ids.update(task['conversation_id'] for task in tasks if task.get('conversation_id'))
            # Existing speaker-tagged conversations need no graph node backfill.
            for conversation in conversation_cache.values():
                if set(_entity_ids_for_conversation(conversation)).intersection(identities):
                    conversation_ids.add(conversation['id'])
            conversation_ids -= withheld
            missing_conversations = sorted(conversation_ids - conversation_cache.keys())[:100]
            if missing_conversations:
                for conversation in conversations.get_mcp_conversations_by_id(
                    uid, missing_conversations, include_transcript=False, firestore_client=store.client()
                ):
                    conversation_cache[conversation['id']] = conversation
            recent = []
            for cid in sorted(conversation_ids)[:100]:
                conversation = conversation_cache.get(cid)
                if not conversation or not conversations.is_visible_conversation(conversation):
                    continue
                if history.hides(conversation):
                    continue
                start = conversation.get('started_at') or conversation.get('created_at')
                end = conversation.get('finished_at') or start
                if start:
                    recent.append(
                        ConversationRef(
                            conversation_id=cid,
                            title=_title(conversation),
                            started_at=start,
                            duration_seconds=max(0, int((end - start).total_seconds())),
                        )
                    )
            pending = _pending_identity_question(uid, identities)
        limit = knowledge_graph.MAX_KNOWLEDGE_GRAPH_EDGES + 1
        if budget:
            limit = min(limit, max(1, budget.remaining_documents * 3 // 4))
        edges = knowledge_graph.get_knowledge_edges(uid, budget=budget, limit=limit)
        if budget and len(edges) == limit:
            budget.mark_partial()
        candidates = []
        for edge in edges[: knowledge_graph.MAX_KNOWLEDGE_GRAPH_EDGES]:
            if edge.get('source_id') in identities:
                other = edge.get('target_id')
            elif edge.get('target_id') in identities:
                other = edge.get('source_id')
            else:
                continue
            if not isinstance(other, str) or other in identities or other in related:
                continue
            candidates.append((other, edge))
        people = 0
        for start in range(0, len(candidates), MAX_RELATED):
            group = [
                (key, edge)
                for key, edge in candidates[start : start + MAX_RELATED]
                if people < MAX_RELATED or not key.startswith('person:')
            ]
            keys = {
                key
                for key, edge in group
                if edge.get('memory_ids')
                and key not in reads.nodes
                and len(key) <= 128
                and knowledge_graph.valid_citation_id(key)
            }
            if len(keys) > 1:
                nodes = reads.batch(uid, 'knowledge_nodes', keys)
                reads.nodes.update((key, nodes[key].to_dict() if key in nodes else {}) for key in keys)
            reads.prepare(
                uid,
                [edge for _, edge in group]
                + [reads.nodes[key] for key in keys if reads.nodes.get(key, {}).get('node_type') == 'organization'],
            )
            for other, edge in group:
                if other in related or not reads.supported(uid, edge):
                    continue
                try:
                    ref = entity_ref(uid, other, reads)
                except store.ReviewNotFound:
                    continue
                if ref.entity_id not in identities and ref.entity_id not in related:
                    related[ref.entity_id] = ref
                    people += int(ref.type == 'person')
    except ListReadBudgetExhausted as exc:
        if budget is None:
            raise
        budget.mark_exhausted(exc.reason)
    except conversation_markers.ConversationMarkersUnavailable as exc:
        if budget is None or not isinstance(exc.__cause__, ListReadBudgetExhausted):
            raise
        budget.mark_exhausted(exc.__cause__.reason)
    if organization is None and node['type'] != 'organization':
        organization = next((r for r in related.values() if r.type == 'organization'), None)
    return EntityPage(
        entity_id=entity_id,
        type=node['type'],
        name=node['name'],
        subtitle=node.get('subtitle'),
        organization=organization,
        summary=cache.get('summary'),
        summary_updated_at=cache.get('updated_at'),
        people=[r for r in related.values() if r.type == 'person'][:MAX_RELATED],
        projects=[r for r in related.values() if r.type == 'project'][:MAX_RELATED],
        facts=facts,
        decisions=decisions if node['type'] == 'project' else [],
        open_tasks=open_tasks[:MAX_RELATED],
        recent_conversations=sorted(recent, key=lambda c: c.started_at, reverse=True)[:10],
        pending_question=pending,
    )


def write_entity_summary(uid: str, entity_id: str, summary: str, *, updated_at: datetime | None = None) -> None:
    """Dream writer: the cache never replaces authoritative facts."""
    store.require_enabled(uid)
    entity_id = resolve_entity(uid, entity_id)['entity_id']
    if len(summary) > 16000:
        raise ValueError('Entity summary is too long')
    store.user(uid).collection('entity_pages').document(entity_id).set(
        store.encode_doc(uid, {'summary': summary, 'updated_at': updated_at or datetime.now(timezone.utc)}), merge=True
    )


def save_user_fact(
    uid: str, entity_id: str, text: str, *, action_id: str | None = None, predicate: str | None = None
) -> str:
    """Append a private user assertion through the owner's admitted canonical writer."""
    client = store.client()
    mode = ensure_canonical_apply_control_state(uid, db_client=client).writer_mode
    provenance = LedgerProvenance(
        source_id=entity_id, source_type='explicit_user_statement', action_id=action_id or uuid4().hex
    )
    if mode == WriterMode.compatibility:
        # An initial append has no superseded row. Apply classifies it by schema
        # even with direct-user authority, so keep this payload free of ledger fields.
        payload = required_processing_payload(
            {
                'id': extraction_memory_id(
                    uid=uid, source_id=provenance.action_id, content=text, subject_entity_id=entity_id
                ),
                'content': text,
                'manually_added': True,
                'visibility': 'private',
                'subject_scope': MemorySubjectScope.third_party.value,
                'subject_entity_id': entity_id,
                'predicate': predicate,
                'evidence': [
                    {
                        'evidence_id': evidence_id_for_ledger_provenance(uid, provenance),
                        'source_id': provenance.source_id,
                        'source_type': provenance.source_type,
                    }
                ],
            },
            source_surface='entity_correction',
        )
        return write_canonical_external_memory(uid, payload, db_client=client)
    if mode != WriterMode.ledger:
        raise WriterAdmissionError('No entity fact writer is admitted')
    return save_fact(
        uid,
        text,
        provenance=provenance,
        write_reason=LedgerWriteReason.direct_user_statement,
        subject_entity_id=entity_id,
        subject_scope=MemorySubjectScope.third_party,
        predicate=predicate,
        user_asserted=True,
        db_client=client,
        _direct_user_authority=mint_direct_user_write_authority(),
    )


def correct_entity(uid: str, entity_id: str, text: str) -> None:
    node = resolve_entity(uid, entity_id)
    try:
        save_user_fact(uid, node['entity_id'], text)
    except RuntimeError as exc:
        # A mode change after planning is returned by apply as invalid_patch.
        # The adapter only preserves its admission reason in the exception text.
        if str(exc).startswith(f'canonical write failed: {ApplyStatus.invalid_patch} (') and (
            ' writer is not admitted while writer mode is ' in str(exc)
        ):
            raise WriterAdmissionError('Entity fact writer admission changed') from exc
        raise
