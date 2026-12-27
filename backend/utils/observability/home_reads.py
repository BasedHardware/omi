"""Request-local timing for the two synchronous Home workers. No paths or payloads."""

from contextvars import ContextVar
from time import perf_counter_ns
from typing import Any, Callable, Iterable, Iterator, TypeVar

_T = TypeVar("_T")

_active: ContextVar[tuple['HomeReads', str] | None] = ContextVar('home_reads', default=None)
_MS = 1_000_000


class _Read:
    """Accumulate time inside the SDK only. A cursor may pause while markers are checked."""

    def __init__(self, kind: str):
        self.kind = kind
        self.state: tuple[int, int | None, int | None] = (0, None, None)

    def call(self, fn: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
        elapsed, first, _ = self.state
        start = perf_counter_ns()
        self.state = elapsed, first, start
        try:
            return fn(*args, **kwargs)
        finally:
            elapsed += perf_counter_ns() - start
            self.state = elapsed, elapsed if first is None else first, None

    def snapshot(self) -> tuple[int, int, bool]:
        elapsed, first, start = self.state
        if start is not None:
            elapsed += perf_counter_ns() - start
        return elapsed, first if first is not None else elapsed, start is not None


class HomeReads:
    def __init__(self, budget: Any):
        self.budget = budget
        self.reads: list[_Read] = []
        self.queues: dict[str, tuple[int, int | None]] = {}
        self.retries = 0

    def worker(self, fn: Callable[[], _T], phase: str) -> Callable[[], _T]:
        queued = perf_counter_ns()
        self.queues[phase] = queued, None

        def run() -> _T:
            self.queues[phase] = queued, perf_counter_ns()
            token = _active.set((self, phase))
            try:
                return fn()
            finally:
                _active.reset(token)

        return run

    def stop_waiting(self, phase: str) -> None:
        # A deadline may cancel a queued worker before it can record a start.
        queued, entered = self.queues[phase]
        if entered is None:
            self.queues[phase] = queued, perf_counter_ns()

    def fields(self) -> str:
        def wait_ms(phase: str) -> int:
            start, end = self.queues.get(phase, (0, 0))
            return ((perf_counter_ns() if end is None else end) - start) // _MS

        samples: list[str] = []
        longest = 0
        reads = self.reads.copy()
        for read in reads:
            duration, first, active = read.snapshot()
            longest = max(longest, duration)
            if len(samples) < 128:
                samples.append(f'{read.kind}:{duration // _MS}:{first // _MS}:{int(active)}')
        return (
            f'read_queue_ms={wait_ms("read")} finish_queue_ms={wait_ms("finish")} '
            f'read_count={len(reads)} longest_ms={longest // _MS} marker_retries={self.retries} '
            f'omitted={len(reads) - len(samples)} reads={",".join(samples) or "-"}'
        )


def observe(kind: str) -> _Read | None:
    active = _active.get()
    if active is None:
        return None
    trace, phase = active
    if phase == 'finish':
        kind = 'finish_' + kind
    elif trace.budget.visibility_pending:
        kind = 'marker_' + kind
    read = _Read(kind)
    trace.reads.append(read)
    return read


def marker_retry() -> None:
    active = _active.get()
    if active is not None:
        active[0].retries += 1


def timed_batch(snapshots: Iterable[Any]) -> Iterable[Any]:
    read = observe('batch')
    if read is None:
        return snapshots
    return _Batch(iter(snapshots), read)


class _Batch:
    def __init__(self, iterator: Iterator[Any], read: _Read):
        self.iterator = iterator
        self.read = read

    def __iter__(self) -> "_Batch":
        return self

    def __next__(self) -> Any:
        return self.read.call(next, self.iterator)
