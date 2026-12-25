"""One-time SCA-9909 metadata migration. See docs/runbooks/retain-closed-captures.md."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.capture_retention import RETAINED_AT
from config.go_batch import workerd_endpoint
from database._client import get_firestore_client
from database.batch_go_privacy import fence_record_retention
from database.batch_privacy_masked_writes import masked_writes_enabled
from database.lifecycle_metrics_queries import RETAINED_LIMIT, in_progress_capture_stock
from scripts.retention_control import RPC, Execution, checkpoint_state, revision

CUTOFF = datetime(2026, 12, 18, 6, 22, 17, tzinfo=timezone.utc)
TARGET = 'projects/based-hardware/databases/omi-uc1'
FIELDS = ('status', 'record_audio_closed', 'finished_at', RETAINED_AT)
PAGE = 50


def cohort(row):
    finish = row.get('finished_at')
    return (
        row.get('status') == 'in_progress'
        and row.get('record_audio_closed') is True
        and isinstance(finish, datetime)
        and finish.tzinfo is not None
        and finish < CUTOFF
    )


def closed(client):
    return (
        client.collection_group('conversations')
        .where(filter=FieldFilter('status', '==', 'in_progress'))
        .where(filter=FieldFilter('record_audio_closed', '==', True))
    )


def checkpoint(path, create):
    # The checkpoint contains private document paths, never audio or text.
    if path.parent.stat().st_mode & 0o077 or path.is_symlink():
        raise ValueError
    if not path.exists() and create:
        path.touch(mode=0o600, exist_ok=False)
    if not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError
    db = sqlite3.connect(path, timeout=0)
    db.execute('PRAGMA locking_mode=EXCLUSIVE')
    with db:
        db.execute('BEGIN EXCLUSIVE')
    if create:
        with db:
            db.execute(
                'CREATE TABLE IF NOT EXISTS run (stamp TEXT, finish TEXT, path TEXT, scanned INT, complete INT, undo INT)'
            )
            db.execute('CREATE TABLE IF NOT EXISTS plan (path TEXT PRIMARY KEY, version TEXT, state TEXT)')
            db.execute('CREATE INDEX IF NOT EXISTS progress ON plan(state)')
            if not db.execute('SELECT 1 FROM run').fetchone():
                # Never silently enroll an older or incomplete checkpoint.
                db.execute('CREATE TABLE control (owner TEXT, last TEXT, pending TEXT)')
                db.execute("INSERT INTO control VALUES (?, '', '')", (uuid4().hex,))
                db.execute('INSERT INTO run VALUES (?, NULL, NULL, 0, 0, 0)', (datetime.now(timezone.utc).isoformat(),))
    return db


def check_path(path):
    parts = path.split('/')
    if len(parts) != 4 or parts[::2] != ['users', 'conversations']:
        raise ValueError


def scan_page(client, db):
    finish, path, scanned, complete = db.execute('SELECT finish, path, scanned, complete FROM run').fetchone()
    if complete:
        return False
    query = (
        closed(client)
        .where(filter=FieldFilter('finished_at', '>=', datetime.min.replace(tzinfo=timezone.utc)))
        .where(filter=FieldFilter('finished_at', '<', CUTOFF))
        .order_by('finished_at')
        .order_by('__name__')
        .select(FIELDS)
    )
    if path:
        query = query.start_after([DatetimeWithNanoseconds.from_rfc3339(finish), client.document(path)])
    docs = query.limit(PAGE).get(**RPC)
    if scanned + len(docs) > RETAINED_LIMIT:
        raise ValueError
    with db:
        for doc in docs:
            row = doc.to_dict()
            path = doc.reference.path
            check_path(path)
            if not cohort(row):
                raise ValueError
            finish = row['finished_at'].rfc3339()
            if RETAINED_AT not in row:
                db.execute("INSERT INTO plan VALUES (?, ?, 'ready')", (path, revision(doc)))
        db.execute(
            'UPDATE run SET finish=?, path=?, scanned=scanned+?, complete=?',
            (finish, path, len(docs), len(docs) < PAGE),
        )
    return len(docs) == PAGE


def fence(path, stamp, version, *, action):
    check_path(path)
    _, uid, _, conversation = path.split('/')
    fence_record_retention(uid, conversation, stamp.isoformat(), version, action=action)


def write_page(client, db, rollback, execution):
    stamp = datetime.fromisoformat(db.execute('SELECT stamp FROM run').fetchone()[0])
    _, _, pending = checkpoint_state(db)
    state = 'marked' if rollback else 'ready'
    staging = 'undo_pending' if rollback else 'pending'
    plans = db.execute(
        "SELECT path, version FROM plan WHERE state=? LIMIT ?", (staging if pending else state, PAGE)
    ).fetchall()
    if not plans:
        if pending:
            raise ValueError
        return False
    for path, _ in plans:
        check_path(path)
    refs = [client.document(path) for path, _ in plans]
    snapshots = {s.reference.path: s for s in client.get_all(refs, field_paths=FIELDS, **RPC)}
    recovered = execution.recover_version
    drift = []
    for path, version in plans:
        snap = snapshots[path]
        row = snap.to_dict() or {}
        expect_marker = not rollback if recovered else rollback
        marker_ok = row.get(RETAINED_AT) == stamp if expect_marker else RETAINED_AT not in row
        if not cohort(row) or not marker_ok or revision(snap) != (recovered or version):
            drift.append((path,))
    if drift:
        # Never discard pending privacy work, even when the row has changed.
        if not pending:
            with db:
                db.executemany("UPDATE plan SET state='changed' WHERE path=?", drift)
        raise ValueError

    if recovered:
        results = [snapshots[path] for path, _ in plans]
    else:
        if not masked_writes_enabled():
            raise ValueError
        page = pending or uuid4().hex
        if not pending:
            with db:
                db.execute('UPDATE control SET pending=?', (page,))
                db.executemany("UPDATE plan SET state=? WHERE path=?", [(staging, p) for p, _ in plans])
        execution.prepare(page)
        batch = client.batch()
        for path, version in plans:
            snap = snapshots[path]
            batch.update(
                snap.reference,
                {RETAINED_AT: firestore.DELETE_FIELD if rollback else stamp},
                option=client.write_option(last_update_time=snap.update_time),
            )
            fence(path, stamp, version, action='check-undo' if rollback else 'block')
        results = execution.commit(batch)

    if rollback:
        for (path, _), result in zip(plans, results, strict=True):
            fence(path, stamp, revision(result), action='undo')
    with db:
        db.executemany(
            'UPDATE plan SET state=?, version=? WHERE path=?',
            [('undone' if rollback else 'marked', revision(r), p) for (p, _), r in zip(plans, results, strict=True)],
        )
        db.execute("UPDATE control SET last=pending, pending=''")
    execution.recover_version = ''
    return True


def summary(db):
    scanned, complete, undo = db.execute('SELECT scanned, complete, undo FROM run').fetchone()
    states = dict(db.execute('SELECT state, count(*) FROM plan GROUP BY state'))
    eligible = sum(states.values())
    pending = states.get('pending', 0) + states.get('undo_pending', 0)
    return dict(
        scanned=scanned,
        scan_complete=complete,
        eligible=eligible,
        marked=states.get('marked', 0),
        skipped=scanned - eligible + states.get('changed', 0),
        changed=states.get('changed', 0),
        pending=pending,
        remaining=states.get('marked' if undo else 'ready', 0) + pending,
        undone=states.get('undone', 0),
    )


def readback(client):
    @firestore.transactional
    def census(transaction):
        def count(query):
            value = int(query.limit(RETAINED_LIMIT + 1).count().get(transaction=transaction, **RPC)[0][0].value)
            if value > RETAINED_LIMIT:
                raise ValueError
            return value

        pre = (
            closed(client)
            .where(filter=FieldFilter('finished_at', '>=', datetime.min.replace(tzinfo=timezone.utc)))
            .where(filter=FieldFilter('finished_at', '<', CUTOFF))
            .order_by('finished_at')
        )
        post = closed(client).where(filter=FieldFilter('finished_at', '>=', CUTOFF)).order_by('finished_at')
        marked = count(pre.order_by(RETAINED_AT))
        return dict(
            marked=marked,
            residual=count(pre) - marked,
            post_cutoff=count(post),
            post_cutoff_marked=count(post.order_by(RETAINED_AT)),
        )

    result = census(client.transaction(read_only=True))
    result.update(
        {f'{audio}_{age}': value for (audio, age), value in in_progress_capture_stock(client, time.time()).items()}
    )
    return result


def run(client, db, args, *, epoch=None):
    writing = args.apply or args.rollback
    if writing:
        # Emulator exercises use a synthetic privacy authority exclusively.
        if any(workerd_endpoint()):
            raise PermissionError
        complete, undo = db.execute('SELECT complete, undo FROM run').fetchone()
        counts = summary(db)
        if not complete or (undo and args.apply) or counts['eligible'] != args.expected_eligible:
            raise ValueError
        pending = counts['pending']
        if bool(pending) != bool(checkpoint_state(db)[2]) or pending > PAGE:
            raise ValueError
        if not 1 <= args.pages <= 10000 or not 1 <= args.rate <= 200 or args.apply == args.rollback:
            raise ValueError
        if args.rollback:
            # Do not strand a partially prepared page by making rollback
            # irreversible before the apply acknowledgements are reconciled.
            if db.execute("SELECT 1 FROM plan WHERE state='pending'").fetchone():
                raise ValueError
        execution = Execution(client, db, args.rollback, epoch)
        if args.rollback:
            with db:
                db.execute('UPDATE run SET undo=1')
    for _ in range(args.pages):
        start = time.monotonic()
        more = write_page(client, db, args.rollback, execution) if writing else scan_page(client, db)
        if not more:
            break
        time.sleep(max(0, PAGE / args.rate - (time.monotonic() - start)))
    report = summary(db)
    if writing:
        if report['pending']:
            raise ValueError
        execution.finish()
    return report


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '{"invalid_arguments":1}\n')


def main(argv=None):
    parser = Parser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    for mode in ('apply', 'rollback', 'readback'):
        modes.add_argument('--' + mode, action='store_true')
    parser.add_argument('--checkpoint', type=Path)
    parser.add_argument('--pages', type=int, default=10)
    parser.add_argument('--rate', type=int, default=50, help='rows per second, in 50-row batches')
    parser.add_argument('--expected-eligible', type=int)
    args = parser.parse_args(argv)
    writing = args.apply or args.rollback
    allowed = {'prod-operator'} if writing else {'prod-operator', 'ro-prod'}
    if (
        os.getenv('FIRESTORE_EMULATOR_HOST')
        or os.getenv('GCP_AGENT_TIER') not in allowed
        or not 1 <= args.pages <= 10000
        or not 1 <= args.rate <= 200
        or bool(args.checkpoint) == args.readback
        or (writing and args.expected_eligible is None)
    ):
        parser.error('invalid operation')
    # No trusted production executor is provisioned. Even prod-operator
    # must not obtain a direct write path through this CLI.
    if writing:
        print('{"paused":1}')
        return 1
    logging.disable(logging.CRITICAL)
    try:
        client = get_firestore_client()
        if client._database_string != TARGET:
            raise ValueError
        if args.readback:
            report = readback(client)
        else:
            with closing(checkpoint(args.checkpoint, not writing)) as db:
                try:
                    report = run(client, db, args)
                except (Exception, KeyboardInterrupt):
                    print(json.dumps(dict(summary(db), paused=1)))
                    return 1
        print(json.dumps(report, sort_keys=True))
        return 0
    except (Exception, KeyboardInterrupt):
        print('{"paused":1}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
