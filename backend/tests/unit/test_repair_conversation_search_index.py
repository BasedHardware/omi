"""Hermetic coverage for the conversation search index repair script."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import re
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from typesense.exceptions import ObjectNotFound

from database import conversation_search_index_jobs
from scripts import repair_conversation_search_index as repair
from utils.conversations import typesense_index

NOW = datetime(2026, 9, 5, 12, 0, tzinfo=timezone.utc)
LIVE = {'created_at': NOW, 'discarded': False, 'structured': {'title': 'Standup'}}
TARGET = repair.Target('based-hardware', 'omi-uc1')
TARGET_ARGUMENTS = ['--project', 'based-hardware', '--database', 'omi-uc1']
HEALTHY = repair.Health(search_p95_sec=1.0, write_timeouts_10m=0.0)


class ReadTimeout(Exception):
    pass


class Firestore:
    """Path-addressed documents; an exception as a value is raised on read."""

    project = TARGET.project
    _database = TARGET.database

    def __init__(self, docs: dict[str, Any], path: tuple[str, ...] = ()) -> None:
        self.docs = docs
        self.path = path
        self.reads: list[str] = []

    def _child(self, name: str) -> Firestore:
        child = Firestore(self.docs, (*self.path, *name.split('/')))
        child.reads = self.reads
        return child

    collection = document = _child

    def get(self, field_paths: Any = None) -> Any:
        path = '/'.join(self.path)
        self.reads.append(path)
        data = self.docs.get(path)
        if isinstance(data, BaseException):
            raise data
        return SimpleNamespace(exists=data is not None, to_dict=lambda: dict(data or {}))


class Typesense:
    """An in-memory index that applies the owner-scoped delete filter and can fail by call number."""

    def __init__(self, stored: tuple[str, ...] = (), fail: Any = lambda call: None) -> None:
        self.stored: dict[str, Any] = {cid: {'id': cid, 'userId': 'user-a'} for cid in stored}
        self.fail = fail
        self.calls: list[tuple[str, str]] = []
        self.collections = {'conversations': SimpleNamespace(documents=self)}

    def _call(self, operation: str, cid: str) -> None:
        self.calls.append((operation, cid))
        error = self.fail(len(self.calls))
        if error:
            raise error

    def __getitem__(self, cid: str) -> Any:
        def retrieve() -> Any:
            self._call('retrieve', cid)
            if cid not in self.stored:
                raise ObjectNotFound('missing')
            return self.stored[cid]

        return SimpleNamespace(retrieve=retrieve)

    def upsert(self, document: dict[str, Any]) -> None:
        self._call('upsert', document['id'])
        self.stored[document['id']] = document

    def delete(self, params: dict[str, str]) -> None:
        cid, uid = re.findall(r'`([^`]*)`', params['filter_by'])
        self._call('delete', cid)
        if self.stored.get(cid, {}).get('userId') == uid:
            del self.stored[cid]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def index_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('TYPESENSE_HOST', 'typesense.invalid')
    monkeypatch.setenv('TYPESENSE_API_KEY', 'test')
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    monkeypatch.delenv('TYPESENSE_CONVERSATION_INDEX_WRITES', raising=False)


def make_items(count: int, phase: int = 0) -> list[repair.Item]:
    return [repair.Item('user-a', f'conv-{n}', phase) for n in range(count)]


def source(items: list[repair.Item], data: Any = LIVE) -> Firestore:
    return Firestore({f'users/{item.uid}/conversations/{item.conversation_id}': data for item in items})


def run(items: Any, firestore: Firestore, index: Any, tmp_path: Any, *, apply: bool = True, **options: Any) -> Any:
    clock = options.pop('clock', Clock())
    checkpoint = repair.Checkpoint(tmp_path / 'checkpoint', items, TARGET, writable=apply)
    options.setdefault('health_probe', lambda: HEALTHY)
    try:
        return repair.replay(
            items,
            firestore_client=firestore,
            policy_client=firestore,
            typesense_client=index,
            apply=apply,
            checkpoint=checkpoint,
            clock=clock,
            sleep=clock.sleep,
            **options,
        )
    finally:
        checkpoint.close()


@pytest.mark.parametrize('data', [None, {**LIVE, 'deleted': True}])
@pytest.mark.parametrize('phase', range(3))
def test_missing_or_deleted_source_is_removed_never_written(tmp_path, data, phase):
    items = make_items(1, phase)
    index = Typesense(stored=('conv-0', 'other'))
    totals = run(items, source(items, data), index, tmp_path)
    assert index.calls == [('retrieve', 'conv-0')] * (phase == 1) + [('delete', 'conv-0')]
    assert set(index.stored) == {'other'}
    assert (totals.deleted, totals.upserted, totals.errors) == (1, 0, 0)


def test_opted_out_account_is_removed(tmp_path):
    items = make_items(1)
    firestore = source(items)
    firestore.docs['users/user-a'] = {'data_protection_level': 'e2ee'}
    index = Typesense(stored=('conv-0',))
    assert run(items, firestore, index, tmp_path).deleted == 1
    assert index.stored == {}


@pytest.mark.parametrize('phase,stored', [(0, ()), (0, ('conv-0',)), (1, ('conv-0',)), (2, ()), (2, ('conv-0',))])
def test_live_source_is_written_never_removed(tmp_path, phase, stored):
    items = make_items(1, phase)
    index = Typesense(stored=stored)
    firestore = source(items)
    totals = run(items, firestore, index, tmp_path)
    assert firestore.reads == [
        'users/user-a',
        'users/user-a/conversations/conv-0',
        'users/user-a/deleted_conversations/conv-0',
    ]
    assert index.calls == [('retrieve', 'conv-0')] * (phase == 1) + [('upsert', 'conv-0')]
    # The index requires a category, so a conversation without one is stored as "other".
    assert index.stored['conv-0']['structured'] == {'title': 'Standup', 'category': 'other'}
    assert (totals.deleted, totals.upserted) == (0, 1)


@pytest.mark.parametrize('doc', [{}, {'userId': None}, {'userId': ''}, {'userId': 123}])
def test_cleanup_unclear_owner_uses_live_source(tmp_path, doc):
    items = make_items(1, phase=1)
    index = Typesense()
    index.stored['conv-0'] = doc
    firestore = source(items)
    totals = run(items, firestore, index, tmp_path)
    assert (totals.upserted, totals.already_gone) == (1, 0)
    assert firestore.reads == [
        'users/user-a',
        'users/user-a/conversations/conv-0',
        'users/user-a/deleted_conversations/conv-0',
    ]
    assert index.calls == [('retrieve', 'conv-0'), ('upsert', 'conv-0')]


def test_cleanup_invalid_response_remains_retryable(tmp_path):
    items = make_items(1, phase=1)
    index = Typesense()
    index.stored['conv-0'] = []
    firestore = source(items)
    totals = run(items, firestore, index, tmp_path)
    assert (totals.errors, totals.already_gone) == (1, 0)
    assert index.calls == [('retrieve', 'conv-0')]
    assert firestore.reads == []
    assert run(items, firestore, Typesense(), tmp_path).already_gone == 1


@pytest.mark.parametrize('phases', [('cleanup', 'refresh'), ('refresh', 'cleanup')])
def test_cleanup_with_refresh_preserves_order_and_syncs_missing_entry(tmp_path, phases):
    rows = [('user-a', 'conv-0', phases[0]), ('user-a', 'conv-1', 'cleanup'), ('user-a', 'conv-0', phases[1])]
    items = repair.load_items(write_input(tmp_path, rows))
    expected = make_items(2, phase=1)
    if phases[0] == 'refresh':
        expected.reverse()
    assert [(item.key, item.phase) for item in items] == [(item.key, item.phase) for item in expected]
    index = Typesense()
    totals = run(items, source(items), index, tmp_path)
    assert (totals.upserted, totals.already_gone) == (1, 1)
    assert sorted(index.calls) == [('retrieve', 'conv-1'), ('upsert', 'conv-0')]


@pytest.mark.parametrize('cid', ['a?b', 'a#b', 'a%20b'])
def test_cleanup_bypasses_unsafe_retrieval_path(tmp_path, cid):
    items = [repair.Item('user-a', cid, phase=1)]
    index = Typesense()
    totals = run(items, source(items), index, tmp_path)
    assert (totals.upserted, totals.already_gone) == (1, 0)
    assert index.calls == [('upsert', cid)]


@pytest.mark.parametrize('other_owner', [False, True])
def test_cleanup_absent_for_owner_is_done_without_source_reads_or_writes(tmp_path, other_owner):
    items = make_items(1, phase=1)
    firestore = source(items)
    index = Typesense()
    if other_owner:
        index.stored['conv-0'] = {'id': 'conv-0', 'userId': 'other'}
    totals = run(items, firestore, index, tmp_path)
    assert (totals.processed, totals.already_gone, totals.errors) == (1, 1, 0)
    assert totals.report(TARGET, apply=True)['already_gone'] == 1
    records = (tmp_path / 'checkpoint').read_text().splitlines()
    assert json.loads(records[-1]) == {'item': items[0].key, 'outcome': 'already_gone', 'reads': 0}
    resumed = run(items, firestore, index, tmp_path)
    assert (resumed.skipped_checkpoint, resumed.firestore_reads_before) == (1, 0)
    assert index.calls == [('retrieve', 'conv-0')]
    assert firestore.reads == []


@pytest.mark.parametrize(
    'error,reason,timeouts', [(ReadTimeout('timed out'), 'consecutive_timeouts', 2), (ValueError(), 'error_rate', 0)]
)
def test_cleanup_lookup_errors_are_retried(tmp_path, error, reason, timeouts):
    items = make_items(3, phase=1)
    firestore = source(items)
    index = Typesense(fail=lambda n: error)
    totals = run(items, firestore, index, tmp_path, limits=repair.Limits(max_consecutive_timeouts=2))
    assert (totals.stop_reason, totals.errors, totals.timeouts, totals.already_gone) == (reason, 2, timeouts, 0)
    assert index.calls == [('retrieve', 'conv-0'), ('retrieve', 'conv-1')]
    assert firestore.reads == []
    records = (tmp_path / 'checkpoint').read_text().splitlines()
    assert json.loads(records[-1]) == {'item': items[1].key, 'outcome': 'error', 'reads': 0}
    resumed = run(items, firestore, Typesense(), tmp_path)
    assert (resumed.already_gone, resumed.firestore_reads_before) == (3, 0)


def test_absent_cleanup_breaks_timeout_streak(tmp_path):
    items = make_items(3, phase=1)
    index = Typesense(fail=lambda n: None if n == 2 else ReadTimeout('timed out'))
    limits = repair.Limits(max_consecutive_timeouts=2, max_error_rate=1)
    totals = run(items, source(items), index, tmp_path, limits=limits)
    assert (totals.stop_reason, totals.timeouts, totals.already_gone) == ('complete', 2, 1)


def test_cleanup_paces_all_requests_and_checks_health_after_skips(tmp_path):
    items = make_items(5, phase=1)
    clock = Clock()
    sent: list[float] = []
    index = Typesense(stored=('conv-0',), fail=lambda n: sent.append(clock.now))
    checks = iter([HEALTHY, repair.Health(7, 0)])
    totals = run(
        items,
        source(items),
        index,
        tmp_path,
        clock=clock,
        health_probe=lambda: next(checks),
        limits=repair.Limits(health_every_items=3),
    )
    assert (totals.stop_reason, totals.already_gone, totals.upserted) == ('search_p95', 2, 1)
    assert sent == pytest.approx([0, 0.2, 0.4, 0.6])


def test_v2_checkpoint_settles_mixed_outcomes(tmp_path):
    items = make_items(4, phase=1)
    index = Typesense(stored=('conv-0', 'conv-1', 'conv-2'))
    firestore = source(items)
    del firestore.docs['users/user-a/conversations/conv-0']
    firestore.docs['users/user-a/conversations/conv-2'] = {}
    totals = run(items, firestore, index, tmp_path)
    assert (totals.deleted, totals.upserted, totals.skipped_unindexable, totals.already_gone) == (1, 1, 1, 1)
    assert json.loads((tmp_path / 'checkpoint').read_text().splitlines()[0])['version'] == 2
    resumed = run(items, firestore, index, tmp_path)
    assert (resumed.skipped_checkpoint, resumed.firestore_reads_before) == (4, len(firestore.reads))


def test_failed_source_read_touches_nothing_and_is_an_error(tmp_path):
    items = make_items(1)
    index = Typesense(stored=('conv-0',))
    totals = run(items, source(items, RuntimeError('timed out')), index, tmp_path)
    assert index.calls == []
    assert (totals.errors, totals.timeouts, totals.deleted) == (1, 0, 0)


@pytest.mark.parametrize('failure', ['upsert', 'delete', 'opted_out_delete', 'source_read'])
def test_failed_item_is_left_to_the_checkpoint_not_the_retry_queue(tmp_path, monkeypatch, failure):
    enqueue = Mock()
    monkeypatch.setattr(conversation_search_index_jobs, 'enqueue', enqueue)
    items = make_items(1)
    firestore = source(items, {'delete': None, 'source_read': RuntimeError('timed out')}.get(failure, LIVE))
    if failure == 'opted_out_delete':
        firestore.docs['users/user-a'] = {'data_protection_level': 'e2ee'}
    index = Typesense(stored=('conv-0',), fail=lambda n: ReadTimeout('timed out'))
    assert run(items, firestore, index, tmp_path).errors == 1
    enqueue.assert_not_called()

    # The same failure outside the script does ask for a retry.
    monkeypatch.setattr(typesense_index, '_typesense_client', lambda: index)
    assert not typesense_index.sync_conversation_index_after_write(
        'user-a', 'conv-0', firestore_client=firestore, db_client=firestore
    )
    enqueue.assert_called_once()

    # A resume picks the item up again.
    if failure == 'source_read':
        firestore.docs.update(source(items).docs)
    index.fail = lambda n: None
    assert run(items, firestore, index, tmp_path).errors == 0


def test_unindexable_live_source_is_reported_not_removed(tmp_path):
    items = make_items(1)
    index = Typesense(stored=('conv-0',))
    totals = run(items, source(items, {'structured': {}}), index, tmp_path)
    assert index.calls == []
    assert (totals.skipped_unindexable, totals.errors) == (1, 0)


def wire_main(monkeypatch: Any, firestore: Any, build_index: Any, policy: Any = None) -> None:
    """Replace the process boundary `main` resolves: both Firestore clients, the index client and live metrics."""
    monkeypatch.setattr(repair, 'get_firestore_client', lambda: firestore)
    monkeypatch.setattr(repair, 'data_plane_db', policy or firestore)
    monkeypatch.setattr(repair, 'build_typesense_client', build_index)
    monkeypatch.setattr(repair, 'gmp_probe', lambda project: HEALTHY)


def answer_metrics(monkeypatch: Any, answers: dict[str, Any]) -> None:
    monkeypatch.setattr(repair.subprocess, 'run', lambda *a, **k: SimpleNamespace(stdout='token\n'))
    monkeypatch.setattr(repair, '_gmp_query', lambda project, token, query: answers[query])


def write_input(tmp_path, rows):
    path = tmp_path / 'input.jsonl'
    path.write_text('\n'.join(json.dumps(dict(zip(('uid', 'conversation_id', 'phase'), row))) for row in rows) + '\n')
    return path


def test_phase_order_and_deduplication(tmp_path):
    path = write_input(
        tmp_path,
        [
            ('u1', 'c1', 'refresh'),
            ('u1', 'c2', 'cleanup'),
            ('u1', 'c3', 'priority'),
            ('u1', 'c4', 'cleanup'),
            ('u1', 'c1', 'priority'),
            ('u1', 'c3', 'refresh'),
            ('u2', 'c3', 'refresh'),
        ],
    )
    assert [(item.uid, item.conversation_id, item.phase) for item in repair.load_items(path)] == [
        ('u1', 'c3', 0),
        ('u1', 'c1', 0),
        ('u1', 'c2', 1),
        ('u1', 'c4', 1),
        ('u2', 'c3', 2),
    ]


@pytest.mark.parametrize('row', [('u1', 'secret/x', 'cleanup'), ('u1', 'secret`', 'cleanup'), ('u1', 'secret', 'x')])
def test_invalid_input_is_refused_by_line_number_only(tmp_path, capsys, row):
    path = write_input(tmp_path, [('u1', 'c1', 'cleanup'), row])
    assert repair.main([*TARGET_ARGUMENTS, '--input', str(path)]) == 2
    output = capsys.readouterr()
    assert 'input line 2' in output.err and 'secret' not in output.out + output.err


def test_resume_continues_without_repeating_writes(tmp_path):
    items = make_items(10)
    path = tmp_path / 'checkpoint'
    first = Typesense()
    stopped = run(items, source(items), first, tmp_path, limits=repair.Limits(max_firestore_reads=12))
    assert (stopped.stop_reason, stopped.processed) == ('firestore_read_cap', 4)
    assert 'user-a' not in path.read_text() and 'conv-' not in path.read_text()

    # A torn final line, as a crash would leave it, is dropped and its item runs normally.
    with path.open('a') as output:
        output.write('{"item": "')
    second = Typesense()
    resumed = run(items, source(items), second, tmp_path)
    assert (resumed.stop_reason, resumed.skipped_checkpoint, resumed.processed) == ('complete', 4, 6)
    assert [cid for _, cid in first.calls + second.calls] == [item.conversation_id for item in items]
    third = Typesense()
    assert run(items, source(items), third, tmp_path).skipped_checkpoint == 10
    assert third.calls == []


def test_failed_item_is_retried_on_resume(tmp_path):
    items = make_items(3)
    assert run(items, source(items), Typesense(fail=lambda n: ReadTimeout('timed out') if n == 2 else None), tmp_path)
    index = Typesense()
    assert run(items, source(items), index, tmp_path).skipped_checkpoint == 2
    assert index.calls == [('upsert', 'conv-1')]


def test_checkpoint_refuses_another_input_or_a_second_run(tmp_path):
    items = make_items(2)
    held = repair.Checkpoint(tmp_path / 'checkpoint', items, TARGET, writable=True)
    with pytest.raises(repair.ReplayRefused, match='in use'):
        repair.Checkpoint(tmp_path / 'checkpoint', items, TARGET, writable=True)
    held.close()
    with pytest.raises(repair.ReplayRefused, match='different input'):
        repair.Checkpoint(tmp_path / 'checkpoint', items[:1], TARGET, writable=True)


def test_dry_run_is_the_default_and_writes_nothing(tmp_path, monkeypatch, capsys):
    path = write_input(tmp_path, [('user-a', 'conv-0', 'refresh'), ('user-a', 'gone', 'cleanup')])
    firestore = source(make_items(1))

    def forbidden(*args: Any) -> Any:
        raise AssertionError('a dry-run must not build an index client')

    wire_main(monkeypatch, firestore, forbidden)
    monkeypatch.setattr(typesense_index, '_typesense_client', forbidden)
    checkpoint = tmp_path / 'checkpoint'
    assert repair.main([*TARGET_ARGUMENTS, '--input', str(path), '--checkpoint', str(checkpoint)]) == 0
    totals = json.loads(capsys.readouterr().out)
    assert totals == {
        'mode': 'dry_run',
        'project': 'based-hardware',
        'database': 'omi-uc1',
        'items': 2,
        'processed': 2,
        'skipped_checkpoint': 0,
        'skipped_unindexable': 0,
        'already_gone': 0,
        'would_delete': 1,
        'would_upsert': 1,
        'errors': 0,
        'timeouts': 0,
        'firestore_reads': 5,
        'firestore_reads_before': 0,
        'stop_reason': 'complete',
    }
    assert not checkpoint.exists()


@pytest.mark.parametrize('extra', [[], ['--checkpoint', 'x', '--health-check', 'none']])
def test_apply_requires_checkpoint_and_health_check(tmp_path, extra):
    with pytest.raises(SystemExit):
        repair.main([*TARGET_ARGUMENTS, '--input', str(tmp_path / 'missing'), '--apply', *extra])


def test_disabled_index_writes_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv('TYPESENSE_CONVERSATION_INDEX_WRITES', 'off')
    with pytest.raises(repair.ReplayRefused):
        run(make_items(1), Firestore({}), Typesense(), tmp_path)


def test_three_consecutive_timeouts_stop_the_run(tmp_path):
    items = make_items(20)
    limits = repair.Limits(max_error_rate=1.0)
    # Calls 1-2 fail, 3 succeeds and resets the streak, 4-6 fail.
    index = Typesense(fail=lambda n: None if n == 3 else ReadTimeout('timed out'))
    totals = run(items, source(items), index, tmp_path, limits=limits)
    assert (totals.stop_reason, totals.processed, totals.timeouts) == ('consecutive_timeouts', 6, 5)


def test_error_rate_over_one_percent_stops_the_run(tmp_path):
    items = make_items(400)
    index = Typesense(fail=lambda n: ValueError('rejected') if n in {5, 150, 250, 251} else None)
    totals = run(items, source(items), index, tmp_path)
    # 1/100, then 2/150 = 1.3%.
    assert (totals.stop_reason, totals.processed, totals.errors, totals.timeouts) == ('error_rate', 150, 2, 0)


def test_one_early_error_does_not_stop_the_run(tmp_path):
    items = make_items(30)
    index = Typesense(fail=lambda n: ValueError('rejected') if n == 1 else None)
    totals = run(items, source(items), index, tmp_path)
    assert (totals.stop_reason, totals.errors, totals.upserted) == ('complete', 1, 29)


@pytest.mark.parametrize(
    'health,reason',
    [
        (repair.Health(6.1, 0), 'search_p95'),
        (repair.Health(1.0, 16), 'index_write_timeouts'),
        (repair.Health(6.0, 15), 'complete'),
        (repair.Health(None, 0), 'complete'),
        (ValueError('no telemetry'), 'health_unavailable'),
    ],
)
def test_live_guards_stop_mid_run(tmp_path, health, reason):
    items = make_items(12)
    checks: list[int] = []
    index = Typesense()

    def probe() -> repair.Health:
        checks.append(len(index.calls))
        if len(checks) == 1:
            return HEALTHY
        if isinstance(health, Exception):
            raise health
        return health

    totals = run(items, source(items), index, tmp_path, health_probe=probe, limits=repair.Limits(health_every_items=5))
    assert checks[:2] == [0, 5]
    assert (totals.stop_reason, len(index.calls)) == (reason, 12 if reason == 'complete' else 5)


def test_live_guards_also_run_on_elapsed_time(tmp_path):
    items = make_items(5)
    checks: list[int] = []
    limits = repair.Limits(max_writes_per_sec=0.05, health_every_sec=30)
    index = Typesense()
    run(items, source(items), index, tmp_path, limits=limits, health_probe=lambda: checks.append(1) or HEALTHY)
    assert len(checks) > 1


@pytest.mark.parametrize('apply', [True, False])
@pytest.mark.parametrize('cap', [1, 5, 6])
def test_firestore_read_cap_is_never_exceeded(tmp_path, apply, cap):
    items = make_items(10)
    firestore = source(items)
    limits = repair.Limits(max_firestore_reads=cap)
    totals = run(items, firestore, Typesense(), tmp_path, apply=apply, limits=limits)
    assert len(firestore.reads) == totals.firestore_reads == cap // 3 * 3
    assert totals.stop_reason == 'firestore_read_cap'
    if apply:
        # The cap covers the whole job, not each restart.
        firestore.reads.clear()
        again = run(items, firestore, Typesense(), tmp_path, limits=limits)
        assert firestore.reads == [] and again.firestore_reads_before == totals.firestore_reads


@pytest.mark.parametrize('stage', ['read', 'write'])
def test_interrupted_items_stay_charged_against_the_read_cap(tmp_path, stage):
    items = make_items(5)
    limits = repair.Limits(max_firestore_reads=9)
    interrupt = KeyboardInterrupt()
    firestore = source(items, interrupt if stage == 'read' else LIVE)
    index = Typesense(fail=lambda n: interrupt if stage == 'write' else None)
    for attempt in range(3):
        totals = run(items, firestore, index, tmp_path, limits=limits)
        assert (totals.stop_reason, totals.firestore_reads_before) == ('interrupted', attempt * 3)
    totals = run(items, firestore, index, tmp_path, limits=limits)
    assert (totals.stop_reason, totals.firestore_reads_before) == ('firestore_read_cap', 9)
    assert len(firestore.reads) == (6 if stage == 'read' else 9)


def test_reservation_is_durable_before_the_first_read(tmp_path):
    items = make_items(1)
    firestore = source(items)
    path = tmp_path / 'checkpoint'
    seen: list[str] = []
    read = Firestore.get

    class Watching(Firestore):
        def _child(self, name: str) -> Any:
            child = Watching(self.docs, (*self.path, *name.split('/')))
            child.reads = self.reads
            return child

        collection = document = _child

        def get(self, field_paths: Any = None) -> Any:
            seen.append(path.read_text().splitlines()[-1])
            return read(self, field_paths)

    assert run(items, Watching(firestore.docs), Typesense(), tmp_path).upserted == 1
    assert json.loads(seen[0]) == {'item': items[0].key, 'reserved': 3}


def test_legacy_reservation_keeps_its_original_charge(tmp_path):
    items = make_items(1)
    run(items, source(items), Typesense(), tmp_path)
    checkpoint = tmp_path / 'checkpoint'
    header, reservation, outcome = map(json.loads, checkpoint.read_text().splitlines())
    reservation['reserved'] = outcome['reads'] = 2
    checkpoint.write_text(''.join(json.dumps(entry) + '\n' for entry in (header, reservation, outcome)))
    assert run(items, source(items), Typesense(), tmp_path).firestore_reads_before == 2


def test_settled_reservation_charges_only_the_reads_made(tmp_path):
    items = make_items(1)
    firestore = source(items)
    firestore.docs['users/user-a'] = {'data_protection_level': 'e2ee'}
    run(items, firestore, Typesense(), tmp_path)
    assert run(items, firestore, Typesense(), tmp_path).firestore_reads_before == len(firestore.reads) == 1


@pytest.mark.parametrize('apply', [True, False])
@pytest.mark.parametrize('wrong', ['source', 'policy', 'emulator'])
@pytest.mark.parametrize('field', ['project', '_database'])
def test_another_firestore_is_refused_before_any_read_or_write(tmp_path, monkeypatch, capsys, apply, wrong, field):
    path = write_input(tmp_path, [('user-a', 'conv-0', 'refresh')])
    good, other = source(make_items(1)), Firestore({})
    setattr(other, field, 'elsewhere')
    if wrong == 'emulator':
        monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', 'localhost:1')
    index = Typesense(stored=('conv-0',))
    clients = {'source': (other, good), 'policy': (good, other), 'emulator': (good, good)}[wrong]
    wire_main(monkeypatch, clients[0], lambda timeout: index, policy=clients[1])
    checkpoint = tmp_path / 'checkpoint'
    arguments = [*TARGET_ARGUMENTS, '--input', str(path), '--checkpoint', str(checkpoint)]
    assert repair.main(arguments + ['--apply'] * apply) == 2
    assert capsys.readouterr().err.startswith('refused: ')
    assert index.calls == good.reads == other.reads == []
    assert not checkpoint.exists()


@pytest.mark.parametrize('apply', [True, False])
@pytest.mark.parametrize(
    'project,database',
    [('based-hardware-dev', '(default)'), ('based-hardware', '(default)'), ('based-hardware-dev', 'omi-uc1')],
)
def test_non_production_source_is_refused_even_when_clients_match(
    tmp_path, monkeypatch, capsys, apply, project, database
):
    path = write_input(tmp_path, [('user-a', 'conv-0', 'refresh')])
    firestore = Firestore({})
    setattr(firestore, 'project', project)
    setattr(firestore, '_database', database)
    index = Typesense(stored=('conv-0',))
    wire_main(monkeypatch, firestore, lambda timeout: index)
    checkpoint = tmp_path / 'checkpoint'
    arguments = ['--project', project, '--database', database, '--input', str(path), '--checkpoint', str(checkpoint)]
    assert repair.main(arguments + ['--apply'] * apply) == 2
    assert capsys.readouterr().err == 'refused: the source must be based-hardware/omi-uc1\n'
    assert firestore.reads == index.calls == []
    assert not checkpoint.exists()


def test_target_flags_are_required(tmp_path):
    with pytest.raises(SystemExit):
        repair.main(['--input', str(tmp_path / 'missing')])


def test_writes_are_rate_limited(tmp_path):
    items = make_items(11)
    clock = Clock()
    run(items, source(items), Typesense(), tmp_path, clock=clock)
    assert clock.now == pytest.approx(2.0)


def test_slow_reads_do_not_let_writes_bunch_up(tmp_path, monkeypatch):
    items = make_items(4)
    clock = Clock()
    delays = iter([0.3, 0.0])
    read = Firestore.get

    def slow(self: Firestore, field_paths: Any = None) -> Any:
        clock.now += next(delays, 0.0)
        return read(self, field_paths)

    monkeypatch.setattr(Firestore, 'get', slow)
    sent: list[float] = []
    index = Typesense(fail=lambda n: sent.append(clock.now))
    run(items, source(items), index, tmp_path, clock=clock)
    assert sent == pytest.approx([0.3, 0.5, 0.7, 0.9])


def test_no_identifier_reaches_output_logs_or_checkpoint(tmp_path, monkeypatch, capfd, caplog):
    uid, cid = 'uid-sentinel', 'cid-sentinel'
    rows = [(uid, f'{cid}-{n}', 'priority' if n == 0 else 'cleanup') for n in range(3)]
    path = write_input(tmp_path, rows)
    firestore = Firestore({f'users/{uid}/conversations/{rows[0][1]}': RuntimeError(f'failed at {uid}/{cid}')})
    index = Typesense(fail=lambda n: ReadTimeout(f'timed out {uid} {cid}'))
    wire_main(monkeypatch, firestore, lambda timeout: index)
    caplog.set_level(logging.DEBUG)

    # The index module logs the failure without identifiers, whoever calls it.
    with monkeypatch.context() as patch:
        patch.setattr(typesense_index, '_typesense_client', lambda: index)
        assert not typesense_index.delete_conversation_index_doc(uid, cid, record_retry=False)
    assert 'ReadTimeout' in caplog.text and 'sentinel' not in caplog.text
    caplog.clear()

    # Control: a client library that logs the item is captured here, so the script has something to suppress.
    def fail(call: int) -> Exception:
        logging.getLogger('typesense').warning('request failed %s/%s', uid, cid)
        return ReadTimeout(f'timed out {uid} {cid}')

    index.fail = fail
    with pytest.raises(ReadTimeout):
        index.upsert({'id': cid})
    assert uid in caplog.text and cid in caplog.text
    index.calls.clear()
    caplog.clear()
    capfd.readouterr()

    checkpoint = tmp_path / 'checkpoint'
    arguments = [
        *TARGET_ARGUMENTS,
        '--input',
        str(path),
        '--checkpoint',
        str(checkpoint),
        '--apply',
        '--max-error-rate',
        '1',
    ]
    assert repair.main(arguments) == 1
    output = capfd.readouterr()
    assert json.loads(output.out)['errors'] == 3
    assert len(index.calls) == 2  # the third item failed on its source read
    assert 'sentinel' not in output.out + output.err + caplog.text + checkpoint.read_text()
    assert logging.root.manager.disable == logging.NOTSET


def test_unexpected_failure_reports_only_its_type(tmp_path, monkeypatch, capfd):
    path = write_input(tmp_path, [('uid-sentinel', 'cid-sentinel', 'cleanup')])

    def broken() -> Any:
        raise RuntimeError('users/uid-sentinel')

    monkeypatch.setattr(repair, 'get_firestore_client', broken)
    assert repair.main([*TARGET_ARGUMENTS, '--input', str(path)]) == 2
    output = capfd.readouterr()
    assert 'RuntimeError' in output.err and 'sentinel' not in output.out + output.err


def vector(*values: str) -> dict[str, Any]:
    return {
        'status': 'success',
        'data': {'resultType': 'vector', 'result': [{'metric': {}, 'value': [1, value]} for value in values]},
    }


def test_metrics_parsing_separates_no_traffic_from_bad_data():
    assert repair.parse_vector(vector('3.5')) == 3.5
    assert repair.parse_vector(vector()) is None
    assert repair.parse_vector(vector('NaN')) is None
    with pytest.raises(ValueError):
        repair.parse_vector(vector('1', '2'))
    with pytest.raises(ValueError):
        repair.parse_vector({**vector('1'), 'status': 'error'})


def test_gmp_probe_requires_write_telemetry(monkeypatch):
    answers: dict[str, Any] = {repair.SEARCH_P95_QUERY: 7.0, repair.WRITE_TIMEOUTS_QUERY: 2.0}
    answer_metrics(monkeypatch, answers)
    assert repair.gmp_probe('project') == repair.Health(7.0, 2.0)
    answers[repair.WRITE_TIMEOUTS_QUERY] = None
    with pytest.raises(ValueError):
        repair.gmp_probe('project')


@pytest.mark.parametrize('calls', [3.0, 0.0, None])
def test_missing_search_latency_is_idle_only_without_search_calls(monkeypatch, calls):
    answers = {
        repair.SEARCH_P95_QUERY: None,
        repair.WRITE_TIMEOUTS_QUERY: 0.0,
        repair.SEARCH_CALLS_QUERY: calls,
    }
    answer_metrics(monkeypatch, answers)
    if calls:
        with pytest.raises(ValueError):
            repair.gmp_probe('project')
    else:
        assert repair.gmp_probe('project') == repair.Health(None, 0.0)


def test_index_client_makes_one_attempt():
    client = repair.build_typesense_client(5.0)
    assert (client.config.num_retries, client.config.retry_interval_seconds) == (0, 0)


def test_inline_encoded_replay_stays_within_three_reads(tmp_path):
    from database import conversations

    items = make_items(1, phase=2)
    row = conversations.encode_conversation_for_write(
        'user-a',
        dict(LIVE, id='conv-0', transcript_segments=[dict(text='Hello', start=0, end=1)]),
        'standard',
        allow_offload=False,
    )
    assert row['transcript_segments_compressed']
    firestore = source(items, row)
    result = run(items, firestore, Typesense(), tmp_path)
    assert (result.upserted, result.errors, result.firestore_reads) == (1, 0, 3)
