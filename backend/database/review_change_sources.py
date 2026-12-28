"""Which review changes show words of a recording that carries the pre-pairing mark.

Mirrors changeConversations, changeTasks and shownMemories in backend-go/internal/adapters/reviewstore/changes.go.
"""

from __future__ import annotations

from google.api_core.exceptions import GoogleAPICallError, RetryError

from database import conversation_markers, conversations
from database.read_boundary import parse_payload_strict
from models.review import ReviewChange
from utils.action_item_visibility import task_sources, task_visible
from database.conversation_sources import memory_conversation_ids
from typing import Any, Iterable, Mapping, Sequence

from database import review_store as store
from models.pre_pairing_quarantine import (
    PAIRING_READ_FIELDS,
    WITHHELD_FIELDS,
    is_pre_pairing_quarantined,
    is_withheld,
)


def _object(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _objects(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, (list, tuple)) else []


def _named(row: Mapping[str, Any], ref_type: str, collection: str) -> list[str]:
    refs = [ref.get('id') for ref in _objects(_object(row.get('change')).get('refs')) if ref.get('type') == ref_type]
    edits = [edit.get('document_id') for edit in _objects(row.get('edits')) if edit.get('collection') == collection]
    return [name for name in refs + edits if isinstance(name, str)]


def _conversations(row: Mapping[str, Any]) -> set[str]:
    """The conversations a change names. It quotes them, so one marked conversation hides the change."""
    cleanup = _object(_object(row.get('memory_hygiene')).get('edit')).get('evidence')
    cited = [str(ref).split('#', 1)[0] for ref in (cleanup if isinstance(cleanup, (list, tuple)) else ())]
    return {
        *_named(row, 'conversation', 'conversations'),
        str(_object(row.get('transcript_overlay')).get('conversation_id') or ''),
        *(ref.removeprefix('conversations/') for ref in cited if ref.startswith('conversations/')),
    }


def _memories(row: Mapping[str, Any]) -> list[set[str]]:
    """The conversations behind each memory whose words a change shows."""
    before = row.get('before')
    shown = _objects(before) if isinstance(before, (list, tuple)) else [_object(before)]
    shown += [_object(memory) for memory in _object(_object(row.get('memory_hygiene')).get('before')).values()]
    return [
        {
            str(source)
            for evidence in _objects(memory.get('evidence'))
            if (
                source := evidence.get('conversation_id')
                or (evidence.get('source_id') if evidence.get('source_type') == 'conversation' else None)
            )
        }
        for memory in shown
    ]


def _memory_ids(row: Mapping[str, Any]) -> set[str]:
    """The stored memories a change reads or writes, before it and after it."""
    cleanup, before, active = _object(row.get('memory_hygiene')), row.get('before'), row.get('active_memory_ids')
    earlier = _objects(before) if isinstance(before, (list, tuple)) else [_object(before)]
    ids = [row.get('active_memory_id'), *(memory.get('memory_id') for memory in earlier)]
    ids += [*(active if isinstance(active, (list, tuple)) else ())]
    ids += [*_object(cleanup.get('before')), *_object(cleanup.get('after'))]
    return {name for name in ids if isinstance(name, str)}


def _stored(uid: str, collection: str, ids: Iterable[str], fields: Sequence[str], transaction=None) -> dict[str, dict]:
    names = sorted({name for name in ids if name and '/' not in name})
    refs = [store.user(uid).collection(collection).document(name) for name in names]
    return {
        snapshot.id: snapshot.to_dict() or {}
        for start in range(0, len(refs), 100)
        for snapshot in store.client().get_all(
            refs[start : start + 100],
            field_paths=fields,
            **({"transaction": transaction} if transaction is not None else {}),
        )
        if snapshot.exists
    }


def require_visible_change(uid, row, transaction):
    if not without_marked(uid, [row], transaction=transaction):
        raise store.ReviewConflict('Edit target no longer available')


def check_change_for_response(uid, row, budget):
    try:
        if not without_marked(uid, [row], budget=budget, strict=True):
            raise store.ReviewConflict('Edit target no longer available')
    except (GoogleAPICallError, RetryError, TimeoutError) as error:
        raise conversation_markers.ConversationMarkersUnavailable('Change check unavailable') from error


def memory_change_result(uid, data, result, budget, document_path):
    try:
        check_change_for_response(uid, data, budget)
    except conversation_markers.ConversationMarkersUnavailable:
        return change_receipt(result)
    return parse_payload_strict(ReviewChange, result, document_path=document_path)


def change_receipt(change):
    """Acknowledge a committed operation without including any optional journal content."""
    return ReviewChange(
        change_id=change['change_id'],
        kind=change['kind'],
        title='',
        created_at=change['created_at'],
        undone=change['undone'],
    )


def without_marked(
    uid: str, rows: list[dict[str, Any]], *, transaction=None, budget=None, strict=False
) -> list[dict[str, Any]]:
    """The changes that show nothing of a marked recording: not its text, nor a task or a memory made from it."""
    marks = list(PAIRING_READ_FIELDS)
    named = [(_conversations(row), _named(row, 'task', 'action_items'), _memories(row)) for row in rows]
    memory_ids = [_memory_ids(row) for row in rows]
    stored = _stored(
        uid,
        'memory_items',
        {i for ids in memory_ids for i in ids},
        [*WITHHELD_FIELDS, 'evidence', 'source_conversation_id', 'provenance'],
        transaction,
    )
    for (_, _, groups), ids in zip(named, memory_ids):
        groups.extend({key for key in memory_conversation_ids(stored[name]) if key} for name in ids if name in stored)
    withheld = {name for name, memory in stored.items() if is_withheld(memory)}
    tasks = _stored(
        uid,
        'action_items',
        (i for _, ids, _ in named for i in ids),
        [*marks, 'conversation_id', 'provenance'],
        transaction,
    )
    sources = {i for ids, _, memories in named for group in (ids, *memories) for i in group}
    sources |= {key for task in tasks.values() for key in task_sources(task) if key}
    sources.discard('')
    parents = _stored(uid, 'conversations', sources, [*marks, 'id', 'v3_list_review'], transaction)
    marked = {name for name, row in parents.items() if is_pre_pairing_quarantined(row)}
    keys = {key: conversation_markers.marker_ids(key, parents.get(key, {}).get('id')) for key in sources}

    quarantined = marked.copy()
    merged = set()
    if transaction is not None:
        marked.update(
            key
            for key in sources
            if conversation_markers.deleted_in(
                transaction, store.user(uid), key, parents.get(key, {}).get('id'), merged=merged
            )
        )
    elif sources:
        removed = conversation_markers.deleted_ids(
            uid,
            (value for group in keys.values() for value in group),
            client=store.client(),
            compact=True,
            merged=merged,
        )
        marked.update(key for key, group in keys.items() if not removed.isdisjoint(group))
        flagged = [key for key, row in parents.items() if row.get('v3_list_review') and key not in marked]
        if flagged:
            marked.update(set(flagged) - conversations.reviewed_card_ids(uid, flagged, budget, strict=strict))
        deleted = removed - merged
        merged = {key for key, group in keys.items() if not merged.isdisjoint(group) and deleted.isdisjoint(group)}

    def shown(conversations: set[str], task_ids: list[str], memories: list[set[str]]) -> bool:
        behind = [tasks[i] for i in task_ids if i in tasks]
        return not (
            conversations & marked
            or any(
                is_pre_pairing_quarantined(task)
                or not quarantined.isdisjoint(task_sources(task))
                or not task_visible(task, marked, merged)
                for task in behind
            )
            or any(memory and memory <= marked for memory in memories)
        )

    return [row for row, names, ids in zip(rows, named, memory_ids) if not ids & withheld and shown(*names)]
