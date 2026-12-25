#!/usr/bin/env python3
"""Finish a closed, reviewed list of cascade deletes whose marker exists and whose conversation is still stored.

The marker is ``users/{uid}/deleted_conversations/{id}``. This tool touches only the list it is given.

The default is a read-only check that prints counts, never an id. ``--execute`` needs the digest of a check that found
the same, so every run needs its own, and the file of accounts that a person cleared. Right before each
``accept_deletion`` it reads all account files again and judges the conversation again: one commit hides it and owes its
erasure, and refuses if the row or the marker changed since. The regular runner checks the legal hold again and erases
the conversation with its transcript, corrections, photos, screen frames, search entries, audio and tasks, and the
memories and voice samples learned from it. That cannot be undone.

``ready`` means that nothing shows the person used it after asking. ``used_after_request`` means that something does, or
that nobody can tell, and ``signs`` counts what:

- An own edit of the row has no time, so it counts even if it is older than the request. So do ``calendar_event`` and
  ``capture_group_exclusions`` (a separation from another conversation), unless the whole row is older. A time that
  cannot be read counts as later.
- ``reprocessed``: its summary or an app ran again. A machine can ask for that too.
- ``memory_by_person``: a memory from it that a person added, corrected or reviewed. ``memory_changed``: one that a
  person or a machine changed.
- ``history_unknown``: the time of the last write does not show whether the row was used after the request.
- ``original_unproven``: the batch rows do not confirm that an original upload labelled with it belongs to it alone, or
  the row, one of its recordings or a row that a recording lists has a Go Batch session.

Check one target alone to see its signs. A target can clear them by name after a person looked, except ``new_speech``,
``memory_by_person`` and ``task_changed``. With ``row_written`` or ``history_unknown``, no trace of the person on the
row can be cleared either: it may be later than the request, and the person's own later change always wins.

``account_not_cleared`` means that nothing else stops it, but its account is not in ``--cleared-accounts``. No target
can clear that, ``excluded`` or ``protected``.

In these states something of it also belongs to another conversation. A target cannot clear them either:

  feeds_other_conversations  It is a hidden v3 recording, its claims name another conversation or cannot be read, or a
                             recording that only it claims is finished but part of something else, or lists a donor
                             that is not provably its own.
  has_merged_sources         Other recordings became part of it: the row, the marker or a merged row says so.
  shared_memories            Another source supports one of its memories.
  shared_tasks               One of its tasks also names another conversation as a source.
  shares_original_upload     An original upload names it and another conversation, or the batch rows show that the
                             upload also fed another one. An original of the account whose links cannot be read counts
                             as well.
  shares_batch_rows          A row of the batch pipeline that the purge would take also names another conversation.

A v3 card can be ``ready``. As in the ordinary delete, the runner gives up its claims and marks only its own part of
each recording as deleted. What another card claims stays. The last two checks include each recording that no other
card claims, with everything it lists as merged into it. Of these, only a finished recording and the rows that
provably lead to it count as its own. Any other name in the same file or row stops it.

It reads what is stored, so it cannot see that the person only opened the conversation. The commit compares the row and
the marker. Everything else is read again right before it. After the commit only a legal hold or an account deletion
stops the erasure, not the account files.

An account can have hundreds of thousands of batch rows. The check reads only the jobs, results, artifacts and intakes
that name the conversation or one of its recordings, those of speech up to six hours before or after it, and the rest
of their units and uploads. A row that names it only in a field without an index (``NOT_INDEXED``) is found through its
job. It is not seen if that job is further away in time, is missing or has no time. The time of an upload whose clock
was repaired is when it arrived, so such an upload more than six hours late is not seen either.

``accepted`` means that the runner still owes it. ``accepted_not_finished`` means that the row is gone, but a purge of
its batch rows (the last one runs up to a day later) or of a recording that it gave up is still owed. ``erased`` means
that the row is gone and none of these is owed. ``originals_without_conversation_id`` and ``of_ready`` are informational
counts.

It runs only where ``OMI_FIRESTORE_DATA_PLANE_PROJECT`` is set and the originals bucket is the one that the operator
expects. The check prints the batch project. It must be that of the runner.

    python scripts/redrive_failed_conversation_deletes.py --targets T PLACE LISTS
    python scripts/redrive_failed_conversation_deletes.py --targets T PLACE LISTS CLEARED
    python scripts/redrive_failed_conversation_deletes.py --targets T PLACE LISTS CLEARED --execute --confirm <digest>

``PLACE`` is ``--originals-bucket B --writes-known-since TIME``. A single write from before that time does not show when
a row was last used.
``LISTS`` is ``--exclusions E --exclusion-ids 12 --protected P --protected-ids 3``.
``CLEARED`` is ``--cleared-accounts C --cleared-account-ids 5``. A check works without it, but its digest does not
allow ``--execute``.
``--targets`` is a JSON list of ``{"uid", "conversation_id", "marked_at", "reviewed_at", "mode", "cleared"}``.
``marked_at`` is the marker's own time. ``reviewed_at`` is when a person looked at this conversation: any later write
stops it. ``mode`` must be ``cascade`` (the marker does not store it, so the list has to prove it). ``cleared`` names
the exact signs that a person cleared for this one conversation.
``--exclusions`` and ``--protected`` are any text files with account ids. Only the exclusion list has to be fresh.
``--cleared-accounts`` names the accounts that another person cleared. It holds one account id per line and nothing
else.
The ``-ids`` arguments say how many different accounts each file must name. Count them where the list comes from, not in
the file: then a file that is cut short, swapped, only a header or full of hashed ids stops the run. Any word of 20 to
42 letters, digits, ``-`` and ``_`` counts, unless it is all hex.
"""

