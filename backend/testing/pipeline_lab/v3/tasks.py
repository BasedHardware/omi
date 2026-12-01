"""Loopback Cloud Tasks: named tasks are recorded on the virtual clock and run in process.

Production's v3 work is driven by named Cloud Tasks (``utils.cloud_tasks.enqueue_named_task``
from ``utils/conversations/v3/triggers.enqueue``): one coalesced task per owner-minute that
calls ``POST /v1/conversations-v3/reconcile``. The lab replaces the enqueue function wherever
it is bound with :meth:`LoopbackTasks.enqueue` (same signature), which

- keeps Cloud Tasks' named-task dedupe: a second create of a name already used answers like
  ``AlreadyExists`` (logged as ``duplicate``; production logs and skips it the same way);
- keeps ``schedule_at`` (epoch seconds) so the driver runs each task at its virtual time;
- never touches the network.

Every enqueue and every run is a row in ``runs/<id>/v3_tasks.jsonl``.

**Queue model** (optional, :class:`QueueModel` per queue; without one a queue behaves as it always did:
no limit, a task takes no time, a failed task is not delivered again):

- ``slots``: how many tasks the queue runs at once (``max_concurrent_dispatches``). A task starts when it is
  due and a slot is free, earliest due first; the driver reports how long each task held its slot
  (:meth:`LoopbackTasks.done`), so a backlog can be scripted.
- retries: a task whose handler failed or answered "retry" is delivered again after the queue's backoff
  (``min_backoff`` doubling up to ``max_backoff``) until ``max_attempts`` deliveries.
- ``missing``: the queue does not exist; creating a task in it raises ``NotFound``, as Cloud Tasks does.
- filler (:meth:`LoopbackTasks.fill`): synthetic tasks that only hold a slot for a while, standing in for
  other accounts' work in the same queue.

A task's own writes land at the instant it starts: the lab clock does not move inside one event. Its cost is
charged to its slot only, so what the model reproduces is waiting for a slot, not a slow task's partial state.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime, timezone
import heapq
import itertools
import threading
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

RECONCILE_PATH = '/v1/conversations-v3/reconcile'
MEMORY_PATH = '/v1/conversations-v3/memory'
FILLER = 'filler'


@dataclass(frozen=True)
class QueueModel:
    """One queue's limits. ``slots`` None = no limit; ``retries`` False = a failed task is dropped.

    ``lose`` stands in for a task that disappears without doing its work (it used every delivery on
    answers nobody scripted, or the queue was purged): the create succeeds and the name stays taken, as
    Cloud Tasks keeps it, but the task never runs.
    """

    slots: Optional[int] = None
    retries: bool = True
    min_backoff: float = 30.0
    max_backoff: float = 300.0
    max_attempts: int = 10
    missing: bool = False
    lose: int = 0  # the first ``lose`` tasks created here are accepted and never delivered

    def backoff(self, attempt: int) -> float:
        """Seconds before delivery ``attempt + 1`` (``attempt`` counts from 0)."""
        return min(self.max_backoff, self.min_backoff * (2 ** max(0, attempt)))


@dataclass(order=True)
class Task:
    due: float
    seq: int
    name: str = field(compare=False)
    queue: str = field(compare=False)
    url: str = field(compare=False)
    payload: dict[str, Any] = field(compare=False, default_factory=dict)
    enqueued_at: float = field(compare=False, default=0.0)
    attempt: int = field(compare=False, default=0)  # deliveries before this one
    started_at: float = field(compare=False, default=0.0)  # set when the driver takes it

    @property
    def path(self) -> str:
        return urlsplit(self.url).path

    @property
    def filler(self) -> Optional[float]:
        """Seconds a filler task holds its slot; None for a product task."""
        value = self.payload.get(FILLER)
        return float(value) if value is not None else None

    def as_row(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'queue': self.queue,
            'path': self.path,
            'due': _iso(self.due),
            'enqueued_at': _iso(self.enqueued_at),
        }


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _queue_missing(queue: str) -> Exception:
    from google.api_core.exceptions import NotFound

    return NotFound(f'Queue does not exist: {queue}')


class LoopbackTasks:
    def __init__(
        self,
        now: Callable[[], datetime],
        *,
        log: Optional[Callable[[dict[str, Any]], None]] = None,
        queues: Optional[Mapping[str, QueueModel]] = None,
        default: Optional[QueueModel] = None,
    ):
        self._now = now
        self._log = log
        self._lock = threading.Lock()
        self._heaps: dict[str, list[Task]] = {}
        self._names: set[tuple[str, str]] = set()
        self._seq = itertools.count()
        self._models = dict(queues or {})
        self._default = default  # the model of a queue not named in ``queues`` (None: the unmodelled queue)
        self._busy: dict[str, list[float]] = {}  # queue -> instants its taken slots free up
        self._stats: dict[str, dict[str, int]] = {}
        self._lost: dict[str, int] = {}  # queue -> tasks already lost to ``QueueModel.lose``
        self.created = 0
        self.duplicates = 0

    # ---- the queue model ------------------------------------------------------------------------

    def model(self, queue: str) -> Optional[QueueModel]:
        return self._models.get(queue, self._default)

    def _count(self, queue: str, key: str, by: int = 1) -> None:
        row = self._stats.setdefault(queue, {})
        row[key] = row.get(key, 0) + by

    def stats(self) -> dict[str, dict[str, int]]:
        """Per queue: tasks ``created``, ``duplicates`` refused, creates ``refused`` (queue missing), product
        tasks ``ran`` to a normal answer, ``retries`` (deliveries after a failed one), tasks ``dropped`` after
        their last delivery failed, tasks ``lost`` (created, never delivered) and ``filler`` tasks run."""
        with self._lock:
            return {queue: dict(sorted(row.items())) for queue, row in sorted(self._stats.items())}

    def _ready_at(self, queue: str) -> Optional[float]:
        """When this queue's earliest task can start: its due instant, or when a slot frees after it."""
        heap = self._heaps.get(queue)
        if not heap:
            return None
        due = heap[0].due
        model = self.model(queue)
        if model is None or model.slots is None:
            return due
        taken = sorted(free for free in self._busy.get(queue, ()) if free > due)
        if len(taken) < model.slots:
            return due
        return taken[len(taken) - model.slots]

    def fill(self, queue: str, at: float, count: int, seconds: float) -> None:
        """``count`` filler tasks due at ``at`` (epoch), each holding a slot of ``queue`` for ``seconds``."""
        with self._lock:
            for index in range(count):
                task = Task(float(at), next(self._seq), f'{FILLER}-{index}', queue, '', {FILLER: float(seconds)}, at)
                heapq.heappush(self._heaps.setdefault(queue, []), task)

    # ---- Cloud Tasks ----------------------------------------------------------------------------

    def enqueue(
        self,
        queue: str,
        url: str,
        task_id: str,
        payload: dict[str, Any],
        *,
        audience: Optional[str] = None,
        invoker_sa: Optional[str] = None,
        schedule_at: Optional[int] = None,
    ) -> bool:
        """Drop-in for ``utils.cloud_tasks.enqueue_named_task``: True when this call created the task, False
        when the name was refused as a duplicate; raises ``NotFound`` for a queue modelled as missing."""
        now = self._now().timestamp()
        due = float(schedule_at) if schedule_at is not None else now
        model = self.model(queue)
        with self._lock:
            if model is not None and model.missing:
                self._count(queue, 'refused')
                outcome = 'refused'
            elif (queue, task_id) in self._names:
                self.duplicates += 1
                self._count(queue, 'duplicates')
                outcome = 'duplicate'
            else:
                self._names.add((queue, task_id))
                self.created += 1
                self._count(queue, 'created')
                outcome = 'created'
                if model is not None and self._lost.get(queue, 0) < model.lose:
                    self._lost[queue] = self._lost.get(queue, 0) + 1
                    self._count(queue, 'lost')
                    outcome = 'lost'
                else:
                    task = Task(due, next(self._seq), task_id, queue, url, dict(payload or {}), now)
                    heapq.heappush(self._heaps.setdefault(queue, []), task)
        if self._log is not None:
            row = {'event': 'enqueue', 'outcome': outcome, 'name': task_id, 'queue': queue, 'path': urlsplit(url).path}
            row.update({'due': _iso(due), 'enqueued_at': _iso(now)})
            self._log(row)
        if outcome == 'refused':
            raise _queue_missing(queue)
        return outcome in ('created', 'lost')

    def next_due(self) -> Optional[float]:
        """The earliest instant a task can start (due, and a slot of its queue free)."""
        with self._lock:
            ready = [at for at in map(self._ready_at, self._heaps) if at is not None]
            return min(ready) if ready else None

    def pop_due(self, now: float) -> Optional[Task]:
        with self._lock:
            best: Optional[tuple[float, float, int, str]] = None
            for queue, heap in self._heaps.items():
                at = self._ready_at(queue)
                if at is not None and at <= now:
                    key = (at, heap[0].due, heap[0].seq, queue)
                    if best is None or key < best:
                        best = key
            if best is None:
                return None
            queue = best[3]
            task = heapq.heappop(self._heaps[queue])
            task.started_at = now
            # Slots freed by now are no longer taken; the one this task takes is recorded by done().
            self._busy[queue] = [free for free in self._busy.get(queue, ()) if free > now]
            return task

    def done(self, task: Task, *, held: float = 0.0, retry: bool = False) -> str:
        """The driver's report for a task it took with :meth:`pop_due`: it held its slot for ``held`` seconds,
        and ``retry`` when its handler failed or asked to be delivered again. Returns ``ran``, ``filler``,
        ``retry`` (delivered again after the queue's backoff) or ``dropped`` (failed, no delivery left)."""
        model = self.model(task.queue)
        free_at = task.started_at + max(0.0, float(held))
        with self._lock:
            if model is not None and model.slots is not None:
                self._busy.setdefault(task.queue, []).append(free_at)
            if task.filler is not None:
                self._count(task.queue, 'filler')
                return 'filler'
            if not retry:
                self._count(task.queue, 'ran')
                return 'ran'
            if model is None or not model.retries or task.attempt + 1 >= model.max_attempts:
                self._count(task.queue, 'dropped')
                return 'dropped'
            again = Task(
                free_at + model.backoff(task.attempt),
                next(self._seq),
                task.name,
                task.queue,
                task.url,
                dict(task.payload),
                task.enqueued_at,
                task.attempt + 1,
            )
            heapq.heappush(self._heaps.setdefault(task.queue, []), again)
            self._count(task.queue, 'retries')
        if self._log is not None:
            self._log(
                {'event': 'retry', 'name': task.name, 'queue': task.queue, 'path': task.path, 'due': _iso(again.due)}
            )
        return 'retry'

    def pending(self) -> int:
        """Product tasks not yet run (filler does not count: it stands for other owners' work)."""
        with self._lock:
            return sum(1 for heap in self._heaps.values() for task in heap if task.filler is None)

    def install(self, stack: ExitStack) -> int:
        """Bind :meth:`enqueue` wherever the product bound ``enqueue_named_task``."""
        from testing.pipeline_lab.stack.patching import replace_everywhere
        from utils import cloud_tasks

        return replace_everywhere(stack, cloud_tasks.enqueue_named_task, self.enqueue)
