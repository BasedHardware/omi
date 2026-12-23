"""Transactional queue unlinking and read-your-writes view for a multi-unit pull."""

from config.batch_pipeline import scheduler_control_key
from database.batch_pipeline_store import Transaction
from database.batch_privacy_write_authority import job_privacy_conversation_ids
from utils.batch_pipeline.control import field, read_control


def unlink_ready_in_transaction(tx: Transaction, job: dict) -> bool:
    """Take a ready ``job`` out of its owner's GPU FIFO; False (nothing written) if it is not linked.

    A head leaves as a lease takes it in ``_pull_shard`` (the next unit becomes the head; an emptied
    queue leaves its shard's ring), without DRR service: nothing ran on a GPU. A unit further back is
    spliced out after its one ready predecessor, as ``_prefer_merge_head`` splices a promoted head.
    For a caller that moves the unit to another stage in the same transaction (vendor overflow).
    """
    priority = int(job['priority'])
    queue_key = f"{priority}_{job['owner_key']}"
    queue = tx.get('queues', queue_key)
    if not queue or not queue.get('head'):
        return False
    if queue['head'] != job['segment_id']:
        previous = tx.ready_predecessor(job['owner_key'], priority, job['segment_id'])
        if not previous or previous.get('state') != 'ready' or previous.get('next') != job['segment_id']:
            return False
        previous['next'] = job.get('next', '')
        tx.put('jobs', previous['segment_id'], previous)
        if queue.get('tail') == job['segment_id']:
            queue['tail'] = previous['segment_id']
        tx.put('queues', queue_key, queue)
        return True
    control_key = scheduler_control_key(job['owner_key'])
    control = read_control(tx, control_key)
    ring = control['rings'][str(priority)]
    queue['head'] = job.get('next', '')
    if not queue['head']:
        queue.update(tail='', deficit=0.0, continuing=False)
        while queue_key in ring:
            ring.remove(queue_key)
        control[field(priority, 'active')] = bool(ring)
        tx.put('control', control_key, control)
    tx.put('queues', queue_key, queue)
    return True


def probe_queue_head(tx, job: dict) -> None:
    """The pre-policy privacy and journal fences shared by pulls and their read-only shadow."""
    tx.probe_write_privacy(
        job['owner_id'],
        job_privacy_conversation_ids(job),
        job.get('privacy_generation'),
    )
    tx.check_journal(job['owner_id'], job.get('journal_generation'))


class PullTransaction:
    """A pull transaction whose index queries see the jobs it already wrote.

    Firestore and Postgres transactions buffer writes until commit, and their
    index queries read the snapshot. Once one transaction leases or splices
    several units, a later query must not return those units as still ready.
    """

    def __init__(self, tx: Transaction):
        self._tx, self._jobs, self._written = tx, set(), set()

    def __getattr__(self, name):
        return getattr(self._tx, name)  # Store-specific helpers pass through unchanged.

    def get(self, table: str, key: str) -> dict:
        return self._tx.get(table, key)

    def check_journal(self, uid: str, generation: int | None) -> None:
        """Probe a journal job's generation before staging it; stores without the flush fence skip it."""
        check = getattr(self._tx, '_check_journal_generation', None)
        if generation is not None and check is not None:
            check(uid, generation)

    def get_existing(self, table: str, key: str) -> dict | None:
        return self._tx.get_existing(table, key)

    def put(self, table: str, key: str, value: dict) -> None:
        if table == 'jobs':
            self._jobs.add(key)
        self._written.add((table, key))
        self._tx.put(table, key, value)

    def buffered_writes(self) -> int:
        return len(self._written)

    def patch(self, table: str, key: str, fields: dict) -> None:
        self._tx.patch(table, key, fields)

    def _own(self, job: dict | None) -> dict | None:
        return self._tx.get('jobs', job['segment_id']) if job and job['segment_id'] in self._jobs else job

    def first_pending(self, owner_key: str) -> dict | None:
        return self._own(self._tx.first_pending(owner_key))

    def pending_page(self, owner_key: str, limit: int, *, after=None) -> list[dict]:
        return [
            own for job in self._tx.pending_page(owner_key, limit, after=after) if (own := self._own(job)) is not None
        ]

    def first_ready_pending(self, owner_key: str) -> dict | None:
        return self._own(self._tx.first_ready_pending(owner_key))

    def fresh_first_pending(self, owner_key: str, *, after=None) -> dict | None:
        return self._own(self._tx.fresh_first_pending(owner_key, after=after))

    def fresh_first_ready_pending(self, owner_key: str) -> dict | None:
        return self._own(self._tx.fresh_first_ready_pending(owner_key))

    def ready_predecessor(self, owner_key: str, priority: int, segment_id: str) -> dict | None:
        return self._own(self._tx.ready_predecessor(owner_key, priority, segment_id))

    def protected_ready(self, owner_key: str, priority: int, now: float, *, after=None) -> list[dict]:
        rows = []
        for job in self._tx.protected_ready(owner_key, priority, now, after=after):
            current = self._own(job)
            if current is not None:
                rows.append(current)
        return rows

    def service_frontier(self, priority: int) -> float:
        return self._tx.service_frontier(priority)

    def check_privacy(self, uid: str, conversation_ids=(), expected_generation: int | None = None) -> int:
        return self._tx.check_privacy(uid, conversation_ids, expected_generation)

    def probe_write_privacy(self, uid: str, conversation_ids=(), expected_generation: int | None = None) -> int:
        probe = getattr(self._tx, '_probe_write_privacy', self._tx.check_privacy)
        return probe(uid, conversation_ids, expected_generation)