import argparse
import functools
import hashlib
import json
import logging
import os
import re
import stat
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud.firestore_v1.base_query import FieldFilter

from config.record_wal_duplicate import MERGE_TARGET_FIELD, RETAINED_DONORS_FIELD
from database.go_conversation_purge import GO_SESSION_BINDING, merge_end
from database.owner_edit_fields import OWNER_EDIT_FIELDS
from scripts.complete_half_deleted_conversations import _aware, runtime_bindings, runtime_client, runtime_digest

FIELDS = {'uid', 'conversation_id', 'marked_at', 'reviewed_at', 'mode', 'cleared'}
MAX_LIST_AGE = timedelta(hours=24)
# Traces of a person's own edit, or of another conversation that took over its recordings. Tested, never printed.
OWN_EDITS = (*OWNER_EDIT_FIELDS, 'updated_at')
# A person or a machine wrote these, and only the row's own write time can say when.
UNSTAMPED = ('calendar_event', 'capture_group_exclusions')
SIGNS = (
    *('history_unknown', 'row_written', 'new_speech', 'reprocessed', 'task_changed', 'event_confirmed', 'visibility'),
    *('memory_by_person', 'memory_changed', 'original_unproven', *OWN_EDITS, *UNSTAMPED),
)
# The person's own later change always wins.
CLEARABLE = frozenset(SIGNS) - {'new_speech', 'memory_by_person', 'task_changed'}
# With one of ``NO_PROOF``, nobody can show that these were set before the request.
NO_PROOF = {'row_written', 'history_unknown'}
UNDATED = {'visibility', 'event_confirmed', *OWN_EDITS, *UNSTAMPED}
ROW_FIELDS = (
    *('deleted', 'sync_merged_into', 'merge_job_id', 'recording', 'claims', 'v3_recording_ids', 'recording_pieces'),
    *('sync_merged_from', 'v3_refined', 'external_data.merge_metadata'),
    *('visibility', 'created_at', 'finished_at'),
    *('structured.events', 'structured.action_items', 'user_corrections_compressed', *OWN_EDITS, *UNSTAMPED),
)
TASK_TIMES = ('created_at', 'updated_at', 'completed_at')
TASK_LIMIT = 200
COUNTED = ('ready', 'accepted', 'accepted_without_job', 'accepted_not_finished', 'erased')
# A recording with one of these is unfinished, or part of something else.
NOT_ITS_OWN = ('v3_pending', 'v3_backfill_run', 'sync_merged_into', MERGE_TARGET_FIELD)
# The runner looks for the originals of a conversation in these places.
ORIGINALS = ('raw-sync', 'raw-mobile-batch')
# These batch tables hold nearly every row of an account, so of them only the rows that lead to a conversation are read.
LARGE_TABLES = ('jobs', 'results', 'artifacts', 'intakes')
# Where the purge looks for the id of a conversation in a row.
NAME_FIELDS = (
    *('conversation_id', 'item.conversation_id', 'source_conversation_id'),
    *('projection_binding.target_conversation_id', 'projection.conversation_id'),
)
NAME_LISTS = ('conversation_ids', 'source_conversation_ids', 'source_alias_fallback.prior_dependencies')
# Firestore has no index for these. Such a row, or one with an id made from its time, is found by the time of the speech.
NOT_INDEXED = {
    ('jobs', 'source_conversation_ids'),
    ('results', 'projection.conversation_id'),
    ('artifacts', 'conversation_ids'),
}
AROUND_THE_SPEECH = timedelta(hours=6)
VALUES_PER_QUERY = 30


class Refused(Exception):
    """The run must not start or go on. The text never holds an id."""


class Found(NamedTuple):
    state: str
    signs: tuple[str, ...] = ()
    memories: int = 0
    originals: int = 0
    # For ``ready``: the row and marker times that ``accept_deletion`` must meet.
    reviewed: tuple[datetime, datetime] | None = None


class Memory(NamedTuple):
    id: str
    shared: bool
    changed_at: datetime
    by_person: bool


class Unit(NamedTuple):
    """Rows that the batch purge takes together: the conversations they name, and what a derived id is made of."""

    names: set[str]
    captures: list[dict]

    def add(self, row: dict) -> None:
        self.names.update(_named(row))
        if row.get('projection_binding') and 'capture_at' in row:
            self.captures.append({name: row[name] for name in ('projection_binding', 'capture_at')})


class Upload(NamedTuple):
    """An intake row by itself, the units that it lists, and whether the purge never trims it."""

    row: Unit
    units: list[tuple]
    whole: bool


class Batch(NamedTuple):
    units: dict[tuple, Unit]
    uploads: list[Upload]
    # Where each original upload went, as far as a row says. None stands for a part that no row accounts for.
    files: dict[str, set[str | None]]


class Original(NamedTuple):
    name: str
    links: set[str] | None  # None if they cannot be read


