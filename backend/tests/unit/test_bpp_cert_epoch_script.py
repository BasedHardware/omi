"""SCA-3508 (c'): the epoch operator script's console-edit and restore drain (scripts/bpp_cert_epoch.py).

Injected fleet readers and clock; a small compare-and-set fake of the epoch
document. The emulator test drives the same steps against real Firestore.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from google.api_core.exceptions import FailedPrecondition
import pytest

from scripts import bpp_cert_epoch as ops

T0 = 1_800_000_000.0


class Clock:
    def __init__(self):
        self.t = T0
        self.on_sleep = []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds or 1.0
        for hook in self.on_sleep:
            hook(self.t)


@dataclass
class Snapshot:
    data: dict | None
    update_time: float
    read_time: datetime

    @property
    def exists(self):
        return self.data is not None

    def to_dict(self):
        return dict(self.data) if self.data is not None else None


class Doc:
    def __init__(self, store):
        self.store = store

    def get(self, **_kwargs):
        return Snapshot(
            None if self.store.data is None else dict(self.store.data),
            self.store.version,
            datetime.fromtimestamp(self.store.clock.now(), timezone.utc),
        )

    def _commit(self, fields):
        self.store.data = {key: value for key, value in fields.items() if key != 'updated_at'}
        self.store.version += 1
        self.store.writes.append(dict(self.store.data))

    def update(self, fields, option=None):
        if option is not None and option != self.store.version:
            raise FailedPrecondition('stale')
        self._commit({**(self.store.data or {}), **fields})

    def create(self, fields):
        self._commit(fields)


class Store:
    def __init__(self, clock, data=None):
        self.clock, self.data, self.version, self.writes = clock, data, 1, []

    def collection(self, _name):
        return self

    def document(self, _name):
        return Doc(self)

    def write_option(self, last_update_time):
        return last_update_time


@dataclass
class Proc:
    service: str
    revision: str
    host: str
    seq: int | None = 1
    frozen: str = 'false'
    expires: float = T0 + 60
    txn: dict = field(default_factory=dict)
    external: dict = field(default_factory=dict)

    @property
    def pod(self):
        return f'{self.host}:7'


class Fleet:
    def __init__(self, clock):
        self.clock = clock
        self.procs = [Proc('backend-sync', 'backend-sync-00042', f'i{n}') for n in range(2)]
        self.instances = {('backend-sync', 'backend-sync-00042'): 2}
        self.env = {'BPP_CERT_MODE': 'on'}
        self.pod_list = []
        self.silent = set()

    def _base(self, proc):
        return {'service': proc.service, 'revision': proc.revision, 'pod': proc.pod, 'instance': proc.host}

    def epoch_seen(self):
        return [
            ops.Sample(
                {**self._base(p), 'seq': str(p.seq) if p.seq is not None else 'none', 'frozen': p.frozen},
                p.expires if p.frozen == 'false' else 1.0,
                self.clock.now(),
            )
            for p in self.procs
            if p.host not in self.silent
        ]

    def inflight(self):
        out = []
        for p in self.procs:
            if p.host in self.silent:
                continue
            for kind, counts in (('txn', p.txn), ('external', p.external)):
                for seq, value in {**{p.seq: 0}, **counts}.items():
                    out.append(ops.Sample({**self._base(p), 'kind': kind, 'seq': str(seq)}, value, self.clock.now()))
        return out

    def revisions(self):
        return [ops.Revision(s, r, n, dict(self.env), 'sha256:new') for (s, r), n in self.instances.items() if n]

    def pods(self):
        return list(self.pod_list)

    def install(self, seq, frozen):
        for p in self.procs:
            p.seq, p.frozen = seq, frozen


@pytest.fixture
def world(tmp_path, monkeypatch):
    clock = Clock()
    store = Store(clock, {'value': 'v' * 32, 'seq': 4, 'frozen': False})
    fleet = Fleet(clock)
    receipts = ops.Receipts(tmp_path / 'receipts.jsonl')
    monkeypatch.setattr(ops.firestore, 'SERVER_TIMESTAMP', 'server-ts')

    def run(action, apply=True, **options):
        return ops.run(
            store,
            action,
            'drill',
            apply,
            fleet=fleet,
            clock=clock,
            receipts=receipts,
            options=ops.Options(**{'poll_seconds': 5.0, **options}),
        )

    return clock, store, fleet, receipts, run


def test_external_timeouts_name_their_config_source_and_the_cap_is_the_longest():
    timeouts = ops.external_call_timeouts()
    assert set(timeouts) == {'soniox_batch_stt', 'modulate_batch_stt', 'summary_llm'}
    for seconds, source in timeouts.values():
        assert seconds > 0 and '.py' in source
    assert ops.external_drain_cap() == max(seconds for seconds, _ in timeouts.values())


def test_freeze_writes_seq_plus_one_waits_for_convergence_and_the_full_txn_lifetime(world):
    clock, store, fleet, receipts, run = world
    fleet.procs[0].txn = {4: 3}  # accepted before the freeze; reports zero almost at once
    fleet.procs[1].external = {4: 2}

    def converge(now):
        if now >= T0 + 20:
            fleet.install(5, 'true')
            fleet.procs[0].txn = {}
        if now >= T0 + 100:
            fleet.procs[1].external = {}

    clock.on_sleep.append(converge)
    result = run('freeze')
    assert store.data['seq'] == 5 and store.data['frozen'] is True and store.data['value'] != 'v' * 32
    entry = result['receipt']
    assert entry['converged_at'] >= T0 + ops.CONVERGENCE_BOUND_SECONDS + ops.CLOCK_SKEW_SECONDS
    # an ambiguous commit can still land: the txn drain never exits on a zero count
    assert entry['txn_drained_at'] >= entry['converged_at'] + ops.TXN_DRAIN_SECONDS
    assert entry['txn_open_at_start'] == 0 and entry['external_max_open'] == 2
    assert entry['external_drained_at'] >= T0 + 100
    assert [r['stage'] for r in receipts.entries()] == ['written', 'drained']


def test_freeze_blocks_while_a_process_serves_the_old_seq(world):
    clock, store, fleet, receipts, run = world
    fleet.procs[1].expires = T0 + 10_000  # cannot happen under the 60 s rule: a bug or a clock fault
    fleet.procs[0].seq, fleet.procs[0].frozen = 5, 'true'
    with pytest.raises(SystemExit, match='FREEZE KEPT'):
        run('freeze', converge_timeout=120)
    assert store.data['frozen'] is True, 'the freeze stays'
    assert receipts.entries()[-1]['stage'] == 'blocked'


def test_freeze_blocks_on_missing_telemetry_never_counting_it_as_zero(world):
    clock, store, fleet, receipts, run = world
    fleet.install(5, 'true')
    fleet.silent = {'i1'}
    with pytest.raises(SystemExit, match='1 of 2 instances'):
        run('freeze', converge_timeout=120)


def test_an_old_revision_still_draining_must_converge_too(world):
    clock, store, fleet, receipts, run = world
    fleet.instances[('backend-sync', 'backend-sync-00041')] = 1  # 0 % traffic, one instance left
    fleet.install(5, 'true')
    with pytest.raises(SystemExit, match='backend-sync-00041: 0 of 1'):
        run('freeze', converge_timeout=120)


def test_a_legacy_revision_is_listed_by_digest_only_when_acknowledged(world):
    clock, store, fleet, receipts, run = world
    fleet.instances[('backend-sync', 'backend-sync-00030')] = 1
    real = fleet.revisions

    def revisions():
        return [
            r if r.revision != 'backend-sync-00030' else ops.Revision(r.service, r.revision, 1, {}, 'sha256:old')
            for r in real()
        ]

    fleet.revisions = revisions
    fleet.install(5, 'true')
    result = run('freeze', legacy_digests=frozenset({'sha256:old'}))
    assert result['receipt']['legacy'] == ['backend-sync/backend-sync-00030@sha256:old']


def test_external_requests_not_drained_by_the_cap_keep_the_freeze(world):
    clock, store, fleet, receipts, run = world
    fleet.install(5, 'true')
    fleet.procs[0].external = {4: 1}  # a timed-out request whose worker never ended
    with pytest.raises(SystemExit, match='FREEZE KEPT.*external requests not drained'):
        run('freeze')
    assert store.data['frozen'] is True and clock.t >= T0 + ops.external_drain_cap()


def test_an_external_drain_past_the_cap_leaves_the_freeze_incomplete_never_drained(world):
    """A slow tail counted past the cap: the freeze stays, no drained receipt, nothing advances (SCA-3508 F4)."""
    clock, store, fleet, receipts, run = world
    fleet.install(5, 'true')
    fleet.procs[1].external = {4: 1}
    with pytest.raises(SystemExit, match='FREEZE KEPT, DO NOT EDIT: external requests not drained'):
        run('freeze')
    stages = [entry.get('stage') for entry in receipts.entries()]
    assert stages == ['written', 'blocked'] and 'drained' not in stages
    blocked = receipts.last('freeze')
    assert (
        blocked['seq'] == 5 and blocked['frozen'] is True and blocked['details'] == ['1 external attempts still open']
    )
    assert store.data['seq'] == 5 and store.data['frozen'] is True and len(store.writes) == 1, 'freeze kept'


def test_an_external_count_that_clears_inside_the_cap_drains(world):
    clock, store, fleet, receipts, run = world
    fleet.install(5, 'true')
    fleet.procs[1].external = {4: 1}
    clear_at = clock.t + ops.CONVERGENCE_BOUND_SECONDS + ops.CLOCK_SKEW_SECONDS + ops.external_drain_cap() - 10
    clock.on_sleep.append(lambda now: now >= clear_at and fleet.procs[1].external.clear())
    result = run('freeze')
    assert result['receipt']['stage'] == 'drained' and result['receipt']['external_max_open'] == 1


def test_a_restore_drain_past_the_cap_blocks_restore_finish(world):
    clock, store, fleet, receipts, run = world
    fleet.env = {}
    fleet.procs[0].external = {1: 1}  # a provider call still counted under the old epoch
    with pytest.raises(SystemExit, match='DO NOT RESTORE: external requests not drained'):
        run('restore-prepare')
    assert clock.t >= T0 + ops.external_drain_cap()
    assert receipts.last('restore-prepare')['stage'] == 'blocked'
    with pytest.raises(SystemExit, match='drained restore-prepare'):
        run('restore-finish')
    assert store.writes == [], 'a blocked restore never writes the fresh epoch'


def test_unfreeze_writes_seq_plus_two_only_for_the_freeze_this_log_wrote(world):
    clock, store, fleet, receipts, run = world
    with pytest.raises(SystemExit):
        run('unfreeze')
    clock.on_sleep.append(lambda _now: fleet.install(5, 'true'))
    run('freeze')
    run('unfreeze')
    assert store.data['seq'] == 6 and store.data['frozen'] is False


def test_concurrent_operators_cannot_reuse_a_seq(world, monkeypatch):
    clock, store, fleet, receipts, run = world
    original = Doc.get

    def get_then_other_operator_writes(doc, **kwargs):
        snapshot = original(doc, **kwargs)
        store.version += 1  # another operator's write lands after this read
        return snapshot

    monkeypatch.setattr(Doc, 'get', get_then_other_operator_writes)
    with pytest.raises(SystemExit, match='another operator'):
        run('freeze')
    assert store.data['seq'] == 4


def test_restore_prepare_verifies_revision_and_pod_env_then_drains(world):
    clock, store, fleet, receipts, run = world
    fleet.pod_list = [ops.Pod('pusher', 'pusher-abc', {'LIVE_PRIVACY_LEASE': 'on'}, 'sha256:new')]
    fleet.env = {'BPP_CERT_MODE': 'off'}
    with pytest.raises(SystemExit, match='pusher/pusher-abc: LIVE_PRIVACY_LEASE'):
        run('restore-prepare')
    fleet.pod_list = [ops.Pod('pusher', 'i0', {'BPP_CERT_MODE': None}, 'sha256:new')]  # valueFrom: unknown
    with pytest.raises(SystemExit, match='BPP_CERT_MODE=None'):
        run('restore-prepare')
    fleet.pod_list = [ops.Pod('pusher', 'i0', {}, 'sha256:new')]
    assert run('restore-prepare', apply=False) == {'action': 'restore-prepare', 'applied': False, 'modes_off': True}
    result = run('restore-prepare')
    assert result['receipt']['txn_drained_at'] >= result['receipt']['verified_at'] + ops.TXN_DRAIN_SECONDS
    assert store.writes == [], 'restore-prepare never writes the epoch'


def test_restore_finish_writes_a_seq_above_its_receipt_log_never_the_restored_doc(world):
    clock, store, fleet, receipts, run = world
    fleet.env = {'BPP_CERT_MODE': 'off', 'LIVE_PRIVACY_LEASE': 'off'}
    with pytest.raises(SystemExit, match='drained restore-prepare'):
        run('restore-finish')
    run('restore-prepare')
    receipts.append({'action': 'freeze', 'seq': 9_000_000_000_000, 'stage': 'written'})  # an earlier, higher seq
    store.data = {'value': 'o' * 32, 'seq': 2, 'frozen': False}  # the restored, older doc
    fleet.env = {'BPP_CERT_MODE': 'on'}
    with pytest.raises(SystemExit, match='modes must stay off'):
        run('restore-finish')
    fleet.env = {}
    result = run('restore-finish')
    assert store.data['seq'] == result['seq'] == 9_000_000_000_001
    assert store.data['frozen'] is False and store.data['value'] != 'o' * 32
    assert receipts.last('restore-finish')['restored_seq'] == 2


def test_restore_finish_floor_is_the_server_clock_with_an_empty_log(world):
    clock, store, fleet, receipts, run = world
    fleet.env = {}
    run('restore-prepare')
    store.data = None  # the restore dropped the document
    result = run('restore-finish')
    assert result['seq'] > int(T0 * 1000)


def test_converged_ignores_frozen_and_expired_processes():
    now = T0 + 100
    sample = lambda seq, frozen, value: ops.Sample(  # noqa: E731
        {'service': 's', 'revision': 'r', 'pod': f'h{seq}{frozen}:1', 'seq': seq, 'frozen': frozen}, value, now
    )
    assert (
        ops.converged([sample('4', 'true', 1.0), sample('none', 'none', 1.0), sample('4', 'false', now - 6)], 5, now)
        == []
    )
    assert len(ops.converged([sample('4', 'false', now + 1)], 5, now)) == 1
    assert 'unfrozen' in ops.converged([sample('6', 'false', now + 50)], 5, now)[0]


# --- L1 (LIVE_PRIVACY_LEASE, #27158): no in-flight series, so L1 must not serve ----------------------
@pytest.mark.parametrize('value', ['on', 'ON', None, 'serve'])
def test_freeze_refuses_before_writing_while_l1_may_serve(world, value):
    clock, store, fleet, receipts, run = world
    fleet.pod_list = [ops.Pod('pusher', 'pusher-abc', {'LIVE_PRIVACY_LEASE': value}, 'sha256:new')]
    with pytest.raises(SystemExit, match='L1 may serve uploads.*pusher/pusher-abc'):
        run('freeze')
    assert store.writes == [] and receipts.entries() == [], 'nothing written, nothing to undo'


@pytest.mark.parametrize('value', ['off', 'shadow', ''])
def test_freeze_proceeds_while_l1_is_off_or_shadow(world, value):
    clock, store, fleet, receipts, run = world
    fleet.pod_list = [ops.Pod('backend-listen', 'i0', {'LIVE_PRIVACY_LEASE': value}, 'sha256:new')]  # reports as i0
    clock.on_sleep.append(lambda _now: fleet.install(5, 'true'))
    assert run('freeze')['seq'] == 5


def test_l1_turned_on_during_the_drain_keeps_the_freeze(world):
    clock, store, fleet, receipts, run = world
    fleet.pod_list = [ops.Pod('pusher', 'i0', {'LIVE_PRIVACY_LEASE': 'shadow'}, 'sha256:new')]

    def converge_then_l1_on(now):
        fleet.install(5, 'true')
        if now >= T0 + 200:
            fleet.pod_list = [ops.Pod('pusher', 'i1', {'LIVE_PRIVACY_LEASE': 'on'}, 'sha256:new')]

    clock.on_sleep.append(converge_then_l1_on)
    with pytest.raises(SystemExit, match='FREEZE KEPT.*L1 was turned on'):
        run('freeze')
    assert store.data['frozen'] is True and receipts.entries()[-1]['stage'] == 'blocked'
