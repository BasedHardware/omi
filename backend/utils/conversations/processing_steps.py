"""Run the same conversation stages inline or with async provider waits."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import partial, wraps
from typing import Any, Callable, Coroutine, Generator, ParamSpec, TypeVar

P = ParamSpec('P')
T = TypeVar('T')


@dataclass(frozen=True)
class AsyncStep:
    invoke: Callable[[], Coroutine[Any, Any, Any]]
    run_sync: Callable[[], Any] | None = None


# A bare yield marks the boundary between two blocking stages. The async
# runner returns the worker to its pool at every boundary.
Steps = Generator[AsyncStep | None, Any, T]


def run_inline(steps: Steps[T]) -> T:
    advance: Callable[[], AsyncStep | None] = steps.__next__
    while True:
        try:
            step = advance()
        except StopIteration as done:
            return done.value
        if step is None:
            advance: Callable[[], AsyncStep | None] = steps.__next__
            continue
        try:
            value = step.run_sync() if step.run_sync is not None else asyncio.run(step.invoke())
        except BaseException as error:
            advance = partial(steps.throw, error)
        else:
            advance = partial(steps.send, value)


def inline_steps(function: Callable[P, Steps[T]]) -> Callable[P, T]:
    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        return run_inline(function(*args, **kwargs))

    return wrapped


def blocking_step(function: Callable[P, T]) -> Callable[P, Steps[T]]:
    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> Steps[T]:
        yield
        return function(*args, **kwargs)

    return wrapped