class Reach(NamedTuple):
    """The ids the check looks at, those only this conversation uses, and the listed donors."""

    names: set[str]
    own: set[str]
    donors: set[str]  # the finished recordings count too
    in_go: bool  # whether Go Batch has a session for any of the names
    spoken: tuple[datetime, datetime] | None


class Account:
    """What a check reads once per account, because each of these names many conversations."""

    def __init__(self, client, uid: str):
        self.client, self.uid = client, uid

    @functools.cached_property
    def history(self) -> list:
        return live_history(self.client, self.uid)

    @functools.cached_property
    def small_tables(self) -> list[tuple]:
        return small_batch_tables(self.uid)

    @functools.cached_property
    def originals(self) -> list[Original]:
        return original_uploads(self.uid)

    @functools.cached_property
    def unnamed(self) -> set[str]:
        return {one.name for one in self.originals if one.links is not None and not one.links}


def private_text(path: str) -> str:
    file = Path(path)
    if not file.is_file() or stat.S_IMODE(file.stat().st_mode) & 0o077:
        raise Refused('input files must exist and be readable by their owner only')
    return file.read_text()


def account_list(path: str, expected: int, *, fresh: bool) -> str:
    """The raw text. An account is listed if its id occurs anywhere in it, so an odd format cannot hide one."""
    text = private_text(path)
    age = datetime.now(timezone.utc) - datetime.fromtimestamp(Path(path).stat().st_mtime, timezone.utc)
    if fresh and not timedelta(minutes=-1) <= age <= MAX_LIST_AGE:
        raise Refused('the exclusion list is older than 24 hours or dated in the future')
    if listed_ids(text) != expected:
        raise Refused('an account list does not name the expected number of accounts')
    return text


def account_lists(args) -> tuple[str, str, str | None]:
    exclusions = account_list(args.exclusions, args.exclusion_ids, fresh=True)
    return exclusions, account_list(args.protected, args.protected_ids, fresh=False), cleared_accounts(args)


def cleared_accounts(args) -> str | None:
    """The raw text, one account id per line and nothing else: here a loose match would erase more, not less."""
    if args.cleared_accounts is None:
        return None
    text = account_list(args.cleared_accounts, args.cleared_account_ids, fresh=False)
    if not all(map(is_account_id, text.splitlines())):
        raise Refused('the file of cleared accounts must hold one account id per line and nothing else')
    return text


def is_account_id(word: str) -> bool:
    """It can be one. A digest cannot: it is all hex, or 43 characters of base64."""
    return bool(re.fullmatch(r'[A-Za-z0-9_-]{20,42}', word)) and not re.fullmatch('[0-9a-fA-F]+', word)


def listed_ids(text: str) -> int:
    return len(set(filter(is_account_id, re.split(r'[^A-Za-z0-9_-]+', text))))


def load_targets(path: str) -> list[dict]:
    targets = json.loads(private_text(path))
    if not isinstance(targets, list) or not targets:
        raise Refused('the target list is empty')
    for target in targets:
        if set(target) != FIELDS or not target['uid'] or not target['conversation_id']:
            raise Refused('a target has missing or unknown fields')
        if not isinstance(target['cleared'], list) or not set(target['cleared']) <= CLEARABLE:
            raise Refused('a target clears a check that cannot be cleared')
        for name in ('marked_at', 'reviewed_at'):
            target[name] = datetime.fromisoformat(target[name])
            if target[name].tzinfo is None:
                raise Refused(f'{name} needs a UTC offset')
        if target['reviewed_at'] > datetime.now(timezone.utc):
            raise Refused('reviewed_at is in the future')
    if len({(target['uid'], target['conversation_id']) for target in targets}) != len(targets):
        raise Refused('a target is listed twice')
    return targets


def _time(value) -> datetime | None:
    """None if it cannot be read. That counts as later than the request."""
    return value if isinstance(value, datetime) else None


def _feeds_others(row: dict, conversation_id: str) -> bool:
    """A hidden recording holds the audio of the cards that its claims name. What cannot be read counts as one."""
    claims = row.get('claims')
    if row.get('recording') not in (None, False) or not isinstance(claims, (list, type(None))):
        return True
    return any(not isinstance(claim, dict) or claim.get('conversation_id') != conversation_id for claim in claims or ())


def _reprocess_times(user, conversation_id: str) -> list[datetime | None]:
    """When a new summary or an app run was asked for. The time of the row does not always show it."""
    row = user.collection('conversations').document(conversation_id)
    claims = row.collection('processing_retry_claims').select(['created_at']).stream()
    return [_time((claim.to_dict() or {}).get('created_at')) for claim in claims]


def _tasks(user, conversation_id: str) -> list | None:
    """The tasks of this conversation, or None if there are too many. Their text is not requested."""
    query = user.collection('action_items').where(filter=FieldFilter('conversation_id', '==', conversation_id))
    tasks = list(query.select([*TASK_TIMES, 'provenance']).limit(TASK_LIMIT).stream())
    return None if len(tasks) == TASK_LIMIT else tasks


def _task_times(tasks: list, known_since: datetime) -> list[datetime | None]:
    rows = [task.to_dict() or {} for task in tasks]
    return [_written(task, known_since) for task in tasks] + [
        _time(row[name]) for row in rows for name in TASK_TIMES if row.get(name) is not None
    ]


