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
from typing import Any, Callable

from config.action_item_identity_key import identity_key
from config.action_item_similarity import (
    core_tokens,
    extends_tokens,
    letter_pairs,
    likeness,
    near_duplicate_tokens,
    sketch,
    sketch_likeness,
    tokens,
)

LIMIT = 2000  # Also after a merge by hand, which keeps the tasks of all its sources.
REWRITE_LIMIT = 200  # A rewrite can delete and create a full set together in one transaction.
RECEIPT = 'action_item_refresh'


def key(value: object) -> str:
    normalized = identity_key(value)
    return sha256(normalized.encode()).hexdigest() if normalized else ''


def enroll(ledger: dict[str, list[str]], rows: dict[str, dict]) -> None:
    for task_id, row in sorted(rows.items()):
        identity = key(row.get('description'))
        if identity and task_id not in ledger.setdefault(identity, []):
            ledger[identity].append(task_id)


def _over_budget(ledger: dict[str, list[str]], limit: int) -> bool:
    return len(ledger) > limit or sum(map(len, ledger.values())) > limit * 2


def remember(receipt: dict, generation: int, ledger: dict[str, list[str]]) -> dict:
    """The next receipt. ``ledger`` must already hold the entries of ``receipt``."""
    if _over_budget(ledger, REWRITE_LIMIT):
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
            active = bool(row) and _lives(row) and not _done(row)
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


def follow_person(
    lines: list, ledger: dict[str, list[str]], rows: dict[str, dict], untouched: set[str] | None = None
) -> list:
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
        spoken = row.get('spoken_date_at') and untouched and chosen[n] in untouched
        if not spoken and row.get('due_at') != line.get('due_at'):
            patch.update(due_at=row.get('due_at'), due=row.get('due'))
        changed = changed or bool(patch)
        followed.append({**line, **patch, 'target_task_id': chosen[n]})
    return followed if changed else lines


def protected_donor(row: dict, aliases: list[str]) -> bool:
    """Keep manual, edited, linked or curated rows. Uncertain historical edits stay kept."""
    updated = row.get('updated_at')
    by_notes = bool(updated) and updated == row.get('notes_written_at')  # The notes' own rewording is no edit.
    if row.get('source') not in (None, 'legacy', 'conversation') or (len(aliases) > 1 and not by_notes):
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
    created = row.get('created_at')
    # All user updates stamp updated_at, including pre-receipt edits. Export and
    # completion updates can also do so: retain these ambiguous rows conservatively.
    return not created or not updated or (updated != created and not by_notes)


def retired(row: dict) -> bool:
    return row.get('status') in ('cancelled', 'superseded')


def dropped(row: dict) -> bool:
    """Whether its owner has no such task any more. The chat only marks a removed one; a hidden copy has no time."""
    return retired(row) or bool(row.get('deleted_at'))


def _lives(row: dict) -> bool:
    return not row.get('deleted') and not retired(row)


def _done(row: dict) -> bool:
    return bool(row.get('completed')) or row.get('status') == 'completed'


Read = Callable[[object], tuple[str, frozenset[str], frozenset[str]]]


def reader() -> Read:
    """The words of a description, kept for the next look: a merge compares every task with every other one."""

    def read(description: object) -> tuple[str, frozenset[str], frozenset[str]]:
        words = tokens(description)
        return key(description), words, core_tokens(words)

    return cache(read)


def _same(row: dict, other: dict, read: Read) -> bool:
    identity, words, core = read(row.get('description'))
    known, others, other_core = read(other.get('description'))
    return core == other_core and (bool(identity) and identity == known or near_duplicate_tokens(words, others))


def repeats(row: dict, keys: dict[str, list[str]], kept: dict[str, dict], read: Read) -> bool:
    """Whether a task says the same as a kept one."""
    return read(row.get('description'))[0] in keys or any(_same(row, other, read) for other in kept.values())


