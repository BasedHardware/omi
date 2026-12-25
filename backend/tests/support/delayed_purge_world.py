"""People with delayed erasure jobs, a clock, and the two ends of the queue: reconciler passes and task runs.

Real: every read, transaction and decision about the jobs, over an in-memory Firestore with queries. Stand-ins: Cloud
Tasks (a list) and the traversal, which takes one page a run and records whom it erased.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import count
from types import SimpleNamespace

import pytest

from database import _client, batch_go_privacy, batch_pipeline_conversation_purge, legal_holds
from database import conversation_batch_purge_jobs as jobs
from tests.unit import test_conversation_delete_gate_wait as fake
from utils.conversations import deletion_batch_purge

START = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)


class Ref(fake._Ref):
    def collection(self, name):
        return Query(self.client, f'{self.path}/{name}')


class Query:
    def __init__(self, client, path, filters=(), order=None, after=None, bound=None):
        self.client, self.path, self.filters = client, path, filters
        self.order, self.after, self.bound = order, after, bound

    def _with(self, **changes):
        return Query(**{**vars(self), **changes})

    def document(self, name):
        return Ref(self.client, f'{self.path}/{name}')

    def where(self, *, filter):
        return self._with(filters=(*self.filters, (filter.field_path, filter.op_string, filter.value)))

    def order_by(self, field):
        return self._with(order=field)

    def limit(self, count):
        return self._with(bound=count)

    def select(self, fields):
        return self

    def start_at(self, values):
        return self._with(after=(values[self.order], ''))

    def start_after(self, snapshot):
        return self._with(after=(snapshot.to_dict()[self.order], snapshot.id + '\0'))

    def count(self):
        return SimpleNamespace(get=lambda **_: [[SimpleNamespace(value=len(self._rows()))]])

    def _rows(self):
        kept = []
        for path, row in self.client.docs.items():
            parent, _, name = path.rpartition('/')
            if parent != self.path or (self.order and row.get(self.order) is None):
                continue
            if all(self._keeps(row.get(field), op, value) for field, op, value in self.filters):
                key = (row[self.order], name) if self.order else (name,)
                if self.after is None or key >= self.after:
                    kept.append((key, path))
        return [path for _, path in sorted(kept)][: self.bound]

    @staticmethod
    def _keeps(have, op, value):
        if op in ('in', '=='):
            return have in value if op == 'in' else have == value
        return have is not None and (have <= value if op == '<=' else have > value)

    def stream(self, **_):
        snapshots = [Ref(self.client, path).get() for path in self._rows()]
        self.client.reads[self.path] += len(snapshots)
        return iter(snapshots)


class Client(fake._Client):
    def __init__(self):
        super().__init__()
        self.reads = Counter()

    def collection(self, name):
        return Query(self, name)


class World:
    def __init__(self):
        self.client, self.now = Client(), START
        self.sent, self.erased, self.traversals = [], [], Counter()
        self.pages = {}  # Runs one traversal of this person takes; 1 unless named.
        self.on_page = lambda uid, page: None
        self.pending = set()  # Tasks still in the queue.
        self.read_seconds = [0.0]  # How long the reads of a pass take, one after the other.
        self.clock = 0.0

    def add(self, uid, cid, *, days, tombstone=True, **row):
        """A delete ``days`` ago whose first pass is done and whose delayed job is due."""
        started = self.now - timedelta(days=days)
        job = f'{uid}-{cid}'
        fields = jobs.arm_fields(uid, cid, started)
        fields.pop('due_at')
        self.client.docs[f'{jobs.COLLECTION}/{job}'] = {
            **fields,
            'post_window': True,
            'post_window_started_at': started,
            'post_window_due_at': started + timedelta(days=1),
            'progress': {'ns': 0},
            **row,
        }
        if tombstone:
            self.client.docs[f'users/{uid}/{jobs.TOMBSTONES}/{cid}'] = {'id': cid}
        return job

    def half_done(self, uid, cid, *, days, batch=(), **row):
        """A leader that an earlier server left behind with a saved cursor."""
        job = self.add(uid, cid, days=days)
        members = {key: {**jobs._arm(self.row(key)), 'conversation_id': key.split('-', 1)[1]} for key in batch}
        self.row(job).update(
            progress={'ns': 0, 'page': 1},
            progress_arm=jobs._arm(self.row(job)),
            owner_batch=members,
            last_outcome='checkpointed',
            **row,
        )
        return job

    def row(self, job):
        return self.client.docs.get(f'{jobs.COLLECTION}/{job}')

    def left(self, uid):
        prefix = f'{jobs.COLLECTION}/{uid}-'
        return sorted(path[len(prefix) :] for path in self.client.docs if path.startswith(prefix) and '/s' not in path)

    def hold(self, uid, active=True):
        self.client.docs[f'{legal_holds.LEGAL_HOLDS_COLLECTION}/{uid}'] = {
            'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            'issuer': 'admin',
            'active': active,
        }

    def timed(self, read, turn):
        def timed_read(**options):
            self.clock += self.read_seconds[next(turn) % len(self.read_seconds)]
            return read(**options)

        return timed_read

    def tick(self, minutes=1):
        """One reconciler pass; the tasks it sent."""
        self.now += timedelta(minutes=minutes)
        before = len(self.sent)
        self.counts = deletion_batch_purge.reconcile_conversation_batch_purges()
        return self.sent[before:]

    def work(self, ticks, minutes=1):
        """Reconciler passes whose tasks all run before the next one; the outcome of each run."""
        return [self.run(task) for _ in range(ticks) for task in self.tick(minutes)]

    def run(self, task):
        return jobs.run_job(*task, firestore_client=self.client, sleep=lambda _: None)

    def traverse(self, uid, members, progress, *, clock, post_window):
        position = dict(progress.position)
        page = position.get('page', 0)
        self.traversals[uid] += page == 0
        self.on_page(uid, page)
        legal_holds.assert_account_deletion_permitted(uid)  # As every real unit does before it erases.
        progress.checkpoint({'ns': 0, 'page': page + 1})
        if page + 1 < self.pages.get(uid, 1):
            raise batch_pipeline_conversation_purge.PurgeCheckpointed()
        self.erased += [(uid, cid) for cid in members]


@pytest.fixture
def delayed_world(monkeypatch):
    world = World()
    client = world.client
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)
    monkeypatch.setattr(jobs, '_in_transaction', lambda _client, body: body(fake._Transaction(client)))
    monkeypatch.setattr(jobs, '_drop_segment_records', lambda _client, job: None)
    monkeypatch.setattr(jobs, '_now', lambda: world.now)
    monkeypatch.setattr(jobs, 'due_jobs', world.timed(jobs.due_jobs, count()))
    monkeypatch.setattr(batch_pipeline_conversation_purge, 'purge_conversations', world.traverse)
    monkeypatch.setattr(batch_go_privacy, 'push_conversation_deletion', lambda uid, cid: True)
    queue = SimpleNamespace(
        is_conversation_batch_purge_dispatch_configured=lambda: True,
        conversation_batch_purge_consumer_ready=lambda: True,
        conversation_batch_purge_task_pending=lambda job, generation, **_: (job, generation) in world.pending,
        enqueue_conversation_batch_purge=lambda job, generation, **_: world.sent.append((job, generation)),
    )
    monkeypatch.setattr(deletion_batch_purge, '_clock', lambda: world.clock, raising=False)
    for name, stand_in in vars(queue).items():
        monkeypatch.setattr(deletion_batch_purge, name, stand_in)
    return world
