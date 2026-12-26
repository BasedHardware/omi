"""Pure add-only task reconciliation. Receipts remember exact identities after hard deletion.

No anchor matching. An edited task is never overwritten; its prior normalized key
remains an alias once enrolled. Missing receipt targets are deletion intent, not
permission to recreate. Pre-enrollment hard deletes/edits cannot be reconstructed.
"""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from typing import Any, Callable

from config.action_item_identity_key import identity_key
from config.action_item_similarity import extends_tokens, near_duplicate_tokens, tokens

LIMIT = 200
RECEIPT = 'action_item_refresh'


def key(value: object) -> str:
    normalized = identity_key(value)
    return sha256(normalized.encode()).hexdigest() if normalized else ''


def enroll(ledger: dict[str, list[str]], rows: dict[str, dict]) -> None:
    for task_id, row in sorted(rows.items()):
        identity = key(row.get('description'))
        if identity and task_id not in ledger.setdefault(identity, []):
            ledger[identity].append(task_id)


def protected_donor(row: dict, aliases: list[str]) -> bool:
    """Keep manual, edited, linked or curated rows. Uncertain historical edits stay kept."""
    if row.get('source') not in (None, 'legacy', 'conversation') or len(aliases) > 1:
        return True
    if any(
        row.get(field)
        for field in (
            'folder_id',
            'manual_assignment',
            'apple_reminder_id',
            'external_task_id',
            'goal_id',
            'workstream_id',
            'recurrence_rule',
            'priority',
        )
    ):
        return True
    created, updated = row.get('created_at'), row.get('updated_at')
    # All user updates stamp updated_at, including pre-receipt edits. Export and
    # completion updates can also do so: retain these ambiguous rows conservatively.
    return not created or not updated or updated != created


def _lives(row: dict) -> bool:
    return not row.get('deleted') and row.get('status') not in ('cancelled', 'superseded')


def _done(row: dict) -> bool:
    return bool(row.get('completed')) or row.get('status') == 'completed'


def _lines(row: dict) -> set[str]:
    """The transcript lines a task was heard in."""
    return {line for ref in row.get('provenance') or [] for line in ref.get('transcript_segment_ids') or []}


def _same(row: dict, other: dict) -> bool:
    return (
        bool(key(row.get('description')))
        and key(row.get('description')) == key(other.get('description'))
        or (near_duplicate_tokens(tokens(row.get('description')), tokens(other.get('description'))))
    )


def repeats(row: dict, keys: dict[str, list[str]], kept: dict[str, dict]) -> bool:
    """Whether a task says the same as a kept one."""
    return key(row.get('description')) in keys or any(_same(row, other) for other in kept.values())


def kept_wordings(
    rows: dict[str, dict], kept: dict[str, dict], listed: list[object], receipt: dict
) -> dict[str, list[str]]:
    """Every wording of a source's kept tasks and of those its owner removed: the merged notes must not repeat them.

    ``rows`` are all tasks of the source, ``listed`` the descriptions in its notes. Notes keep the first wording of a
    task its owner reworded in the task list. With such a task, a listed wording that no task has counts as its. If
    the notes also lack a task nobody touched, they were written anew since, and that tells nothing. Nor does a
    receipt that lacks a task the notes wrote: a reprocess replaced them all since, so its missing ones do not mean
    that their owner removed them.
    """
    keys: dict[str, list[str]] = {}
    enroll(keys, kept)
    recorded = receipt.get('keys') or {}
    by_notes = {i for i, row in rows.items() if row.get('source') == 'conversation' and not row.get('candidate_id')}
    if by_notes - {task_id for task_ids in recorded.values() for task_id in task_ids}:
        recorded = {}
    for identity, task_ids in recorded.items():
        known = [task_id for task_id in task_ids if task_id in kept or task_id not in rows]
        if known:
            keys[identity] = list(dict.fromkeys([*keys.get(identity, []), *known]))
    noted = {key(description) for description in listed} - {''}
    wordings = {i: key(row.get('description')) for i, row in rows.items() if row.get('source') == 'conversation'}
    reworded = [task_id for task_id, identity in wordings.items() if identity not in noted]
    if reworded and all(task_id in kept for task_id in reworded):
        for identity in noted - recorded.keys() - {key(row.get('description')) for row in rows.values()}:
            keys.setdefault(identity, list(reworded))
    return keys


