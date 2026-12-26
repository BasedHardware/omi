"""Live, owner-scoped conversation visibility checks."""

from collections.abc import Iterable, Mapping
from typing import Any

from google.api_core.exceptions import Aborted, DeadlineExceeded, GoogleAPICallError, InvalidArgument, RetryError
from google.cloud.firestore_v1 import FieldFilter

from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.observability.fallback import record_fallback
from utils.other.list_budget import LIST_READ_MIN_RPC_SECONDS, ListReadBudget, ListReadBudgetExhausted

BATCH_READ_SECONDS = 2.0


class ConversationMarkersUnavailable(RuntimeError):
    """The requested set of conversations could not be checked completely."""

    @property
    def budget_or_timeout(self) -> bool:
        return isinstance(self.__cause__, (ListReadBudgetExhausted, DeadlineExceeded, TimeoutError))


def _marker_timeout(budget: ListReadBudget | None, *, standard_tail: bool = False) -> float:
    if budget is None:
        return 2.0
    # Recompute before each RPC, including after a nonempty probe. Allow
    # slow reads past 2 s while leaving time for a retry and row preparation.
    # Standard deadline queries skip the probe and can use the remaining time.
    remaining = budget.remaining_seconds
    timeout = min(BATCH_READ_SECONDS, remaining) if standard_tail else remaining / 2
    if timeout < LIST_READ_MIN_RPC_SECONDS:
        raise ListReadBudgetExhausted('deadline')
    return timeout


class McpReadBudget(ListReadBudget):
    """Carry the card prefilter to its projection once, never to a subsequent hydration."""

    def __init__(self, *, track_list: bool = False, **kwargs):
        super().__init__(**kwargs)
        self._cards: dict[tuple[str, str], bool] = {}
        self._checked_since: float | None = None
        self.track_list = track_list
        self._dependencies: dict[tuple[str, str], tuple[set[str], set[str]]] = {}

    def start_visibility_check(self) -> None:
        if self._checked_since is None:
            self._checked_since = self._clock()

    def needs_refresh(self) -> bool:
        self.check()
        return self._checked_since is not None and self._clock() - self._checked_since >= 5.0

    def remember_projection(self, uid: str, cid: str, keys: set[str], deleted: set[str]) -> None:
        # A later hydration replaces the dependencies of the earlier, transcript-free view.
        self._dependencies[uid, cid] = keys, keys & deleted

    def newly_hidden(self, uid: str, shown: set[str]) -> set[str]:
        """One fresh pass over only the markers behind the admitted response."""
        from database._client import get_firestore_client

        if not shown or not self.needs_refresh():
            return set()
        if any((uid, cid) not in self._dependencies for cid in shown):
            raise MarkerReadUnavailable('Missing visibility check')
        checks = {cid: self._dependencies[uid, cid] for cid in shown}
        keys = set[str]().union(*(refs for refs, _ in checks.values()))
        marked = deleted_ids(uid, keys, client=get_firestore_client(), budget=self)
        return {cid for cid, (refs, previous) in checks.items() if (refs & marked) - previous}

    def remember_cards(self, uid: str, keys: list[str], deleted: set[str]) -> None:
        self._cards.update({(uid, key): key in deleted for key in keys})

    def take_cards(self, uid: str) -> dict[str, bool]:
        cards, self._cards = self._cards, {}
        return {key: marked for (owner, key), marked in cards.items() if uid == owner}


class InvalidConversationReference(ConversationMarkersUnavailable):
    """A stored reference cannot name a conversation. Asking again gives the same answer."""


class MarkerReadUnavailable(ConversationMarkersUnavailable):
    """A deletion-marker lookup failed, as distinct from an unreadable source."""


class PartialMarkerCheck(MarkerReadUnavailable):
    """Only IDs in fully checked batches have a known deletion status."""

    def __init__(self, checked: set[str], deleted: set[str]):
        super().__init__('Conversation visibility unavailable')
        self.checked = checked
        self.deleted = deleted


def changes_protection_level(row: Mapping[str, Any]) -> bool:
    """Whether a protection-level change covers this conversation. A shared one keeps its level; a deleted
    one, or one with the pre-pairing mark, is answered as missing."""
    return not (row.get('deleted') or row.get('visibility') in ('public', 'shared') or is_pre_pairing_quarantined(row))


def marker_ids(conversation_id: str, stored_id: object = None) -> list[str]:
    """The ids a deletion marker can have: the document id, and the stored id if it can name a document."""
    if isinstance(stored_id, str) and stored_id and stored_id != conversation_id and '/' not in stored_id:
        return [conversation_id, stored_id]
    return [conversation_id]


