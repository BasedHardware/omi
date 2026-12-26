#!/usr/bin/env python3
# LIFECYCLE: one-time
"""SCA-9980: count, or give back, the minutes kept sync sources cost their owners before they were free.

Counting is the default and writes nothing. Writing needs a separate go for one exact count: ``--apply`` must
repeat it as ``--approved UPLOADS:SECONDS``, is refused before the first write when more is found than was
approved, and never returns more than that. Each upload is one transaction with its own receipt, so a rerun
cannot give the same minutes back twice.

``--owners-file`` is a private (0600) JSON list of accounts; it is never printed. The two keep-source settings
must be in the environment exactly as they serve. An account they do not admit, one on the exclusion list, one
under an active legal hold and one whose hold cannot be read are left out and only counted. Output is counts only.

Run it after every worker carries the version that charges nothing, otherwise new charges keep appearing.

    python scripts/return_kept_source_minutes.py --stage prod --since 2026-12-20T00:26:00+00:00 --owners-file FILE
"""

import argparse
from collections import Counter
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.sync_finalize import custody_keep_admission
from database.batch_pipeline_projection import ProjectionStore
from database.batch_pipeline_store import FirestoreStore
from database.kept_source_minutes import check_charge, find_charges, give_back
from database.legal_holds import read_legal_hold


def load_owners(path: str) -> list[str]:
    file = Path(path)
    if file.stat().st_mode & 0o077:
        raise ValueError('owners file must be private (0600)')
    owners = json.loads(file.read_text())
    if not isinstance(owners, list) or not owners or not all(isinstance(uid, str) and uid for uid in owners):
        raise ValueError('owners file must be a list of accounts')
    return sorted(set(owners))


def left_out(uid: str, client) -> str | None:
    """Why this account is not touched, or None. An unreadable hold counts as a hold."""
    if custody_keep_admission(uid) is None:
        return 'accounts_not_admitted'
    try:
        hold = read_legal_hold(uid, firestore_client=client)
    except Exception:
        return 'accounts_hold_unreadable'
    return None if hold is None or hold.get('active') is False else 'accounts_on_hold'


def count(store: ProjectionStore, owners: list[str], since: datetime):
    """Every charge that can be returned, and the counts that describe them. Reads only."""
    charges, report = [], Counter(accounts_checked=len(owners))
    for uid in owners:
        if reason := left_out(uid, store.client):
            report[reason] += 1
            continue
        found, skipped = find_charges(store, uid, since)
        report.update({f'uploads_{reason}': number for reason, number in skipped.items()})
        proven = [charge for charge in found if check_charge(store.client, uid, charge)]
        report['uploads_unproven'] += len(found) - len(proven)
        report['accounts'] += bool(proven)
        charges += [(uid, charge) for charge in proven]
    report['uploads'] = len(charges)
    report['seconds'] = sum(charge.seconds for _, charge in charges)
    return charges, report


def apply(store: ProjectionStore, charges) -> Counter:
    done: Counter = Counter()
    for uid, charge in charges:
        # A hold can start after the count, so it is read again before every write.
        returned = left_out(uid, store.client) is None and give_back(store.client, uid, charge)
        done['uploads_returned' if returned else 'uploads_changed'] += 1
        done['seconds_returned'] += charge.seconds if returned else 0
    return done


def approved_count(value: str) -> tuple[int, int]:
    uploads, seconds = value.split(':')
    return int(uploads), int(seconds)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--stage', choices=('prod', 'dev'), required=True)
    parser.add_argument('--since', type=datetime.fromisoformat, required=True, help='when the setting went live')
    parser.add_argument('--owners-file', required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--approved', type=approved_count, help='UPLOADS:SECONDS of the count that was approved')
    args = parser.parse_args()
    if args.since.tzinfo is None:
        parser.error('--since needs a time zone')
    if args.apply != (args.approved is not None):
        parser.error('--apply and --approved UPLOADS:SECONDS go together')
    if args.stage == 'prod' and (
        os.getenv('FIRESTORE_EMULATOR_HOST')
        or os.getenv('GCP_AGENT_TIER') != ('prod-operator' if args.apply else 'ro-prod')
    ):
        parser.error('wrong identity for production operation')
    logging.disable(logging.CRITICAL)
    os.environ['OMI_ENV_STAGE'] = args.stage
    # With a release id the store would announce this process as a worker, which is a write.
    os.environ.pop('OMI_BACKEND_RELEASE_SHA', None)
    owners = load_owners(args.owners_file)
    store = ProjectionStore(FirestoreStore(f'batch_pipeline_{args.stage}'))
    charges, report = count(store, owners, args.since)
    print(json.dumps({'mode': 'count', **dict(sorted(report.items()))}), flush=True)
    if not args.apply:
        return 0
    if report['uploads'] > args.approved[0] or report['seconds'] > args.approved[1]:
        print(json.dumps({'mode': 'refused', 'reason': 'more_than_approved'}))
        return 2
    print(json.dumps({'mode': 'apply', **dict(sorted(apply(store, charges).items()))}))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        # A message can name a document, so only the class is printed.
        print(json.dumps({'mode': 'error', 'error_type': type(error).__name__}))
        sys.exit(1)
