"""Elect one maintenance process per instance across Redis outages and worker loss."""

import asyncio
import fcntl
import os
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from utils.executors import run_blocking, storage_executor

# Keep the winning descriptors through interpreter exit. A cancelled coroutine
# does not guarantee its synchronous reconciler has stopped in the DB executor.
_leases: list[TextIO] = []


def try_worker_lock(directory: str, duty: str) -> TextIO | None:
    """Return a nonblocking instance lock. Closing the handle releases it."""
    candidate = (Path(directory) / f'{duty}.lock').open('a')
    try:
        fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        candidate.close()
        return None
    except OSError:
        candidate.close()
        raise
    return candidate


def _claim_worker_lease(directory: str, duty: str) -> bool:
    if (lease := try_worker_lock(directory, duty)) is None:
        return False
    _leases.append(lease)
    return True


async def acquire_worker_lease(directory: str, duty: str) -> None:
    while not await run_blocking(storage_executor, _claim_worker_lease, directory, duty):
        await asyncio.sleep(1)


def _publish_owner(directory: str) -> None:
    owner = Path(directory) / 'maintenance.owner'
    pending = owner.with_suffix('.next')
    pending.write_text(str(os.getpid()))
    pending.replace(owner)


async def run_instance_maintenance(directory: str, start: Callable[[], None]) -> None:
    await acquire_worker_lease(directory, 'maintenance')
    await run_blocking(storage_executor, _publish_owner, directory)
    start()
