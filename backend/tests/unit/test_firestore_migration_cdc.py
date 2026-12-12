"""Firestore region-move CDC tooling (SCA-6184 Path B): copy, worker, log, reconcile, compare."""

import datetime as dt
import math
import sys
import threading
from pathlib import Path
from typing import Any, Optional, Sequence

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from google.cloud.firestore_v1.types import document, firestore, write  # noqa: E402

from scripts.firestore_migration.cdc import changelog, cli, docio, loadgen, paths, reconcile, worker  # noqa: E402
from scripts.firestore_migration.cdc.changelog import GroupCommitLog, LogRow  # noqa: E402
from scripts.firestore_migration.cdc.docio import Copier, SourceDoc, WriteOp  # noqa: E402
from scripts.firestore_migration.cdc.paths import Database  # noqa: E402

SRC = Database('proj', '(default)')
DST = Database('proj', 'omi-uc1')
DocPb = document.Document.pb()
ValuePb = document.Value.pb()


def fields_of(**values: Any) -> Any:
    doc = DocPb()
    for key, value in values.items():
        doc.fields[key].CopyFrom(value)
    return doc.fields


def v(**kw: Any) -> Any:
    return ValuePb(**kw)


class FakeStore:
    """In-memory DocStore keyed by (database, path); fields are deep-copied like the wire."""

    def __init__(self) -> None:
        self.docs: dict[tuple[str, str], Any] = {}
        self.versions: dict[tuple[str, str], int] = {}
        self.fail_writes: list[tuple[int, str]] = []
        self.fail_gets = 0
        self.before_write: Optional[Any] = None
        self.gets = 0
        self.write_calls: list[list[WriteOp]] = []

    def put(self, db: Database, path: str, fields: Optional[Any]) -> None:
        key = (db.name, path)
        if fields is None:
            self.docs.pop(key, None)
        else:
            doc = DocPb()
            doc.fields.MergeFrom(fields)
            self.docs[key] = doc
        self.versions[key] = self.versions.get(key, 0) + 1

    def get_many(self, db: Database, paths_: Sequence[str], metadata_only: bool = False) -> dict[str, SourceDoc]:
        self.gets += 1
        if self.fail_gets:
            self.fail_gets -= 1
            raise docio.TransientError('unavailable')
        out = {}
        for p in paths_:
            doc = self.docs.get((db.name, p))
            if doc is None:
                out[p] = SourceDoc(p, None, None)
            else:
                copy = DocPb()
                copy.CopyFrom(doc)
                out[p] = SourceDoc(p, copy.fields, (self.versions[(db.name, p)], 0))
        return out

    def write_many(self, db: Database, ops: Sequence[WriteOp]) -> list[Optional[tuple[int, str]]]:
        self.write_calls.append(list(ops))
        if self.before_write is not None:
            hook, self.before_write = self.before_write, None
            hook()
        out: list[Optional[tuple[int, str]]] = []
        for op in ops:
            if self.fail_writes:
                out.append(self.fail_writes.pop(0))
                continue
            self.put(db, op.path, op.fields)
            out.append(None)
        return out


def canon(store: FakeStore, db: Database, path: str) -> bytes:
    doc = store.docs.get((db.name, path))
    return b'' if doc is None else reconcile.canonical(doc.fields)


def edge_fields() -> Any:
    nested = v()
    nested.map_value.fields['nan'].double_value = math.nan
    nested.array_value  # noqa: B018 - touching an unset oneof is harmless
    arr = v()
    arr.array_value.values.append(v(integer_value=-(2**63)))
    arr.array_value.values.append(v(double_value=-0.0))
    arr.array_value.values.append(v(bytes_value=b'\x00\xff'))
    ts = v()
    ts.timestamp_value.seconds = 1_700_000_000
    ts.timestamp_value.nanos = 123_456_000
    return fields_of(
        nan=v(double_value=math.nan),
        negzero=v(double_value=-0.0),
        inf=v(double_value=math.inf),
        big=v(integer_value=2**63 - 1),
        one_double=v(double_value=1.0),
        one_int=v(integer_value=1),
        ts=ts,
        nested=nested,
        arr=arr,
        ref=v(reference_value=f'{SRC.documents_root}/users/u1'),
        geo=v(geo_point_value={'latitude': 1.5, 'longitude': -2.25}),
        null=v(null_value=0),
        s=v(string_value='ünïcødé ✓'),
    )


