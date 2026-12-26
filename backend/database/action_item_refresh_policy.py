"""Pure task reconciliation. Receipts remember exact identities after hard deletion.

An edited task is never overwritten; its prior normalized key
remains an alias once enrolled. Missing receipt targets are deletion intent, not
permission to recreate. The commit that creates tasks enrolls them; hard deletes/edits
of tasks from before that cannot be reconstructed. A receipt that would outgrow its
budget is marked ``full``: extraction then leaves that conversation's tasks alone.
"""

from __future__ import annotations

from copy import deepcopy
from functools import cache
from hashlib import sha256
from typing import Any

from config.action_item_identity_key import identity_key
from config.action_item_similarity import letter_pairs, likeness, near_duplicate_tokens, sketch, sketch_likeness, tokens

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
    return {**receipt, 'generation': generation, 'keys': ledger}


def lines(row: dict) -> set[str]:
    return {line for ref in row.get('provenance') or [] for line in ref.get('transcript_segment_ids') or []}


def newest(removed: dict, limit: int = 100) -> dict:
    """Firestore maps have no insertion order. Concurrent deletions in one commit can tie."""
    return dict(sorted(removed.items(), key=lambda entry: entry[1].get('at', 0), reverse=True)[:limit])


def pair(items: list[dict], rows: dict[str, dict], receipt: dict) -> dict[int, str]:
    """Match once per task, exact words and aliases first, then similar wording on shared transcript lines."""
    spelled, words, identity_of = cache(letter_pairs), cache(tokens), cache(key)
    # At most 2,000 fingerprints even for a very large set of notes. Exact aliases are still known.
    removed = newest(receipt.get('removed') or {}, min(100, 2000 // max(1, len(items))))
    known = {i: row for i, row in rows.items() if not row.get('refresh_duplicate_of')}
    heard = {i: lines(row) for i, row in known.items()}
    heard.update({i: set(entry['lines']) for i, entry in removed.items() if i not in rows})
    matches = []
    for index, item in enumerate(items):
        text, cited = item.get('description'), lines(item)
        identity = key(text)
        aliases = (receipt.get('keys') or {}).get(identity, ())
        for task_id in sorted(heard.keys() | set(aliases)):
            row = known.get(task_id, {})
            other = row.get('description')
            shared = len(cited & heard.get(task_id, set()))
            active = bool(row) and not (
                row.get('deleted')
                or row.get('completed')
                or row.get('status') in ('completed', 'cancelled', 'superseded')
            )
            rank = (bool(row) and row.get('due_at') == item.get('due_at'), active, shared)
            if identity and (
                task_id in aliases or identity == identity_of(other) or near_duplicate_tokens(words(text), words(other))
            ):
                matches.append(((1, *rank), index, task_id))
            elif shared:
                if row:
                    alike = likeness(spelled(text), spelled(other))
                else:
                    alike = sketch_likeness(sketch(text, task_id), removed[task_id].get('sketch') or b'')
                if alike >= 0.5:
                    matches.append(((0, alike, *rank), index, task_id))
    found: dict[int, str] = {}
    for _, index, task_id in sorted(matches, reverse=True):
        if index not in found and task_id not in found.values():
            found[index] = task_id
    return found


def rewrite(
    rows: dict[str, dict], untouched: set[str], items: list[dict], receipt: dict
) -> tuple[dict[str, list[str]], list[dict], dict[str, dict], list[str]]:
    """Return the ledger, the items to create, the untouched tasks that stay and those to remove.

    Every other row belongs to the person. It stays, and no item says it again. Neither does an item
    repeat a task that the receipt knows and that is gone or was reworded.
    """
    ledger = deepcopy(receipt.get('keys') or {})
    enroll(ledger, rows)
    handled = {identity for identity, ids in ledger.items() if not untouched.issuperset(ids)}
    keys = {task_id: key(row.get('description')) for task_id, row in rows.items()}
    replaceable = {task_id for task_id in untouched if keys[task_id] not in handled}
    pairs = pair(items, rows, receipt)
    kept_words = {i: tokens(row.get('description')) for i, row in rows.items() if i not in replaceable}
    creates: list[dict] = []
    stay: dict[str, dict] = {}
    for index, item in enumerate(items):
        identity = key(item.get('description'))
        if identity in handled:
            continue
        match = pairs.get(index)
        if match is None and kept_words:
            words = tokens(item.get('description'))
            match = next((i for i, kept in kept_words.items() if near_duplicate_tokens(words, kept)), None)
        if match is not None:
            if match not in replaceable:
                ledger[identity] = [match]
                handled.add(identity)
                continue
            spoken = rows[match].get('spoken_date_at') and not item.get('due_at')
            if spoken or rows[match].get('due_at') == item.get('due_at'):
                stay[match] = {}
                if keys[match] != identity:
                    stay[match] = {field: item.get(field) for field in ('description', 'provenance')}
                    ledger[identity] = [match]
                continue
        creates.append(item)
    removed = sorted(replaceable - stay.keys())
    for identity, ids in list(ledger.items()):
        if left := [task_id for task_id in ids if task_id not in removed]:
            ledger[identity] = left
        else:
            del ledger[identity]
    return ledger, creates, stay, removed


def follow_person(lines: list, ledger: dict[str, list[str]], rows: dict[str, dict]) -> list:
    """The task list inside new notes, with each line as the person left its task.

    A line that names its task shows that one. Any other takes one task known by its words, each task once,
    the closest first: the same words now, then the same due time, then the same completion. A line whose
    tasks are all taken, deleted, cancelled or superseded is left out. Ids alone are no reason to rewrite
    the list, because a changed list makes the next notes run pay for the same notes again.
    """
    hidden = ('cancelled', 'superseded')
    shown = {i: row for i, row in rows.items() if not row.get('deleted') and row.get('status') not in hidden}
    known = set(rows).union(*ledger.values())
    items = [line if isinstance(line, dict) else {'description': line} for line in lines]
    named = [item.get('target_task_id') in known for item in items]
    options = [
        [item['target_task_id']] if name else ledger.get(key(item.get('description')), [])
        for item, name in zip(items, named)
    ]

    def distance(pair: tuple[int, str]) -> tuple[bool, ...]:
        item, row = items[pair[0]], shown[pair[1]]
        return (
            not named[pair[0]],
            key(row.get('description')) != key(item.get('description')),
            row.get('due_at') != item.get('due_at'),
            bool(row.get('completed')) != bool(item.get('completed')),
        )

    chosen: dict[int, str] = {}
    for n, task_id in sorted(((n, i) for n, ids in enumerate(options) for i in ids if i in shown), key=distance):
        if n not in chosen and task_id not in chosen.values():
            chosen[n] = task_id
    followed, changed = [], False
    for n, line in enumerate(lines):
        if n not in chosen:
            if options[n]:
                changed = True
            else:
                followed.append(line)
            continue
        if not isinstance(line, dict):
            followed.append(line)
            continue
        row, patch = shown[chosen[n]], {}
        if key(row.get('description')) != key(line.get('description')):
            patch['description'] = row['description']
        if bool(row.get('completed')) != bool(line.get('completed')):
            patch.update(completed=bool(row.get('completed')), completed_at=row.get('completed_at'))
        # A date added after the notes were saved belongs to the task. Keep the notes checkpoint reusable
        # until a later edit changes the task's stamp.
        spoken = row.get('spoken_date_at') and row.get('notes_written_at') == row.get('updated_at')
        if not spoken and row.get('due_at') != line.get('due_at'):
            patch.update(due_at=row.get('due_at'), due=row.get('due'))
        changed = changed or bool(patch)
        followed.append({**line, **patch, 'target_task_id': chosen[n]})
    return followed if changed else lines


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
    return not created or not updated or updated not in (created, row.get('spoken_date_at'))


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
        pairs = pair(items, rows, receipt)
        existing_tokens = {task_id: tokens(row.get('description')) for task_id, row in rows.items()}
        for index, item in enumerate(items):
            identity = key(item.get('description'))
            if not identity:
                raise ValueError('refresh requires a nonempty exact task identity')
            if ledger.get(identity):
                counts['skipped_duplicate'] += 1
                continue
            candidate_tokens = tokens(item.get('description'))
            match = pairs.get(index) or next(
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
    full: dict[str, Any] = {'full': True} if receipt.get('full') or (donor_receipt or {}).get('full') else {}
    removed = {**((donor_receipt or {}).get('removed') or {}), **(receipt.get('removed') or {})}
    if removed:
        full['removed'] = newest(removed)
    return {'generation': generation, 'keys': ledger, **full}, creates, updates, counts
