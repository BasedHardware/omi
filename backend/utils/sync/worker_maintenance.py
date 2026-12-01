"""Elect one maintenance process per instance across Redis outages and worker loss."""

import asyncio
import fcntl
import os
from collections.abc import Callable
from pathlib import Path

# Keep the winning descriptors through interpreter exit. A cancelled coroutine
# does not guarantee its synchronous reconciler has stopped in the DB executor.
_leases: list[int] = []


async def acquire_worker_lease(directory: str, duty: str) -> None:
    with (Path(directory) / f'{duty}.lock').open('a') as candidate:
        while True:
            try:
                fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                await asyncio.sleep(1)
            else:
                # A dup shares the same open file description and therefore the same lock.
                _leases.append(os.dup(candidate.fileno()))
                return


async def run_instance_maintenance(directory: str, start: Callable[[], None]) -> None:
    await acquire_worker_lease(directory, 'maintenance')
    owner = Path(directory) / 'maintenance.owner'
    pending = owner.with_suffix('.next')
    pending.write_text(str(os.getpid()))
    pending.replace(owner)
    start()