# --- paths -----------------------------------------------------------------


def test_parse_database_forms():
    assert paths.parse_database('projects/p/databases/omi-uc1') == Database('p', 'omi-uc1')
    assert paths.parse_database('p/(default)') == Database('p', '(default)')
    assert paths.parse_database('omi-uc1', default_project='p') == Database('p', 'omi-uc1')
    with pytest.raises(ValueError):
        paths.parse_database('omi-uc1')
    with pytest.raises(ValueError):
        paths.parse_database('projects/p/x/y')


def test_event_path_from_headers():
    assert paths.event_document_path({'Ce-Document': 'users/u1/conversations/c1'}) == 'users/u1/conversations/c1'
    assert paths.event_document_path({'ce-subject': 'documents/users/u1'}) == 'users/u1'
    for bad in ({}, {'ce-document': 'users'}, {'ce-subject': 'documents/a//b/c'}):
        with pytest.raises(ValueError):
            paths.event_document_path(bad)


def test_event_database_from_source_or_attributes():
    assert paths.event_database({'ce-source': '//firestore.googleapis.com/projects/p/databases/(default)'}) == Database(
        'p', '(default)'
    )
    assert paths.event_database({'ce-project': 'p', 'ce-database': 'omi-uc1'}) == Database('p', 'omi-uc1')
    assert paths.event_database({}) is None


def test_rewrite_reference_only_touches_source_database():
    assert paths.rewrite_reference(f'{SRC.documents_root}/a/b', SRC, DST) == f'{DST.documents_root}/a/b'
    other = 'projects/other/databases/(default)/documents/a/b'
    assert paths.rewrite_reference(other, SRC, DST) == other


# --- copier ----------------------------------------------------------------


def test_copy_preserves_every_value_bit_for_bit():
    store = FakeStore()
    store.put(SRC, 'users/u1', edge_fields())
    result = Copier(store, SRC, DST).copy_paths(['users/u1'])
    assert (result.read, result.written, result.deleted, result.failed) == (1, 1, 0, {})
    assert canon(store, DST, 'users/u1') == canon(store, SRC, 'users/u1') != b''
    copied = store.docs[(DST.name, 'users/u1')].fields
    assert math.isnan(copied['nan'].double_value)
    assert math.copysign(1.0, copied['negzero'].double_value) == -1.0
    assert copied['one_double'].WhichOneof('value_type') == 'double_value'
    assert copied['one_int'].WhichOneof('value_type') == 'integer_value'
    assert copied['ref'].reference_value.startswith(SRC.documents_root)  # untouched without the flag


def test_copy_deletes_target_when_source_is_gone():
    store = FakeStore()
    store.put(DST, 'users/u1', fields_of(a=v(integer_value=1)))
    result = Copier(store, SRC, DST).copy_paths(['users/u1', 'users/u1'])
    assert (result.read, result.deleted) == (1, 1)
    assert (DST.name, 'users/u1') not in store.docs


def test_copy_rewrites_references_when_asked():
    store = FakeStore()
    store.put(SRC, 'users/u1', edge_fields())
    Copier(store, SRC, DST, rewrite_references=True).copy_paths(['users/u1'])
    copied = store.docs[(DST.name, 'users/u1')].fields
    assert copied['ref'].reference_value == f'{DST.documents_root}/users/u1'
    # compare treats a rewritten reference as equal
    res = reconcile.compare_paths(store, SRC, DST, ['users/u1'], workers=1, references_rewritten=True)
    assert res.equal == 1 and res.mismatches == 0


def test_transient_write_is_retried_then_succeeds():
    store = FakeStore()
    store.put(SRC, 'a/1', fields_of(x=v(integer_value=1)))
    store.fail_writes = [(14, 'unavailable')]
    result = Copier(store, SRC, DST, sleep=lambda _: None).copy_paths(['a/1'])
    assert result.written == 1 and not result.transient
    assert len(store.write_calls) == 2


def test_permanent_and_exhausted_failures_are_reported_not_raised():
    store = FakeStore()
    store.put(SRC, 'a/1', fields_of(x=v(integer_value=1)))
    store.put(SRC, 'a/2', fields_of(x=v(integer_value=2)))
    store.fail_writes = [(3, 'invalid'), (14, 'x'), (14, 'x'), (14, 'x'), (14, 'x')]
    result = Copier(store, SRC, DST, sleep=lambda _: None).copy_paths(['a/1', 'a/2'])
    assert 'a/1' in result.failed and 'a/2' in result.transient
    store.fail_gets = 10
    result = Copier(store, SRC, DST, sleep=lambda _: None).copy_paths(['a/1'])
    assert 'a/1' in result.transient and result.read == 0