def _task_names_others(task, conversation_id: str) -> bool:
    """Its sources can be of other kinds too. A source that cannot be read counts as another conversation."""
    sources = (task.to_dict() or {}).get('provenance') or []
    return not isinstance(sources, list) or any(
        not isinstance(source, dict) or source.get('kind') == 'conversation' and source.get('id') != conversation_id
        for source in sources
    )


def _merged(user, marker: dict, row: dict, conversation_id: str) -> bool:
    """Whether other recordings became part of it: by itself, by the person, or as v3 cards."""
    by_person = (row.get('external_data') or {}).get('merge_metadata')
    if row.get('sync_merged_from') or row.get('v3_refined') or by_person or marker.get('has_merged_sources'):
        return True
    donors = user.collection('conversations').where(filter=FieldFilter('sync_merged_into', '==', conversation_id))
    return bool(list(donors.select(['sync_merged_into']).limit(1).stream()))


def _reach(user, row: dict, conversation_id: str) -> Reach:
    from database.conversations_v3 import AUDIO_PURGE_DONORS_FIELD, AUDIO_PURGE_GO_SOURCES_FIELD

    donor_lists = (RETAINED_DONORS_FIELD, AUDIO_PURGE_DONORS_FIELD)
    lists = ('sync_merged_from', AUDIO_PURGE_GO_SOURCES_FIELD, *donor_lists)
    times = ('started_at', 'created_at', 'finished_at')
    fields = ['recording', 'status', 'claims', 'deleted', GO_SESSION_BINDING, *NOT_ITS_OWN, *lists, *times]

    @functools.cache
    def read(name: str) -> dict:
        return user.collection('conversations').document(name).get(field_paths=fields).to_dict() or {}

    reached, own, donors = {conversation_id}, {conversation_id}, set()
    pieces = [piece.get('recording_id') for piece in row.get('recording_pieces') or []]
    for recording_id in {*(row.get('v3_recording_ids') or []), *pieces} - {None}:
        recording = read(recording_id)
        if _feeds_others({'claims': recording.get('claims')}, conversation_id):
            continue
        listed = {name for field in lists for name in recording.get(field) or []}
        reached |= {recording_id, *listed}
        donors.update(*(recording.get(field) or [] for field in donor_lists))
        finished = recording.get('recording') and recording.get('status') == 'completed'
        if finished:
            donors.add(recording_id)
        if finished and not any(recording.get(field) for field in NOT_ITS_OWN):
            own |= {recording_id, *(name for name in listed if _leads_to(name, recording_id, read))}
    rows = [read(name) for name in reached]
    ends = [value for one in rows for value in (one.get('started_at') or one.get('created_at'), one.get('finished_at'))]
    ends = [value for value in ends if isinstance(value, datetime)]
    spoken = (min(ends), max(ends)) if ends else None
    return Reach(reached, own, donors, any(one.get(GO_SESSION_BINDING) for one in rows), spoken)


def _leads_to(name: str, recording_id: str, read) -> bool:
    """Whether a merged row belongs to this recording only."""
    row = read(name)
    if row.get('claims') or row.get('v3_backfill_run') or row.get(MERGE_TARGET_FIELD) not in (None, recording_id):
        return False
    return merge_end(name, row, read, stop=recording_id) == recording_id


def _still_owed(client, user, uid: str, conversation_id: str) -> bool:
    """Whether a purge of its batch rows, or of the audio of a recording that it gave up, has not run yet."""
    from database.conversation_batch_purge_jobs import COLLECTION

    jobs = client.collection(COLLECTION).where(filter=FieldFilter('conversation_id', '==', conversation_id))
    if any(uid in (job.to_dict() or {}).values() for job in jobs.select(['uid', 'go_owner']).stream()):
        return True
    recordings = user.collection('conversations').where(filter=FieldFilter('v3_audio_purge_pending', '==', True))
    return any(
        span.get('conversation_id') == conversation_id
        for recording in recordings.select(['deleted_spans']).stream()
        for span in (recording.to_dict() or {}).get('deleted_spans') or []
    )


def _write_unknown(snapshot, known_since: datetime) -> bool:
    return snapshot.create_time == snapshot.update_time <= known_since


def _written(snapshot, known_since: datetime) -> datetime:
    """The last write, or the beginning of time if it says nothing."""
    return datetime.min.replace(tzinfo=timezone.utc) if _write_unknown(snapshot, known_since) else snapshot.update_time


