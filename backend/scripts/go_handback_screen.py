# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/29267
"""Trusted private parent. Never log, persist or pass proofs on a command line."""

import json
import signal
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from psycopg.rows import dict_row

from database.batch_engine_pin import EXTERNAL_PIN
from scripts.go_handback_continue import CURSOR, check_subject, require, valid_cursor
from scripts.go_handback_pages import LIMIT, checked_store
from scripts.go_handback_start import (
    MAX_RECEIPTS,
    REVISION,
    privacy_owner_key,
    validate,
)

# Stricter than SealEpoch for retained recordings. No audio or text columns.
SQL = """
WITH q AS (SELECT %s::text AS uid, %s::bigint AS epoch)
SELECT transaction_timestamp() AS at,
 (SELECT sealed_through FROM session_engine_seals WHERE uid=q.uid) AS sealed_through,
 EXISTS(SELECT FROM session_owner_privacy WHERE uid=q.uid AND refused) AS refused,
 EXISTS(SELECT FROM queue_erasure WHERE tenant_hash=(
   SELECT sha256(erasure_salt || convert_to(q.uid,'UTF8')) FROM queue_settings
 )) AS erased,
 (SELECT count(*) FROM session_privacy_purges WHERE uid=q.uid AND finished_at IS NULL) AS purges,
 (SELECT count(*) FROM session_chunks WHERE uid=q.uid AND state IN ('pending','reserved')) AS chunks,
 s.*, r.*
FROM q
CROSS JOIN LATERAL (
 SELECT count(*) FILTER (WHERE revision<>flushed) AS publish,
        count(*) FILTER (WHERE summary_at IS NULL) AS summary
 FROM sessions WHERE uid=q.uid AND deleted_at IS NULL AND empty_at IS NULL
) s
CROSS JOIN LATERAL (
 SELECT count(*) FILTER (WHERE committed) AS committed,
        count(*) FILTER (WHERE committed AND cancelled) AS cancelled,
        count(*) FILTER (WHERE NOT committed) AS uncommitted
 FROM session_external_receipts WHERE uid=q.uid AND epoch=q.epoch
) r
WHERE (SELECT count(*)=1 AND count(erasure_salt)=1 FROM queue_settings)
"""


def screen(conn, subject, sealed):
    uid, epoch = subject
    check_subject(uid, epoch)
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        cur.execute("SET LOCAL statement_timeout='8s'")
        cur.execute("SET LOCAL lock_timeout='500ms'")
        proof = cur.execute(SQL, (uid, epoch)).fetchone()
        require(proof and 0 <= proof['committed'] <= MAX_RECEIPTS)
        rows = cur.execute(
            """SELECT content_id,handle,cancelled FROM session_external_receipts
            WHERE uid=%s AND epoch=%s AND committed ORDER BY content_id LIMIT %s""",
            (uid, epoch, MAX_RECEIPTS + 1),
        )
        receipts = [[r['content_id'], r['handle'], r['cancelled']] for r in rows]
    proof.update(
        at=proof['at'].isoformat(),
        stage='sealed_pages' if sealed else 'needs_park',
        owner_key=privacy_owner_key(uid),
        epoch=epoch,
        sql_clear=True,
    )
    request = [REVISION, uid, epoch, proof, receipts]
    validate(request, terminal=sealed, paged=True)
    return request


def _expired(*_):
    raise TimeoutError()


@contextmanager
def exclusive(conn):
    # Use a dedicated, unpooled workerd session. No table writes. Closing
    # this connection releases the session lock even on a failed readback.
    require(conn.autocommit and conn.read_only is True and signal.getitimer(signal.ITIMER_REAL) == (0, 0))
    handler = signal.signal(signal.SIGALRM, _expired)
    try:
        with conn:
            require(
                conn.execute("SELECT NOT pg_is_in_recovery() AND pg_try_advisory_lock(29267,92)").fetchone() == (True,)
            )
            yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, handler)


def _invoke(revision, request, flags, refresh=None):
    def send(pipe, proof):
        line = json.dumps([revision, proof], separators=(',', ':')).encode() + b'\n'
        require(len(line) <= LIMIT)
        pipe.write(line)
        pipe.flush()

    cmd = [sys.executable, '-B', '-m', 'scripts.go_handback_pages', *flags]
    with subprocess.Popen(
        cmd,
        cwd=Path(__file__).resolve().parents[1],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as child:
        try:
            signal.alarm(600)
            if child.stdin is None or child.stdout is None:
                raise ValueError('refused')
            send(child.stdin, request)
            reply = child.stdout.readline(32)
            while reply == b'outcome=verify_seal\n':
                if refresh is None:
                    raise ValueError('refused')
                send(child.stdin, refresh())
                reply = child.stdout.readline(32)
            child.stdin.close()
            dry = flags in ((), ('--verify-reclaim',))
            expected = b'outcome=eligible\n' if dry else b'outcome=complete\n'
            require(reply == expected and child.stdout.read(1) == b'' and child.wait() == 0)
        finally:
            signal.alarm(0)
            if child.poll() is None:
                child.kill()


def member(groups, uid):
    new, previous = groups['new'], groups['previous']
    require(len(new) == 30 and len(previous) == 207 and new.keys().isdisjoint(previous))
    owner = new[uid] if uid in new else previous[uid]
    require(owner['batch_engine'] == 'to_go' and owner.get(EXTERNAL_PIN) is True and CURSOR not in owner)
    epoch = owner['batch_engine_epoch']
    check_subject(uid, epoch)
    return uid, epoch


class ReconciliationRequired(ValueError):
    """The private parent must alert the operator and halt. No automatic retry."""


def start_one(conn, revision, groups, uid, *, claim=None, canary_uid=None, reclaim_after=None):
    """Use only after verified image, runtime, private SQL connection and cohort selection."""
    with exclusive(conn):
        checked_store(revision)
        subject = member(groups, uid)
        completed_canary = None
        if canary_uid is None:
            require(uid in groups['new'])
        else:
            require(canary_uid in groups['new'])
            completed_canary = member(groups, canary_uid)
            require(subject[0] != completed_canary[0])
            _invoke(revision, screen(conn, completed_canary, True), ('--read-back',))
        reclaim = reclaim_after is not None
        require(not reclaim or valid_cursor(reclaim_after))
        request = screen(conn, subject, reclaim)
        if reclaim:
            snapshot = request[3]
            if not isinstance(snapshot, dict):
                raise ValueError('refused')
            snapshot['reclaim_after'] = reclaim_after
        _invoke(revision, request, ('--verify-reclaim',) if reclaim else ())
        if claim is None:
            return 'eligible'
        # The private parent owns the durable, single-use approval. Consume
        # it before the first possible mutation, including uncertain calls.
        if reclaim:
            require(claim(subject, completed_canary, reclaim_after) is True)
        else:
            require(claim(subject, completed_canary) is True)

        def fresh():
            proof = screen(conn, subject, True)
            require(proof[4] == request[4])
            return proof

        try:
            _invoke(revision, request, ('--reclaim-one',) if reclaim else ('--apply-one',), fresh)
            _invoke(revision, fresh(), ('--read-back',))
        except Exception:
            raise ReconciliationRequired(
                'handback stopped: inspect lease and reconcile receipts before retry'
            ) from None
        return 'complete'