def test_verify_after_write_closes_the_two_worker_race():
    store = FakeStore()
    store.put(SRC, 'hot/1', fields_of(n=v(integer_value=1)))

    # Between worker A's read (v1) and its write, B writes v2 to the source and target.
    def race() -> None:
        store.put(SRC, 'hot/1', fields_of(n=v(integer_value=2)))
        store.put(DST, 'hot/1', fields_of(n=v(integer_value=2)))

    store.before_write = race
    plain = Copier(store, SRC, DST)
    plain.copy_paths(['hot/1'])
    assert store.docs[(DST.name, 'hot/1')].fields['n'].integer_value == 1  # stale: the race

    store.before_write = lambda: store.put(SRC, 'hot/1', fields_of(n=v(integer_value=3)))
    result = Copier(store, SRC, DST, verify_after_write=True).copy_paths(['hot/1'])
    assert result.rechecked == 1
    assert store.docs[(DST.name, 'hot/1')].fields['n'].integer_value == 3


def test_write_batches_respect_count_and_bytes():
    ops = [WriteOp(f'a/{i}') for i in range(1200)]
    assert [len(b) for b in docio.write_batches(ops, lambda op: 1)] == [500, 500, 200]
    big = [WriteOp(f'b/{i}') for i in range(5)]
    sizes = [len(b) for b in docio.write_batches(big, lambda op: 4 * 1024 * 1024)]
    assert sizes == [2, 2, 1]


def test_same_database_is_refused():
    with pytest.raises(ValueError):
        Copier(FakeStore(), SRC, SRC)


# --- worker ----------------------------------------------------------------

HEADERS = {
    'ce-id': 'ev-1',
    'ce-time': '2026-12-02T10:00:00.123456789Z',
    'ce-document': 'users/u1',
    'ce-source': f'//firestore.googleapis.com/{SRC.name}',
}


def processor(store: FakeStore, append: Any = None) -> tuple[worker.EventProcessor, list[LogRow]]:
    rows: list[LogRow] = []
    proc = worker.EventProcessor(
        Copier(store, SRC, DST, sleep=lambda _: None),
        append or rows.append,
        now=lambda: dt.datetime(2026, 12, 2, 10, 0, 1, tzinfo=dt.timezone.utc),
    )
    return proc, rows


def test_worker_copies_then_logs_then_acks():
    store = FakeStore()
    store.put(SRC, 'users/u1', fields_of(a=v(integer_value=1)))
    proc, rows = processor(store)
    assert proc.handle(HEADERS) == (200, 'written')
    assert canon(store, DST, 'users/u1') == canon(store, SRC, 'users/u1')
    [row] = rows
    assert (row.path, row.outcome, row.event_id) == ('users/u1', 'written', 'ev-1')
    assert row.event_time == dt.datetime(2026, 12, 2, 10, 0, 0, 123456, tzinfo=dt.timezone.utc)
    assert row.source_db == SRC.name and row.target_db == DST.name


def test_worker_logs_deletes():
    store = FakeStore()
    store.put(DST, 'users/u1', fields_of(a=v(integer_value=1)))
    proc, rows = processor(store)
    assert proc.handle(HEADERS) == (200, 'deleted')
    assert rows[0].outcome == 'deleted'


def test_worker_returns_503_when_the_log_write_fails():
    store = FakeStore()
    store.put(SRC, 'users/u1', fields_of(a=v(integer_value=1)))

    def broken(_row: LogRow) -> None:
        raise RuntimeError('bigquery down')

    proc, _ = processor(store, broken)
    assert proc.handle(HEADERS)[0] == 503
    assert proc.stats['log_errors'] == 1


def test_worker_logs_transient_failure_before_asking_for_redelivery():
    store = FakeStore()
    store.fail_gets = 99
    proc, rows = processor(store)
    code, _ = proc.handle(HEADERS)
    assert code == 503
    assert [r.outcome for r in rows] == ['failed']  # the path is covered by reconcile even if redelivery is lost


