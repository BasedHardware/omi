"""Which pending speaker segments to embed first when the budget cannot embed them all.

Scheduling only: no I/O and no concurrency (embeds stay serial). Callers keep
their clip, cache-key, failure-stop and deadline semantics; this only reorders.
"""

import time
from typing import Any, Callable, Collection, Iterable, Iterator, List, Optional, Sequence, Tuple, TypeVar

T = TypeVar('T')


class EmbedPacer:
    """Observed seconds per serial embed call, used to predict budget exhaustion."""

    def __init__(self) -> None:
        self.calls = 0
        self.seconds = 0.0

    def observe(self, seconds: float) -> None:
        self.calls += 1
        self.seconds += max(0.0, seconds)

    def exhausts(self, remaining: int, time_left: float) -> bool:
        """True once the observed per-call time cannot cover ``remaining`` calls.

        Before any observation nothing is known, so chronological order stays.
        """
        if self.calls == 0 or remaining <= 1:
            return False
        return remaining * (self.seconds / self.calls) > time_left


def longest_first(items: Sequence[T], seconds: Callable[[T], float]) -> List[T]:
    """Speech seconds descending; the stable sort keeps the given order on ties."""
    return sorted(items, key=lambda item: -seconds(item))


def paced_clips(
    base: Iterable[Tuple[Any, bytes, Tuple[float, float]]],
    pending: Sequence[Any],
    base_ids: Collection[Optional[str]],
    fallback: Optional[Callable[[Any], Optional[Tuple[Any, bytes, Tuple[float, float]]]]],
    time_left: Callable[[], float],
    seconds: Callable[[Any], float],
) -> Iterator[Tuple[Any, bytes, Tuple[float, float]]]:
    """Yield ``base`` clips, then ``fallback`` clips for pending segments base did not yield.

    Order stays chronological while the observed per-call time covers what is
    left. Once it cannot, the rest go through the order-free ``fallback`` clip
    with the most speech first. Without a fallback (legacy reads) nothing changes.
    The consumer's embed call runs while this generator is suspended at ``yield``.
    """
    pacer = EmbedPacer()
    switched = False
    for item in base:
        began = time.monotonic()
        yield item
        pacer.observe(time.monotonic() - began)
        if fallback is not None and pacer.exhausts(len(pending) - len(base_ids), time_left()):
            switched = True
            break
    if fallback is None:
        return
    queue = [segment for segment in pending if segment.id not in base_ids]
    queue = longest_first(queue, seconds) if switched else queue
    while queue:
        segment = queue.pop(0)
        if time_left() < 0:
            return
        item = fallback(segment)
        if item is None:
            continue
        began = time.monotonic()
        yield item
        pacer.observe(time.monotonic() - began)
        if not switched and pacer.exhausts(len(queue), time_left()):
            switched, queue = True, longest_first(queue, seconds)