def deleted_in(transaction, user_ref, conversation_id: str, stored_id: object = None) -> bool:
    """Whether a marker exists, under the document id or the stored id, in a transaction before it writes."""
    markers = user_ref.collection('deleted_conversations')
    try:
        return any(
            markers.document(marker_id).get(transaction=transaction).exists
            for marker_id in marker_ids(conversation_id, stored_id)
        )
    except (Aborted, InvalidArgument):
        raise  # A contended or expired transaction is run again by its caller.
    except (GoogleAPICallError, RetryError) as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc


def has_markers(uid: str, *, client=None, budget=None, timeout_limit: float = 2.0) -> bool:
    """Probe before reusing responses that no longer carry source references."""
    from database._client import db
    from database.firestore_retry import FIRESTORE_NO_RETRY

    if not uid:
        raise ConversationMarkersUnavailable('Invalid owner')
    client = db if client is None else client
    try:
        markers = client.collection('users').document(uid).collection('deleted_conversations')
        if budget is not None:
            budget.charge()
        timeout = timeout_limit if budget is None else min(timeout_limit, budget.remaining_seconds / 2)
        if timeout <= 0:
            raise MarkerReadUnavailable()
        return bool(list(markers.select([]).limit(1).stream(retry=FIRESTORE_NO_RETRY, timeout=timeout)))
    except Exception as exc:
        raise MarkerReadUnavailable('Conversation visibility unavailable') from exc


def read_mcp_documents(uid, client, refs, fields, budget):
    """For a single detail, fetch the card and its marker in the same BatchGet before decoding."""
    from database.firestore_retry import FIRESTORE_NO_RETRY
    from utils.other.list_budget import budgeted_get_all

    fields = list(dict.fromkeys(fields))
    if not isinstance(budget, McpReadBudget) or len(refs) != 1:
        return budgeted_get_all(client, refs, budget, field_paths=fields), False

    card = refs[0]
    marker = client.collection('users').document(uid).collection('deleted_conversations').document(card.id)
    budget.start_visibility_check()
    docs = []
    for attempt in range(2):
        timeout = min(BATCH_READ_SECONDS, budget.rpc_timeout())
        budget.charge(2)
        try:
            docs = list(client.get_all([card, marker], field_paths=fields, retry=FIRESTORE_NO_RETRY, timeout=timeout))
            break
        except (GoogleAPICallError, RetryError, TimeoutError) as exc:
            if attempt:
                raise MarkerReadUnavailable('Conversation visibility unavailable') from exc
    budget.check()
    found = {doc.reference.path: doc for doc in docs}
    if len(docs) != 2 or found.keys() != {card.path, marker.path} or type(found[marker.path].exists) is not bool:
        raise MarkerReadUnavailable('Incomplete detail read')
    if found[marker.path].exists:
        return [], True
    budget.remember_cards(uid, [card.id], set())
    return [found[card.path]], True