def current_receipt(rows: dict[str, dict], receipt: dict) -> dict:
    """The receipt, or only the owner's recorded removals if it lacks a task the notes wrote.

    A reprocess replaced them all since, so its missing ones do not mean that their owner removed them.
    """
    recorded = {task_id for task_ids in (receipt.get('keys') or {}).values() for task_id in task_ids}
    by_notes = {i for i, row in rows.items() if row.get('source') == 'conversation' and not row.get('candidate_id')}
    if not by_notes - recorded:
        return receipt
    if not (removed := receipt.get('removed')):
        return {}
    keys = {identity: [i for i in ids if i in removed] for identity, ids in (receipt.get('keys') or {}).items()}
    return {
        'generation': receipt.get('generation', 0),
        'keys': {k: v for k, v in keys.items() if v},
        'removed': removed,
    }


def kept_wordings(
    rows: dict[str, dict], kept: dict[str, dict], listed: list[object], receipt: dict
) -> dict[str, list[str]]:
    """Every wording of a source's kept tasks and of those its owner removed: the merged notes must not repeat them.

    ``rows`` are all tasks of the source, ``listed`` the descriptions in its notes. Notes keep the first wording of a
    task its owner reworded in the task list. With such a task, a listed wording that no task has counts as its. If
    the notes also lack a task nobody touched, they were written anew since, and that tells nothing.
    """
    keys: dict[str, list[str]] = {}
    enroll(keys, kept)
    recorded = receipt.get('keys') or {}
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


def rewordings(
    kept: dict[str, dict], items: list[dict], keys: dict[str, list[str]], read: Read | None = None
) -> dict[str, list[str]]:
    """The wordings in ``items`` that say a kept task with more or fewer words, heard in the same transcript lines.

    Only for a merge: its notes are written anew, and seldom word a task as before. A kept task that an item repeats
    as it is has no other wording there, so that item is a task of its own.
    """
    read = read or reader()
    heard = set[str]().union(*(lines(item) for item in items))
    kept = {task_id: row for task_id, row in kept.items() if _lives(row) and lines(row)}
    if heard.isdisjoint(line for row in kept.values() for line in lines(row)):
        return {}
    left = [item for item in items if key(item.get('description')) and not repeats(item, keys, kept, read)]
    said = {
        i
        for item in items
        for i, row in kept.items()
        if _same(item, row, read) or i in keys.get(key(item.get('description')), ())
    }
    found: dict[str, list[str]] = {}
    for item in left:
        words = read(item.get('description'))[1]
        for task_id in sorted(kept.keys() - said):
            others = read(kept[task_id].get('description'))[1]
            if len(words & others) > 1 and extends_tokens(words, others) and lines(item) & lines(kept[task_id]):
                found[key(item.get('description'))] = [task_id]
                said.add(task_id)
                break
    return found


def new_id(conversation_id: str, generation: int, identity: str, number: int = 0) -> str:
    """The id a refresh gives a new task. Repeats of one refresh name the same one."""
    return 'refresh-' + sha256(f'{conversation_id}:{generation}:{identity}:{number}'.encode()).hexdigest()


