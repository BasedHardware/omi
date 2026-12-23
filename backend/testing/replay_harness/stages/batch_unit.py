"""One synthetic batch unit driven through the real queue, log and projector.

Every transition is a production call: ``intake.admit``, ``Scheduler.pull`` /
``fail`` / ``recover`` / ``complete``, ``OrderedMerge.commit_next``,
``finish_external_go_handback``, ``Projector.persist`` and
``ProjectionFollowups.run``. A case's event list only chooses their order and
the virtual time between them. The local leaves are the result payload, the
workerd seal response, and queue, playback and client delivery.

The Go engine pin and a competing ledger row are seeded state, not transitions:
their writers live in workerd or in an earlier upload.
"""

from contextlib import ExitStack
import json
import os
from unittest.mock import patch

from testing.replay_harness.report import record_exception
from testing.replay_harness.seed import seed_case

SEGMENT = 'synthetic-replay-unit'
CONTENT = 'a' * 64
JOB = 'synthetic-replay-job'
MAX_EVENTS = 64
# Every value that may reach a report is one of these static tokens.
JOB_STATES = frozenset(
    {'ready', 'leased', 'retry', 'result_ready', 'committed', 'quarantined', 'quarantine_parked', 'dead'}
)
ENVIRONMENT = {
    'BATCH_PIPELINE_ENABLED': 'true',
    'BATCH_PIPELINE_PERCENT': '100',
    'BATCH_PIPELINE_ASYNC_PROJECTION_ENABLED': 'true',
    'SYNC_BACKFILL_ROUTING_ENABLED': 'false',
    'SYNC_TASKS_QUEUE': 'replay-enrichment',
    'SYNC_TASKS_HANDLER_URL': 'https://replay.invalid/v2/sync-jobs/run',
    'SYNC_TASKS_INVOKER_SA': 'replay@example.invalid',
}


def token(value, allowed):
    return value if value in allowed else 'missing' if value is None else 'other'


def validated_events(seed, known, default):
    events = seed.get('events', default)
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_EVENTS or set(events) - set(known):
        raise ValueError('invalid replay events')
    return events