def test_worker_acks_permanent_failure_after_logging_it():
    store = FakeStore()
    store.put(SRC, 'users/u1', fields_of(a=v(integer_value=1)))
    store.fail_writes = [(3, 'invalid argument')]
    proc, rows = processor(store)
    assert proc.handle(HEADERS)[0] == 200
    assert rows[0].outcome == 'failed' and 'invalid' in (rows[0].detail or '')


def test_worker_drops_events_from_another_database_and_rejects_garbage():
    proc, rows = processor(FakeStore())
    other = dict(HEADERS, **{'ce-source': '//firestore.googleapis.com/projects/proj/databases/staging'})
    assert proc.handle(other)[0] == 204
    assert proc.handle({'ce-id': 'x'})[0] == 400
    assert rows == []


# --- change log ------------------------------------------------------------


def test_group_commit_batches_concurrent_appends():
    batches: list[int] = []
    gate = threading.Event()

    def insert(rows: Sequence[LogRow]) -> None:
        gate.wait(5)
        batches.append(len(rows))

    log = GroupCommitLog(insert, max_rows=1000, max_wait_s=0.2, flushers=1)
    row = LogRow('a/1', dt.datetime.now(dt.timezone.utc), dt.datetime.now(dt.timezone.utc), 's', 't', 'written')
    threads = [threading.Thread(target=log.append, args=(row,)) for _ in range(50)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join(10)
    log.close()
    assert sum(batches) == 50 and len(batches) <= 3


def test_group_commit_failure_reaches_every_waiter():
    def insert(_rows: Sequence[LogRow]) -> None:
        raise RuntimeError('insertAll 500')

    log = GroupCommitLog(insert, max_rows=10, max_wait_s=0.01, flushers=1)
    row = LogRow('a/1', dt.datetime.now(dt.timezone.utc), dt.datetime.now(dt.timezone.utc), 's', 't', 'written')
    with pytest.raises(RuntimeError, match='insertAll'):
        log.append(row)
    log.close()


def test_parse_time_and_row_json():
    assert changelog.parse_time('2026-12-02T10:00:00Z') == dt.datetime(2026, 12, 2, 10, tzinfo=dt.timezone.utc)
    assert changelog.parse_time('2026-12-02T10:00:00.5+00:00').microsecond == 500000
    assert changelog.parse_time('2026-12-02T10:00:00.123456789Z').microsecond == 123456
    assert changelog.parse_time('2026-12-02T12:00:00.25+02:00') == dt.datetime(
        2026, 12, 2, 10, 0, 0, 250000, tzinfo=dt.timezone.utc
    )
    with pytest.raises(ValueError):
        changelog.parse_time('yesterday')
    row = LogRow(
        'a/1',
        dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
        dt.datetime(2026, 1, 1, 0, 0, 1),
        's',
        't',
        'failed',
        'e',
        'x' * 5000,
        7,
    )
    data = row.as_json()
    assert data['event_time'] == '2026-01-01T00:00:00Z' and data['logged_at'] == '2026-01-01T00:00:01Z'
    assert len(data['detail']) == 1000 and data['copy_ms'] == 7


class FakeResponse:
    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self) -> dict[str, Any]:
        return self._body


class FakeSession:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = responses
        self.posts: list[tuple[str, Any]] = []

    def post(self, url: str, json: Any = None, timeout: float = 0) -> FakeResponse:
        self.posts.append((url, json))
        return self.responses.pop(0)

    def get(self, url: str, params: Any = None, timeout: float = 0) -> FakeResponse:
        return self.responses.pop(0)


def test_insert_raises_on_rejected_rows_and_dedupes_by_event_id():
    row = LogRow('a/1', dt.datetime.now(dt.timezone.utc), dt.datetime.now(dt.timezone.utc), 's', 't', 'written', 'ev-9')
    session = FakeSession([FakeResponse(200, {}), FakeResponse(200, {'insertErrors': [{'index': 0}]})])
    log = changelog.BigQueryChangeLog('p', 'd', session=session)
    log.insert([row])
    assert session.posts[0][1]['rows'][0]['insertId'] == 'ev-9:written'
    with pytest.raises(RuntimeError, match='rejected'):
        log.insert([row])


