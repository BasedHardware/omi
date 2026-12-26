#!/usr/bin/env python3
# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/29267
"""Remove one unprocessed Python hold row that blocks an owner's Go handback.

Upload coalescing could write a Python ledger row for an upload that Go Batch
already held. Handback must create Go's receipt at that same address, so it
refuses forever. This deletes only that row. The next ordinary handback then
writes the handle and cancellation state that Go itself returns. If Go returns
no receipt, the held audio is still in its coalescing group, whose individual
drain admits it to Python once the owner is back on Python. Nothing here calls
Go, writes a receipt, moves the pin or touches audio.

    source ~/.local/bin/gcp-agent-env.sh ro-prod
    python scripts/go_handback_release_hold.py --target-file F

    source ~/.local/bin/gcp-agent-env.sh prod-operator  # --apply refuses any other tier
    python scripts/go_handback_release_hold.py --target-file F --plan-sha256 D --undo-file U --apply
    python scripts/go_handback_release_hold.py --target-file F --undo-file U --undo [--apply]

Read go_handback_release_hold.md before using --apply.

F is a private JSON file, mode 0600 in a 0700 directory: {"uid", "content_id"}.
Output is one JSON line of counts, hashes and states. Undo works only until the
handback has moved on. After that the row belongs to Go and must stay.
"""

import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore

from database import batch_engine_pin as fence
from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key
from database.batch_pipeline_staging import artifact_id
from database.firestore_target import PROD_PROJECT as PROJECT, resolve_database_id

NAMESPACE = 'batch_pipeline_prod'
LEDGER = 'sync_content_ledger'
CURSOR = 'go_batch_handback_cursor'
BLOCKS = ('blocked', 'purging', 'go_deleting', 'go_deletion_refused', 'go_user_refused')


class Refused(Exception):
    """Carries a fixed code only, never an identifier."""


def require(condition, code):
    if not condition:
        raise Refused(code)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def private_directory(path):
    parent = path.parent
    require(path.is_absolute() and parent.is_dir() and not parent.is_symlink(), 'private_path')
    require(not stat.S_IMODE(parent.stat().st_mode) & 0o077, 'private_directory_mode')


def read_private(path):
    path = Path(path)
    private_directory(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), encoding='utf-8') as file:
        require(stat.S_IMODE(os.fstat(file.fileno()).st_mode) == 0o600, 'private_file_mode')
        return json.load(file)