class BatchUnit:
    def __init__(self, case, environment):
        from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
        from utils.batch_pipeline.scheduler import Scheduler

        if case.manifest.tier != 'S':
            raise ValueError('batch unit replay is synthetic-only')
        self.case, self.environment = case, environment
        self.store = environment.store
        seed_case(case, environment)
        self.seeded = {table: self.keys(table) for table in ('jobs', 'results')}
        self.uid, self.cid = environment.replay_uid, environment.replay_cid
        row = environment.conversation_ref.get().to_dict()
        # Follow the recorded capture: this unit is fresh whatever the harness epoch is.
        self.now = row['finished_at'].timestamp()
        start = row['started_at'].timestamp()
        self.item = WorkItem(
            SEGMENT,
            self.uid,
            start,
            'gs://replay-staged/synthetic-audio#1',
            self.now - start,
            Priority.FRESH,
            conversation_id=self.cid,
            privacy_generation=0,
        )
        self.binding = ProjectionBinding(
            self.uid,
            JOB,
            CONTENT,
            (SEGMENT,),
            target_conversation_id=self.cid,
            data_protection_level='standard',
            record_origin=True,
            native_record=True,
        )
        self.queue = Scheduler(self.store)
        self.leases = []
        self.receipts = []  # What each event returned, as static tokens.
        self.wakes = 0

    @property
    def lease(self):
        if not self.leases:
            raise ValueError('event needs an issued lease')
        return self.leases[-1]

    def infrastructure(self, stack):
        from database import batch_pipeline_projection_claim as claims
        from utils.enrichment import outbox

        target = self.store.client.collection(outbox.COLLECTION).document(outbox.key(self.uid, self.cid))
        if target not in self.environment.replay_documents:
            self.environment.replay_documents.append(target)

        def wake(_value):
            self.wakes += 1

        stack.enter_context(patch.dict(os.environ, ENVIRONMENT))
        stack.enter_context(patch.object(claims, '_redis_client', lambda: self.environment.redis))
        stack.enter_context(patch.object(outbox, '_enqueue', wake))

    def job(self):
        return self.store.run(lambda tx: tx.get('jobs', SEGMENT))

    def entry(self):
        return self.store.run(lambda tx: tx.get('results', SEGMENT))

    def keys(self, table):
        return {row.id for row in self.store.client.collection(f'{self.store.namespace}_{table}').stream()}

    def rows(self, table):
        """Rows this unit's events made. The case may have seeded others before them."""
        return len(self.keys(table) - self.seeded[table])

    async def call(self, function, *args, **kwargs):
        from utils.executors import db_executor, run_blocking

        return await run_blocking(db_executor, function, *args, **kwargs)

    # Worker events.

    async def admit(self):
        from database.batch_pipeline_intake import admit

        receipt = await self.call(
            admit, self.store, [self.item], self.binding, self.now, namespace=self.store.namespace
        )
        return token(receipt.get('outcome'), {'batch', 'busy', 'completed'})

    async def pull(self):
        found = [x for x in await self.call(self.queue.pull, self.now) if x.item.segment_id == SEGMENT]
        self.leases.extend(found)
        return 'leased' if found else 'empty'

    async def expire(self):
        """The worker disappears: its lease lapses and maintenance recovers the row."""
        from utils.batch_pipeline.scheduler import LEASE_SECONDS

        self.now += LEASE_SECONDS + 1
        return 'recovered' if await self.call(self.queue.recover, self.now) else 'unchanged'

    async def retry(self):
        """Reach the persisted retry time, then let maintenance requeue the row."""
        self.now = max(self.now, float(self.job().get('available_at') or 0)) + 1
        return 'requeued' if await self.call(self.queue.recover, self.now) else 'unchanged'

    async def fail(self):
        failed = await self.call(self.queue.fail, SEGMENT, self.lease.token, self.now, quarantine=True)
        return 'quarantined' if failed else 'fenced'

    async def _complete(self, lease):
        from utils.batch_pipeline.contracts import WorkResult

        result = WorkResult(SEGMENT, 'gs://replay-staged/synthetic-result#1')
        accepted = await self.call(self.queue.complete, result, lease.token, self.now)
        return 'accepted' if accepted else 'fenced'

    async def complete(self):
        self.now += 1
        return await self._complete(self.lease)

    async def complete_first(self):
        """The first worker answers late, after another worker took the unit."""
        self.now += 1
        if len(self.leases) < 2:
            raise ValueError('a late answer needs a replaced lease')
        return await self._complete(self.leases[0])

    async def commit(self):
        from utils.batch_pipeline.merge import OrderedMerge

        self.now += 1
        entry = await self.call(OrderedMerge(self.store).commit_next, self.uid, self.now)
        return 'committed' if entry is not None else 'waiting'

    async def seed_handback(self):
        """Seed the state an external Go owner is in once its epoch is parked."""
        from database.batch_engine_pin import EXTERNAL_PIN, owner_reference

        pin = {'batch_engine': 'to_python', 'batch_engine_epoch': 1, EXTERNAL_PIN: True}
        await self.call(owner_reference(self.store, self.uid).set, pin, merge=True)
        return 'seeded'

    async def seed_competing_receipt(self):
        """An earlier Python upload already owns the content Go also accepted."""
        from database.sync_content_documents import sync_content_document

        target = sync_content_document(self.store.client, self.uid, CONTENT)
        await self.call(target.set, {'engine': 'python', 'job_id': 'synthetic-python-job', 'status': 'queued'})
        return 'seeded'

    async def handback(self):
        """One upload retry's handback turn. The sealed page is the only fake."""
        from database.batch_engine_pin import finish_external_go_handback
        from utils.batch_pipeline import go_session

        page = [(CONTENT, 'synthetic-go-handle', False)]
        with patch.object(go_session, 'sealed_receipts', lambda _uid, _epoch, after: [] if after else page):
            pin = await self.call(finish_external_go_handback, self.store, self.uid, 1)
        return token(pin.engine, {'python', 'to_python'})

    # Projection events.

    def projector(self):
        from utils.batch_pipeline.projection import Projector

        path = self.case.directory / 'cassettes' / 'batch_result.json'
        if self.case.directory not in path.resolve().parents:
            raise ValueError('result cassette escapes case directory')
        payload = json.loads(path.read_text())
        return Projector(
            self.store,
            lambda *_: payload,
            publish=lambda *_: None,
            playback=lambda *_: None,
            clock=lambda: self.now,
        )

    async def persist(self):
        self.now += 1
        await self.call(self.projector().persist, SEGMENT)
        return 'returned'

    async def followup(self):
        from utils.batch_pipeline.projection_followup import ProjectionFollowups

        await ProjectionFollowups(self.projector()).run(SEGMENT)
        return 'returned'

    async def run(self, stage, events):
        """Run events in order. Returns the first product exception, sanitized."""
        with ExitStack() as stack:
            self.infrastructure(stack)
            for event in events:
                try:
                    outcome = await getattr(self, event)()
                except Exception as error:
                    self.receipts.append([event, 'raised'])
                    return record_exception(error, stage)
                self.receipts.append([event, outcome])
        return None


def batch_unit(case, environment):
    unit = getattr(environment, 'batch_unit', None)
    if unit is None:
        unit = environment.batch_unit = BatchUnit(case, environment)
    return unit
