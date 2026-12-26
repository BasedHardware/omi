"""A person's own deletion also erases the words that Go hid from the deleted conversations.

Go keeps the words that an earlier deletion hid apart from every conversation
(``docs/listen_pusher_pipeline/sync-and-recovery.md``), so a merge, a clean-up or a lost conversation cannot take them.
The routes where a person deletes a conversation owe this command, in the commit of the deletion mark (``by_owner`` in
``conversation_tombstones``). Nothing else may: the purge notices of ``go_conversation_purge`` do not touch these words.

A card can share its recording with other cards. The words hidden from the recording go when the last one is deleted.
Until workerd has the command, no words of the person are brought back (``settle``).
"""

import hashlib
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

from config.go_batch import workerd_url
from database.go_conversation_purge import GO_SESSION_BINDING, merge_end
from database.privacy_check_metrics import HIDDEN_DELETIONS, observe_hidden_deletions_pending

logger = logging.getLogger(__name__)

# Older code reads neither the field nor rows that have only it.
DUE = 'hidden_delete_due_at'
# workerd's MaxHiddenDeletions.
PAGE = 50
RETRY_MIN, RETRY_MAX = timedelta(minutes=5), timedelta(hours=6)
# What is read here of a conversation. A donor's row can still hold its whole transcript.
FIELDS = (
    'id',
    'status',
    'deleted',
    'sync_merged_into',
    'sync_merged_from',
    'external_data',
    'recording',
    'claims',
    'v3_pending',
    'v3_backfill_run',
    'v3_backfill_deleted_copies',
)

Read = Callable[[str], dict]


def _ids(values: Iterable[Any]) -> list[str]:
    """The ids that workerd accepts, once each."""
    return [
        value
        for value in dict.fromkeys(v for v in values if isinstance(v, str))
        if 0 < len(value) <= 256
        and value == value.strip()
        and value not in ('.', '..')
        and not set(value) & set('/\0\r\n')
    ]


def _sources(row: dict) -> list[str]:
    """What was merged into this row. An automatic merge lists its sources there, and a manual one in its metadata."""
    external = row.get('external_data')
    merge = external.get('merge_metadata') if isinstance(external, dict) else None
    merge = merge if isinstance(merge, dict) else {}
    lists = ('source_conversation_ids', 'earlier_source_ids', 'absorbed_source_ids')
    return _ids([*(row.get('sync_merged_from') or []), *(cid for name in lists for cid in merge.get(name) or [])])


def _reader(client: Any, uid: str, ids: Iterable[str] = ()) -> Read:
    """Reads each of the person's conversations once, and ``ids`` in one call. An empty row is one that is gone."""
    conversations = client.collection('users').document(uid).collection('conversations')
    refs = [conversations.document(cid) for cid in ids]
    rows = (
        {found.id: found.to_dict() or {} for found in client.get_all(refs, field_paths=FIELDS, timeout=3)}
        if refs
        else {}
    )

    def read(cid: str) -> dict:
        if cid not in rows:
            rows[cid] = conversations.document(cid).get(field_paths=FIELDS, timeout=3).to_dict() or {}
        return rows[cid]

    return read


def lineage(client: Any, uid: str, conversation_id: str, row: dict) -> list[str]:
    """What was merged into this conversation, also what its sources had taken in before.

    A manual merge removes its sources, so it keeps this list for them (``absorbed_source_ids``).
    """
    sources = _sources(row)
    if not sources:
        return []
    read = _reader(client, uid, sources)
    here = [cid for cid in sources if merge_end(cid, read(cid), read, stop=conversation_id) == conversation_id]
    return list(dict.fromkeys([*sources, *(earlier for cid in here for earlier in _sources(read(cid)))]))


def _jobs(client: Any) -> Any:
    from database.conversation_batch_purge_jobs import COLLECTION

    return client.collection(COLLECTION)


def owe(writer: Any, client: Any, uid: str, conversation_id: str, row: dict) -> None:
    """Owe the command for a conversation that its owner deletes, in the commit that marks it as deleted.

    ``row`` is what that commit read. A repeated delete adds to what the first one owes, because the row can be gone.
    """
    if not _ids([conversation_id]) or not (workerd_url() or row.get(GO_SESSION_BINDING)):
        return
    lists = {
        'merged': lineage(client, uid, conversation_id, row),
        'recordings': _ids(
            [*(row.get('v3_recording_ids') or []), *(p.get('recording_id') for p in row.get('recording_pieces') or [])]
        ),
    }
    key = hashlib.sha256(f'hidden-speech\x00{uid}\x00{conversation_id}'.encode()).hexdigest()
    writer.set(
        _jobs(client).document(key),
        {
            'go_owner': uid,
            'conversation_id': conversation_id,
            DUE: firestore.SERVER_TIMESTAMP,
            **{name: firestore.ArrayUnion(ids) for name, ids in lists.items() if ids},
        },
        merge=True,
    )


