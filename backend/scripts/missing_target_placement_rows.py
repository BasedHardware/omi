#!/usr/bin/env python3
# LIFECYCLE: permanent
"""After each pilot step: one owner's conversations of a missing-target placement run, and their titles.

    python scripts/missing_target_placement_rows.py --uid <uid> --run <run id> [--retitle]

Every placed row should get a title and a summary (``structured.overview``). A row is ``titled``; ``waiting`` (under
the Home word minimum, so its title call waits for the rest of its chain); or ``untitled`` (listed on Home with no
summary: its title calls failed, were fenced out, or no automatic trigger came after a failure). Read-only unless
``--retitle``, which makes one company title call per untitled row through minimal redrive's operator title path
(title and overview, fenced on the row's sync revision). Prints counts and the untitled rows' ids, never text.
Change note: backend/docs/listen_pusher_pipeline/changes/2026-12-13-missing-live-target-placement.md.
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google.cloud.firestore_v1.base_query import FieldFilter

from config.batch_pipeline import PLACEMENT_RUN_FIELD
from database._client import get_firestore_client
from database.conversation_idle_policy import HOME_GATE_REASON
from utils.sync.minimal_redrive import title_new_conversation

FIELDS = ['structured.overview', 'home_hidden_reason', 'deleted']
# More rows than one owner's run can hold in the pilot; a full page is reported, never silently cut.
PAGE = 1000


def run_rows(client, uid: str, run: str) -> list[dict] | None:
    """The owner's rows this run created (automatic single-field index); None on a full page."""
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter(PLACEMENT_RUN_FIELD, '==', run))
        .select(FIELDS)
        .limit(PAGE)
    )
    rows = [dict(doc.to_dict() or {}, id=doc.id) for doc in query.stream()]
    return None if len(rows) >= PAGE else rows


def status(row: dict) -> str | None:
    if row.get('deleted'):
        return None
    if (row.get('structured') or {}).get('overview'):
        return 'titled'
    return 'waiting' if row.get('home_hidden_reason') == HOME_GATE_REASON else 'untitled'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--uid', required=True)
    parser.add_argument('--run', required=True)
    parser.add_argument('--retitle', action='store_true')
    args = parser.parse_args(argv)
    rows = run_rows(get_firestore_client(), args.uid, args.run)
    if rows is None:
        print(f'refused: more than {PAGE} rows')
        return 2
    by_status = {row['id']: status(row) for row in rows}
    print(dict(Counter(value for value in by_status.values() if value)))
    untitled = sorted(cid for cid, value in by_status.items() if value == 'untitled')
    for conversation_id in untitled:
        print('untitled', conversation_id)
    if args.retitle:
        print(dict(Counter(title_new_conversation(args.uid, conversation_id) for conversation_id in untitled)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