def rewordings(kept: dict[str, dict], items: list[dict], keys: dict[str, list[str]]) -> dict[str, list[str]]:
    """The wordings in ``items`` that say a kept task with more or fewer words, heard in the same transcript lines.

    Only for a merge: its notes are written anew, and seldom word a task as before. A kept task that an item repeats
    as it is has no other wording there, so that item is a task of its own.
    """
    kept = {task_id: row for task_id, row in kept.items() if _lives(row) and _lines(row)}
    left = [item for item in items if key(item.get('description')) and not repeats(item, keys, kept)]
    said = {
        i
        for item in items
        for i, row in kept.items()
        if _same(item, row) or i in keys.get(key(item.get('description')), ())
    }
    found: dict[str, list[str]] = {}
    for item in left:
        words = tokens(item.get('description'))
        for task_id in sorted(kept.keys() - said):
            others = tokens(kept[task_id].get('description'))
            if len(words & others) > 1 and extends_tokens(words, others) and _lines(item) & _lines(kept[task_id]):
                found[key(item.get('description'))] = [task_id]
                said.add(task_id)
                break
    return found


def new_id(conversation_id: str, generation: int, identity: str) -> str:
    """The id a refresh gives a new task. Repeats of one refresh name the same one."""
    return 'refresh-' + sha256(f'{conversation_id}:{generation}:{identity}:0'.encode()).hexdigest()


def carry(
    rows: dict[str, dict],
    kept: dict[str, dict],
    listed: list[object],
    receipt: dict,
    there: dict[str, dict],
    own: dict[str, dict],
    ledger: dict[str, list[str]],
    named: Callable[[str], str],
) -> tuple[dict[str, list[str]], dict[str, dict], dict[str, dict]]:
    """Which tasks of a merge source go on, and which the merged notes wrote again.

    ``rows`` are the source's tasks, ``kept`` those its owner touched. ``there`` are the merged conversation's, ``own``
    those its notes wrote, ``ledger`` the wordings it knows, ``named`` the id its notes give a task. Returns the new
    ledger, the tasks to move and those of ``own`` to hide. A task nobody touched moves too if the merged notes will
    not repeat it and no living task stands for it: its owner did or removed an equal one, not this one.
    """
    keys = kept_wordings(rows, kept, listed, receipt)
    keys.update(rewordings(kept, list(own.values()), keys))
    copies = {task_id: row for task_id, row in own.items() if repeats(row, keys, kept)}
    ledger = {
        identity: list(dict.fromkeys([*keys.get(identity, []), *ledger.get(identity, [])]))
        for identity in {**ledger, **keys}
    }
    moving = dict(kept)
    known = {**there, **{task_id: {**row, 'deleted': True} for task_id, row in copies.items()}, **kept}
    for task_id, row in sorted(rows.items()):
        if task_id in kept or not _lives(row):
            continue
        living = {i: other for i, other in known.items() if _lives(other)}
        # What its owner has done does not stand for the same task still open.
        standing = {i: other for i, other in living.items() if _done(row) or not _done(other)}
        if any(_same(row, other) for other in standing.values()):
            continue
        identity = key(row.get('description'))
        said_by = ledger.get(identity, [])
        if identity and named(identity) in set(said_by) - there.keys():
            continue  # The merged notes wrote it again, and its owner removed that.
        brought = {i: other for i, other in living.items() if i not in own}
        if (
            (said_by and not standing.keys() & set(said_by))
            or any(_same(row, other) for other in known.values())
            or rewordings(brought, [row], ledger)
        ):
            moving[task_id] = known[task_id] = row
            enroll(ledger, {task_id: row})
    return ledger, moving, copies