def write_private(path, body):
    """Durable before the caller may write to Firestore. Never replaces an earlier copy."""
    path = Path(path)
    private_directory(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as file:
        os.fchmod(file.fileno(), 0o600)
        json.dump(body, file, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class Repair:
    def __init__(self, client, target):
        require(isinstance(target, dict) and set(target) == {'uid', 'content_id'}, 'target_shape')
        uid, content_id = target['uid'], target['content_id']
        require(isinstance(uid, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', uid), 'target_shape')
        require(isinstance(content_id, str) and re.fullmatch('[0-9a-f]{64}', content_id), 'target_shape')
        self.client, self.uid, self.content_id = client, uid, content_id
        self.key = privacy_owner_key(uid)
        self.row_ref = client.collection('users').document(uid).collection(LEDGER).document(content_id)
        self.reads = 0

    def get(self, tx, reference):
        self.reads += 1
        return reference.get(transaction=tx, timeout=3, retry=None)

    def table(self, name, key):
        return self.client.collection(f'{NAMESPACE}_{name}').document(key)

    def custody(self, tx, row):
        """Prove that this row is an unprocessed hold and that both outcomes of a handback keep its audio."""
        owner = self.get(tx, self.table('owners', self.key)).to_dict() or {}
        pin = fence.pin_fields(owner)
        require(fence.read_pin(owner).engine == 'to_python' and owner.get(fence.EXTERNAL_PIN) is True, 'owner_state')
        # Handback pages forward. A row behind the cursor would never get Go's receipt.
        require(isinstance(pin.get(CURSOR, ''), str) and self.content_id > pin.get(CURSOR, ''), 'row_behind_cursor')
        job_id = row.get('job_id')
        require(isinstance(job_id, str) and re.fullmatch('bp_[0-9A-Za-z-]{1,64}', job_id), 'row_shape')
        # Exactly what coalescing enqueue writes: no result, cancellation, engine or expiry.
        hold = {
            'owner_id': self.uid,
            'status': 'processing',
            'dispatch_protocol': 'batch_v1',
            'job_id': job_id,
            'batch_pipeline': {'namespace': NAMESPACE},
        }
        require(row == hold, 'row_shape')

        intake = self.get(tx, self.table('intakes', job_id)).to_dict() or {}
        require(intake.get('owner_id') == self.uid and intake.get('content_id') == self.content_id, 'intake_owner')
        require(intake.get('segment_ids') == [] and not intake.get('coalesce_target'), 'python_work_exists')
        require(intake.get('owner_cancelled_at') is None, 'owner_cancelled')
        group_id = intake.get('coalesce_group')
        require(isinstance(group_id, str) and group_id, 'not_held')
        group = self.get(tx, self.table('coalesce_groups', group_id)).to_dict() or {}
        # Individual mode is permanent. It reuses this content id, so a Go receipt here
        # stops a second admission. A merged drain has a new id and would transcribe twice.
        require(group.get('state') == 'sealed' and group.get('mode') == 'individual', 'group_state')
        require(group.get('owner_id') == self.uid and not group.get('quota_released'), 'group_state')
        members = [m for m in group.get('members', ()) if m.get('content_id') == self.content_id]
        require(len(members) == 1 and members[0].get('job_id') == job_id, 'group_member')
        source, uri = members[0]['item']['segment_id'], members[0]['uri']
        artifact = self.get(tx, self.table('artifacts', artifact_id(source, uri))).to_dict() or {}
        require(artifact.get('owner_id') == self.uid, 'held_audio')
        require(not any(artifact.get(k) for k in ('erasure_requested', 'cleanup_after', 'expires_at')), 'held_audio')

        privacy = self.get(tx, self.client.collection(PRIVACY_COLLECTION).document(self.key)).to_dict() or {}
        require(not any(privacy.get(k) for k in BLOCKS), 'privacy_blocked')
        require(privacy.get('generation', 0) == intake.get('privacy_generation'), 'privacy_changed')
        return {'row': row, 'pin': pin, 'intake_sha256': digest(intake)}

    def plan(self, tx):
        """None when the hold is already gone, whatever has replaced it."""
        snapshot = self.get(tx, self.row_ref)
        if self.state(snapshot) != 'python_hold':
            return None
        return self.custody(tx, snapshot.to_dict())

    @staticmethod
    def state(snapshot):
        if not snapshot.exists:
            return 'absent'
        return 'go_receipt' if snapshot.to_dict().get('engine') == 'go' else 'python_hold'

    def run(self, body, *, read_only=False):
        # One attempt: an ambiguous commit is settled by the readback, never by a blind retry.
        transaction = self.client.transaction(max_attempts=1, read_only=read_only)
        return firestore.transactional(body)(transaction)

    def readback(self):
        try:
            return self.state(self.get(None, self.row_ref))
        except Exception:
            return 'unknown'  # A failed readback must not hide a commit.

    def commit(self, body):
        """Report the state that was read back, also when the commit reply was lost."""
        try:
            self.run(body)
        except Refused:
            raise
        except Exception:
            return {'outcome': 'uncertain_commit', 'row_after': self.readback()}
        return {'outcome': 'committed', 'row_after': self.readback()}

    def release(self, *, apply, plan_sha256=None, undo_file=None):
        plan = self.run(self.plan, read_only=True)
        if plan is None:
            return {'outcome': 'already_repaired', 'row_after': self.readback()}
        found = {
            'plan_sha256': digest(plan),
            'row_sha256': digest(plan['row']),
            'pin': [plan['pin']['batch_engine'], plan['pin']['batch_engine_epoch']],
            'row_fields': len(plan['row']),
        }
        if not apply:
            return {'outcome': 'eligible', 'would_delete': 1, **found}
        require(plan_sha256 == found['plan_sha256'], 'plan_changed')
        write_private(undo_file, {'uid': self.uid, 'content_id': self.content_id, **plan})

        def delete(tx):
            require(self.plan(tx) == plan, 'changed_since_read')
            tx.delete(self.row_ref)

        return {**self.commit(delete), **found}

    def undo(self, *, apply, undo_file):
        saved = read_private(undo_file)
        require(isinstance(saved, dict), 'undo_target')
        require((saved.pop('uid', None), saved.pop('content_id', None)) == (self.uid, self.content_id), 'undo_target')
        require(set(saved) == {'row', 'pin', 'intake_sha256'}, 'undo_target')

        def check(tx):
            snapshot = self.get(tx, self.row_ref)
            if snapshot.exists and snapshot.to_dict() == saved['row']:
                return False
            require(not snapshot.exists, 'row_replaced')
            require(self.custody(tx, saved['row']) == saved, 'changed_since_read')
            return True

        def restore(tx):
            if check(tx):
                tx.create(self.row_ref, saved['row'])

        if not self.run(check, read_only=True):
            return {'outcome': 'already_restored'}
        found = {'row_sha256': digest(saved['row'])}
        if not apply:
            return {'outcome': 'eligible', 'would_create': 1, **found}
        return {**self.commit(restore), **found}


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused('arguments')  # argparse would echo the rejected value


def main(argv=None):
    repair = None
    try:
        parser = QuietParser(
            description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False
        )
        parser.add_argument('--target-file', required=True)
        parser.add_argument('--plan-sha256', help='The hash the approved dry run printed')
        parser.add_argument('--undo-file', help='New private file for the prior row, or the one to restore from')
        parser.add_argument('--undo', action='store_true')
        parser.add_argument('--apply', action='store_true')
        args = parser.parse_args(argv)
        allowed = {'prod-operator'} if args.apply else {'ro-prod', 'prod-operator'}
        require(os.getenv('GCP_AGENT_TIER') in allowed and not os.getenv('FIRESTORE_EMULATOR_HOST'), 'wrong_tier')
        require(args.undo_file or not (args.apply or args.undo), 'undo_file_required')
        target = read_private(args.target_file)
        client = firestore.Client(project=PROJECT, database=resolve_database_id(PROJECT))
        repair = Repair(client, target)
        if args.undo:
            report = repair.undo(apply=args.apply, undo_file=args.undo_file)
        else:
            report = repair.release(apply=args.apply, plan_sha256=args.plan_sha256, undo_file=args.undo_file)
    except Refused as error:
        report = {'outcome': 'refused', 'reason': str(error)}
    except Exception as error:
        # SDK messages carry document paths.
        report = {'outcome': 'error', 'reason': type(error).__name__}
    report |= {'mode': 'apply' if '--apply' in (argv or sys.argv[1:]) else 'dry_run'}
    report['documents_read'] = repair.reads if repair else 0
    print(json.dumps(report, sort_keys=True))
    return 0 if report['outcome'] in ('eligible', 'committed', 'already_repaired', 'already_restored') else 1


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    sys.exit(main())
