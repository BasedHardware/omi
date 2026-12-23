"""Private 65-owner chain. Only SQL and control-plane boundaries are synthetic."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import time
from unittest.mock import Mock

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
        )
        counts = (110,) * 31 + (0,) * 34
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
            controls.roster(self.ticket.snapshot, allowed, counts),
        )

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
        assert check_parked() is True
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


@pytest.mark.parametrize('n', [110, 4002])
def test_all_receipts_and_independent_snapshot(flow, n):
    flow.source['receipts'] = rows(n)
    flow.ticket = replace(flow.ticket, count=n)
    counts = (n, *flow.evidence.frozen_counts[1:])
    flow.evidence = replace(
        flow.evidence,
        frozen_counts=counts,
        approved_roster=controls.roster(flow.ticket.snapshot, flow.ticket.allowed, counts),
    )
    assert flow.execute() == 'verified'
    assert len(flow.confirmations) == 1
    assert flow.events == ['backup', 'seal'] + ['frozen'] * ((n + 99) // 100 + 1)
    old = json.loads(flow.saved[flow.ticket.attempt])
    assert old['seal'] is None and old['engine'] == 'to_go' and not old['cursor'] and not old['existing']
    assert old['evidence']['receipts'] == rows(n)
    assert old['evidence']['chunks_by_status'] == flow.source['chunks_by_status']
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


@pytest.mark.parametrize('recover', ['ok', 'proof', 'changed', 'live', 'cursor', 'activity'])
def test_only_new_approval_after_expiry_with_identical_receipts(flow, recover, monkeypatch):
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
    if recover != 'live':
        lease['until'] = datetime.now(timezone.utc) - timedelta(seconds=1)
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
        (30, 'remaining', True),
        (30, 'unstarted', False),
        (31, 'unstarted', True),
        (64, 'unstarted', True),
    ],
)
def test_batch_approval_boundaries(task, finished, wave, allowed):
    t = task.ticket
    canary = t.owner
    confirmed = frozenset(t.allowed[:finished])
    ticket = replace(
        t, owner=t.allowed[finished], canary=canary, wave=wave, count=task.evidence.frozen_counts[finished]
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
    flow.ticket = replace(flow.ticket, wave='unstarted', canary=names[0], allowed=names, count=n)
    flow.evidence = replace(
        flow.evidence,
        confirmed=frozenset(names[:31]),
        canary_verified=names[0],
        approved_roster=controls.roster(flow.ticket.snapshot, names, counts),
        frozen_counts=counts,
    )
    flow.source['receipts'] = rows(n)
    assert flow.execute() == 'verified'
    assert flow.fire.rows[OWNER] == {'batch_engine': 'python', 'batch_engine_epoch': 8}
    flow.fire.seal.assert_not_called()
