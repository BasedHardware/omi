"""Live, owner-scoped conversation visibility checks."""

from collections.abc import Iterable


class ConversationMarkersUnavailable(RuntimeError):
    """The requested set of conversations could not be checked completely."""


def deleted_ids(uid: str, ids: Iterable[object], *, client=None, budget=None) -> set[str]:
    from database._client import db
    from database.firestore_retry import FIRESTORE_NO_RETRY

    unique: dict[str, None] = {}
    for key in ids:
        if not uid or not isinstance(key, str) or not key or '/' in key:
            raise ConversationMarkersUnavailable('Invalid conversation reference')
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
    probe = len(keys) >= 10 and (budget is None or budget.remaining_documents > len(keys))
    deleted = set()
    for start in range(0, len(keys), 100):
        batch = keys[start : start + 100]
        refs = [markers.document(key) for key in batch]
        for attempt in range(2):
            try:
                timeout = 2.0 if budget is None else min(2.0, budget.remaining_seconds / 2)
                if timeout <= 0:
                    raise ConversationMarkersUnavailable()
                if probe:
                    if budget is not None:
                        budget.charge()
                    exists = list(markers.select([]).limit(1).stream(retry=FIRESTORE_NO_RETRY, timeout=timeout))
                    if not exists:
                        if budget is not None:
                            budget.visibility_pending = False
                        return set()
                    probe = False
                if budget is not None:
                    # Charge missing documents and retries too.
                    budget.charge(len(refs))
                snapshots = client.get_all(refs, field_paths=['id'], retry=FIRESTORE_NO_RETRY, timeout=timeout)
                seen = {}
                for snapshot in snapshots:
                    if snapshot.id in seen or type(snapshot.exists) is not bool:
                        raise ConversationMarkersUnavailable()
                    seen[snapshot.id] = snapshot.exists
                if seen.keys() != set(batch):
                    raise ConversationMarkersUnavailable()
                deleted.update(key for key, exists in seen.items() if exists)
                break
            except Exception as exc:
                if attempt:
                    raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    if budget is not None:
        budget.visibility_pending = False
    return deleted
