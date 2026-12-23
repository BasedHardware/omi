"""Private 65-owner chain. Only SQL and control-plane boundaries are synthetic."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import time
from unittest.mock import Mock
from types import SimpleNamespace

import pytest

from scripts import go_handback_job as job
from scripts import go_handback_job_preflight as controls
from tests.unit.test_go_handback_pages import (
    OWNER,
    PRIVACY,
    ROW,
    groups as original_groups,
    rows,
    start,
    plane,
    owner_clock,
)  # noqa: F401


def groups():
    selected = original_groups()
    selected['previous'][ROW[0]] = selected['new'].pop(ROW[0])
    selected['new']['old-206'] = selected['previous'].pop('old-206')
    return selected


class Host:
    def __init__(self, selected):
        self.saved = {}
        self.confirmations = []
        self.active = 6
        self.events = []
        self.digests = {name: 'sha256:' + 'a' * 64 for name in controls.SERVICES}
        allowed = tuple((uid, 7) for uid in [ROW[0], *[f'old-{i}' for i in range(59)], *[f'new-{i}' for i in range(5)]])
        now = int(time.time())
        counts = (110,) * 30 + (None,) + (0,) * 34
        roster = controls.roster(controls.fingerprint(selected), allowed)
        self.ticket = controls.Approval(
            'a' * 64,
            controls.JOB + '-abcde',
            int(time.time()) + 700,
            'backend-sync-123',
            controls.fingerprint(selected),
            allowed[0],
            None,
            self.digests,
            allowed,
            'canary',
            110,
            now - 1,
            now,
            controls.receipt_pin(roster, now - 1, counts, allowed[30]),
            allowed[30],
        )
        self.evidence = controls.Evidence(
            int(time.time()),
            self.ticket.execution,
            controls.IDENTITY,
            self.digests['backend-sync'],
            1,
            1,
            0,
            ((self.ticket.revision, 100),),
            {n: (d,) for n, d in self.digests.items()},
            True,
            True,
            True,
            None,
            frozenset(),
            False,
            'synthetic-excluded',
            counts,
            roster,
            self.ticket.excluded,
            self.ticket.counts_pin,
        )

    @contextmanager
    def writer_fence(self, approval, limit):
        self.locked = True
        try:
            yield self
        finally:
            self.locked = False

    def held(self, approval, limit):
        return self.locked and limit.timestamp() == approval.expires

    def inventory(self):
        return self.evidence

    def idle_generation(self, approval, tx):
        return self.active

    def claim_once(self, approval, backup):
        if approval.attempt in self.saved:
            return False
        self.saved[approval.attempt] = backup
        self.events.append('backup')
        return True

    def read_backup(self, key):
        return self.saved[key]

    def fresh_reader(self):
        db = Mock(autocommit=True, read_only=True)
        db.__enter__ = Mock(return_value=db)
        db.__exit__ = Mock(return_value=False)
        db.execute.return_value.fetchone.return_value = (True,)
        return db

    def mark_verified_once(self, approval, proof):
        self.confirmations.append((approval.attempt, proof))
        return True


@pytest.fixture
def task(start, owner_clock, monkeypatch):
    host = Host(groups())
    for key in (
        'K_REVISION',
        'K_SERVICE',
        'GOOGLE_APPLICATION_CREDENTIALS',
        'SERVICE_ACCOUNT_JSON',
        'DATABASE_URL',
        'GO_QUEUE_ERASE_RECOVERY_DATABASE_URL',
        'GRPC_TRACE',
    ):
        monkeypatch.delenv(key, raising=False)
    for k, v in dict(
        CLOUD_RUN_JOB=controls.JOB,
        CLOUD_RUN_EXECUTION=host.ticket.execution,
        CLOUD_RUN_TASK_COUNT='1',
        CLOUD_RUN_TASK_INDEX='0',
        CLOUD_RUN_TASK_ATTEMPT='0',
        GOOGLE_CLOUD_PROJECT='based-hardware',
        FIRESTORE_DATABASE_ID='omi-uc1',
    ).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(
        job, 'metadata', lambda key: 'based-hardware' if key == 'project/project-id' else controls.IDENTITY
    )
    host.source = dict(
        privacy_generation=0,
        binding=b'sql',
        digest='d' * 64,
        receipts=rows(110),
        chunks_by_status={'silent': 3, 'complete': 7},
        sealed_through=None,
        active=False,
        at=datetime.now(timezone.utc),
    )
    host.execute = lambda: job.execute(start.store, host.fresh_reader(), host, host.ticket, groups())
    host.fire = start
    return host


@pytest.fixture
def flow(task, monkeypatch):
    def inspect(db, uid, epoch):
        assert [uid, epoch] == ROW[:2]
        return deepcopy(task.source)

    def seal(db, uid, epoch, expected, deadline, *, check_parked):
        assert task.locked and check_parked() is True
        assert task.events[-1] == 'backup'
        assert task.fire.rows[OWNER]['batch_engine'] == 'to_python'
        assert task.source == expected
        assert deadline > datetime.now(timezone.utc)
        task.events.append('seal')
        task.source['sealed_through'] = epoch
        return inspect(db, uid, epoch)

    @contextmanager
    def frozen(db, uid, epoch, expected, deadline, *, before_park=False):
        assert task.source == expected
        if not before_park:
            task.events.append('frozen')
        yield inspect(db, uid, epoch)

    monkeypatch.setattr(job.sql, 'inspect_owner', inspect)
    monkeypatch.setattr(job.sql, 'seal_owner', seal)
    monkeypatch.setattr(job.sql, 'frozen_owner', frozen)
    return task


# CI checks the full 41-page ledger in the slow guardrail lane.
@pytest.mark.parametrize('n', [110, 1002, pytest.param(4002, marks=pytest.mark.slow)])
def test_all_receipts_and_independent_snapshot(flow, n):
    flow.source['receipts'] = rows(n)
    counts = (n, *flow.evidence.frozen_counts[1:])
    flow.ticket = replace(
        flow.ticket,
        count=n,
        counts_pin=controls.receipt_pin(
            flow.evidence.approved_roster, flow.ticket.screened_at, counts, flow.ticket.excluded
        ),
    )
    flow.evidence = replace(
        flow.evidence,
        frozen_counts=counts,
        approved_counts_pin=flow.ticket.counts_pin,
    )

    def ledger_entries():
        return {
            path[-1]: (doc['job_id'], doc['status'])
            for path, doc in flow.fire.rows.items()
            if path[:3] == ('users', ROW[0], 'sync_content_ledger')
        }

    expected = ledger_entries()
    expected.update(
        {key: (handle, 'owner_cancelled' if cancelled else 'go_session_receipt') for key, handle, cancelled in rows(n)}
    )
    assert flow.execute() == 'verified'
    assert len(flow.confirmations) == 1
    assert flow.events == ['backup', 'seal'] + ['frozen'] * ((n + 99) // 100 + 1)
    old = json.loads(flow.saved[flow.ticket.attempt])
    assert old['seal'] is None and old['engine'] == 'to_go' and not old['cursor'] and not old['existing']
    assert old['evidence']['receipts'] == rows(n)
    assert old['evidence']['chunks_by_status'] == flow.source['chunks_by_status']
    assert ledger_entries() == expected
    assert flow.fire.rows[OWNER] == {'batch_engine': 'python', 'batch_engine_epoch': 8}
    flow.fire.seal.assert_not_called()


@pytest.mark.parametrize(
    'blocked',
    [
        'project',
        'retry',
        'old_job',
        'concurrency',
        'lock',
        'operator',
        'expired',
        'execution',
        'sql_gen',
        'held',
        'outside',
        'denied',
        'second',
        'canary',
        'cohort',
        'no_approval',
        'writer',
        'partial',
        'protected',
        'stale',
    ],
)
def test_stop_before_backup(flow, blocked, monkeypatch):
    v = flow.evidence
    if blocked == 'project':
        monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'wrong')
    if blocked == 'retry':
        monkeypatch.setenv('CLOUD_RUN_TASK_ATTEMPT', '1')
    if blocked == 'old_job':
        monkeypatch.setenv('K_SERVICE', 'backend-sync')
    if blocked == 'concurrency':
        flow.evidence = replace(v, parallelism=2)
    if blocked == 'lock':
        flow.evidence = replace(v, train_locked=False)
    if blocked == 'operator':
        flow.evidence = replace(v, other_operators_drained=False)
    if blocked == 'stale':
        flow.evidence = replace(v, observed=v.observed - 35)
    if blocked == 'expired':
        flow.ticket = replace(flow.ticket, expires=int(time.time()) - 1)
    if blocked == 'execution':
        flow.evidence = replace(v, execution=v.execution + '1')
    if blocked == 'sql_gen':
        flow.source['privacy_generation'] = 1
    if blocked == 'held':
        flow.source['chunks_by_status']['pending'] = 1
    if blocked == 'outside':
        flow.ticket = replace(flow.ticket, owner=('new-2', 7))
    if blocked == 'denied':
        flow.fire.rows[PRIVACY]['blocked'] = True
    if blocked == 'second':
        flow.claim_once = lambda *args: False
    if blocked == 'canary':
        flow.ticket = replace(flow.ticket, wave='five')
    if blocked == 'cohort':
        flow.ticket = replace(flow.ticket, snapshot='0' * 64)
    if blocked == 'no_approval':
        flow.evidence = replace(v, blocked=True)
    if blocked == 'writer':
        flow.evidence = replace(v, active={**v.active, 'apid': ('sha256:' + 'b' * 64,)})
    if blocked == 'partial':
        flow.evidence = replace(v, inventory_complete=False)
    if blocked == 'protected':
        flow.evidence = replace(v, personal_owner=ROW[0])
    previous = deepcopy(flow.fire.rows)
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    assert not flow.saved and flow.fire.rows == previous and flow.events == []
    flow.fire.seal.assert_not_called()


@pytest.mark.parametrize('source', ['sql', 'listen'])
def test_busy_before_park_is_deferred(flow, source):
    if source == 'sql':
        flow.source['active'] = True
    else:
        flow.active = None
    assert flow.execute() == 'deferred'
    assert not flow.events and not flow.saved


@pytest.mark.parametrize('event', ['backup', 'park', 'seal', 'page1', 'page2', 'release', 'readback'])
def test_stop_at_every_boundary(flow, monkeypatch, event):
    old_observe = flow.fire.store.run_read_only
    old_inventory = flow.inventory

    def inventory():
        if event == 'seal' and flow.events == ['backup', 'seal']:
            raise TimeoutError
        return old_inventory()

    def observe(*args):
        if flow.events and event == 'park' and flow.fire.rows[OWNER]['batch_engine'] == 'to_python':
            raise TimeoutError
        if (
            event in ('page1', 'page2', 'release')
            and flow.events.count('frozen') == {'page1': 1, 'page2': 2, 'release': 3}[event]
        ):
            raise TimeoutError
        return old_observe(*args)

    flow.inventory = inventory
    if event == 'backup':
        flow.read_backup = lambda key: b'partial'
    if event == 'readback':
        flow.fresh_reader = Mock(side_effect=[flow.fresh_reader(), TimeoutError])
    monkeypatch.setattr(flow.fire.store, 'run_read_only', observe)
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    assert not flow.confirmations and len(flow.saved) == 1
    flow.fire.seal.assert_not_called()
    if event == 'backup':
        assert flow.fire.rows[OWNER]['batch_engine'] == 'to_go'
    elif event in ('release', 'readback'):
        assert flow.fire.rows[OWNER]['batch_engine'] == 'python'
    else:
        assert flow.fire.rows[OWNER]['batch_engine'] == 'to_python'
        lease = flow.fire.rows[OWNER][job.pins.HANDBACK_LEASE]
        lease['until'] = datetime.now(timezone.utc) - timedelta(seconds=1)
        with pytest.raises(job.pins.GoCohortRefused):
            job.pins.finish_external_go_handback(flow.fire.store, ROW[0], 7)
        flow.fire.seal.assert_not_called()


@pytest.mark.parametrize('change', ['recording', 'upload', 'deadline', 'ledger', 'cancellation', 'chunk', 'privacy'])
def test_stop_after_first_page(flow, change):
    orig = flow.inventory

    def updated():
        if flow.events.count('frozen') == 1:
            if change == 'recording':
                flow.active = 7
            if change == 'upload':
                flow.active = None
            if change == 'deadline':
                flow.fire.rows[OWNER][job.pins.HANDBACK_LEASE]['until'] = datetime.now(timezone.utc)
            if change == 'ledger':
                flow.fire.rows[('users', ROW[0], 'sync_content_ledger', rows(1)[0][0])]['job_id'] = 'other'
            if change == 'cancellation':
                flow.source['receipts'][0][2] = False
            if change == 'chunk':
                flow.source['chunks_by_status']['complete'] -= 1
            if change == 'privacy':
                flow.fire.rows[PRIVACY]['generation'] = 1
        return orig()

    flow.inventory = updated
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    assert flow.fire.rows[OWNER]['batch_engine'] == 'to_python'
    assert not flow.confirmations
    flow.fire.seal.assert_not_called()


@pytest.mark.parametrize(
    'recover', ['ok', 'proof', 'changed', 'live', 'cursor', 'activity', 'digest', 'expiry', 'token', 'extra']
)
def test_only_new_approval_after_expiry_with_identical_receipts(flow, recover, monkeypatch, owner_clock):
    real_inventory = flow.inventory

    def interrupt():
        if flow.fire.rows[OWNER].get(job.CURSOR):
            raise TimeoutError
        return real_inventory()

    flow.inventory = interrupt
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    flow.inventory = real_inventory
    owner = flow.fire.rows[OWNER]
    lease = owner[job.pins.HANDBACK_LEASE]
    now = flow.ticket.expires + 1 if recover != 'live' else int(time.time())
    owner_clock.side_effect = lambda: datetime.fromtimestamp(now, timezone.utc)
    monkeypatch.setattr(job, 'time', SimpleNamespace(time=lambda: now, monotonic=time.monotonic))
    flow.ticket = replace(flow.ticket, expires=now + 700, selected_at=now)
    flow.evidence = replace(flow.evidence, observed=now)
    if recover == 'digest':
        flow.source['digest'] = 'f' * 64
    if recover == 'expiry':
        lease['until'] -= timedelta(seconds=1)
    if recover == 'token':
        lease['token'] = 'other'
    if recover == 'extra':
        add_existing(flow, 109)
    if recover == 'proof':
        lease['proof'] = '0' * 64
    if recover == 'changed':
        flow.source['receipts'][0][2] = False
    if recover == 'activity':
        flow.active += 1
    flow.ticket = replace(
        flow.ticket,
        attempt='b' * 64,
        prior=flow.ticket.attempt,
        reclaim_after=owner[job.CURSOR] if recover != 'cursor' else '',
    )
    if recover == 'ok':
        assert flow.execute() == 'verified'
        assert flow.events.count('backup') == 2
        assert flow.fire.rows[OWNER] == {'batch_engine': 'python', 'batch_engine_epoch': 8}
    else:
        old = deepcopy(flow.fire.rows)
        with pytest.raises(job.ReconciliationRequired):
            flow.execute()
        assert flow.fire.rows == old and not flow.confirmations
    flow.fire.seal.assert_not_called()


@pytest.mark.parametrize(
    'finished,wave,allowed',
    [
        (0, 'five', False),
        (1, 'five', True),
        (5, 'five', True),
        (5, 'remaining', False),
        (6, 'five', False),
        (6, 'remaining', True),
        (29, 'remaining', True),
        (30, 'remaining', False),
        (29, 'unstarted', False),
        (30, 'unstarted', True),
        (63, 'unstarted', True),
    ],
)
def test_batch_approval_boundaries(task, finished, wave, allowed):
    t = task.ticket
    canary = t.owner
    eligible = tuple(pair for pair in t.allowed if pair != t.excluded)
    confirmed = frozenset(eligible[:finished])
    ticket = replace(
        t,
        owner=eligible[finished],
        canary=canary,
        wave=wave,
        count=task.evidence.frozen_counts[t.allowed.index(eligible[finished])],
    )
    proof = replace(task.evidence, confirmed=confirmed, canary_verified=canary)

    def check():
        controls.check(
            ticket,
            proof,
            groups(),
            job.os.environ,
            project='based-hardware',
            account=controls.IDENTITY,
            now=int(time.time()),
        )

    if allowed:
        check()
    else:
        with pytest.raises(ValueError):
            check()


@pytest.mark.parametrize('change', ['selected_count', 'reselected', 'new_count', 'changed_source'])
def test_frozen_roster_rejects_reselection(flow, change):
    if change == 'selected_count':
        flow.ticket = replace(flow.ticket, count=111)
    if change == 'reselected':
        names = flow.ticket.allowed
        flow.ticket = replace(flow.ticket, allowed=(*names[:1], ('old-120', 7), *names[2:]))
    if change == 'new_count':
        flow.evidence = replace(flow.evidence, frozen_counts=(*flow.evidence.frozen_counts[:-1], 1))
    if change == 'changed_source':
        flow.source['receipts'] = rows(111)
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    assert not flow.saved and not flow.confirmations


@pytest.mark.parametrize('n', [0, 1, 100])
def test_small_owner_only_after_first_group_is_confirmed(flow, n):
    before = flow.ticket.allowed
    names = (before[31], *before[1:31], before[0], *before[32:])
    counts = (*flow.evidence.frozen_counts[:31], n, *flow.evidence.frozen_counts[32:])
    membership = controls.roster(flow.ticket.snapshot, names)
    pin = controls.receipt_pin(membership, flow.ticket.screened_at, counts, flow.ticket.excluded)
    flow.ticket = replace(flow.ticket, wave='unstarted', canary=names[0], allowed=names, count=n, counts_pin=pin)
    flow.evidence = replace(
        flow.evidence,
        confirmed=frozenset(names[:31]) - {flow.ticket.excluded},
        canary_verified=names[0],
        approved_roster=membership,
        approved_counts_pin=pin,
        frozen_counts=counts,
    )
    flow.source['receipts'] = rows(n)
    assert flow.execute() == 'verified'
    assert flow.fire.rows[OWNER] == {'batch_engine': 'python', 'batch_engine_epoch': 8}
    flow.fire.seal.assert_not_called()


def add_existing(flow, index):
    key, handle, cancelled = flow.source['receipts'][index]
    path = ('users', ROW[0], 'sync_content_ledger', key)
    flow.fire.rows[path] = dict(
        engine='go', engine_epoch=7, job_id=handle, status='owner_cancelled' if cancelled else 'go_session_receipt'
    )
    return path


@pytest.mark.parametrize(
    'case', ['deleted', 'inserted', 'proof', 'until', 'unfenced', 'interrupted', 'live', 'generation']
)
def test_park_to_commit_barrier(flow, case):
    path = add_existing(flow, 109)
    held = flow.held

    def check_fence(ticket, limit):
        if case == 'unfenced':
            return False
        if flow.fire.rows[OWNER]['batch_engine'] == 'to_python':
            if case == 'deleted':
                del flow.fire.rows[path]
            if case == 'inserted':
                add_existing(flow, 108)
            if case == 'proof':
                flow.fire.rows[OWNER][job.pins.HANDBACK_LEASE]['proof'] = 'a' * 64
            if case == 'until':
                flow.fire.rows[OWNER][job.pins.HANDBACK_LEASE]['until'] += timedelta(seconds=1)
            if case == 'interrupted':
                raise TimeoutError
            if case == 'live':
                flow.active = None
            if case == 'generation':
                flow.fire.rows[PRIVACY]['generation'] = 1
        return held(ticket, limit)

    flow.held = check_fence
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    assert flow.events == ['backup'] and not flow.confirmations and flow.source['sealed_through'] is None
    assert flow.fire.rows[OWNER]['batch_engine'] == ('to_go' if case == 'unfenced' else 'to_python')


@pytest.mark.parametrize('case', ['deleted', 'prefix', 'inserted', 'proof', 'until'])
def test_exact_committed_set_before_second_page(flow, monkeypatch, case):
    path = add_existing(flow, 109)
    call = job.pins.advance_seal_only_handback

    def advance(store, uid, epoch, cursor, page, **kwargs):
        if cursor and page:
            if case == 'deleted':
                del flow.fire.rows[path]
            if case == 'prefix':
                del flow.fire.rows[(*path[:3], rows(1)[0][0])]
            if case == 'inserted':
                add_existing(flow, 108)
            if case == 'proof':
                flow.fire.rows[OWNER][job.pins.HANDBACK_LEASE]['proof'] = 'a' * 64
            if case == 'until':
                flow.fire.rows[OWNER][job.pins.HANDBACK_LEASE]['until'] += timedelta(seconds=1)
        return call(store, uid, epoch, cursor, page, **kwargs)

    monkeypatch.setattr(job.pins, 'advance_seal_only_handback', advance)
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    assert flow.fire.rows[OWNER][job.CURSOR] == rows(100)[-1][0] and not flow.confirmations


@pytest.mark.parametrize('case', ['future', 'reselected', 'unbound', 'historical'])
def test_separate_preflight_before_selection(flow, case):
    if case == 'future':
        flow.ticket = replace(flow.ticket, selected_at=flow.evidence.observed + 1)
    if case == 'reselected':
        flow.ticket = replace(flow.ticket, selected_at=flow.ticket.screened_at)
    if case == 'unbound':
        flow.ticket = replace(flow.ticket, screened_at=flow.ticket.screened_at - 1)
    if case == 'historical':
        flow.ticket = replace(
            flow.ticket, screened_at=int(datetime(2026, 12, 23, 2, 38, tzinfo=timezone.utc).timestamp())
        )
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    assert not flow.saved


@pytest.mark.parametrize('case', ['after_authority', 'after_sql', 'tx_end'])
def test_fence_crosses_sql_commit_and_has_no_automatic_retry(flow, case, monkeypatch):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreTransaction

    original = flow.idle_generation
    original_commit = StrictFirestoreTransaction._commit
    calls = []

    def read(approval, tx):
        if flow.locked and flow.fire.rows[OWNER]['batch_engine'] == 'to_python' and tx._id:
            assert not tx._read_only and tx._max_attempts == 1
            calls.append(tx)
            if case == 'after_authority':
                flow.locked = False
        return original(approval, tx)

    def commit(tx):
        if tx in calls:
            assert flow.locked and flow.source['sealed_through'] == 7
            if case == 'tx_end':
                raise TimeoutError
        return original_commit(tx)

    flow.locked = False
    flow.idle_generation = read
    held = flow.held
    flow.held = lambda *a: held(*a) and not (case == 'after_sql' and 'seal' in flow.events)
    monkeypatch.setattr(StrictFirestoreTransaction, '_commit', commit)
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    assert len(calls) == 1 and not flow.confirmations
    assert flow.source['sealed_through'] == (None if case == 'after_authority' else 7)
    assert flow.fire.rows[OWNER]['batch_engine'] == 'to_python' and job.CURSOR not in flow.fire.rows[OWNER]


@pytest.mark.parametrize(
    'case', ['target', 'confirmed', 'omitted', 'changed', 'screened', 'unbound', 'wrong_slot', 'moved']
)
def test_erased_owner_never_read_or_counted(flow, case, monkeypatch):
    inspect = Mock(side_effect=AssertionError('selection must precede SQL read'))
    monkeypatch.setattr(job.sql, 'inspect_owner', inspect)
    t = flow.ticket
    e = flow.evidence
    if case == 'target':
        flow.ticket = replace(t, owner=t.excluded)
    if case == 'confirmed':
        flow.evidence = replace(e, confirmed=frozenset({t.excluded}), canary_verified=t.excluded)
        flow.ticket = replace(t, wave='five', canary=t.excluded)
    if case == 'omitted':
        flow.evidence = replace(e, excluded=None)
    if case == 'changed':
        flow.evidence = replace(e, excluded=t.allowed[1])
    if case == 'screened':
        flow.evidence = replace(e, frozen_counts=(110,) * 31 + (0,) * 34)
    if case == 'unbound':
        flow.evidence = replace(e, approved_counts_pin='0' * 64)
    if case == 'wrong_slot':
        counts = (110,) * 29 + (None, 110) + (0,) * 34
        pin = controls.receipt_pin(e.approved_roster, t.screened_at, counts, t.excluded)
        flow.evidence = replace(e, approved_counts_pin=pin, frozen_counts=counts)
        flow.ticket = replace(t, counts_pin=pin)
    if case == 'moved':
        flow.ticket = replace(t, excluded=t.allowed[1])
        flow.evidence = replace(e, excluded=t.allowed[1])
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    inspect.assert_not_called()
    assert not flow.saved


@pytest.mark.parametrize('service', ['backend-listen', 'pusher', 'listend', 'pushd', 'workerd'])
def test_live_and_draining_coverage(flow, service):
    active = dict(flow.evidence.active)
    active[service] += ('sha256:' + 'b' * 64,)
    flow.evidence = replace(flow.evidence, active=active)
    with pytest.raises(job.ReconciliationRequired):
        flow.execute()
    assert not flow.saved