def deleted_ids(
    uid: str,
    ids: Iterable[object],
    *,
    client=None,
    budget=None,
    batch_get: bool = False,
    read_deadline=None,
    timeout_limit: float = 2.0,
    card_prefilter: bool = False,
) -> set[str]:
    from database._client import db
    from database.firestore_retry import FIRESTORE_NO_RETRY
    from utils.observability.home_reads import marker_retry

    unique: dict[str, None] = {}
    for key in ids:
        if not uid or not isinstance(key, str) or not key or '/' in key:
            raise InvalidConversationReference('Invalid conversation reference')
        unique[key] = None
    if not unique:
        return set()
    keys = list(unique)
    client = db if client is None else client
    # A wall timeout during verification must not look like an empty page.
    if budget is not None:
        budget.visibility_pending = True
    markers = client.collection('users').document(uid).collection('deleted_conversations')
    # For larger batches a fresh, empty collection
    # proves absence for the whole batch without billing every missing key.
    probe = not batch_get and len(keys) >= 10 and (budget is None or budget.remaining_documents > len(keys))
    # For a full Home page with historical deletions, point misses would
    # double billed reads. Query document IDs in groups of at most 30.
    grouped = not batch_get and budget is not None and len(keys) >= 10
    large_page_budget = budget if budget is not None and budget.large_conversation_page else None
    if large_page_budget is not None and large_page_budget.remaining_seconds <= BATCH_READ_SECONDS:
        probe = False
    standard_tail = (
        budget is not None and budget.standard_conversation_page and budget.remaining_seconds <= BATCH_READ_SECONDS
    )
    if budget is not None and standard_tail:
        budget.used_deadline_queries = True
        # A standard page needs at most two queries for its usual 50 IDs.
        # Skip the extra probe, without switching to a slower point-read stream.
        probe = False
        grouped = True
    mcp = isinstance(budget, McpReadBudget)
    if isinstance(budget, McpReadBudget):
        budget.start_visibility_check()
        # A document-name query bills hits (one read minimum), not every missing marker.
        probe = False
        grouped = len(keys) > (2 if card_prefilter else 1)
    deleted: set[str] = set()
    start = 0
    while start < len(keys):
        for attempt in range(2):
            # An expired transcript parent cannot authorize even a retry.
            limit = min(timeout_limit, read_deadline.remaining()) if read_deadline is not None else timeout_limit
            try:
                retry_batch = attempt and not probe
                if probe:
                    timeout = min(limit, _marker_timeout(budget))
                    if attempt:
                        marker_retry()
                    if not has_markers(uid, client=client, budget=budget, timeout_limit=timeout):
                        if budget is not None:
                            budget.visibility_pending = False
                        return set()
                    probe = False
                    if read_deadline is not None:
                        limit = min(limit, read_deadline.remaining())
                # A slow probe or earlier group can leave too little time for
                # sequential queries. Batch only the still-unverified suffix.
                if large_page_budget is not None and large_page_budget.remaining_seconds <= BATCH_READ_SECONDS:
                    probe = grouped = False
                size = 30 if grouped else 100
                batch = keys[start : start + size]
                refs = [markers.document(key) for key in batch]
                timeout = min(limit, _marker_timeout(budget, standard_tail=standard_tail))
                if budget is not None:
                    # Reserve the worst case including retries before issuing the query.
                    budget.charge(len(refs))
                if retry_batch:
                    marker_retry()
                if grouped:
                    query = markers.where(filter=FieldFilter('__name__', 'in', refs)).select([])
                    hits = list(query.stream(retry=FIRESTORE_NO_RETRY, timeout=timeout))
                    if mcp and any(hit.exists is not True for hit in hits):
                        raise MarkerReadUnavailable()
                    found = {hit.id for hit in hits}
                    if len(found) != len(hits) or not found.issubset(batch):
                        raise MarkerReadUnavailable()
                    deleted.update(found)
                else:
                    snapshots = client.get_all(refs, field_paths=['id'], retry=FIRESTORE_NO_RETRY, timeout=timeout)
                    seen = {}
                    for snapshot in snapshots:
                        if snapshot.id in seen or type(snapshot.exists) is not bool:
                            raise MarkerReadUnavailable()
                        seen[snapshot.id] = snapshot.exists
                    if seen.keys() != set(batch):
                        raise MarkerReadUnavailable()
                    deleted.update(key for key, exists in seen.items() if exists)
                start += len(batch)
                break
            except Exception as exc:
                if read_deadline is not None:
                    read_deadline.remaining()
                if mcp and (attempt or isinstance(exc, ListReadBudgetExhausted)):
                    if isinstance(exc, ListReadBudgetExhausted):
                        raise
                    raise MarkerReadUnavailable('Conversation visibility unavailable') from exc
                if attempt or isinstance(exc, ListReadBudgetExhausted):
                    if start and budget is not None:
                        raise PartialMarkerCheck(set(keys[:start]), deleted) from exc
                    if isinstance(exc, ConversationMarkersUnavailable):
                        # Preserve the probe's timeout cause for verified-prefix recovery.
                        raise
                    raise MarkerReadUnavailable('Conversation visibility unavailable') from exc
                timed_out = isinstance(exc, (DeadlineExceeded, TimeoutError)) or (
                    isinstance(exc, ConversationMarkersUnavailable) and exc.budget_or_timeout
                )
                if large_page_budget is not None and grouped and timed_out:
                    # Spend the existing retry on an independent BatchGet.
                    # A timeout never proves that any of these keys is absent.
                    probe = grouped = False
                    record_fallback(
                        component='firestore_read',
                        from_mode='marker_query',
                        to_mode='batch_get',
                        reason='timeout',
                        outcome='degraded',
                    )
    if isinstance(budget, McpReadBudget):
        budget.check()
        if card_prefilter:
            budget.remember_cards(uid, keys, deleted)
    if budget is not None:
        budget.visibility_pending = False
    return deleted