def _with_sources(read: Read, owner: str, sources: list[str]) -> list[str]:
    """The conversation and those merged into it, except one that lives or that now belongs to another live one."""
    return [
        owner,
        *(source for source in sources if merge_end(source, read(source), read, stop=owner) in (owner, None)),
    ]


def _merging(row: dict) -> bool:
    """A manual merge still holds this conversation. It ends with the merged one, or comes back."""
    return row.get('status') == 'merging' and not row.get('deleted')


def _emptied(read: Read, rid: str) -> list[str] | None:
    """The ids of a recording that has no conversation left, or none if it has one. None: that is not settled yet."""
    row, owner = read(rid), rid
    if row.get('deleted') and row.get('sync_merged_into'):
        owner = merge_end(rid, row, read) or rid
        row = read(owner)
    if row and not row.get('deleted'):
        claims = [read(claim['conversation_id']) for claim in row.get('claims') or []]
        if not row.get('recording') or any(card and not card.get('deleted') and not _merging(card) for card in claims):
            return []
        # The undo of a backfill can still show it again, but not once a person has deleted one of its cards.
        restorable = row.get('v3_backfill_run') and not row.get('v3_backfill_deleted_copies')
        # The cut of a deleted card and the builder can still change what it shows.
        if claims or row.get('v3_pending') or restorable or row.get('status') != 'completed':
            return None
    return _ids([rid, *_with_sources(read, owner, _sources(row))])


def _run(client: Any, snapshot: Any) -> bool:
    """Send one command. True when nothing is left to do for it."""
    from database.batch_go_privacy import push_hidden_speech_deletion

    job = snapshot.to_dict()
    uid = job['go_owner']
    outcome = 'failed'
    try:
        merged = job.get('merged') or []
        read = _reader(client, uid, merged)
        emptied = [_emptied(read, rid) for rid in job.get('recordings') or []]
        waits = None in emptied or any(_merging(read(cid)) for cid in merged)
        ids = _with_sources(read, job['conversation_id'], merged)
        ids = list(dict.fromkeys([*ids, *(cid for found in emptied for cid in found or [])]))
        # workerd checks for a legal hold where it erases. Until then it only keeps the words from coming back.
        if all(push_hidden_speech_deletion(uid, ids[at : at + PAGE]) for at in range(0, len(ids), PAGE)):
            outcome = 'waiting' if waits else 'done'
    except Exception as error:  # noqa: BLE001 - it stays owed, and the others still go
        logger.warning('hidden speech deletion failed (%s)', type(error).__name__)
    HIDDEN_DELETIONS.labels(outcome).inc()

    # A repeated delete that commits meanwhile is still owed.
    version = client.write_option(last_update_time=snapshot.update_time)
    now = datetime.now(timezone.utc)
    try:
        if outcome == 'done':
            snapshot.reference.delete(option=version, timeout=3, retry=None)
            return True
        wait = min(max((now - snapshot.create_time) / 10, RETRY_MIN), RETRY_MAX)
        snapshot.reference.update({DUE: now + wait}, option=version, timeout=3, retry=None)
    except (FailedPrecondition, NotFound):
        pass
    return False


def reconcile(limit: int = 50, budget_seconds: float = 15) -> int:
    """Send the commands that are due. How many are done."""
    if not workerd_url():
        return 0
    from database._client import get_firestore_client

    client = get_firestore_client()
    due = _jobs(client).where(filter=firestore.FieldFilter(DUE, '<=', datetime.now(timezone.utc))).order_by(DUE)
    done, started = 0, time.monotonic()
    for snapshot in list(due.limit(limit).stream(timeout=3, retry=None)):
        if time.monotonic() - started >= budget_seconds:
            break
        done += _run(client, snapshot)
    observe_hidden_deletions_pending(_jobs(client), DUE)
    return done


def settle(client: Any, uid: str) -> bool:
    """Send what this person's deletions still owe. While something is owed nothing may be brought back: False."""
    owed = [
        snapshot
        for snapshot in _jobs(client).where(filter=firestore.FieldFilter('go_owner', '==', uid)).stream()
        if DUE in (snapshot.to_dict() or {})
    ]
    return all([_run(client, snapshot) for snapshot in owed])
