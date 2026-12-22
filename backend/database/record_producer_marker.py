"""Rollback inventory marker for pushd producer tokens (custody rev 3, SCA-8598; built by SCA-8610).

``record_upload_sessions`` is a map, which Firestore cannot query by sub-field. So every write of
that map also writes ``record_pushd_tokens_held`` in the same transaction: ``True`` while any
``producer_engine: "pushd"`` token remains, and deleted (never ``False``) once none does, so
ordinary rows never gain an index entry. pushd sets it in its own mint transaction; every Python
writer adds ``**pushd_marker_patch(row, sessions)`` beside its literal ``record_upload_sessions`` key.
A row that never held a pushd token is written exactly as before.

- Undercount is impossible: only pushd mints pushd tokens, and it sets the marker when it does.
- Overcount only delays rollback (fail-closed): the inventory reconcile re-reads such rows.
"""

from google.cloud import firestore

PUSHD_TOKENS_HELD = 'record_pushd_tokens_held'


def holds_pushd_token(sessions) -> bool:
    return isinstance(sessions, dict) and any(
        isinstance(token, dict) and token.get('producer_engine') == 'pushd' for token in sessions.values()
    )


def pushd_marker_patch(row, sessions) -> dict:
    """The marker field to write with ``sessions`` over ``row``; empty when the row never held one."""
    if holds_pushd_token(sessions):
        return {PUSHD_TOKENS_HELD: True}
    if isinstance(row, dict) and PUSHD_TOKENS_HELD in row:
        return {PUSHD_TOKENS_HELD: firestore.DELETE_FIELD}
    return {}
