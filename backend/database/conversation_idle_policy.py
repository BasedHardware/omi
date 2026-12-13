"""Server-owned idle conversation marker and write fences."""

from datetime import datetime, timezone

from google.cloud import firestore
from models.finalization_owner import python_owns_finalization

# Title calls a marker that keeps the overview (missing-target placement's rows) may claim: each automatic
# trigger may claim one while the stand-in title is still there, so a failed call or a write the next sync
# append fenced out is retried, never more than this.
OVERVIEW_TITLE_ATTEMPTS = 3
# Home's reason for a row under the word minimum (v3 visibility.project; assignment_policy.gate_placed_home for a
# placed row). Such a row claims no title until its chain lands: a title now would describe the first piece only,
# and replacing the stand-in ends every later claim.
HOME_GATE_REASON = 'below_word_minimum'
# How long a claimed title call may still be running: an operator retitle waits this long after the last claim.
TITLE_CLAIM_LEASE_SECONDS = 600
# The row's fields a title claim reads. ``finished_at`` is stored on an overview claim as the end of the speech
# the title covers, so the run's listing can flag a title a later piece of its chain never reached.
CLAIM_FIELDS = ['idle_backlog', 'structured.title', 'structured.title_provenance', 'deleted', 'home_hidden_reason']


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
        row = ref.get(field_paths=[*CLAIM_FIELDS, 'finished_at'], transaction=tx).to_dict() or {}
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
            and not (retried and row.get('home_hidden_reason') == HOME_GATE_REASON)
            and (row.get('structured') or {}).get('title_provenance') == 'server_minimum'
        )
        if claim:
            tx.update(
                ref,
                {
                    'idle_backlog.title_attempted': True,
                    **(_overview_claim(attempts + 1, row, datetime.now(timezone.utc)) if retried else {}),
                },
            )
        return marker, claim

    return read(client.transaction())


def _overview_claim(attempts: int, row: dict, now: datetime) -> dict:
    return {
        'idle_backlog.title_attempts': attempts,
        'idle_backlog.title_claimed_at': now,
        'idle_backlog.title_claimed_through': row.get('finished_at'),
    }


def claim_operator_title(uid, conversation_id, *, now: datetime | None = None) -> bool:
    """The operator retitle of a placed row (``scripts/missing_target_placement_rows.py --retitle``) takes the
    title claim as an automatic trigger does: only over the stand-in title, never under the Home gate, and not
    while a call claimed in the last ``TITLE_CLAIM_LEASE_SECONDS`` may still run. It spends every automatic
    attempt, so no automatic call starts after it."""
    from database._client import get_firestore_client

    now = now or datetime.now(timezone.utc)
    client = get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def claim(tx):
        row = ref.get(field_paths=[*CLAIM_FIELDS, 'finished_at'], transaction=tx).to_dict() or {}
        marker = row.get('idle_backlog') or {}
        claimed = marker.get('title_claimed_at')
        if (
            row.get('deleted')
            or marker.get('conversation_id') != conversation_id
            or marker.get('overview') is not True
            or row.get('home_hidden_reason') == HOME_GATE_REASON
            or (row.get('structured') or {}).get('title_provenance') != 'server_minimum'
            or (isinstance(claimed, datetime) and (now - claimed).total_seconds() < TITLE_CLAIM_LEASE_SECONDS)
        ):
            return False
        attempts = max(marker.get('title_attempts') or 0, OVERVIEW_TITLE_ATTEMPTS)
        tx.update(ref, {'idle_backlog.title_attempted': True, **_overview_claim(attempts, row, now)})
        return True

    return claim(client.transaction())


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