def carry(
    rows: dict[str, dict],
    kept: dict[str, dict],
    listed: list[object],
    receipt: dict,
    there: dict[str, dict],
    own: dict[str, dict],
    ledger: dict[str, list[str]],
    named: Callable[[str, int], str],
) -> tuple[dict[str, list[str]], dict[str, dict], dict[str, dict]]:
    """Which tasks of a merge source go on, and which the merged notes wrote again.

    ``rows`` are the source's tasks, ``kept`` those its owner touched. ``there`` are the merged conversation's, ``own``
    those its notes wrote, ``ledger`` the wordings it knows, ``named`` the ids its notes give a task. Returns the new
    ledger, the tasks to move and those of ``own`` to hide. A task nobody touched moves too if the merged notes will
    not repeat it and no living task stands for it: its owner did or removed an equal one, not this one. Nor does an
    equal one of the same source that its owner has on another day.
    """
    read = reader()
    keys = kept_wordings(rows, kept, listed, receipt)
    keys.update(rewordings(kept, list(own.values()), keys, read))
    copies = {task_id: row for task_id, row in own.items() if repeats(row, keys, kept, read)}
    ledger = {
        identity: list(dict.fromkeys([*keys.get(identity, []), *ledger.get(identity, [])]))
        for identity in {**ledger, **keys}
    }
    # The merged notes wrote these for all sources, so what their owner did with one counts for each source's.
    again = {
        identity: {named(identity, number) for number in range(len(task_ids))}.intersection(task_ids)
        for identity, task_ids in ledger.items()
    }
    written = set[str]().union(*again.values())
    removed = written - {task_id for task_id, row in there.items() if not dropped(row)}
    moving = dict(kept)
    known = {task_id: row for task_id, row in there.items() if task_id not in removed}
    known |= {task_id: {**row, 'deleted': True} for task_id, row in copies.items()} | kept
    for task_id, row in sorted(rows.items()):
        identity = key(row.get('description'))
        said_by = ledger.get(identity, [])
        if task_id in kept or task_id in said_by or not _lives(row):
            continue
        # What its owner has done does not stand for the same task still open.
        open_too = lambda i: _lives(known[i]) and (_done(row) or not _done(known[i]) or i in written)
        alike = {i for i, other in known.items() if _same(row, other, read)}
        same_day = {i for i in alike if row.get('due_at') == known[i].get('due_at')}
        other_day = (alike - same_day) & (kept.keys() | (written if same_day & written else set()))
        standing = {i for i in alike - other_day if open_too(i)}
        if standing:
            if standing - own.keys() - written:  # Its owner's. Remember it: it may be done or gone at the next look.
                enroll(ledger, {task_id: row})
            continue
        if again.get(identity) and again[identity] <= removed:
            continue  # The merged notes wrote it again, and its owner removed that.
        if (
            alike
            or (said_by and not any(i in known and open_too(i) for i in said_by))
            or rewordings({i: other for i, other in known.items() if i not in own}, [row], ledger, read)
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
    deleted_keys: set[str] | None = None,
    donor_rows: dict[str, dict] | None = None,
    donor_receipt: dict | None = None,
    merged: bool = False,
) -> tuple[dict, dict[str, dict], dict[str, dict], dict[str, int]]:
    """Return receipt, creates, partial updates and bounded counters (all reads supplied).

    ``merged`` items are the first tasks of a manual merge, and all go in, as a first processing writes them: two
    that say the same can be due on two days. Only what the conversation had before keeps one out.
    """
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
                    and not protected_donor(target, [identity])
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
        before = dict(ledger) if merged else ledger
        for index, item in enumerate(items):
            identity = key(item.get('description'))
            if not identity:
                raise ValueError('refresh requires a nonempty exact task identity')
            if before.get(identity) or (deleted_keys and identity in deleted_keys):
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
            task_id = new_id(conversation_id, generation, identity, len(ledger.get(identity, [])))
            ledger[identity] = [*ledger.get(identity, []), task_id]
            creates[task_id] = {**item, 'account_generation': generation, 'refresh_delivery': 'pending'}
            if not merged:
                existing_tokens[task_id] = candidate_tokens
            counts['added_new'] += 1
    if _over_budget(ledger, LIMIT) or len(rows.keys() | creates.keys() | updates.keys()) > LIMIT:
        raise ValueError('refresh task budget exceeded')
    full: dict[str, Any] = {'full': True} if receipt.get('full') or (donor_receipt or {}).get('full') else {}
    removed = {**((donor_receipt or {}).get('removed') or {}), **(receipt.get('removed') or {})}
    if removed:
        full['removed'] = newest(removed)
    return {'generation': generation, 'keys': ledger, **full}, creates, updates, counts