def test_paths_since_filters_direction_and_pages():
    session = FakeSession(
        [
            FakeResponse(
                200,
                {
                    'jobComplete': True,
                    'jobReference': {'jobId': 'j'},
                    'totalRows': '2',
                    'rows': [{'f': [{'v': 'a/1'}]}],
                    'pageToken': 't',
                },
            ),
            FakeResponse(200, {'jobComplete': True, 'rows': [{'f': [{'v': 'a/2'}]}]}),
        ]
    )
    log = changelog.BigQueryChangeLog('p', 'd', session=session)
    got = log.paths_since(SRC.name, DST.name, dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc))
    assert got == ['a/1', 'a/2']
    body = session.posts[0][1]
    assert 'source_db = @source' in body['query'] and 'GROUP BY path' in body['query']
    params = {p['name']: p['parameterValue']['value'] for p in body['queryParameters']}
    assert params['source'] == SRC.name and params['target'] == DST.name and params['since'] == '2026-12-01T00:00:00Z'


# --- reconcile and compare -------------------------------------------------


def test_reconcile_converges_target_to_source():
    store = FakeStore()
    for i in range(450):
        store.put(SRC, f'c/{i}', fields_of(i=v(integer_value=i)))
    store.put(DST, 'c/999', fields_of(stale=v(boolean_value=True)))  # deleted at the source
    store.put(DST, 'c/1', fields_of(i=v(integer_value=-1)))  # stale value
    logged = [f'c/{i}' for i in range(450)] + ['c/999']
    result = reconcile.reconcile_paths(Copier(store, SRC, DST), logged, workers=4)
    assert (result.read, result.written, result.deleted) == (451, 450, 1)
    res = reconcile.compare_paths(store, SRC, DST, logged, workers=4)
    assert res.mismatches == 0 and res.equal == 450 and res.both_missing == 1


def test_compare_paths_finds_each_kind_of_difference():
    store = FakeStore()
    store.put(SRC, 'a/same', edge_fields())
    store.put(DST, 'a/same', edge_fields())  # NaN == NaN byte-wise
    store.put(SRC, 'a/missing', fields_of(x=v(integer_value=1)))
    store.put(DST, 'a/extra', fields_of(x=v(integer_value=1)))
    store.put(SRC, 'a/diff', fields_of(x=v(integer_value=1)))
    store.put(DST, 'a/diff', fields_of(x=v(double_value=1.0)))  # same number, different type
    res = reconcile.compare_paths(store, SRC, DST, ['a/same', 'a/missing', 'a/extra', 'a/diff'], workers=2)
    assert res.equal == 1
    assert (res.missing_in_target, res.extra_in_target, res.different) == (['a/missing'], ['a/extra'], ['a/diff'])


def test_compare_streams_is_order_independent():
    left = [('a/1', fields_of(x=v(integer_value=1))), ('a/2', fields_of(x=v(integer_value=2))), ('a/3', None)]
    right = [('a/4', fields_of()), ('a/2', fields_of(x=v(integer_value=3))), ('a/1', fields_of(x=v(integer_value=1)))]
    res = reconcile.compare_streams(left, right)
    assert (
        res.equal == 1
        and res.different == ['a/2']
        and res.extra_in_target == ['a/4']
        and res.missing_in_target == ['a/3']
    )


# --- GAPIC adapter ---------------------------------------------------------


class FakeGapic:
    def __init__(self) -> None:
        self.write_request: Any = None

    def batch_get_documents(self, request: Any, timeout: float) -> list[Any]:
        found = document.Document(name=f'{SRC.documents_root}/a/1', fields={'x': document.Value(integer_value=5)})
        found.update_time = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
        return [
            firestore.BatchGetDocumentsResponse(found=found),
            firestore.BatchGetDocumentsResponse(missing=f'{SRC.documents_root}/a/2'),
        ]

    def batch_write(self, request: Any, timeout: float) -> Any:
        self.write_request = request
        return firestore.BatchWriteResponse(status=[{'code': 0}, {'code': 10, 'message': 'aborted'}])


def test_gapic_store_maps_requests_and_responses():
    gapic = FakeGapic()
    store = docio.GapicDocStore(client=gapic)
    got = store.get_many(SRC, ['a/1', 'a/2'])
    assert got['a/1'].fields['x'].integer_value == 5 and got['a/1'].update_key is not None
    assert not got['a/2'].exists
    outcomes = store.write_many(DST, [WriteOp('a/1', got['a/1'].fields), WriteOp('a/2')])
    assert outcomes == [None, (10, 'aborted')]
    req = firestore.BatchWriteRequest.pb(gapic.write_request)
    assert req.database == DST.name
    assert req.writes[0].update.name == f'{DST.documents_root}/a/1'
    assert not req.writes[0].HasField('update_mask')  # full replace
    assert req.writes[1].delete == f'{DST.documents_root}/a/2'


