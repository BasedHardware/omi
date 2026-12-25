"""Pure add-only task reconciliation. Receipts remember exact identities after hard deletion.

No anchor matching. An edited task is never overwritten; its prior normalized key
remains an alias once enrolled. Missing receipt targets are deletion intent, not
permission to recreate. The commit that creates tasks enrolls them; hard deletes/edits
of tasks from before that cannot be reconstructed. A receipt that would outgrow its
budget is marked ``full``: extraction then leaves that conversation's tasks alone.
"""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from typing import Any

from config.action_item_identity_key import identity_key
from config.action_item_similarity import near_duplicate_tokens, tokens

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


def _over_budget(ledger: dict[str, list[str]]) -> bool:
    return len(ledger) > LIMIT or sum(map(len, ledger.values())) > LIMIT * 2


def remember(receipt: dict, generation: int, ledger: dict[str, list[str]]) -> dict:
    """The next receipt. ``ledger`` must already hold the entries of ``receipt``."""
    if _over_budget(ledger):
        return {'keys': {}, **receipt, 'generation': generation, 'full': True}
    return {'generation': generation, 'keys': ledger}


def rewrite(
    rows: dict[str, dict], untouched: set[str], items: list[dict], receipt: dict
) -> tuple[dict[str, list[str]], list[dict], set[str], list[str]]:
    """Return the ledger, the items to create, the untouched tasks that stay and those to remove.

    Every other row belongs to the person. It stays, and no item says it again. Neither does an item
    repeat a task that the receipt knows and that is gone or was reworded.
    """
    ledger = deepcopy(receipt.get('keys') or {})
    enroll(ledger, rows)
    handled = {identity for identity, ids in ledger.items() if not untouched.issuperset(ids)}
    keys = {task_id: key(row.get('description')) for task_id, row in rows.items()}
    replaceable = {task_id for task_id in untouched if keys[task_id] not in handled}
    kept_tokens = {i: tokens(row.get('description')) for i, row in rows.items() if i not in replaceable}
    generated = {keys[task_id] for task_id in replaceable}
    creates: list[dict] = []
    stay: set[str] = set()
    for item in items:
        identity, words = key(item.get('description')), tokens(item.get('description'))
        if identity in handled:
            continue
        same = (i for i in sorted(replaceable - stay) if keys[i] == identity)
        if match := next((i for i in same if rows[i].get('due_at') == item.get('due_at')), None):
            stay.add(match)
            continue
        said = next((i for i, kept in kept_tokens.items() if near_duplicate_tokens(words, kept)), None)
        if said is not None and identity not in generated:
            ledger[identity] = [said]  # Stays away after the person edits or deletes that task, too.
            continue
        creates.append(item)
    removed = sorted(replaceable - stay)
    for identity, ids in list(ledger.items()):
        if left := [task_id for task_id in ids if task_id not in removed]:
            ledger[identity] = left
        else:
            del ledger[identity]
    return ledger, creates, stay, removed


def follow_person(lines: list, ledger: dict[str, list[str]], rows: dict[str, dict]) -> list:
    """The task list inside new notes, with finished, reworded and deleted tasks as the person left them."""
    followed = []
    for line in lines:
        text = line.get('description') if isinstance(line, dict) else line
        task_ids = ledger.get(key(text))
        row = next((rows[i] for i in task_ids or () if i in rows and not rows[i].get('deleted')), None)
        if task_ids and row is None:
            continue
        if row and isinstance(line, dict):
            done = bool(row.get('completed'))
            if key(row.get('description')) != key(text):
                line = {**line, 'description': row['description']}
            if bool(line.get('completed')) != done:
                line = {**line, 'completed': done, 'completed_at': row.get('completed_at')}
        followed.append(line)
    return followed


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


def plan(
    conversation_id: str,
    rows: dict[str, dict],
    items: list[dict],
    receipt: dict,
    generation: int,
    *,
    donor_rows: dict[str, dict] | None = None,
    donor_receipt: dict | None = None,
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
            ordinal = 0
            task_id = 'refresh-' + sha256(f'{conversation_id}:{generation}:{identity}:{ordinal}'.encode()).hexdigest()
            ledger[identity] = [task_id]
            creates[task_id] = {**item, 'account_generation': generation, 'refresh_delivery': 'pending'}
            existing_tokens[task_id] = candidate_tokens
            counts['added_new'] += 1
    if _over_budget(ledger) or len(rows.keys() | creates.keys() | updates.keys()) > LIMIT:
        raise ValueError('refresh task budget exceeded')
    full = {'full': True} if receipt.get('full') or (donor_receipt or {}).get('full') else {}
    return {'generation': generation, 'keys': ledger, **full}, creates, updates, counts
