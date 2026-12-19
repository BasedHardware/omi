"""Bound the DB wait before a request starts work that cannot be abandoned."""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager
import logging
import os
import re
import sys
import threading
import time
from typing import AsyncIterator

from utils.executors import db_executor

logger = logging.getLogger(__name__)
DB_PREFLIGHT_SECONDS = 10.0
_next_sample = 0.0


class DbPreflightExpired(Exception):
    """The request can retry without replaying a tool or a paid operation."""


def _sample_workers() -> None:
    # The pool health gauge cannot distinguish a stuck socket from a lock or
    # an SDK wait. Sample at most once a minute per process, only on expiry.
    global _next_sample
    now = time.monotonic()
    if now < _next_sample:
        return
    _next_sample = now + 60
    try:
        workers = {
            thread.ident: thread.name
            for thread in threading.enumerate()
            if thread.name.startswith('db_') or re.fullmatch(r'mcp_auth_\d+', thread.name)
        }
        paths: Counter[str] = Counter()
        auth_stacks: dict[str, str] = {}
        for ident, frame in sys._current_frames().items():  # type: ignore[reportPrivateUsage]
            if ident not in workers:
                continue
            # Source locations only. Never format locals, arguments or source text.
            locations: list[str] = []
            for _ in range(12):
                if frame is None:
                    break
                name = os.path.basename(frame.f_code.co_filename)
                if re.fullmatch(r'[a-zA-Z0-9_.-]{1,80}\.py', name):
                    locations.append(f'{name}:{frame.f_lineno}')
                frame = frame.f_back
            stack = ' <- '.join(locations)
            name = workers[ident]
            if name.startswith('mcp_auth_'):
                auth_stacks[name] = stack
            else:
                paths[stack] += 1
        logger.warning(
            'event=db_preflight_expired active=%d stacks=%s mcp_auth_stacks=%s',
            db_executor.active_count,
            paths.most_common(8),
            auth_stacks,
        )
    except Exception:
        logger.warning('event=db_preflight_expired sample=unavailable')


@asynccontextmanager
async def db_preflight_budget(*, timeout: float | None = None) -> AsyncIterator[None]:
    """Include queue time. Only use for reads or fenced, retry-safe preflight operations.

    Cancellation skips queued work. A worker that already started can still finish.
    """
    limit = DB_PREFLIGHT_SECONDS if timeout is None else min(DB_PREFLIGHT_SECONDS, timeout)
    deadline = asyncio.timeout(limit)
    try:
        async with deadline:
            yield
    except TimeoutError as error:
        if not deadline.expired():
            raise  # Preserve a TimeoutError raised by the operation itself.
        _sample_workers()
        raise DbPreflightExpired from error