def state(
    client, target: dict, excluded: str, protected: str, compared: str | None, account: Account, known_since: datetime
) -> Found:
    """What this conversation is now. The account is read only if nothing about the row or the lists stops it."""
    from database.account_deletion_policy import account_deletion_blocks_access, normalize_account_deletion_status
    from database.conversation_batch_purge_jobs import TOMBSTONES, erasure_job_ref
    from database.conversations import has_created_calendar_events
    from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted
    from utils.batch_pipeline.missing_target_placement_guard import user_edited

    uid, conversation_id = target['uid'], target['conversation_id']
    user = client.collection('users').document(uid)
    marker = user.collection(TOMBSTONES).document(conversation_id).get(field_paths=['deleted_at', 'has_merged_sources'])
    row = user.collection('conversations').document(conversation_id).get(field_paths=list(ROW_FIELDS))
    owed = erasure_job_ref(client, uid, conversation_id).get(field_paths=['due_at']).exists
    data = row.to_dict() or {}
    if marker.exists and not row.exists:
        unfinished = owed or _still_owed(client, user, uid, conversation_id)
        return Found('accepted_not_finished' if unfinished else 'erased')
    if data.get('sync_merged_into') or data.get('merge_job_id'):
        return Found('merged')
    if data.get('deleted') is True:
        return Found('accepted' if owed else 'accepted_without_job')
    if owed:
        return Found('job_already_owed')
    if not marker.exists:
        return Found('no_marker')
    if uid in protected:
        return Found('protected')
    if uid in excluded:
        return Found('excluded')
    wipe = client.collection('account_deletions').document(uid).get(field_paths=['wipe_status'])
    status = normalize_account_deletion_status(
        marker_exists=wipe.exists, raw_status=(wipe.to_dict() or {}).get('wipe_status')
    )
    if account_deletion_blocks_access(status):
        return Found('account_deletion')
    try:
        assert_account_deletion_permitted(uid)
    except LegalHoldActive:
        return Found('held')
    if target['mode'] != 'cascade':
        return Found('unknown_mode')
    marked_at = (marker.to_dict() or {}).get('deleted_at')
    if not isinstance(marked_at, datetime) or marked_at != target['marked_at']:
        return Found('marker_changed')
    if _feeds_others(data, conversation_id):
        return Found('feeds_other_conversations')
    if _merged(user, marker.to_dict() or {}, data, conversation_id):
        return Found('has_merged_sources')
    # The slow reads come first, so a memory, a task or a new summary that arrives during them is still seen.
    originals = account.originals
    reach = _reach(user, data, conversation_id)
    reached, own = reach.names, reach.own
    taken = [one for one in originals if one.links is None or one.links & reached]
    batch = batch_rows(account, reach, {one.name for one in taken})
    learned = memories(client, target, account.history)
    tasks = _tasks(user, conversation_id)
    if tasks is None:
        return Found('too_many_tasks')
    inside = data.get('structured') or {}
    inner = [task.get(name) for task in inside.get('action_items') or [] for name in TASK_TIMES]
    written = {
        'row_written': [_written(row, known_since)],
        'reprocessed': _reprocess_times(user, conversation_id),
        'task_changed': [*_task_times(tasks, known_since), *(_time(value) for value in inner if value is not None)],
        'memory_by_person': [memory.changed_at for memory in learned if memory.by_person],
        'memory_changed': [memory.changed_at for memory in learned if not memory.by_person],
    }
    if any(value and value > target['reviewed_at'] for values in written.values() for value in values):
        return Found('changed_since_review')
    if _reach(user, data, conversation_id) != reach:
        return Found('changed_since_review')
    if not reach.donors <= own:
        return Found('feeds_other_conversations')
    if any(memory.shared for memory in learned):
        return Found('shared_memories')
    if any(_task_names_others(task, conversation_id) for task in tasks):
        return Found('shared_tasks')
    if any(one.links is None or not (one.links | batch.files.get(one.name, set())) - {None} <= own for one in taken):
        return Found('shares_original_upload')
    if _shares_rows(batch, reached, own):
        return Found('shares_batch_rows')
    signs = {name for name, values in written.items() if any(value is None or value > marked_at for value in values)}
    if marked_at < known_since and _write_unknown(row, known_since):
        signs.add('history_unknown')
    if reach.in_go or any(None in (batch.files.get(one.name) or {None}) for one in taken):
        signs.add('original_unproven')
    if row.update_time > marked_at or 'history_unknown' in signs:
        signs.update(name for name in UNSTAMPED if data.get(name))
    # A row made or spoken after the request is another conversation under the same id.
    times = [data.get('created_at'), data.get('finished_at')]
    if any(not isinstance(value, datetime) or value > marked_at for value in times):
        signs.add('new_speech')
    if has_created_calendar_events(inside):
        signs.add('event_confirmed')
    if data.get('visibility') not in (None, 'private'):
        signs.add('visibility')
    signs.update(name for name in OWN_EDITS if data.get(name))
    # An empty list of corrections is stored packed, which is not empty.
    if not user_edited({name: data.get(name) for name in ('user_corrections', 'user_corrections_compressed')}, uid):
        signs.discard('user_corrections')
    signs -= set(target['cleared']) - (UNDATED if signs & NO_PROOF else set())
    if signs:
        return Found('used_after_request', tuple(sorted(signs)))
    if compared is not None and uid not in compared.splitlines():
        return Found('account_not_cleared')
    tied = [name for name in account.unnamed if batch.files.get(name) and batch.files[name] <= own]
    return Found('ready', (), len({memory.id for memory in learned}), len(tied), (row.update_time, marked_at))


def _shares_rows(batch: Batch, reached: set[str], own: set[str]) -> bool:
    """Whether the batch purge would take a row that also names another conversation."""

    def names(unit: Unit) -> set[str]:
        return unit.names | _derived(unit, reached)

    units = {key: names(unit) for key, unit in batch.units.items()}
    if any(one & reached and not one <= own for one in units.values()):
        return True
    for upload in batch.uploads:
        itself, parts = names(upload.row), [units[key] for key in upload.units if key in units]
        found = [bool(part & reached) for part in parts]
        # If the row itself names nothing reached, the purge only takes those units out of it, unless none is left.
        if itself & reached or any(found) and (upload.whole or all(found)):
            if not itself.union(*parts) <= own:
                return True
    return False


