"""Observable invariants for bounded work. Each suite drives its own real operation."""

import pytest

from utils.other.list_budget import ListReadBudget


def assert_retries(work, delays, expected):
    """A retry repeats the same work, waits once per extra attempt and stops at success or the cap."""
    assert delays == expected
    assert work and work[0] and work == [work[0]] * (1 + len(expected))


def assert_resume(ordered, first, second):
    """Only first visits count. After an interrupted prefix, resume at the first unvisited row."""
    assert 1 < len(first) < len(ordered)
    assert first == ordered[: len(first)]
    assert second[: len(ordered) - len(first)] == ordered[len(first) :]


deadline_cases = pytest.mark.parametrize(
    'admission, queued, scan, remaining',
    [(5, 0, 15, 4), (3, 4, 13, 4), (5, 3, 16, 0)],
    ids=['admission', 'queued', 'scan-exhausted'],
)


class RequestClock:
    """Charge the worker's queue delay before any read under the middleware's request stamp."""

    def __init__(self, monkeypatch, executor, queued):
        self.now = 100.0
        self.dispatches = []
        factory = ListReadBudget.for_request
        submit = executor.submit

        def enqueue(fn, *args, **kwargs):
            self.dispatches.append(self.now)
            self.now += queued
            return submit(fn, *args, **kwargs)

        monkeypatch.setenv('HTTP_GET_TIMEOUT', '30')
        monkeypatch.delenv('OMI_LIST_READ_BUDGET_SECONDS', raising=False)
        monkeypatch.setattr(executor, 'submit', enqueue)
        monkeypatch.setattr(
            ListReadBudget, 'for_request', lambda request, **kw: factory(request, **dict(kw, clock=self.monotonic))
        )

    def monotonic(self):
        return self.now
