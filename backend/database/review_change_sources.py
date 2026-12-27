"""The recordings behind review changes and questions: marked before pairing, or deleted.

``without_marked`` mirrors changeConversations, changeTasks and shownMemories in backend-go/internal/adapters/reviewstore/changes.go.
"""

from __future__ import annotations

from typing import Any, Iterable, Iterator, Mapping, Sequence

from database import review_store as store
from models.agent_refs import base_ref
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


def _stored(uid: str, collection: str, ids: Iterable[str], fields: Sequence[str]) -> dict[str, dict]:
    names = sorted({name for name in ids if name and '/' not in name})
    refs = [store.user(uid).collection(collection).document(name) for name in names]
    return {
        snapshot.id: snapshot.to_dict() or {}
        for start in range(0, len(refs), 100)
        for snapshot in store.client().get_all(refs[start : start + 100], field_paths=fields)
        if snapshot.exists
    }


def _cited(value: Any) -> Iterator[str]:
    """The conversations that a question or an edit names, as a ref, by an id field or by type and id."""
    if isinstance(value, str) and value.startswith('conversations/'):
        yield base_ref(value).removeprefix('conversations/')
    elif isinstance(value, Mapping):
        yield value.get('conversation_id') or ''
        if 'conversation' in (value.get('type'), value.get('kind'), value.get('source_type')):
            yield value.get('id') or value.get('source_id') or ''
        for pair in value.items():
            for part in pair:
                yield from _cited(part)
    elif isinstance(value, (list, tuple)):
        for part in value:
            yield from _cited(part)


def _asked_about(item: Any, source: Mapping[str, Any]) -> set[str]:
    """The conversations whose words a question can show.

    A stored record counts by its own name only. Its fields also name conversations that are rightly gone: those
    merged into this one, or one of several that a memory came from. So do the ids of a task candidate's evidence.
    """
    stored = {'records', 'fences', 'auxiliary', 'evidence_refs'}
    named = {key: value for key, value in source.items() if key not in stored}
    cited = _cited([item.model_dump(mode='python'), named, list(source.get('records') or {})])
    return {cid for cid in cited if cid and '/' not in cid}


def sources_deleted(uid: str, tx, item: Any, source: Mapping[str, Any] | None) -> bool:
    """Whether a conversation behind this question is deleted, or accepted for deletion.

    Deleting a conversation erases its questions once, so none may be stored or offered after that.
    """
    owner = store.user(uid)
    ids = sorted(_asked_about(item, source or {}))
    cards = [owner.collection('conversations').document(cid) for cid in ids]
    tombstones = [owner.collection('deleted_conversations').document(cid) for cid in ids]
    if not ids:
        return False
    found = store.client().get_all(cards + tombstones, field_paths=['deleted'], transaction=tx)
    here = {row.reference.path: row.to_dict() or {} for row in found if row.exists}
    return any(ref.path in here for ref in tombstones) or any(
        here.get(ref.path, {'deleted': True}).get('deleted') for ref in cards
    )


def without_marked(uid: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The changes that show nothing of a marked recording: not its text, nor a task or a memory made from it."""
    marks = list(PAIRING_READ_FIELDS)
    named = [(_conversations(row), _named(row, 'task', 'action_items'), _memories(row)) for row in rows]
    memory_ids = [_memory_ids(row) for row in rows]
    stored = _stored(uid, 'memory_items', {i for ids in memory_ids for i in ids}, [*WITHHELD_FIELDS])
    withheld = {name for name, memory in stored.items() if is_withheld(memory)}
    tasks = _stored(uid, 'action_items', (i for _, ids, _ in named for i in ids), [*marks, 'conversation_id'])
    sources = {i for ids, _, memories in named for group in (ids, *memories) for i in group}
    sources |= {str(task.get('conversation_id') or '') for task in tasks.values()}
    marked = {
        name for name, row in _stored(uid, 'conversations', sources, marks).items() if is_pre_pairing_quarantined(row)
    }

    def shown(conversations: set[str], task_ids: list[str], memories: list[set[str]]) -> bool:
        behind = [tasks[i] for i in task_ids if i in tasks]
        return not (
            conversations & marked
            or any(is_pre_pairing_quarantined(task) or task.get('conversation_id') in marked for task in behind)
            or any(memory and memory <= marked for memory in memories)
        )

    return [row for row, names, ids in zip(rows, named, memory_ids) if not ids & withheld and shown(*names)]
