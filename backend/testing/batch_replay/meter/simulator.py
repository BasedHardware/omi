"""Document operation accounting for the offline Python replay's stores."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from functools import wraps
from unittest.mock import patch

from testing.pipeline_sim.store import SimStore, SimTransaction
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument


class SimulatorMeter:
    def __init__(self):
        self.stage = 'admission'
        self.counts = defaultdict(Counter)

    def add(self, operation, caller, count=1):
        if (
            caller
            in {
                'account_deletions',
                'users',
                'users/deleted_conversations',
                'batch_pipeline_privacy',
                'batch_pipeline_privacy_global',
            }
            and self.stage != 'harness'
        ):
            caller = f'authority/{caller}'
        self.counts[self.stage][operation, caller] += count

    @contextmanager
    def at(self, stage):
        previous, self.stage = self.stage, stage
        try:
            yield
        finally:
            self.stage = previous

    @contextmanager
    def watch_documents(self, client):
        # SDK BatchGet in this fixture delegates to Document.get once per ref.
        original = StrictFirestoreDocument.get

        def read(ref, *args, **kwargs):
            result = original(ref, *args, **kwargs)
            if ref._database is client:
                self.add('reads', '/'.join(ref.path[::2]))
            return result

        with patch.object(StrictFirestoreDocument, 'get', read):
            yield

    def report(self, records):
        stages = {}
        for stage, counts in sorted(self.counts.items()):
            by_caller = {}
            for (operation, caller), count in sorted(counts.items()):
                by_caller.setdefault(caller, {})[operation] = count
            stages[stage] = {
                **{
                    op: sum(n for (kind, _), n in counts.items() if kind == op) for op in ('reads', 'writes', 'queries')
                },
                'callers': by_caller,
            }
        return {
            'kind': 'counting_simulator',
            'committed_units': sum(
                row['key']['boundary'] == 'merge_commit' and row['disposition'] == 'committed' for row in records
            ),
            'stages': stages,
        }


def in_stage(stage):
    def decorate(function):
        @wraps(function)
        def run(replay, *args, **kwargs):
            with replay.cost.at(stage):
                return function(replay, *args, **kwargs)

        return run

    return decorate


def query(method, count):
    """Meter returned rows, with empty requests reported separately like Go."""

    @wraps(method)
    def run(store, *args, **kwargs):
        result = method(store, *args, **kwargs)
        caller = method.__name__.lstrip('_')
        store.meter.add('queries', caller)
        store.meter.add('reads', caller, count(result))
        return result

    return run


def one_row(result):
    return int(result is not None)


class MeteredTransaction(SimTransaction):
    def __init__(self, store):
        super().__init__(store)
        self.reads = set()
        self.meter = store.meter

    def get(self, table, key):
        address = (table, key)
        if address not in self.reads:
            self.reads.add(address)
            self.meter.add('reads', f'get/{table}')
        return super().get(table, key)

    def get_existing(self, table, key):
        # The real FirestoreTransaction.get_existing calls get on misses too.
        self.get(table, key)
        return super().get_existing(table, key)

    _fresh_first = query(SimTransaction._fresh_first, one_row)
    protected_ready = query(SimTransaction.protected_ready, len)


class MeteredStore(SimStore):
    def __init__(self, customer, *, namespace, meter):
        super().__init__(customer, namespace=namespace)
        self.meter = meter

    def run(self, body):
        self.transactions += 1
        tx = MeteredTransaction(self)
        result = body(tx)
        tx.flush()
        for table, _ in (*tx.writes, *tx.patches):
            self.meter.add('writes', f'write/{table}')
        return result

    allowance_page = query(SimStore.allowance_page, len)
    control_candidates = query(SimStore.control_candidates, len)
    due = query(SimStore.due, len)
    first_pending = query(SimStore.first_pending, one_row)
    fresh_pending = query(SimStore.fresh_pending, len)
    longest_ready_pending = query(SimStore.longest_ready_pending, one_row)
    packing_candidates = query(SimStore.packing_candidates, len)
    pending_page = query(SimStore.pending_page, len)
    protected_retries = query(SimStore.protected_retries, len)
    ready_pending = query(SimStore.ready_pending, len)
    ready_predecessor = query(SimStore.ready_predecessor, one_row)

    def service_frontier(self, priority):
        result = super().service_frontier(priority)
        self.meter.add('queries', 'service_frontier')
        if any(f'p{priority}_service' in self.rows['control', key] for key in self._controls):
            self.meter.add('reads', 'service_frontier')
        return result

    def acquire_pull_claim(self, *args, **kwargs):
        self.meter.add('reads', 'acquire_pull_claim')
        claimed = super().acquire_pull_claim(*args, **kwargs)
        if claimed:
            self.meter.add('writes', 'acquire_pull_claim')
        return claimed

    def get(self, table, key):
        self.meter.add('reads', f'get/{table}')
        return super().get(table, key)