def test_gapic_errors_are_classified():
    from google.api_core import exceptions

    assert isinstance(docio._classify(exceptions.ServiceUnavailable('x')), docio.TransientError)
    assert isinstance(docio._classify(exceptions.InvalidArgument('x')), docio.PermanentError)


# --- CLI and guards --------------------------------------------------------


def test_preflight_refuses_both_directions_live():
    triggers = [
        {'database': '(default)', 'destination': 'fs-migrate-cdc'},
        {'database': 'omi-uc1', 'destination': 'fs-migrate-cdc-reverse'},
        {'database': 'omi-uc1', 'destination': 'ext-typesense'},
    ]
    assert cli.check_directions(triggers, '(default)', 'omi-uc1', 'fs-migrate-cdc')
    assert cli.check_directions(triggers[:1] + triggers[2:], '(default)', 'omi-uc1', 'fs-migrate-cdc') is None


def test_write_commands_require_confirm_target():
    args = cli.build_parser().parse_args(
        ['reconcile', '--source', 'p/(default)', '--target', 'p/omi-uc1', '--since', '2h', '--confirm-target', 'nope']
    )
    with pytest.raises(SystemExit):
        cli._check_confirm(args)
    args.confirm_target = 'omi-uc1'  # the database id alone does not name the project
    with pytest.raises(SystemExit):
        cli._check_confirm(args)
    args.confirm_target = 'other-project/omi-uc1'
    with pytest.raises(SystemExit):
        cli._check_confirm(args)
    args.confirm_target = 'p/omi-uc1'
    cli._check_confirm(args)
    assert args.since < dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1, minutes=59)


def test_loadgen_refuses_prod_and_non_test_databases():
    for db in (Database('based-hardware', 'cdc-test-src'), Database('based-hardware-dev', '(default)')):
        with pytest.raises(SystemExit):
            loadgen.guard(db)
    loadgen.guard(Database('based-hardware-dev', 'cdc-test-src'))


def test_http_server_answers_a_burst_of_concurrent_events():
    """Regression: the stdlib backlog of 5 reset connections under a burst (dev 503s)."""
    import http.client
    from concurrent.futures import ThreadPoolExecutor

    store = FakeStore()
    for i in range(20):
        store.put(SRC, f'users/u{i}', fields_of(a=v(integer_value=i)))
    proc, rows = processor(store)
    server = worker.Server(('127.0.0.1', 0), worker._make_handler(proc))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(i: int) -> int:
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        conn.request('POST', '/', body=b'\x00' * 100, headers=dict(HEADERS, **{'ce-document': f'users/u{i % 20}'}))
        status = conn.getresponse().status
        conn.close()
        return status

    try:
        with ThreadPoolExecutor(max_workers=64) as pool:
            statuses = list(pool.map(post, range(300)))
    finally:
        server.shutdown()
        server.server_close()
    assert statuses.count(200) == 300
    assert len(rows) == 300


def test_failed_or_short_query_never_reads_as_no_changes():
    """A job error or a truncated read must raise, not look like zero changed paths."""
    failed = FakeSession(
        [FakeResponse(200, {'jobComplete': True, 'jobReference': {'jobId': 'j'}, 'errors': [{'reason': 'x'}]})]
    )
    with pytest.raises(RuntimeError, match='query failed'):
        changelog.BigQueryChangeLog('p', 'd', session=failed).paths_since(SRC.name, DST.name, dt.datetime(2026, 1, 1))
    pending_then_failed = FakeSession(
        [
            FakeResponse(200, {'jobComplete': False, 'jobReference': {'jobId': 'j'}}),
            FakeResponse(200, {'jobComplete': True, 'status': {'errorResult': {'reason': 'backendError'}}}),
        ]
    )
    with pytest.raises(RuntimeError, match='query failed'):
        changelog.BigQueryChangeLog('p', 'd', session=pending_then_failed).paths_since(
            SRC.name, DST.name, dt.datetime(2026, 1, 1)
        )
    short = FakeSession(
        [FakeResponse(200, {'jobComplete': True, 'jobReference': {'jobId': 'j'}, 'totalRows': '5', 'rows': []})]
    )
    with pytest.raises(RuntimeError, match='0 of 5'):
        changelog.BigQueryChangeLog('p', 'd', session=short).paths_since(SRC.name, DST.name, dt.datetime(2026, 1, 1))


