"""Carry a store call out, then lose its reply.

``lose_reply(client, 'execute_command', error=redis.TimeoutError())`` lets the next Redis command
reach the server and raises instead of answering. The same patch fits a Firestore commit
(``client._firestore_api, 'commit'``) and a Postgres one (``connection, 'commit'``): name the
lowest method that sends the request, so the library's own retries run as they do in production.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import inspect
from typing import Any
from unittest.mock import patch


@contextmanager
def lose_reply(
    target: Any,
    method: str,
    *,
    error: BaseException | None,
    times: int = 1,
    when: Callable[..., bool] = lambda *args, **kwargs: True,
) -> Iterator[list[tuple[Any, ...]]]:
    """Lose the replies of the first ``times`` matching calls. Yields their arguments.

    With ``error=None`` the same request is sent again and that answer is returned or raised, as a
    client does that resends an unanswered request by itself (a Firestore commit after UNAVAILABLE).
    """
    real = getattr(target, method)
    lost: list[tuple[Any, ...]] = []

    def losing(args: tuple[Any, ...], kwargs: dict[str, Any]) -> bool:
        if len(lost) >= times or not when(*args, **kwargs):
            return False
        lost.append(args)
        return True

    def call(*args: Any, **kwargs: Any) -> Any:
        result = real(*args, **kwargs)
        if losing(args, kwargs):
            if error is not None:
                raise error
            return real(*args, **kwargs)
        return result

    async def call_async(*args: Any, **kwargs: Any) -> Any:
        result = await real(*args, **kwargs)
        if losing(args, kwargs):
            if error is not None:
                raise error
            return await real(*args, **kwargs)
        return result

    with patch.object(target, method, call_async if inspect.iscoroutinefunction(real) else call):
        yield lost
