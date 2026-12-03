#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Provision, freeze or restore the batch privacy certificate global epoch (SCA-3508).

`batch_pipeline_privacy_global/epoch` = {value, frozen, updated_at, reason}. A
missing, malformed or frozen document makes every process accept and mint no
certificate, so nothing creates it implicitly: Operations runs `provision`
once as the activation step, `freeze` before any console edit or restore, and
`restore` (a new random value, unfrozen) last. Between them: wait until
`bpp_cert_global_epoch_state{state="frozen"}` reports on every pod of every
serving revision (old revisions included), then a further 275 s (Firestore's
270 s server transaction lifetime bounds any commit already served by a
certificate, plus the 5 s pre-call start window) before editing. The drain of
external requests already started is the runbook's, not this tool's. Dry run
unless `--apply`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore

from database.batch_privacy_cert import EPOCH_COLLECTION, EPOCH_DOCUMENT


def new_value() -> str:
    return secrets.token_hex(16)


def status(client) -> dict:
    snapshot = client.collection(EPOCH_COLLECTION).document(EPOCH_DOCUMENT).get()
    if not snapshot.exists:
        return {'exists': False}
    data = snapshot.to_dict() or {}
    return {'exists': True, 'frozen': data.get('frozen'), 'reason': data.get('reason')}


def run(client, action: str, reason: str, apply: bool) -> dict:
    """Returns what was (or, without apply, would be) written; never prints the value."""
    reference = client.collection(EPOCH_COLLECTION).document(EPOCH_DOCUMENT)
    if action == 'status':
        return status(client)
    if not reason.strip():
        raise SystemExit('--reason is required')
    if action == 'provision':
        fields = {'value': new_value(), 'frozen': False, 'reason': reason}
    elif action == 'freeze':
        fields = {'frozen': True, 'reason': reason}
    elif action == 'restore':
        fields = {'value': new_value(), 'frozen': False, 'reason': reason}
    else:
        raise SystemExit(f'unknown action {action}')
    plan = {'action': action, 'fields': sorted(fields), 'applied': False}
    if not apply:
        return plan
    fields['updated_at'] = firestore.SERVER_TIMESTAMP
    if action == 'provision':
        try:
            reference.create(fields)
        except AlreadyExists:
            raise SystemExit('epoch already exists; use freeze then restore to change it')
    else:
        current = reference.get()
        if not current.exists:
            raise SystemExit('epoch is missing; run provision first')
        if action == 'restore' and (current.to_dict() or {}).get('frozen') is not True:
            raise SystemExit('restore requires a frozen epoch; freeze it and verify every revision first')
        reference.update(fields, option=client.write_option(last_update_time=current.update_time))
    plan['applied'] = True
    return plan


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status', 'provision', 'freeze', 'restore'))
    parser.add_argument('--reason', default='')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--project', default=None)
    args = parser.parse_args(argv)
    client = firestore.Client(project=args.project)
    print(json.dumps(run(client, args.action, args.reason, args.apply), sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
