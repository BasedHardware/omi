"""Synthetic #29267 interleavings on an isolated, socket-only PostgreSQL cluster."""

from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import psycopg
import pytest

from scripts import go_handback_seal as handback

pytestmark = pytest.mark.integration
UID = 'test-handback-only'
EPOCH = 7


def expires(seconds=300):
    return datetime.now(timezone.utc) + timedelta(seconds=seconds)


@pytest.fixture(scope='module')
def cluster():
    if not (shutil.which('initdb') and shutil.which('pg_ctl')) or os.getuid() == 0:
        pytest.skip('requires local PostgreSQL binaries and an unprivileged user')
    # Never use an ambient service, credential, server, or port.
    go = Path(__file__).resolve().parents[3] / 'backend-go' / 'internal'
    with tempfile.TemporaryDirectory(prefix='seal-', dir='/tmp') as work, pytest.MonkeyPatch.context() as env:
        for name in tuple(os.environ):
            if name.startswith('PG'):
                env.delenv(name)
        env.setenv("LC_ALL", "C")
        data = work + '/pg'
        subprocess.run(
            ['initdb', '-D', data, '-U', 'fixture', '-A', 'trust', '--no-locale', '-E', 'UTF8'],
            check=True,
            capture_output=True,
        )
        ctl = ['pg_ctl', '-D', data, '-w']
        subprocess.run(
            [*ctl, '-l', work + '/server.log', '-o', f"-k {work} -h '' -p 54597", 'start'],
            check=True,
            capture_output=True,
        )
        try:

            def connect():
                return psycopg.connect(host=work, port=54597, dbname='postgres', user='fixture', autocommit=True)

            with connect() as db:
                root = db.execute('SHOW data_directory').fetchone()
                assert root and Path(root[0]).samefile(data)
                for folder, numbers in [
                    ('queue', [1, 2, 3]),
                    ('adapters/sessionstore', [*range(1, 10), 18]),
                    ('adapters/sessionprivacy', [2, 4, 5]),
                ]:
                    for number in numbers:
                        (sql,) = (go / folder / 'migrations').glob(f'{number:03d}_*.sql')
                        db.execute(sql.read_bytes())
            yield connect
        finally:
            subprocess.run([*ctl, '-m', 'immediate', 'stop'], check=True, capture_output=True)


@pytest.fixture
def pair(cluster):
    with cluster() as db, cluster() as other:
        other.execute('TRUNCATE queue_tenants, queue_erasure, session_owner_privacy, session_privacy_purges CASCADE')
        other.execute('INSERT INTO queue_tenants(uid) VALUES (%s)', (UID,))
        other.execute("INSERT INTO session_owner_privacy VALUES (%s,now(),4,'',false,false,false)", (UID,))
        other.execute(
            """INSERT INTO sessions(uid, session_id, capture_start_s, capture_end_s, summary_at, conversation_id)
               VALUES (%s,'s',1,2,now(),'c')""",
            (UID,),
        )
        other.execute(
            """INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state)
               VALUES (%s,'k','s',1,2,'complete'), (%s,'z',NULL,1,2,'silent')""",
            (UID, UID),
        )
        other.execute(
            """INSERT INTO session_external_receipts(uid, content_id, epoch, handle, keys, committed, cancelled)
               SELECT %s, lpad(i::text,64,'0'), 7, 'bp_go_'||lpad(i::text,64,'0'), ARRAY['k'], true, i=2
               FROM generate_series(111,1,-1) i""",
            (UID,),
        )
        db.read_only = True
        db.execute('SELECT pg_advisory_lock(29267,92)')
        yield db, other


def observed(db):
    return handback.inspect_owner(db, UID, EPOCH)


def seal(db, expected, check_parked=lambda: True):
    return handback.seal_owner(db, UID, EPOCH, expected, expires(), check_parked=check_parked)


def unchanged(db):
    # Compare every column on our synthetic rows, including cancelled receipts.
    return [
        db.execute('SELECT row_to_json(t)::text FROM ' + table + ' t ORDER BY 1').fetchall()
        for table in (
            'queue_tenants',
            'queue_settings',
            'queue_erasure',
            'sessions',
            'session_chunks',
            'session_external_receipts',
            'session_external_parts',
            'session_owner_privacy',
            'session_privacy_purges',
        )
    ]