def _derived(unit: Unit, reached: set[str]) -> set[str]:
    """The purge also finds a row by an id that it makes from the time of the capture."""
    from database.batch_pipeline_purge import row_belongs

    return {one for one in reached if any(row_belongs(capture, one) for capture in unit.captures)}


def _named(value) -> set[str]:
    """Every conversation that a batch row names, at any depth."""
    if isinstance(value, list):
        return set().union(*map(_named, value))
    found: set[str] = set()
    for key, inner in value.items() if isinstance(value, dict) else ():
        if key.endswith('conversation_id'):
            found.add(inner)
        elif key.endswith('conversation_ids') or key in ('prior_dependencies', 'new_memories', 'updated_memories'):
            found.update(inner or [])
        else:
            found |= _named(inner)
    return found - {None, ''}


def _segment(table: str, name: str, row: dict) -> str | None:
    """The unit of a row. A purge that finds the job or the result of one also takes its artifacts and projections."""
    if table in ('jobs', 'results'):
        return name
    return row.get('segment_id') if table in ('artifacts', 'projections') else None


def small_batch_tables(uid: str) -> list[tuple]:
    """Every row of the account in the other tables that a purge by conversation looks at: (namespace, table, id, row)."""
    from database import batch_pipeline_privacy_queries as queries
    from database._client import get_data_plane_firestore_client
    from database.batch_pipeline_conversation_purge import DEPENDENT_TABLES, DISCOVER_TABLES
    from database.batch_pipeline_privacy import privacy_owner_key
    from database.batch_pipeline_purge import NAMESPACES

    client, key, rows = get_data_plane_firestore_client(), privacy_owner_key(uid), []
    for namespace in NAMESPACES:
        for table in (*DISCOVER_TABLES, *DEPENDENT_TABLES):
            after = None
            while table not in LARGE_TABLES and (
                page := queries.owner_documents(client, namespace, table, key, after=after)
            ):
                after = page[-1]
                rows += [(namespace, table, snapshot.id, snapshot.to_dict() or {}) for snapshot in page]
    return rows


def _large_batch_tables(
    client, namespace: str, uid: str, reach: Reach, files: set[str], known: set[str]
) -> list[tuple]:
    """The rows of the large tables that lead to these conversations or files, and every row of their units.

    ``known`` are the units that the small tables tie to the conversations.
    """
    from database.batch_pipeline_privacy import privacy_owner_key

    key, rows = privacy_owner_key(uid), {}

    def keep(table: str, found, by_id: bool = False) -> None:
        for snapshot in found:
            row = snapshot.to_dict() or {}
            # The purge takes the job and the result of a unit by their id. It does not ask whose they are.
            if row and by_id or row.get('owner_key') == key or table == 'artifacts' and row.get('owner_id') == uid:
                rows[(table, snapshot.id)] = row

    def groups(values) -> list[list]:
        ordered = sorted(values)
        return [ordered[start : start + VALUES_PER_QUERY] for start in range(0, len(ordered), VALUES_PER_QUERY)]

    def find(table: str, field: str, op: str, values) -> None:
        for some in groups(values):
            keep(table, client.collection(f'{namespace}_{table}').where(filter=FieldFilter(field, op, some)).stream())

    def in_uploads(read: Callable[[dict], list[str]]) -> set[str]:
        return {one for (table, _), row in rows.items() if table == 'intakes' for one in read(row)}

    def units(names: set[str] | None = None) -> set[str]:
        found = {_segment(table, name, row) for (table, name), row in rows.items() if not names or _named(row) & names}
        return found - {None}

    def whole(segments: set[str]) -> None:
        for table in ('jobs', 'results'):
            for some in groups(segments):
                documents = [client.collection(f'{namespace}_{table}').document(one) for one in some]
                keep(table, client.get_all(documents), by_id=True)
        find('artifacts', 'segment_id', 'in', segments)

    if reach.spoken:
        since, until = reach.spoken[0] - AROUND_THE_SPEECH, reach.spoken[1] + AROUND_THE_SPEECH
        jobs = client.collection(f'{namespace}_jobs').where(filter=FieldFilter('owner_key', '==', key))
        jobs = jobs.where(filter=FieldFilter('merge_pending', 'in', [False, True]))
        jobs = jobs.where(filter=FieldFilter('capture_at', '>=', since.timestamp()))
        jobs = jobs.where(filter=FieldFilter('capture_at', '<=', until.timestamp()))
        keep('jobs', jobs.order_by('capture_at').order_by('segment_id').stream())
    for table in LARGE_TABLES:
        for fields, op in ((NAME_FIELDS, 'in'), (NAME_LISTS, 'array_contains_any')):
            for field in fields:
                if (table, field) not in NOT_INDEXED:
                    find(table, field, op, reach.names)
    find('intakes', 'raw_capture_paths', 'array_contains_any', files)
    followed, read, opened = set(), set(), set(files)
    follow = known | units()
    while True:  # an upload can lead to one more unit of the conversation, and that one to its other uploads
        whole(follow - read)
        find('intakes', 'segment_ids', 'array_contains_any', follow)
        find('intakes', 'raw_capture_paths', 'array_contains_any', in_uploads(_files) - opened)
        opened |= in_uploads(_files)
        beside = in_uploads(_parts) - read - follow
        whole(beside)
        read |= follow | beside
        followed |= follow
        follow = units(reach.names) - followed
        if not follow:
            break
    return [(namespace, table, name, row) for (table, name), row in rows.items()]