class PubSubSession:
    def __init__(self, batches: list[list[dict[str, Any]]]) -> None:
        self.batches = batches
        self.acked: list[str] = []

    def post(self, url: str, json: Any = None, timeout: float = 0) -> FakeResponse:
        if url.endswith(':pull'):
            return FakeResponse(200, {'receivedMessages': self.batches.pop(0)} if self.batches else {})
        assert url.endswith(':acknowledge')
        self.acked += json['ackIds']
        return FakeResponse(200, {})


def dlq_message(ack: str, attrs: dict[str, str]) -> dict[str, Any]:
    return {'ackId': ack, 'message': {'attributes': attrs, 'messageId': ack, 'publishTime': '2026-12-02T10:00:00Z'}}


def test_dlq_replay_copies_logs_then_acks():
    from scripts.firestore_migration.cdc import dlq

    store = FakeStore()
    store.put(SRC, 'users/u1', fields_of(a=v(integer_value=1)))
    store.put(DST, 'users/gone', fields_of(a=v(integer_value=1)))
    session = PubSubSession(
        [
            [
                dlq_message('a1', {'ce-document': 'users/u1', 'ce-source': f'//firestore.googleapis.com/{SRC.name}'}),
                dlq_message(
                    'a2', {'document': 'users/gone', 'time': '2026-12-02T09:00:00.5Z'}
                ),  # unprefixed attributes
                dlq_message('a3', {'ce-document': 'users/x', 'ce-database': 'staging', 'ce-project': 'proj'}),
                dlq_message('a4', {'ce-id': 'garbage'}),
            ]
        ]
    )
    rows: list[LogRow] = []
    result = dlq.replay_dlq(session, 'projects/p/subscriptions/dlq', Copier(store, SRC, DST), rows.extend)
    assert (result.pulled, result.copied, result.ignored, result.unparseable) == (4, 2, 1, 1)
    assert canon(store, DST, 'users/u1') == canon(store, SRC, 'users/u1')
    assert (DST.name, 'users/gone') not in store.docs
    assert sorted(r.path for r in rows) == ['users/gone', 'users/u1'] and {r.outcome for r in rows} == {'replayed'}
    assert sorted(session.acked) == ['a1', 'a2', 'a3']  # the unparseable message stays in the DLQ


def test_dlq_replay_does_not_ack_when_the_log_write_fails():
    from scripts.firestore_migration.cdc import dlq

    store = FakeStore()
    store.put(SRC, 'users/u1', fields_of(a=v(integer_value=1)))
    session = PubSubSession([[dlq_message('a1', {'ce-document': 'users/u1'})]])

    def broken(_rows: Sequence[LogRow]) -> None:
        raise RuntimeError('bigquery down')

    with pytest.raises(RuntimeError, match='bigquery down'):
        dlq.replay_dlq(session, 'projects/p/subscriptions/dlq', Copier(store, SRC, DST), broken)
    assert session.acked == []


def test_worker_rewrites_references_by_default_like_import():
    assert worker.rewrite_references_enabled({}) is True
    assert worker.rewrite_references_enabled({'CDC_REWRITE_REFERENCES': '1'}) is True
    assert worker.rewrite_references_enabled({'CDC_REWRITE_REFERENCES': '0'}) is False


def test_dlq_failed_replay_is_logged_at_replay_time_so_the_final_reconcile_window_covers_it():
    from scripts.firestore_migration.cdc import dlq

    store = FakeStore()
    store.put(SRC, 'users/u1', fields_of(a=v(integer_value=1)))
    store.fail_writes = [(3, 'invalid')]  # permanent: logged as failed and acked
    session = PubSubSession([[dlq_message('a1', {'ce-document': 'users/u1', 'ce-time': '2026-12-01T00:00:00Z'})]])
    replay_time = dt.datetime(2026, 12, 3, 12, 0, tzinfo=dt.timezone.utc)
    rows: list[LogRow] = []
    result = dlq.replay_dlq(
        session, 'projects/p/subscriptions/dlq', Copier(store, SRC, DST), rows.extend, now=lambda: replay_time
    )
    assert result.failed == 1 and session.acked == ['a1']
    [row] = rows
    assert row.outcome == 'failed' and row.event_time == replay_time  # inside any `reconcile --since` after replay
    assert '2026-12-01T00:00:00' in row.detail
