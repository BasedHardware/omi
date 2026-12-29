"""Run one read per batch unit on a shared pool, with the calling thread always taking part."""

from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from typing import Any

from utils.executors import MonitoredThreadPoolExecutor, submit_with_context


def fan_out(
    executor: MonitoredThreadPoolExecutor,
    read: Callable[[Any], Any],
    items: Sequence[Any],
    *,
    stop: Callable[[Future[Any]], bool],
) -> list[Future[Any]]:
    """One settled future per item, in item order; ``stop(future)`` leaves the items not yet taken cancelled.

    A busy pool costs the help, never the progress: the caller reads too, so the slowest case is the serial loop.
    Items are taken in order, so a cancelled item always follows the one that stopped the reads.
    """
    futures: list[Future[Any]] = [Future() for _ in items]
    waiting = deque(zip(futures, items))

    def work() -> None:
        while True:
            try:
                future, item = waiting.popleft()
            except IndexError:
                return
            try:
                future.set_result(read(item))
            except Exception as error:
                future.set_exception(error)
            if stop(future):
                waiting.clear()

    helpers: list[Future[None]] = []
    try:
        for _ in range(min(executor._max_workers, len(items) - 1)):
            helpers.append(submit_with_context(executor, work))
    except RuntimeError:
        pass  # Saturated or shutting down: this thread reads with the helpers it already has.
    work()
    for helper in helpers:
        if not helper.cancel():
            helper.result()
    for future in futures:
        future.cancel()  # Settled futures ignore this.
    return futures