@pytest.mark.parametrize('previous', [None, 6, 7])
def test_only_one_watermark_changes(pair, previous):
    db, other = pair
    if previous:
        other.execute('INSERT INTO session_engine_seals VALUES (%s,%s)', (UID, previous))
    original = unchanged(other)
    expected = observed(db)
    assert expected['privacy_generation'] == 4 and expected['sealed_through'] == previous
    assert expected['chunks_by_status'] == {'complete': 1, 'silent': 1}
    assert expected['receipts'] == [[f'{i:064}', f'bp_go_{i:064}', i == 2] for i in range(1, 112)]
    assert expected['active'] is False and db.read_only
    result = seal(db, expected)
    assert result == dict(expected, at=result['at'], sealed_through=7)
    assert result['at'] > expected['at']
    assert db.read_only and other.execute('SELECT * FROM session_engine_seals').fetchall() == [(UID, EPOCH)]
    with handback.frozen_owner(db, UID, EPOCH, result, expires()) as fresh:
        assert fresh['binding'] == result['binding']
    assert unchanged(other) == original


@pytest.mark.parametrize(
    'sql',
    [
        'DELETE FROM queue_tenants',
        'DELETE FROM session_owner_privacy',
        'UPDATE session_owner_privacy SET refused=true',
        'UPDATE session_owner_privacy SET purge_staging=true',
        'INSERT INTO session_privacy_purges(uid) SELECT uid FROM queue_tenants',
        "INSERT INTO queue_erasure SELECT sha256(erasure_salt||convert_to(uid,'UTF8')) FROM queue_tenants, queue_settings",
        'DELETE FROM queue_settings',
        'INSERT INTO session_engine_seals SELECT uid,8 FROM queue_tenants',
        "UPDATE session_external_receipts SET handle='unknown'",
        'UPDATE session_external_receipts SET epoch=8',
    ],
)
def test_ambiguous_authority_fails_closed(pair, sql):
    db, other = pair
    expected = observed(db)
    other.execute(sql)
    before = unchanged(other)
    with pytest.raises(ValueError):
        observed(db)
    with pytest.raises(ValueError):
        seal(db, expected)
    assert unchanged(other) == before
    if sql == 'DELETE FROM queue_settings':
        other.execute('INSERT INTO queue_settings DEFAULT VALUES')


@pytest.mark.parametrize(
    'sql',
    [
        "UPDATE session_chunks SET state='pending', allowance_deadline=now()-interval '1 day' WHERE chunk_key='k'",
        "UPDATE session_chunks SET state='reserved', lease_until=now()-interval '1 day' WHERE chunk_key='k'",
        "UPDATE sessions SET summary_at=NULL",
        "UPDATE sessions SET revision=1, dirty_since=now()",
        "UPDATE sessions SET kind='native_record', live=true",
        "UPDATE session_external_receipts SET committed=false",
        "INSERT INTO session_external_parts SELECT uid,content_id,epoch,'k',now(),'{}'::jsonb FROM session_external_receipts LIMIT 1",
        "INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,'c',true FROM queue_tenants",
    ],
)
def test_unfinished_deferred(pair, sql):
    db, other = pair
    expected = observed(db)
    other.execute(sql)
    before = unchanged(other)
    busy = observed(db)
    assert busy['active'] is True
    for snapshot in (busy, expected):
        with pytest.raises(ValueError):
            seal(db, snapshot)
    assert unchanged(other) == before
    assert not other.execute('SELECT * FROM session_engine_seals').fetchall()


@pytest.mark.parametrize(
    'sql',
    [
        'UPDATE session_owner_privacy SET generation=5',
        'UPDATE session_external_receipts SET cancelled=NOT cancelled',
        "UPDATE session_external_receipts SET keys=ARRAY['another']",
        "UPDATE session_chunks SET chunk_key='new' WHERE chunk_key='k'",
        'UPDATE sessions SET revision=1, flushed=1',
        'INSERT INTO session_engine_seals SELECT uid,6 FROM queue_tenants',
    ],
)
def test_stale_snapshot_even_with_same_counts(pair, sql):
    db, other = pair
    expected = observed(db)
    other.execute(sql)
    with pytest.raises(ValueError):
        seal(db, expected)


@pytest.mark.parametrize('seed', [447119, 118734921])
def test_concurrent_writer_before_and_during_page(pair, seed):
    db, other = pair
    expected = observed(db)
    query = 'SELECT pg_try_advisory_xact_lock_shared(hashtextextended(%s,%s))'
    with other.transaction():
        assert other.execute(query, (UID, seed)).fetchone() == (True,)
        assert observed(db)['active']
        with pytest.raises(ValueError):
            seal(db, expected)
    result = seal(db, expected)
    with handback.frozen_owner(db, UID, EPOCH, result, expires()):
        assert other.execute(query, (UID, seed)).fetchone() == (False,)
        assert other.execute(query, ('unrelated', seed)).fetchone() == (True,)
        assert other.execute('SELECT sealed_through FROM session_engine_seals WHERE uid=%s', (UID,)).fetchone() == (7,)
    assert other.execute(query, (UID, seed)).fetchone() == (True,)


