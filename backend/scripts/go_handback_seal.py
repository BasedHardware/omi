# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/29267
"""One externally selected owner. Seal only after parking. Never connect, select owners or log here.

The private caller owns approval, Firestore lease, generation and activity checks.
Only the dedicated primary connection holding go_handback_screen.exclusive may
enter. SQL and Firestore do not share a commit. Stop and reconcile on ANY error.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import TypedDict

from psycopg.pq import TransactionStatus

from scripts.go_handback_continue import check_subject, require, valid_cursor
from scripts.go_handback_start import MAX_RECEIPTS
from utils.batch_pipeline.go_session import is_handle

# Same keys as queue/scope.go and platform/pg/session_fence.go. In particular,
# sessionprivacy.Admit holds the latter BEFORE staging any part outside SQL.
_GUARD = """
WITH keys AS (
 SELECT hashtextextended(%s, seed) AS k FROM (VALUES (447119), (118734921)) s(seed)
), locks AS (
 SELECT * FROM pg_locks WHERE locktype='advisory'
 AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
)
SELECT clock_timestamp(), pg_backend_pid(),
 NOT pg_is_in_recovery() AND pg_my_temp_schema()=0
 AND NOT EXISTS (SELECT FROM unnest(ARRAY[
   'queue_tenants','queue_erasure','queue_settings','session_owner_privacy','session_privacy_purges',
   'session_engine_seals','session_chunks','sessions','session_external_receipts','session_external_parts',
   'session_record_retention'
 ]) r WHERE row_security_active(r))
 AND EXISTS (
   SELECT FROM locks WHERE pid=pg_backend_pid() AND classid=29267 AND objid=92
   AND objsubid=2 AND granted AND mode='ExclusiveLock'),
 EXISTS (SELECT FROM locks JOIN keys ON classid=((k >> 32) & 4294967295)::oid AND objid=(k & 4294967295)::oid
         WHERE objsubid=1 AND pid IS DISTINCT FROM pg_backend_pid())
"""

# A positive privacy decision and an existing tenant are mandatory. No tenant
# creation, expiry settlement, or special case for a retained summary.
_STATUS = """
WITH q AS (SELECT %s::text AS uid)
SELECT p.generation, p.xmin::text, t.xmin::text,
 (SELECT sealed_through FROM session_engine_seals WHERE uid=q.uid),
 EXISTS (SELECT FROM sessions WHERE uid=q.uid AND deleted_at IS NULL AND empty_at IS NULL
         AND (revision<>flushed OR summary_at IS NULL OR (kind='native_record' AND finished_at IS NULL)))
 OR EXISTS (SELECT FROM session_external_parts WHERE uid=q.uid)
 OR EXISTS (SELECT FROM session_record_retention WHERE uid=q.uid AND (blocked OR operation_at IS NOT NULL))
 OR EXISTS (SELECT FROM session_chunks WHERE uid=q.uid AND
    (allowance_deadline IS NOT NULL OR retention_ambiguous OR staging_purge_at IS NOT NULL
     OR staging_purge_if_refused_at IS NOT NULL))
FROM q JOIN queue_tenants t ON t.uid=q.uid JOIN session_owner_privacy p ON p.uid=q.uid
WHERE NOT (p.refused OR p.deleting OR p.purge_staging)
 AND (SELECT count(*)=1 AND count(erasure_salt)=1 FROM queue_settings)
 AND NOT EXISTS (SELECT FROM queue_erasure WHERE tenant_hash=(
   SELECT sha256(erasure_salt || convert_to(q.uid,'UTF8')) FROM queue_settings))
 AND NOT EXISTS (SELECT FROM session_privacy_purges WHERE uid=q.uid
                  AND (finished_at IS NULL OR greatest(enqueued_at, fenced_at, finished_at)
                       >= TIMESTAMPTZ '2026-12-23 02:38:00+00'))
