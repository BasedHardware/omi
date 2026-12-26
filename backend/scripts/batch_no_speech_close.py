#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Finish old uploads whose last waiting pieces have no words. Counts only in the output, no text or sound is read.

plan   reads the pieces named in ``--pieces`` (a private JSON list of their ids), asks for the upload of each whether it
       can be closed, writes the private plan, prints counts of the pieces named, of the uploads,
       and how many pieces they have
apply  closes the first ``--limit`` uploads of the plan (default all). Each is one transaction that checks everything
       again, also account deletion and legal hold. A second run skips what is done.
check  reads every upload of the plan back
undo   puts the closed uploads back as they were, while their sound has more than a day left

``--exclude`` takes CSV files with a ``uid`` column, more than once. Nothing is planned, closed or undone for those
accounts.
``apply``, ``check`` and ``undo`` need the checksum ``plan`` printed. The rule: database/batch_no_speech_close.py.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database.batch_no_speech_close import NoSpeechClose, refusal
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.batch_pipeline_recovery_fence import NO_SPEECH_CLOSE
from database.batch_pipeline_store import FirestoreStore
from database.legal_holds import LegalHoldActive, LegalHoldAuthorityUnavailable
from database.operator_firestore import operator_firestore_database
from database.sync_ledger import sync_content_ledger_ref

OPERATION = 'batch-no-speech-close-v1'
WORKERS = 8
# The hourly count of stuck people reads each closed piece once, for as long as its row is kept (45 days). That pass may
# read 20,000 rows, uses about 11,500, and publishes nothing when they run out. ``plan`` refuses more pieces than this.
# The runbook: all runs of 45 days together stay below it.
MAX_PIECES = 3_000


def checksum(plan: dict) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def read_private(path: str) -> str:
    refused = 'refused: a private file must be a plain file that only its owner can read'
    try:
        # The file that was checked is the one that is read.
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as source:
            info = os.fstat(source.fileno())
            if stat.S_ISREG(info.st_mode) and not stat.S_IMODE(info.st_mode) & 0o077:
                return source.read()
    except OSError:
        pass  # A link, a folder, or nothing there.
    raise SystemExit(refused)


def excluded(paths: list[str]) -> set[str]:
    accounts: set[str] = set()
    for path in paths:
        with open(path, newline='', encoding='utf-8-sig') as source:
            rows = csv.DictReader(source)
            if 'uid' not in (rows.fieldnames or []):
                raise SystemExit('refused: an --exclude file has no uid column')
            named = {(row['uid'] or '').strip() for row in rows}
        if not named or '' in named:
            raise SystemExit('refused: an --exclude file is empty or has a row without an account')
        accounts |= named
    return accounts


def asked(step, *upload) -> int | str:
    """One upload. Only the refusals that belong to an account are answers; anything else ends the run."""
    try:
        return step(*upload)
    except BatchPrivacyBlocked:
        return 'privacy'
    except LegalHoldActive:
        return 'legal_hold'
    except LegalHoldAuthorityUnavailable:
        return 'legal_hold_unreadable'
    except ProjectionBlocked:
        return 'upload_changed'


def each(work, uploads) -> list:
    with ThreadPoolExecutor(WORKERS) as pool:
        waiting = [pool.submit(work, *upload) for upload in uploads]
        try:
            return [one.result() for one in waiting]
        except BaseException:
            for one in waiting:
                one.cancel()
            raise