def test_global_lock_and_bounds(pair):
    db, other = pair
    expected = observed(db)
    assert not other.execute('SELECT pg_try_advisory_lock(29267,92)').fetchone()[0]
    with pytest.raises(ValueError):
        handback.seal_owner(db, UID, EPOCH + 1, expected, expires(), check_parked=lambda: True)
    for deadline in (expires(-1), expires(905), expires(3), datetime.now()):
        with pytest.raises(ValueError):
            handback.seal_owner(db, UID, EPOCH, expected, deadline, check_parked=lambda: True)
    with pytest.raises(ValueError):
        seal(db, dict(expected, at=expires(-122)))
    with pytest.raises(ValueError):
        seal(db, dict(expected, receipts=[]))
    with pytest.raises(ValueError):
        with handback.frozen_owner(db, UID, EPOCH, expected, expires()):
            pytest.fail('must be sealed before import')
    db.execute('SELECT pg_advisory_unlock(29267,92)')
    other.execute('SELECT pg_advisory_lock(29267,92)')
    with pytest.raises(ValueError):
        observed(db)
    with pytest.raises(ValueError):
        seal(db, expected)
    other.read_only = True
    with pytest.raises(ValueError):
        seal(other, expected)
    assert not db.execute('SELECT * FROM session_engine_seals').fetchall()


def test_interruption_before_commit_and_during_page(pair, monkeypatch):
    db, other = pair
    expected = observed(db)
    execute = db.execute

    def interrupt(query, *args, **kwargs):
        cursor = execute(query, *args, **kwargs)
        if 'INSERT INTO session_engine_seals' in query:
            assert not other.execute('SELECT * FROM session_engine_seals').fetchall()
            raise KeyboardInterrupt()
        return cursor

    with monkeypatch.context() as patch:
        patch.setattr(db, 'execute', interrupt)
        with pytest.raises(KeyboardInterrupt):
            seal(db, expected)
    assert not other.execute('SELECT * FROM session_engine_seals').fetchall()
    result = seal(db, expected)
    with pytest.raises(KeyboardInterrupt):
        with handback.frozen_owner(db, UID, EPOCH, result, expires()):
            raise KeyboardInterrupt()
    assert observed(db)['sealed_through'] == 7
    other.execute("UPDATE session_external_receipts SET cancelled=true")
    with pytest.raises(ValueError):
        with handback.frozen_owner(db, UID, EPOCH, result, expires()):
            pytest.fail('SQL receipts changed')


def test_never_park_on_stale_sql_or_seal_with_stale_lease(pair):
    db, other = pair
    expected = observed(db)
    with handback.frozen_owner(db, UID, EPOCH, expected, expires(), before_park=True) as before:
        assert before['sealed_through'] is None
    calls = []

    def no_park():
        calls.append(1)
        assert other.execute(
            'SELECT pg_try_advisory_xact_lock_shared(hashtextextended(%s,118734921))', (UID,)
        ).fetchone() == (False,)
        return False

    with pytest.raises(ValueError):
        seal(db, expected, no_park)
    assert calls == [1]
    assert not other.execute('SELECT * FROM session_engine_seals').fetchall()
    other.execute('UPDATE session_external_receipts SET cancelled=true')
    with pytest.raises(ValueError):
        with handback.frozen_owner(db, UID, EPOCH, expected, expires(), before_park=True):
            pytest.fail('must not park')
    with pytest.raises(ValueError):
        seal(db, expected, no_park)
    assert calls == [1]


@pytest.mark.parametrize('seed', [447119, 118734921])
def test_waiting_new_admission_before_seal_stops_write(pair, seed):
    db, other = pair
    expected = observed(db)
    other.execute("SET statement_timeout = '4s'")
    with ThreadPoolExecutor(max_workers=1) as writers:

        def new_upload():
            future = writers.submit(
                other.execute, 'SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,%s))', (UID, seed)
            )
            limit = monotonic() + 2
            while monotonic() < limit and not future.done():
                if db.execute(
                    "SELECT EXISTS(SELECT FROM pg_locks WHERE pid=%s AND NOT granted)", (other.info.backend_pid,)
                ).fetchone()[0]:
                    return True
            pytest.fail('new upload did not wait')

        with pytest.raises(ValueError):
            seal(db, expected, new_upload)
    assert not other.execute('SELECT * FROM session_engine_seals').fetchall()


