"""Whether the conversations that stored text was made from may still be used.

A deleted conversation has a marker. A merged one names the conversation that took over its words (``sync_merged_into``),
on its own row or, once that row is gone, on its marker. Such a source lives on under the other id. An automatic merge
also leaves a marker, and that one names no other conversation, so the row is asked too.
"""

from collections.abc import Iterable
from enum import Enum
from typing import Any, NamedTuple

from google.api_core.exceptions import Aborted, GoogleAPICallError, InvalidArgument, RetryError

from database._client import get_firestore_client
from database.conversation_markers import ConversationMarkersUnavailable, marker_ids
from database.conversation_sources import names_a_document
from database.firestore_retry import FIRESTORE_NO_RETRY
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.fragment_visibility import SETTLING_FIELDS
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

BATCH = 100
MAX_MERGES = 16
READ_SECONDS = 2.0
# What ``is_visible_conversation`` looks at, with the lock, the stored id and the merge.
ROW_FIELDS = sorted(
    {
        'id',
        'deleted',
        'sync_merged_into',
        'is_locked',
        'status',
        'discarded',
        'recording',
        'home_hidden_reason',
        'pre_pairing_quarantined',
        'dream_duplicate_of',
        'sync_bridge_pending',
        'sync_relevance',
        'sync_relevance_user_kept',
        'relevance_decision',
        'has_photos',
        'user_title',
        'starred',
        'folder_user_set',
        'started_at',
        'finished_at',
        'structured.title_provenance',
        *SETTLING_FIELDS,
    }
)
# Another try can help. Anything else, such as a damaged row, stays as it is.
TEMPORARY = (GoogleAPICallError, RetryError, ConversationMarkersUnavailable, ListReadBudgetExhausted, TimeoutError)


class SourcesUnavailable(ConversationMarkersUnavailable):
    """Nobody can say now whether a source still exists. The app answers with a retryable 503."""


class State(Enum):
    live = 'live'
    hidden = 'hidden'  # Not shown now: locked, discarded or being rewritten.
    missing = 'missing'  # No row and no marker: removed long ago, or a phone or Mac has not saved it yet.
    gone = 'gone'  # Its owner deleted it, or the conversation that took it over.
    unread = 'unread'


class Source(NamedTuple):
    state: State
    id: str  # The conversation that holds the words now.
    # False if the recording may be someone else's, or if its merges can't be followed to an end.
    reusable: bool = True


def get_all(client, refs, fields, transaction, budget: ListReadBudget | None) -> dict[str, dict]:
    if not refs:
        return {}
    options: dict[str, Any] = {'transaction': transaction} if transaction is not None else {}
    if transaction is None:
        timeout = READ_SECONDS
        if budget is not None:
            budget.charge(len(refs))
            timeout = min(timeout, budget.rpc_timeout() / 2)  # Half, so a slow read leaves time for another try.
        options = {'retry': FIRESTORE_NO_RETRY, 'timeout': timeout}
    snapshots = {s.reference.path: s for s in client.get_all(refs, field_paths=fields, **options)}
    if snapshots.keys() != {ref.path for ref in refs}:
        raise SourcesUnavailable('Incomplete read')
    return {path: snapshot.to_dict() or {} for path, snapshot in snapshots.items() if snapshot.exists}


class Merged(NamedTuple):
    into: str
    reusable: bool


def _look(client, user, keys: list[str], transaction, budget) -> dict[str, Source | Merged]:
    """For each conversation its state, or the conversation it was merged into."""
    from database.conversations import is_visible_conversation

    rows, marks = user.collection('conversations'), user.collection('deleted_conversations')
    refs = [ref for key in keys for ref in (rows.document(key), marks.document(key))]
    found = get_all(client, refs, ROW_FIELDS, transaction, budget)
    stored = {key: found.get(rows.document(key).path) for key in keys}
    # A marker can also carry the id that the row stores.
    others = {key: marker_ids(key, (stored[key] or {}).get('id'))[1:] for key in keys}
    aliases = sorted({alias for ids in others.values() for alias in ids})
    found |= get_all(client, [marks.document(alias) for alias in aliases], ROW_FIELDS, transaction, budget)
    result: dict[str, Source | Merged] = {}
    for key in keys:
        row = stored[key]
        trusted = not is_pre_pairing_quarantined(row)
        mark = next((m for i in [key, *others[key]] if (m := found.get(marks.document(i).path)) is not None), None)
        removed = bool((row or {}).get('deleted'))
        target = (mark or {}).get('sync_merged_into') or (removed and (row or {}).get('sync_merged_into'))
        if target:
            known = isinstance(target, str) and names_a_document(target)
            result[key] = Merged(target, trusted) if known else Source(State.hidden, key, reusable=False)
        elif removed or mark is not None:
            result[key] = Source(State.gone, key)
        elif row is None:
            result[key] = Source(State.missing, key)
        else:
            shown = is_visible_conversation(row) and not (row or {}).get('is_locked')
            result[key] = Source(State.live if shown else State.hidden, key, trusted)
    return result


def _look_or_unread(client, user, keys: list[str], transaction, budget) -> dict[str, Source | Merged]:
    if transaction is not None:
        try:
            return _look(client, user, keys, transaction, budget)
        except (Aborted, InvalidArgument, SourcesUnavailable):
            raise  # A contended or expired transaction is run again by its caller.
        except Exception as error:
            raise SourcesUnavailable('Conversation visibility unavailable') from error
    try:
        return _look(client, user, keys, transaction, budget)
    except ListReadBudgetExhausted:
        return {key: Source(State.unread, key) for key in keys}
    except Exception as error:
        if len(keys) == 1:
            state = State.unread if isinstance(error, TEMPORARY) else State.hidden
            return {keys[0]: Source(state, keys[0], reusable=False)}
    # One conversation that cannot be read must not hide what the others support.
    result: dict[str, Source | Merged] = {}
    for key in keys:
        result |= _look_or_unread(client, user, [key], transaction, budget)
        if all(isinstance(s, Source) and s.state is State.unread for s in result.values()) and len(result) == 3:
            return {key: Source(State.unread, key) for key in keys}  # The database is down, not one row.
    return result


def read(uid: str, ids: Iterable[str], *, client=None, transaction=None, budget=None) -> dict[str, Source]:
    """The state of every cited conversation. In a transaction a failed read raises, outside it is ``unread``."""
    client = get_firestore_client() if client is None else client
    user = client.collection('users').document(uid)
    result = {key: Source(State.hidden, key, reusable=False) for key in ids}
    paths = {key: [key] for key in result if names_a_document(key)}
    refused: set[str] = set()
    for _ in range(MAX_MERGES):
        if not paths:
            break
        keys = sorted({path[-1] for path in paths.values()})
        looked: dict[str, Source | Merged] = {}
        for start in range(0, len(keys), BATCH):
            looked |= _look_or_unread(client, user, keys[start : start + BATCH], transaction, budget)
        ahead = {}
        for key, path in paths.items():
            found = looked[path[-1]]
            if not found.reusable:
                refused.add(key)
            if isinstance(found, Source):
                result[key] = found._replace(reusable=key not in refused)
            elif found.into not in path:
                ahead[key] = [*path, found.into]
        paths = ahead
    return result