def uploads_of(store, pieces: list[str], now: float) -> tuple[list[tuple[str, str]], Counter]:
    """The uploads of those pieces that may be closed, and how the pieces were counted."""
    counted: Counter = Counter()
    uploads: set[tuple[str, str]] = set()
    jobs = store.client.collection(f'{store.namespace}_jobs')
    for start in range(0, len(pieces), 300):
        for row in store.client.get_all([jobs.document(piece) for piece in pieces[start : start + 300]]):
            job = row.to_dict() or {}
            counted[reason := refusal(job, now) or 'can_close'] += 1
            if reason == 'can_close':
                uploads.add((job['owner_id'], job['projection_binding']['content_id']))
    return sorted(uploads), counted


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('step', choices=('plan', 'apply', 'check', 'undo'))
    parser.add_argument('--stage', choices=('prod', 'dev'), required=True)
    parser.add_argument('--plan', required=True, help='private file; written by plan, read by the other steps')
    parser.add_argument('--pieces', help='private JSON list of piece ids, for plan')
    parser.add_argument('--checksum')
    parser.add_argument('--exclude', action='append', default=[])
    parser.add_argument('--limit', type=int)
    args = parser.parse_args(argv)
    if args.step != 'plan' and not args.checksum:
        parser.error('--checksum is required')
    if (args.step == 'plan') != bool(args.pieces):
        parser.error('--pieces is for plan, and plan needs it')
    if args.step != 'check' and not args.exclude:
        parser.error('--exclude is required: name the accounts that must stay as they are')
    if args.limit is not None and args.limit < 1:
        parser.error('--limit is a number of uploads, at least 1')
    logging.disable(logging.CRITICAL)
    os.environ['OMI_ENV_STAGE'] = args.stage
    project = os.environ['GOOGLE_CLOUD_PROJECT']
    client = firestore.Client(project=project, database=operator_firestore_database(project))
    store = FirestoreStore(f'batch_pipeline_{args.stage}', firestore_client=client)
    close, skip, now = NoSpeechClose(store), excluded(args.exclude), time.time()

    if args.step == 'plan':
        named = sorted(set(json.loads(read_private(args.pieces))))
        if not 0 < len(named) <= MAX_PIECES:
            raise SystemExit('refused: --pieces names no piece, or more than one run may read')
        uploads, pieces = uploads_of(store, named, now)
        answers = each(lambda uid, content: 'excluded' if uid in skip else asked(close.ask, uid, content, now), uploads)
        # An upload is closed with every piece of it that waits, also those --pieces does not name.
        chosen = [(list(upload), answer) for upload, answer in zip(uploads, answers) if isinstance(answer, int)]
        closes = sum(waiting for _, waiting in chosen)
        if closes > MAX_PIECES:
            raise SystemExit('refused: these uploads have more waiting pieces than one run may close')
        plan = {'operation': OPERATION, 'namespace': store.namespace, 'uploads': [upload for upload, _ in chosen]}
        with os.fdopen(os.open(args.plan, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as out:
            json.dump(plan, out)
        return {
            'pieces_named': pieces,
            'uploads': Counter('can_close' if isinstance(answer, int) else answer for answer in answers),
            'people': len({upload[0] for upload, _ in chosen}),
            'closes_pieces': closes,  # each is one more read an hour in the count of stuck people
            'checksum': checksum(plan),
        }

    plan = json.loads(read_private(args.plan))
    if checksum(plan) != args.checksum or (plan['operation'], plan['namespace']) != (OPERATION, store.namespace):
        raise SystemExit('refused: this is not the plan of that checksum')
    uploads, name = [tuple(upload) for upload in plan['uploads']][: args.limit], args.checksum[:16]
    if args.step == 'check':
        return {'uploads': Counter(each(lambda uid, content: state(store, uid, content, name), uploads))}
    step = close.reopen if args.step == 'undo' else close.close
    return {
        'uploads': Counter(
            each(lambda uid, content: 'excluded' if uid in skip else asked(step, uid, content, name, now), uploads)
        )
    }


def state(store, uid: str, content_id: str, plan: str) -> str:
    """What the upload's record and the sound of its pieces say now."""
    ledger = sync_content_ledger_ref(store.client, uid, content_id).get().to_dict() or {}
    closed = ledger.get(NO_SPEECH_CLOSE) or {}
    if closed.get('plan') != plan:
        return f"open_{ledger.get('status')}"
    if ledger.get('status') != 'completed':
        return 'wrong'
    dated = 0
    for piece in closed['pieces']:
        rows = store.client.collection(f'{store.namespace}_artifacts').where(
            filter=FieldFilter('segment_id', '==', piece)
        )
        dated += any(
            row.get('uri') and row.get('kind') == 'audio' and row.get('cleanup_after') == closed['sound_until']
            for row in (one.to_dict() or {} for one in rows.stream())
        )
    if dated == len(closed['pieces']):
        return 'closed_sound_kept'
    return 'closed_sound_gone' if datetime.now(timezone.utc) > closed['sound_until'] else 'closed_sound_changed'


if __name__ == '__main__':
    try:
        print(json.dumps(main()))
    except Exception as error:
        print(json.dumps({'operation': OPERATION, 'outcome': 'error', 'exception_type': type(error).__name__}))
        sys.exit(1)