def test_row_locks_prevent_competing_receipts_and_new_chunks(pair):
    db, other = pair
    expected = observed(db)
    other.execute("SET lock_timeout='60ms'")
    with handback.frozen_owner(db, UID, EPOCH, expected, expires(), before_park=True):
        for command in (
            'UPDATE session_external_receipts SET cancelled=true',
            "INSERT INTO session_chunks(uid,chunk_key,capture_start_s,capture_end_s,state) SELECT uid,'later',0,1,'silent' FROM queue_tenants",
            "UPDATE session_owner_privacy SET refused=true",
            "UPDATE sessions SET summary_at=NULL",
        ):
            with pytest.raises(psycopg.errors.LockNotAvailable):
                other.execute(command)
    with other.transaction():
        other.execute('SELECT 1 FROM session_chunks FOR UPDATE')
        with pytest.raises(psycopg.errors.LockNotAvailable):
            seal(db, expected)
    assert not other.execute('SELECT * FROM session_engine_seals').fetchall()


def test_earlier_receipts_untouched_and_current_page_limit(pair):
    db, other = pair
    other.execute("INSERT INTO session_engine_seals SELECT uid,6 FROM queue_tenants")
    other.execute("""INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed)
           SELECT uid,content_id,5,handle,keys,true FROM session_external_receipts""")
    other.execute(
        """INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed)
           SELECT %s,lpad(i::text,64,'0'),7,'bp_go_'||lpad(i::text,64,'0'),ARRAY['k'],true
           FROM generate_series(112,4002) i""",
        (UID,),
    )
    expected = observed(db)
    assert len(expected['receipts']) == 4002
    other.execute("UPDATE session_external_receipts SET cancelled=true WHERE epoch=5")
    with pytest.raises(ValueError):
        seal(db, expected)
    assert len(seal(db, observed(db))['receipts']) == 4002
    other.execute(
        """INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed)
           SELECT %s,lpad(i::text,64,'0'),7,'bp_go_'||lpad(i::text,64,'0'),ARRAY['k'],true
           FROM generate_series(4003,4097) i""",
        (UID,),
    )
    with pytest.raises(ValueError):
        observed(db)


def test_interrupted_committed_readback_must_stop(pair, monkeypatch):
    db, other = pair
    expected = observed(db)
    original = handback.inspect_owner

    def raced(*args):
        assert other.execute('SELECT sealed_through FROM session_engine_seals').fetchone() == (EPOCH,)
        other.execute('UPDATE session_external_receipts SET cancelled=true')
        return original(*args)

    monkeypatch.setattr(handback, 'inspect_owner', raced)
    with pytest.raises(ValueError):
        seal(db, expected)
    assert other.execute('SELECT sealed_through FROM session_engine_seals').fetchone() == (EPOCH,)


def test_synthetic_server_clock_expiry_during_callback(pair, monkeypatch):
    db, other = pair
    expected = observed(db)

    execute = db.execute

    def advance_clock(query, *args, **kwargs):
        return execute(query.replace("clock_timestamp()", "clock_timestamp()+interval '301 seconds'"), *args, **kwargs)

    def expired_park():
        # Advance only the isolated server clock projection beyond the lease.
        monkeypatch.setattr(db, 'execute', advance_clock)
        return True

    with pytest.raises(ValueError):
        seal(db, expected, expired_park)
    assert not other.execute('SELECT * FROM session_engine_seals').fetchall()


def test_explicitly_empty_receipts_require_existing_tenant_and_authority(pair):
    db, other = pair
    other.execute('DELETE FROM session_external_receipts')
    snapshot = observed(db)
    assert not snapshot['receipts']
    result = seal(db, snapshot)
    assert result['sealed_through'] == 7 and not result['receipts']
    with handback.frozen_owner(db, UID, EPOCH, result, expires()):
        assert db.execute('SELECT count(*) FROM session_external_receipts').fetchone() == (0,)


@pytest.mark.parametrize('finished', ['2026-12-01 00:00:01+00', '2026-12-23 02:38:00+00', '2026-12-23 03:00:00+00'])
def test_purge_since_roster_is_never_replayed(pair, finished):
    db, other = pair
    other.execute(
        """INSERT INTO session_privacy_purges(uid,enqueued_at,finished_at)
                     SELECT uid,'2026-12-01 00:00:00+00',%s FROM queue_tenants""",
        (finished,),
    )
    if finished.startswith('2026-12-01'):
        assert seal(db, observed(db))['sealed_through'] == 7
    else:
        with pytest.raises(ValueError):
            observed(db)
        assert not other.execute('SELECT FROM session_engine_seals').fetchall()