"""

# Row versions catch replacements without reading media, text or paths.
# Include prior epochs to avoid stranding an older multipart upload.
_VERSIONS = """
SELECT state, count(*), sha256(convert_to(string_agg(xmin::text||ctid::text,',' ORDER BY ctid),'UTF8'))
FROM session_chunks WHERE uid=%s GROUP BY state
UNION ALL
SELECT '', count(*), sha256(convert_to(string_agg(xmin::text||ctid::text,',' ORDER BY ctid),'UTF8'))
FROM sessions WHERE uid=%s ORDER BY state
"""


class OwnerSnapshot(TypedDict):
    at: datetime
    sealed_through: int | None
    chunks_by_status: dict[str, int]
    receipts: list[list[str | bool]]
    active: bool
    privacy_generation: int
    binding: bytes
    digest: str


def _guard(conn, uid, deadline=None, *, reserve=0):
    at, pid, locked, busy = conn.execute(_GUARD, (uid,)).fetchone()
    require(locked)
    if deadline is not None:
        require(not busy and at + timedelta(seconds=reserve) < deadline <= at + timedelta(minutes=15))
    return at.astimezone(timezone.utc), pid, busy


@contextmanager
def _transaction(conn, uid, epoch, *, write):
    check_subject(uid, epoch)
    require(conn.autocommit and conn.read_only is True and conn.info.transaction_status == TransactionStatus.IDLE)
    with conn.transaction():
        # PostgreSQL requires READ WRITE for row locks. Only seal_owner issues DML.
        if write:
            conn.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE')
        else:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout = '4s'")
        conn.execute("SET LOCAL lock_timeout = '400ms'")
        conn.execute("SET LOCAL idle_in_transaction_session_timeout = '20s'")
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        yield


def _read(conn, uid: str, epoch: int) -> OwnerSnapshot:
    at, pid, busy = _guard(conn, uid)
    status = conn.execute(_STATUS, (uid,)).fetchall()
    require(len(status) == 1)
    generation, privacy, tenant, sealed, active = status[0]
    require(type(generation) is int and generation >= 0 and (sealed is None or 0 < sealed <= epoch))
    versions = conn.execute(_VERSIONS, (uid, uid)).fetchall()
    counts = {state: n for state, n, _ in versions if state}
    require(set(counts) <= {'pending', 'reserved', 'silent', 'complete', 'failed'})
    history, last_epoch, unfinished = conn.execute(
        """SELECT sha256(convert_to(string_agg(xmin::text||ctid::text,',' ORDER BY ctid),'UTF8')),
                  max(epoch), bool_or(NOT committed)
           FROM session_external_receipts WHERE uid=%s AND epoch<>%s""",
        (uid, epoch),
    ).fetchone()
    require(last_epoch is None or (sealed is not None and last_epoch <= sealed))
    rows = conn.execute(
        """SELECT content_id, handle, cancelled, committed, xmin::text, ctid::text
        FROM session_external_receipts WHERE uid=%s AND epoch=%s ORDER BY content_id LIMIT %s""",
        (uid, epoch, MAX_RECEIPTS + 1),
    ).fetchall()
    require(len(rows) <= MAX_RECEIPTS)
    receipts: list[list[str | bool]] = []
    for key, handle, cancelled, committed, *_ in rows:
        require(valid_cursor(key) and is_handle(handle) and type(cancelled) is type(committed) is bool)
        if not committed:
            active = True
        else:
            receipts.append([key, handle, cancelled])
    material = [
        uid,
        epoch,
        generation,
        privacy,
        tenant,
        history.hex() if history else '',
        rows,
        [(s, n, v.hex() if v else '') for s, n, v in versions],
    ]
    digest = hashlib.sha256(json.dumps(material, separators=(',', ':')).encode()).hexdigest()
    return {
        'at': at,
        'sealed_through': sealed,
        'chunks_by_status': counts,
        'receipts': receipts,
        'active': bool(active or unfinished or busy or counts.get('pending') or counts.get('reserved')),
        'privacy_generation': generation,
        'binding': hashlib.sha256(f'{pid}:{digest}'.encode()).digest(),
        'digest': digest,
    }


def inspect_owner(conn, uid: str, epoch: int) -> OwnerSnapshot:
    """An observation only. A busy owner must be skipped, never force-drained."""
    with _transaction(conn, uid, epoch, write=False):
        return _read(conn, uid, epoch)


def _match(current, expected, *, sealed, age):
    require(expected['active'] is False and current['active'] is False)
    require(timedelta() <= current['at'] - expected['at'] <= timedelta(seconds=age))
    require(current == dict(expected, at=current['at'], sealed_through=sealed))


@contextmanager
def _fence(conn, uid, epoch, expected, deadline, *, seal=False, before_park=False):
    require(isinstance(deadline, datetime) and deadline.utcoffset() is not None)
    require(type(before_park) is bool and deadline <= expected['at'] + timedelta(minutes=15))
    with _transaction(conn, uid, epoch, write=True):
        _guard(conn, uid, deadline, reserve=20)
        for seed in (447119, 118734921):
            require(
                conn.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s,%s))', (uid, seed)).fetchone()
                == (True,)
            )
        # Lock the existing FK parent before reading children. READ COMMITTED
        # ensures a transaction that finished just before the locks is visible.
        require(conn.execute('SELECT 1 FROM queue_tenants WHERE uid=%s FOR UPDATE NOWAIT', (uid,)).fetchone())
        require(conn.execute('SELECT 1 FROM session_owner_privacy WHERE uid=%s FOR SHARE NOWAIT', (uid,)).fetchone())
        conn.execute('SELECT 1 FROM session_engine_seals WHERE uid=%s FOR UPDATE NOWAIT', (uid,))
        conn.execute('SELECT 1 FROM session_external_receipts WHERE uid=%s FOR UPDATE NOWAIT', (uid,))
        conn.execute('SELECT 1 FROM sessions WHERE uid=%s FOR SHARE NOWAIT', (uid,))
        conn.execute('SELECT 1 FROM session_chunks WHERE uid=%s FOR SHARE NOWAIT', (uid,))
        conn.execute('SELECT 1 FROM session_record_retention WHERE uid=%s FOR SHARE NOWAIT', (uid,))
        conn.execute('SELECT 1 FROM session_privacy_purges WHERE uid=%s FOR SHARE NOWAIT', (uid,))
        current = _read(conn, uid, epoch)
        _match(current, expected, sealed=expected['sealed_through'], age=120 if seal or before_park else 900)
        require(seal or before_park or current['sealed_through'] == epoch)
        _guard(conn, uid, deadline, reserve=20)
        yield current
        _match(_read(conn, uid, epoch), expected, sealed=expected['sealed_through'] if before_park else epoch, age=900)
        _guard(conn, uid, deadline, reserve=1)


def seal_owner(conn, uid: str, epoch: int, expected, deadline: datetime, *, check_parked) -> OwnerSnapshot:
    """CAS only the certified watermark. No ordinary SealEpoch side effects."""
    with _fence(conn, uid, epoch, expected, deadline, seal=True) as before:
        # The caller must confirm the exact parked lease, consent and empty
        # activity set within its 13s budget. Never infer consent from SQL.
        require(check_parked() is True)
        _match(_read(conn, uid, epoch), expected, sealed=expected['sealed_through'], age=120)
        _guard(conn, uid, deadline, reserve=5)
        previous = before['sealed_through']
        if previous is None:
            changed = conn.execute(
                """INSERT INTO session_engine_seals (uid,sealed_through)
                   SELECT %s,%s WHERE clock_timestamp()<%s RETURNING sealed_through""",
                (uid, epoch, deadline),
            )
            require(changed.fetchone() == (epoch,))
        elif previous < epoch:
            changed = conn.execute(
                """UPDATE session_engine_seals SET sealed_through=%s
                WHERE uid=%s AND sealed_through=%s AND clock_timestamp()<%s RETURNING sealed_through""",
                (epoch, uid, previous, deadline),
            )
            require(changed.fetchone() == (epoch,))
    after = inspect_owner(conn, uid, epoch)
    _match(after, expected, sealed=epoch, age=120)
    require(after['at'] < deadline)
    return after


@contextmanager
def frozen_owner(conn, uid, epoch, expected, deadline, *, before_park=False):
    """Hold trusted writer fences across ONE bounded park, page or release. No SQL DML."""
    with _fence(conn, uid, epoch, expected, deadline, before_park=before_park) as current:
        yield current