def _files(upload: dict) -> list[str]:
    return upload.get('raw_capture_paths') or []


def _parts(upload: dict) -> list[str]:
    return upload.get('segment_ids') or []


def batch_rows(account: Account, reach: Reach, files: set[str]) -> Batch:
    """The rows that a purge of these conversations would take, and those that say where these files went."""
    from database._client import get_data_plane_firestore_client
    from database.batch_pipeline_purge import INTAKE_RECORD_WAL_KINDS, NAMESPACES

    client, rows = get_data_plane_firestore_client(), list(account.small_tables)
    for namespace in NAMESPACES:
        named = [(table, name, row) for at, table, name, row in rows if at == namespace and _named(row) & reach.names]
        known = {_segment(*one) for one in named} - {None}
        rows += _large_batch_tables(client, namespace, account.uid, reach, files, known)
    units: dict[tuple, Unit] = defaultdict(lambda: Unit(set(), []))
    for namespace, table, name, row in rows:
        if table != 'intakes':
            segment = _segment(table, name, row)
            units[(namespace, segment) if segment else (namespace, table, name)].add(row)
    uploads, went = [], defaultdict(set)
    for namespace, table, _, row in rows:
        if table != 'intakes':
            continue
        parts = [(namespace, segment) for segment in _parts(row)]
        upload = Upload(Unit(set(), []), parts, row.get('kind') in INTAKE_RECORD_WAL_KINDS)
        upload.row.add(row)
        uploads.append(upload)
        for path in _files(row):
            named = [units[part].names if part in units else set() for part in parts]
            went[path] |= upload.row.names.union(*(names or {None} for names in named))
    return Batch(dict(units), uploads, dict(went))


def original_uploads(uid: str) -> list[Original]:
    """Each stored version of an original upload of the account."""
    from utils.other.storage import get_private_cloud_sync_bucket

    bucket = get_private_cloud_sync_bucket()
    return [
        Original(blob.name, _links(blob.metadata or {}))
        for prefix in ORIGINALS
        for blob in bucket.list_blobs(prefix=f'{prefix}/{uid}/', versions=True)
    ]


def _links(metadata: dict) -> set[str] | None:
    """The conversations that an original names, or None if that cannot be read."""
    try:
        links = json.loads(metadata.get('conversation_ids', '[]'))
    except (TypeError, ValueError):
        return None
    if not isinstance(links, list) or not all(isinstance(link, str) for link in links):
        return None
    one = metadata.get('conversation_id')
    if one == 'multiple' and len(links) < 2:
        return None
    return {*links, one} - {None, '', 'unknown', 'multiple'}


def live_history(client, uid: str) -> list:
    """The person's memories in the older store, as the cascade reads them."""
    from utils.memory.memory_service import MemoryService

    return MemoryService(db_client=client).history.all_live(uid)


def memories(client, target: dict, history: list) -> list[Memory]:
    """Every memory that names this conversation as a source, in both stores. One memory can be in both."""
    from models.product_memory import MemoryItemStatus
    from utils.memory.product_memory_read_service import fetch_authoritative_product_memory_items_for_source

    conversation_id, found = target['conversation_id'], []
    for item in fetch_authoritative_product_memory_items_for_source(target['uid'], conversation_id, db_client=client):
        here = [conversation_id in (evidence.source_id, evidence.conversation_id) for evidence in item.evidence]
        if item.status != MemoryItemStatus.tombstoned and any(here):
            by_person = item.user_asserted or (item.promotion or {}).get('user_review') is not None
            found.append(Memory(item.memory_id, not all(here), item.updated_at, by_person))
    for memory in (record.memory for record in history):
        here = [item.source_type == 'conversation' and item.source_id == conversation_id for item in memory.evidence]
        if memory.conversation_id == conversation_id or any(here):
            shared = memory.conversation_id not in (None, conversation_id) or not all(here)
            # Every row of this store says ``reviewed``, so that flag says nothing. Old times can lack a zone.
            by_person = memory.manually_added or memory.edited or memory.user_review is not None
            found.append(Memory(memory.id, shared, _aware(memory.updated_at), by_person))
    return found


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        # The usual message repeats the argument, which can be an id.
        self.exit(2, 'refused: unknown or incomplete arguments\n')


def _count(text: str) -> int:
    if int(text) < 1:
        raise ValueError
    return int(text)


