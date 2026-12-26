"""Which review changes show words of a recording that carries the pre-pairing mark.

Mirrors changeConversations, changeTasks and shownMemories in backend-go/internal/adapters/reviewstore/changes.go.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from models.pre_pairing_quarantine import PAIRING_READ_FIELDS, is_pre_pairing_quarantined


def _object(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _objects(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, (list, tuple)) else []


def _named(row: Mapping[str, Any], ref_type: str, collection: str) -> list[Any]:
    refs = [ref.get('id') for ref in _objects(_object(row.get('change')).get('refs')) if ref.get('type') == ref_type]
    edits = [edit.get('document_id') for edit in _objects(row.get('edits')) if edit.get('collection') == collection]
    return refs + edits


def _conversations(row: Mapping[str, Any]) -> set[Any]:
    """The conversations a change names. It quotes them, so one marked conversation hides the change."""
    cleanup = _object(_object(row.get('memory_hygiene')).get('edit')).get('evidence')
    cited = [str(ref).split('#', 1)[0] for ref in (cleanup if isinstance(cleanup, (list, tuple)) else ())]
    return {
        *_named(row, 'conversation', 'conversations'),
        _object(row.get('transcript_overlay')).get('conversation_id'),
        *(ref.removeprefix('conversations/') for ref in cited if ref.startswith('conversations/')),
    }


def _memories(row: Mapping[str, Any]) -> list[set[Any]]:
    """The conversations behind each memory whose words a change shows."""
    before = row.get('before')
    shown = _objects(before) if isinstance(before, (list, tuple)) else [_object(before)]
    shown += [_object(memory) for memory in _object(_object(row.get('memory_hygiene')).get('before')).values()]
    return [
        {
            evidence.get('conversation_id')
            or (evidence.get('source_id') if evidence.get('source_type') == 'conversation' else None)
            for evidence in _objects(memory.get('evidence'))
        }
        - {None, ''}
        for memory in shown
    ]


def _stored(owner: Any, client: Any, collection: str, ids: Iterable[Any], fields: list[str]) -> dict[str, dict]:
    names = sorted({name for name in ids if isinstance(name, str) and name and '/' not in name})
    refs = [owner.collection(collection).document(name) for name in names]
    return {
        snapshot.id: snapshot.to_dict() or {}
        for start in range(0, len(refs), 100)
        for snapshot in client.get_all(refs[start : start + 100], field_paths=fields)
        if snapshot.exists
    }


def without_marked(rows: list[dict[str, Any]], *, owner: Any, client: Any) -> list[dict[str, Any]]:
    """The changes that show nothing of a marked recording: not its text, nor a task or a memory made from it."""
    marks = list(PAIRING_READ_FIELDS)
    named = [(_conversations(row), _named(row, 'task', 'action_items'), _memories(row)) for row in rows]
    tasks = _stored(owner, client, 'action_items', (i for _, ids, _ in named for i in ids), [*marks, 'conversation_id'])
    sources = {i for ids, _, memories in named for group in (ids, *memories) for i in group}
    sources |= {task.get('conversation_id') for task in tasks.values()}
    marked = {
        name
        for name, row in _stored(owner, client, 'conversations', sources, marks).items()
        if is_pre_pairing_quarantined(row)
    }

    def shown(conversations: set[Any], task_ids: list[Any], memories: list[set[Any]]) -> bool:
        behind = [tasks[i] for i in task_ids if i in tasks]
        return not (
            conversations & marked
            or any(is_pre_pairing_quarantined(task) or task.get('conversation_id') in marked for task in behind)
            or any(memory and memory <= marked for memory in memories)
        )

    return [row for row, names in zip(rows, named) if shown(*names)]
