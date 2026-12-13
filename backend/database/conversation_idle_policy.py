"""Server-owned idle conversation marker and write fences."""

from datetime import datetime

from google.cloud import firestore
from models.finalization_owner import python_owns_finalization

# Title calls a marker that keeps the overview (missing-target placement's rows) may claim: each automatic
# trigger may claim one while the stand-in title is still there, so a failed call or a write the next sync
# append fenced out is retried, never more than this.
OVERVIEW_TITLE_ATTEMPTS = 3


def _idle_first_open_marker(row, cid):
    marker = row.get('idle_backlog') or {}
    if cid and marker.get('conversation_id') == cid and marker.get('mode') == 'title_emoji_full_on_open':
        return marker
    return None


def idle_open_available(row, cid):
    marker = _idle_first_open_marker(row, cid)
    return marker is not None and marker.get('opened_at') is None


def idle_open_claim_at(row, cid) -> datetime | None:
    opened_at = (_idle_first_open_marker(row, cid) or {}).get('opened_at')
    return opened_at if isinstance(opened_at, datetime) else None


def idle_processing_policy(uid, conversation_id, *, claim_title):
    from database._client import get_firestore_client

    client = get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def read(tx):
        snapshot = ref.get(
            field_paths=['idle_backlog', 'structured.title', 'structured.title_provenance', 'deleted'], transaction=tx
        )
        row = snapshot.to_dict() or {}
        marker = row.get('idle_backlog') or {}
        if row.get('deleted') or marker.get('conversation_id') != conversation_id:
            return None, False
        attempts = marker.get('title_attempts') or 0
        retried = marker.get('overview') is True
        claim = (
            claim_title
            and marker.get('mode') in ('title_emoji', 'title_emoji_full_on_open')
            and not marker.get('opened_at')
            and (attempts < OVERVIEW_TITLE_ATTEMPTS if retried else not marker.get('title_attempted'))
            and (row.get('structured') or {}).get('title_provenance') == 'server_minimum'
        )
        if claim:
            tx.update(
                ref,
                {
                    'idle_backlog.title_attempted': True,
                    **({'idle_backlog.title_attempts': attempts + 1} if retried else {}),
                },
            )
        return marker, claim

    return read(client.transaction())


def deferred_reacquirable(row):
    return (
        python_owns_finalization(row)
        and row.get('status') in {'processing', 'completed'}
        and not row.get('discarded')
        and not row.get('deleted')
        and row.get('deferred') is True
    )


def preserve_idle_processing_write(existing, payload):
    marker = existing.get('idle_backlog') or {}
    if not marker or marker.get('opened_at') is not None:
        return False
    structured = existing.get('structured') or {}
    if structured.get('title_provenance') != 'server_minimum' and structured.get('title'):
        payload['structured'] = structured
    return True
