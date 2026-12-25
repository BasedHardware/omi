"""The real v3 card builder as a child process, for a driver that writes the recordings itself.

    python -m testing.pipeline_lab.scenario.builder_loop DIR

One Unix time per line on stdin: the clock moves there, one builder pass runs with the work it starts, and one
line answers. ``reset`` clears this run's Redis database and admits the lab owner again. Same lab environment as
``scenario/run.py``, with its loopback peers and project from the environment. The driver owns Firestore.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import sys

from testing.pipeline_lab.chain.barrier import ExecutorBarrier
from testing.pipeline_lab.chain.run import PRODUCT_MODULES
from testing.pipeline_lab.llm_proxy.fake_upstream import FakeUpstream
from testing.pipeline_lab.scenario.run import product_runtime_env
from testing.pipeline_lab.sinks.capture import CaptureSinks
from testing.pipeline_lab.stack.clock import LabClock, installed_clock
from testing.pipeline_lab.stack.config import LabStackConfig
from testing.pipeline_lab.stack.env import lab_environment
from testing.pipeline_lab.stack.overlay import Overlay
from testing.pipeline_lab.stack.runtime_env import overlay_from_runtime_env
from testing.pipeline_lab.v3.product import V3_MODULES, admit
from testing.pipeline_lab.v3.run import lab_overlay
from testing.pipeline_lab.v3.tasks import LoopbackTasks


async def serve(uid: str, redis, clock: LabClock, barrier: ExecutorBarrier) -> None:
    from utils.conversations.v3 import service

    for line in sys.stdin:
        if line.strip() == 'reset':
            redis.flushdb()
            admit(uid)
        else:
            clock.set(datetime.fromtimestamp(float(line), timezone.utc))
            await service.reconcile(uid)
            await service.drain_processing(uid)
            await asyncio.to_thread(barrier.wait, 60.0)
        print('done', flush=True)


def main() -> None:
    out = Path(sys.argv[1])
    payload, _ = overlay_from_runtime_env(product_runtime_env(), environment='prod', service='backend-sync')
    upstream = FakeUpstream().start()
    config = replace(LabStackConfig.from_env(), llm_proxy_url=upstream.url, lab_root=out / 'lab')
    clock = LabClock(datetime.now(timezone.utc), tick=False)
    overlay, modules = lab_overlay(Overlay.from_mapping(payload)), PRODUCT_MODULES + V3_MODULES
    with lab_environment(config, overlay, run_dir=out, preimport=modules) as env, ExitStack() as stack:
        CaptureSinks(
            run_dir=out, clock=clock.now, allowed_ports=config.loopback_ports(), proxy_url=config.llm_proxy_url
        ).install(stack)
        barrier = ExecutorBarrier()
        barrier.instrument_product(stack)
        LoopbackTasks(clock.now, log=lambda row: None).install(stack)
        stack.enter_context(installed_clock(clock))
        asyncio.run(serve(config.uid, env.redis, clock, barrier))
    upstream.stop()


if __name__ == '__main__':
    main()