def plan(
    conversation_id: str,
    rows: dict[str, dict],
    items: list[dict],
    receipt: dict,
    generation: int,
    *,
    donor_rows: dict[str, dict] | None = None,
    donor_receipt: dict | None = None,
    limit: int = LIMIT,
) -> tuple[dict, dict[str, dict], dict[str, dict], dict[str, int]]:
    """Return receipt, creates, partial updates and bounded counters (all reads supplied)."""
    ledger = deepcopy(receipt.get('keys') or {}) if receipt.get('generation', generation) == generation else {}
    enroll(ledger, rows)
    counts = dict(kept_existing=len(rows), added_new=0, transferred_from_donor=0, skipped_duplicate=0, disabled=0)
    creates: dict[str, dict] = {}
    updates: dict[str, dict] = {}
    if donor_rows is not None:
        available = deepcopy(ledger)  # Includes edited aliases and structurally deleted target ids.
        donor_keys = deepcopy((donor_receipt or {}).get('keys') or {})
        enroll(donor_keys, donor_rows)
        # Preserve receipts for already deleted donors, too. They remain suppressors.
        for identity, task_ids in donor_keys.items():
            ledger.setdefault(identity, []).extend(i for i in task_ids if i not in ledger.get(identity, []))
        for task_id, row in sorted(donor_rows.items()):
            identity = key(row.get('description'))
            aliases = [identity, *(k for k, ids in donor_keys.items() if task_id in ids and k != identity)]
            matches = next((available[k] for k in aliases if available.get(k)), [])
            patch: dict[str, Any] = {'conversation_id': conversation_id}
            # Transfer is never a new-task delivery. Retire even a donor's
            # pre-claim retry marker before the survivor can observe it.
            if row.get('refresh_delivery') == 'pending':
                patch['refresh_delivery'] = 'transferred'
            # Only ordinary unedited generated duplicates can be hidden. Never
            # delete a user-created/edited task or discard a separate external link.
            if matches:
                target_id = matches[0]
                patch['refresh_duplicate_of'] = target_id
                target = rows.get(target_id) or donor_rows.get(target_id) or {}
                if not protected_donor(row, aliases):
                    patch['deleted'] = True
                if (
                    (row.get('completed') or row.get('status') == 'completed')
                    and target
                    and key(target.get('description')) == identity
                    and not (
                        target.get('deleted')
                        or target.get('status') in ('cancelled', 'superseded')
                        or target.get('completed')
                        or target.get('status') == 'completed'
                    )
                ):
                    updates.setdefault(target_id, {}).update(
                        completed=True, status='completed', completed_at=row.get('completed_at')
                    )
                counts['skipped_duplicate'] += 1
            else:
                enroll(available, {task_id: row})
            updates.setdefault(task_id, {}).update(patch)
            counts['transferred_from_donor'] += 1
    else:
        existing_tokens = {task_id: tokens(row.get('description')) for task_id, row in rows.items()}
        for item in items:
            identity = key(item.get('description'))
            if not identity:
                raise ValueError('refresh requires a nonempty exact task identity')
            if ledger.get(identity):
                counts['skipped_duplicate'] += 1
                continue
            candidate_tokens = tokens(item.get('description'))
            match = next(
                (
                    task_id
                    for task_id, words in existing_tokens.items()
                    if near_duplicate_tokens(candidate_tokens, words)
                ),
                None,
            )
            if match is not None:
                ledger[identity] = [match]  # Enroll this rewording as an edit/delete suppressor.
                counts['skipped_duplicate'] += 1
                continue
            task_id = new_id(conversation_id, generation, identity)
            ledger[identity] = [task_id]
            creates[task_id] = {**item, 'account_generation': generation, 'refresh_delivery': 'pending'}
            existing_tokens[task_id] = candidate_tokens
            counts['added_new'] += 1
    if (
        len(ledger) > limit
        or sum(map(len, ledger.values())) > limit * 2
        or len(rows.keys() | creates.keys() | updates.keys()) > limit
    ):
        raise ValueError('refresh task budget exceeded')
    return {'generation': generation, 'keys': ledger}, creates, updates, counts
