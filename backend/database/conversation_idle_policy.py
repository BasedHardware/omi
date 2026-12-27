"""Server-owned idle conversation marker and write fences."""

from datetime import datetime
from typing import Any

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
# Home's reason for a placed row hidden by ``scripts/missing_target_release.py --undo``.
UNDO_HIDE_REASON = 'placement_undone'
# ``finished_at`` is stored on an overview claim as the end of the speech the title covers, so the run's report can
# count a title that a later piece of its chain never reached.
CLAIM_FIELDS = [
    'idle_backlog',
    'structured.title',
    'structured.title_provenance',
    'deleted',
    'home_hidden',
    'home_hidden_reason',
    'finished_at',
]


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
        row = ref.get(field_paths=CLAIM_FIELDS, transaction=tx).to_dict() or {}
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
            and not (
                retried
                and (row.get('home_hidden') or row.get('home_hidden_reason') in (HOME_GATE_REASON, UNDO_HIDE_REASON))
            )
            and (row.get('structured') or {}).get('title_provenance') == 'server_minimum'
        )
        if claim:
            patch: dict[str, Any] = {'idle_backlog.title_attempted': True}
            if retried:
                patch['idle_backlog.title_attempts'] = attempts + 1
                patch['idle_backlog.title_claimed_through'] = row.get('finished_at')
            tx.update(ref, patch)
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
    # Automatic idle writes never own Home visibility set by --undo or the Home gate.
    for field in ('home_hidden', 'home_hidden_reason', 'home_list_visible'):
        payload.pop(field, None)
    return True
