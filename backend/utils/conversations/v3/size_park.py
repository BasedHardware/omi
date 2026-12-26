"""Attribute a failed v3 projection to its pending seed using the actual loader graph."""

from datetime import datetime

from config.deleted_time import cut_spans


def reached(starts, recordings, existing, planned, neighbours=None):
    """Every loaded document ``starts`` reach through claims and time neighbours (recording -> row) and sources (row -> recording)."""
    rows = {**existing, **{row['id']: row for row in planned}}
    seen, frontier = set(), set(starts)
    while frontier:
        doc = frontier.pop()
        if doc in seen:
            continue
        seen.add(doc)
        claims = (recordings.get(doc) or {}).get('claims') or ()
        frontier.update(c.get('conversation_id') for c in claims if isinstance(c, dict) and c.get('conversation_id'))
        frontier.update((neighbours or {}).get(doc, ()))
        row = rows.get(doc) or {}
        frontier.update(row.get('v3_recording_ids') or ())
        frontier.update(p['recording_id'] for p in row.get('recording_pieces') or () if p.get('recording_id'))
    return seen


def indirect_head(page, commit, oversized):
    """Only a single pending recording and its completed closure, with no independent loader roots."""
    if page.seeds != (1, 0) or len(page.pending_ids) != 1 or page.independent or page.fenced:
        return None
    recordings, existing, _ = commit
    (seed,) = page.pending_ids
    if oversized not in existing or not existing[oversized].get('v3_derived'):
        return None
    if {rid for rid, row in recordings.items() if row.get('v3_pending')} != {seed}:
        return None
    if page.quarantined.intersection(recordings):
        return None
    for row in (*recordings.values(), *existing.values()):
        if (
            row.get('status') != 'completed'
            or row.get('deleted')
            or row.get('discarded')
            or cut_spans(row)
            or row.get('sync_merged_into')
            or row.get('_v3_unreadable')
            or row.get('v3_unlocked')
            or not isinstance(row.get('started_at'), datetime)
            or not isinstance(row.get('finished_at'), datetime)
            or row['started_at'].tzinfo is None
            or row['finished_at'].tzinfo is None
            or row['finished_at'] < row['started_at']
        ):
            return None
    # Use the stored graph. A planned edge cannot prove which seed made the loader read this row.
    closure = reached((seed,), recordings, existing, (), page.neighbours)
    if oversized not in closure or not closure <= recordings.keys() | existing.keys():
        return None
    return seed
