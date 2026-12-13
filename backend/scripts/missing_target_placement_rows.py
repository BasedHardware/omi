#!/usr/bin/env python3
# LIFECYCLE: permanent
"""After each pilot step: one owner's conversations of a missing-target placement run, and their titles.

    python scripts/missing_target_placement_rows.py --uid <uid> --run <run id> [--drained] [--retitle]

Every placed row should be listed on Home with a title and a summary (``structured.overview``). Each row is:

- ``titled``;
- ``titled_early``: titled, then a later piece of its chain joined, so the title covers only the speech before
  that piece (the claim stores the end it covered). Titles are not redone; the chief of staff decides;
- ``waiting``: under the Home word minimum, so off Home and untitled until the rest of its chain lands. After a
  drained step (no admitted unit pending or mid-chain) nothing more lands: with ``--drained`` these rows are
  failures to undo (change note, "List and undo"), and the script exits 1;
- ``untitled``: listed on Home with no summary. Its title calls failed or were fenced out and no automatic
  trigger came after, or its processing took the hold's ``unchanged``, ``late_cap`` or ``immaterial`` outcome,
  which claims no title. ``--retitle`` takes the operator title claim for each (``claim_operator_title``) and
  makes one company title call through minimal redrive's operator title path (title and overview, fenced on the
  row's sync revision).

Read-only unless ``--retitle``. Prints counts and the flagged rows' ids, never text.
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
from database.conversation_idle_policy import HOME_GATE_REASON, claim_operator_title
from utils.sync.minimal_redrive import title_new_conversation

FIELDS = ['structured.overview', 'home_hidden_reason', 'deleted', 'finished_at', 'idle_backlog.title_claimed_through']
# More rows than one owner's run can hold in the pilot; a full page is reported, never silently cut.
PAGE = 1000
FLAGGED = ('titled_early', 'waiting', 'untitled')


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
        through = (row.get('idle_backlog') or {}).get('title_claimed_through')
        finished = row.get('finished_at')
        return 'titled_early' if through is not None and finished is not None and finished > through else 'titled'
    return 'waiting' if row.get('home_hidden_reason') == HOME_GATE_REASON else 'untitled'


def retitle(uid: str, conversation_id: str) -> str:
    if not claim_operator_title(uid, conversation_id):
        return 'not_claimed'  # Titled meanwhile, gated, or a claimed call may still be running.
    return title_new_conversation(uid, conversation_id)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--uid', required=True)
    parser.add_argument('--run', required=True)
    parser.add_argument('--drained', action='store_true', help='the step has drained: waiting rows are failures')
    parser.add_argument('--retitle', action='store_true')
    args = parser.parse_args(argv)
    rows = run_rows(get_firestore_client(), args.uid, args.run)
    if rows is None:
        print(f'refused: more than {PAGE} rows')
        return 2
    by_status = {row['id']: status(row) for row in rows}
    print(dict(Counter(value for value in by_status.values() if value)))
    for flag in FLAGGED:
        for conversation_id in sorted(cid for cid, value in by_status.items() if value == flag):
            print(flag, conversation_id)
    if args.retitle:
        untitled = sorted(cid for cid, value in by_status.items() if value == 'untitled')
        print(dict(Counter(retitle(args.uid, conversation_id) for conversation_id in untitled)))
    if args.drained and 'waiting' in by_status.values():
        print('failed: waiting rows after a drained step; undo them (change note, "List and undo")')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