def _past(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None or moment > datetime.now(timezone.utc):
        raise ValueError
    return moment


def main(argv=None) -> int:
    parser = QuietParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--targets', required=True)
    parser.add_argument('--originals-bucket', required=True, help='the bucket that the runner erases originals from')
    parser.add_argument('--writes-known-since', type=_past, required=True, help='see above, with a UTC offset')
    parser.add_argument('--exclusions', required=True, help='account ids that must not be erased, under 24 hours old')
    parser.add_argument('--exclusion-ids', type=_count, required=True, help='how many accounts that list must name')
    parser.add_argument('--protected', required=True, help='account ids that this tool may never erase')
    parser.add_argument('--protected-ids', type=_count, required=True, help='how many accounts that list must name')
    parser.add_argument('--cleared-accounts', help='the only accounts --execute may erase from, one id per line')
    parser.add_argument('--cleared-account-ids', type=_count, help='how many accounts that file must name')
    parser.add_argument('--execute', action='store_true', help='accept the erasure of each ready conversation')
    parser.add_argument('--confirm', help='digest printed by a check with the same list and runtime')
    parser.add_argument('--limit', type=_count, default=1, help='most conversations to accept in this run')
    parser.add_argument('--pause', type=float, default=5.0, help='seconds between two conversations')
    args = parser.parse_args(argv)
    if (args.cleared_accounts is None) != (args.cleared_account_ids is None) or not 0 <= args.pause <= 3600:
        parser.error('')
    # The shared readers log account and memory ids.
    logging.disable(logging.CRITICAL)
    try:
        return run(args)
    except Refused as error:
        print(f'refused: {error}', file=sys.stderr)
    except KeyboardInterrupt:
        print('interrupted: run the check again', file=sys.stderr)
    except Exception as error:  # noqa: BLE001 - Firestore errors can name a document path, so only the type is printed
        print(f'failed: {type(error).__name__}', file=sys.stderr)
    finally:
        logging.disable(logging.NOTSET)
    return 2


def run(args) -> int:
    from database._client import get_data_plane_firestore_client
    from database.account_deletion_marker import account_deletion_firestore_client
    from utils.other.storage import private_cloud_sync_bucket

    if args.execute and args.cleared_accounts is None:
        raise Refused('--execute needs --cleared-accounts and --cleared-account-ids')
    # In another place the checks for shared files and rows would find nothing.
    if not os.getenv('OMI_FIRESTORE_DATA_PLANE_PROJECT', '').strip():
        raise Refused('this runtime must set OMI_FIRESTORE_DATA_PLANE_PROJECT')
    if args.originals_bucket != private_cloud_sync_bucket:
        raise Refused('this runtime reads the originals from another bucket than --originals-bucket')
    targets, lists = load_targets(args.targets), account_lists(args)
    client, holds = runtime_client(), account_deletion_firestore_client()
    if (client.project, client._database) != (holds.project, holds._database):
        raise Refused('conversations and legal holds are in different databases')
    accounts = {target['uid']: Account(client, target['uid']) for target in targets}
    found = [state(client, target, *lists, accounts[target['uid']], args.writes_known_since) for target in targets]
    # Only of accounts from which something was or would be erased.
    counted = {target['uid'] for target, one in zip(targets, found) if one.state in COUNTED}
    bindings = runtime_bindings(client)
    seen = json.dumps([targets, lists, args.writes_known_since, found], sort_keys=True, default=str).encode()
    digest = runtime_digest({**bindings, 'seen': hashlib.sha256(seen).hexdigest()})
    states, signs = Counter(one.state for one in found), Counter(sign for one in found for sign in one.signs)
    print(f'project={bindings["firestore_project"]} database={bindings["firestore_database"]} digest={digest}')
    print(f'batch_project={get_data_plane_firestore_client().project}')
    print(f'exclusion_ids={listed_ids(lists[0])} protected_ids={listed_ids(lists[1])}')
    print(f'cleared_account_ids={"not given" if lists[2] is None else listed_ids(lists[2])}')
    print(f'conversations={len(targets)} people={len({target["uid"] for target in targets})}')
    print(f'states={json.dumps(states, sort_keys=True)}')
    print(f'signs={json.dumps(signs, sort_keys=True)}')
    print(f'memories_of_ready={sum(one.memories for one in found)}')
    unnamed = sum(len(accounts[uid].unnamed) for uid in counted)
    print(f'originals_without_conversation_id={unnamed} of_ready={sum(one.originals for one in found)}')
    if not args.execute:
        return 0

    from database import conversation_tombstones
    from utils.conversations.deletion_batch_purge import accepts_conversation_deletes

    if args.confirm != digest:
        raise Refused('--confirm is not the digest of a check that found the same')
    if not accepts_conversation_deletes():
        raise Refused('this runtime cannot dispatch the erasure')
    ready = [target for target, one in zip(targets, found) if one.state == 'ready'][: args.limit]
    done, committing = 0, False
    try:
        for target in ready:
            if done:
                time.sleep(args.pause)
            now = state(client, target, *lists, Account(client, target['uid']), args.writes_known_since)
            if now.state != 'ready':
                raise Refused(f'a conversation became {now.state} after the check')
            if account_lists(args) != lists:
                raise Refused('an account list changed after the check')
            committing = True
            conversation_tombstones.accept_deletion(
                target['uid'], target['conversation_id'], expected_exists=True, reviewed=now.reviewed
            )
            done, committing = done + 1, False
    finally:
        # A lost reply can hide a commit, so the last one stays unknown until the next check.
        print(f'accepted={done}' + (' last=unknown, run the check again' if committing else ''))
    return 0 if done else 1


if __name__ == '__main__':
    raise SystemExit(main())
