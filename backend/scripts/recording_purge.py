"""Run as a module from backend using the restricted operator identity."""

import argparse
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from config.rollout_cohorts import valid_uid
from database import recording_purge_control as control
from database._client import get_firestore_client
from database.recording_purge_proof import Refused, require
from utils.conversations.v3 import purge_plan, purge_reconcile


def parse():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True)
    for action in ('stop', 'status', 'settle'):
        commands.add_parser(action)
    commands.add_parser('reconcile').add_argument('--wiped-owners', type=Path)
    for action in ('plan', 'arm'):
        command = commands.add_parser(action, allow_abbrev=False)
        command.add_argument('--exclusions', type=Path, required=True)
        command.add_argument('--approval-file', type=Path, required=True)
        command.add_argument('--revision', required=True)
        command.add_argument('--mode', choices=('pilot', 'daily'), required=True)
        command.add_argument('--cutoff', type=datetime.fromisoformat, required=True)
        for option in ('limit', 'scan-budget', 'proof-budget', 'daily', 'half-hour', 'seconds'):
            command.add_argument('--' + option, type=int, required=True)
    return parser.parse_args()


def run(client, args):
    action = args.command
    if action == 'stop':
        control.stop(client)
    if action in ('status', 'stop'):
        row = control.state(client)
        return {
            k: row.get(k)
            for k in (
                'epoch',
                'mode',
                'stopped',
                'reason',
                'remaining',
                'expires',
                'heartbeat',
                'totals',
                'pilot',
                'growth',
                'oldest',
                'delayed',
                'delayed_readback_due',
                'confirmed',
                'quarantined',
                'proved',
                'cursor',
                'abandoned',
                'wiped',
            )
        } | {
            'unresolved': bool(row.get('lease')),
            'expired': bool(row.get('expires') and control.now() >= row['expires']),
        }
    if action == 'settle':
        return purge_reconcile.settle(client)
    if action == 'reconcile':
        owners = json.loads(args.wiped_owners.read_text()) if args.wiped_owners else []
        require(isinstance(owners, list) and len(owners) <= control.MAX_BATCH and all(valid_uid(u) for u in owners))
        return purge_reconcile.reconcile(client, wiped_owners=owners)
    options = vars(args).copy()
    options.pop('command')
    filename = options.pop('exclusions')
    approval = options.pop('approval_file')
    require(args.cutoff.tzinfo and args.cutoff.utcoffset() == timezone.utc.utcoffset(None))
    batch = purge_plan.plan(client, filename=filename, **options)
    if action == 'plan':
        with os.fdopen(os.open(approval, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as out:
            out.write(control.approval_digest(batch))
    else:
        control.arm(client, batch, approval.read_text().strip())
    return batch['counts']


def main():
    logging.disable(logging.CRITICAL)
    args = parse()
    try:
        print(json.dumps(run(get_firestore_client(), args), default=str))
    except Refused as error:
        print(json.dumps(error.counts or {'approved': 0}))
        raise SystemExit('Recording purge operation refused.') from None
    except Exception:
        raise SystemExit(
            'Recording purge operation refused or unconfirmed. Inspect status before proceeding.'
        ) from None


if __name__ == '__main__':
    main()
