"""Check source visibility at external reads, leaving internal cascade reads intact."""

from typing import Any

from fastapi import HTTPException

from database import conversation_markers, conversation_sources
from utils.other.list_budget import ListReadBudget

# Leave one marker RPC window after even a slow full-history scan.
MARKER_RESERVE_SECONDS = conversation_markers.BATCH_READ_SECONDS
# What task_sources reads besides conversation_id. List projections leave these out unless asked.
TASK_SOURCE_FIELDS = ('source_conversation_id', 'provenance', 'evidence_refs')


def task_sources(row: dict[str, Any]) -> list[str]:
    ids = [row['conversation_id']] if row.get('conversation_id') is not None else []
    if row.get('source_conversation_id') is not None:
        ids.append(row['source_conversation_id'])
    for field in ('provenance', 'evidence_refs'):
        refs = row.get(field)
        if isinstance(refs, list):
            ids.extend(
                ref['id']
                for ref in refs
                if isinstance(ref, dict) and ref.get('kind') == 'conversation' and isinstance(ref.get('id'), str)
            )
    return ids


def source_refs(row: dict[str, Any]) -> list[dict[str, Any]]:
    """A row's sources besides conversation_id, for a cache whose response leaves them out."""
    keys = dict.fromkeys(task_sources({**row, 'conversation_id': None}))
    return [{'kind': 'conversation', 'id': key} for key in keys]


def removed_action_item_sources(uid: str, ids: list[str], *, budget: ListReadBudget | None = None) -> set[str]:
    if not ids:
        return set()
    try:
        return conversation_markers.deleted_ids(uid, ids, budget=budget)
    except conversation_markers.PartialMarkerCheck:
        raise
    except conversation_markers.ConversationMarkersUnavailable as exc:
        raise HTTPException(status_code=503, detail='Action items temporarily unavailable') from exc


def visible_action_items(
    uid: str,
    rows: list[dict[str, Any]],
    *,
    budget: ListReadBudget | None = None,
    include_evidence: bool = False,
    owner: bool = False,
    client=None,
) -> list[dict[str, Any]]:
    """Check the source owner's live markers before projecting or copying task descriptions."""
    # An unlinked paywall record still has to participate in mutation and
    # share checks (402). Carry no description or other content beyond them.
    groups = [task_sources(row) for row in rows]
    if not owner:
        rows = [
            (
                {'id': row.get('id'), 'completed': row.get('completed', False), 'is_locked': True, 'description': ''}
                if not group and row.get('is_locked')
                else row
            )
            for row, group in zip(rows, groups)
        ]
    invalid = {key for group in groups for key in group if not conversation_markers.valid_marker_id(key)}
    ids = [key for group in groups for key in group if key not in invalid]
    if not ids:
        return [row for row, group in zip(rows, groups) if invalid.isdisjoint(group)]
    merged = set()
    try:
        removed = conversation_markers.deleted_ids(
            uid, ids, budget=budget, client=client, compact=include_evidence, merged=merged
        )
    except conversation_markers.PartialMarkerCheck as exc:
        if budget is None:
            raise HTTPException(status_code=503, detail='Action items temporarily unavailable') from exc
        budget.mark_partial()
        for index, group in enumerate(groups):
            if not (exc.checked | invalid).issuperset(group):
                rows = rows[:index]
                break
        removed = exc.deleted
    except conversation_markers.ConversationMarkersUnavailable as exc:
        raise HTTPException(status_code=503, detail='Action items temporarily unavailable') from exc
    remaining = {key for group in groups[: len(rows)] for key in group} - invalid - removed
    try:
        locked: set[str] = set()
        options = {'locked': locked} if owner else {}
        withheld = conversation_sources.withheld_sources(uid, remaining, client=client, budget=budget, **options)
    except conversation_markers.ConversationMarkersUnavailable as exc:
        raise HTTPException(status_code=503, detail='Action items temporarily unavailable') from exc
    visible = []
    for row, group in zip(rows, groups):
        if not invalid.isdisjoint(group) or not task_visible(row, removed, merged):
            continue
        primary = row.get('conversation_id')
        if primary in withheld or (not primary and not withheld.isdisjoint(group)):
            continue
        if group and not owner and row.get('is_locked'):
            continue
        hidden = withheld | locked | (removed if primary else set())
        if not hidden.isdisjoint(group):
            row = row.copy()
            if primary in locked:
                row['is_locked'] = True
            if row.get('source_conversation_id') in hidden:
                row.pop('source_conversation_id', None)
            for field in ('provenance', 'evidence_refs'):
                if isinstance(row.get(field), list):
                    row[field] = [
                        r
                        for r in row[field]
                        if not (isinstance(r, dict) and r.get('kind') == 'conversation' and r.get('id') in hidden)
                    ]
        visible.append(row)
    return visible


def task_visible(row, removed, merged):
    sources = task_sources(row)
    return row.get('conversation_id') not in removed and (
        not sources or any(key not in removed or key in merged for key in sources)
    )


def visible_projection(uid, rows, events, *, client=None):
    event_rows = [event.model_dump(mode='python') for event in events]
    merged = set()
    removed, unchecked = conversation_markers.list_visibility(
        uid,
        (key for row in [*rows, *event_rows] for key in task_sources(row)),
        client=client,
        merged=merged,
    )

    remaining = {key for row in [*rows, *event_rows] for key in task_sources(row)} - removed - unchecked
    try:
        withheld = conversation_sources.withheld_sources(uid, remaining, client=client)
    except conversation_markers.ConversationMarkersUnavailable:
        unchecked.update(remaining)
        withheld = set()

    def visible(row):
        return (unchecked | withheld).isdisjoint(task_sources(row)) and task_visible(row, removed, merged)

    return (
        [row for row in rows if visible(row)],
        [event for event, row in zip(events, event_rows) if visible(row)],
        bool(unchecked),
    )
