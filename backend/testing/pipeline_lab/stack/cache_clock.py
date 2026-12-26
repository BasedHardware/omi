"""Age the product's shared read cache (``database.fsr_read_cache``) on the lab clock.

Its entries expire in Redis, which counts real seconds, so a slow host read a document once more than a fast one
in the same scenario. Here Redis keeps the entries and each one leaves when the lab clock passes its lifetime.
"""

from __future__ import annotations

from contextlib import ExitStack
import math
import threading
from typing import Any
from unittest.mock import patch

from testing.pipeline_lab.stack.clock import LabClock

_SLOWEST_READ_MS = 3_600_000


def install_cache_clock(stack: ExitStack, clock: LabClock) -> None:
    from database import fsr_read_cache as cache

    run_script = cache._eval
    lock = threading.Lock()
    asked: dict[str, int] = {}  # Redis' own time at a miss: a publish counts its lifetime from there.
    due: dict[str, float] = {}

    def on_lab_clock(script: str, numkeys: int, *args: Any) -> Any:
        client, keys, values = cache._redis(), args[:numkeys], list(args[numkeys:])
        with lock:
            now = clock.timestamp()
            for key in keys:
                if key in due and due[key] <= now:
                    del due[key]
                    client.delete(key)
            lifetime = None
            if script == cache._PUBLISH and keys[2] in asked:
                lifetime = (int(values[2]) - asked[keys[2]]) / 1000
                values[2] = int(values[2]) + _SLOWEST_READ_MS  # However long the read took, it is published.
            result = run_script(script, numkeys, *keys, *values)
            if script == cache._READ and result and result[2]:
                asked[keys[2]] = int(result[2])
            for key in keys:
                left = client.pttl(key)
                if left > 0:  # Just written with an expiry: it moves to the lab clock.
                    due[key] = now + (lifetime or math.ceil(left / 1000))
                    client.persist(key)
            return result

    stack.enter_context(patch.object(cache, '_eval', on_lab_clock))
