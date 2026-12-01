"""NVIDIA MPS for the batch worker's pump processes (SCA-5987).

Without MPS, the pod's worker processes time-slice the L4: one CUDA context
runs at a time, so one process's small kernels cannot fill the gaps another
leaves. With an MPS control daemon in the pod, every worker process is an MPS
client and their kernels run concurrently. On the dev L4 bench (public corpus,
2 x depth 4) this was +6% at 2 processes and +32% at 3, with bit-identical
outputs (data/run-2026-11-30-gpu-efficiency/sweepA-result.md in omi-workspace).

The supervisor starts the daemon before it spawns the children and passes the
pipe directory through their environment. Anything that stops the daemon from
starting leaves the children on plain time-slicing, which is today's behaviour.
Kill switch: BATCH_PIPELINE_MPS_ENABLED=false.

Fault scope: a fatal GPU exception in one MPS client can end the other clients'
contexts. The supervisor already restarts the whole pod when any child exits,
so the failure unit stays the pod, as it is today.
"""

from contextlib import contextmanager
import logging
import os
import re
import shutil
import subprocess
import tempfile
from typing import Callable, Iterator

logger = logging.getLogger(__name__)

MPS_ENABLED_ENV = 'BATCH_PIPELINE_MPS_ENABLED'
# Optional per-client device memory cap, e.g. '7G' (MPS set_default_device_pinned_mem_limit).
# Unset means no cap. Three processes need one so allocator caches cannot outgrow the device;
# a long-unit dev bench measured 4.73 GiB allocated per process with a 7G cap never reached.
MPS_CLIENT_MEMORY_ENV = 'BATCH_PIPELINE_MPS_CLIENT_MEMORY_LIMIT'
_MEMORY_LIMIT = re.compile(r'^[1-9][0-9]{0,4}[MG]$')
CONTROL = 'nvidia-cuda-mps-control'
# GKE mounts the node driver's userspace tools here in GPU containers.
DRIVER_BIN = '/usr/local/nvidia/bin'
CONTROL_TIMEOUT_SECONDS = 30


def mps_enabled() -> bool:
    """Default on; off/false/0/no disables (kill switch)."""
    return os.getenv(MPS_ENABLED_ENV, 'true').strip().lower() not in {'false', '0', 'off', 'no'}


@contextmanager
def mps_daemon(
    processes: int,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    which: Callable[..., str | None] = shutil.which,
) -> Iterator[dict[str, str]]:
    """Run one MPS control daemon for the pod; yield the env its clients need, or {} without MPS."""
    if processes < 2 or not mps_enabled():
        yield {}
        return
    binary = which(CONTROL, path=os.pathsep.join(filter(None, [os.getenv('PATH'), DRIVER_BIN])))
    if binary is None:
        logger.warning('event=batch_worker_mps outcome=unavailable reason=no_control_binary')
        yield {}
        return
    root = tempfile.mkdtemp(prefix='omi-mps-')
    env = {
        'CUDA_MPS_PIPE_DIRECTORY': os.path.join(root, 'pipe'),
        'CUDA_MPS_LOG_DIRECTORY': os.path.join(root, 'log'),
    }
    for path in env.values():
        os.makedirs(path, exist_ok=True)
    daemon_env = {**os.environ, **env}
    try:
        started = run([binary, '-d'], env=daemon_env, capture_output=True, timeout=CONTROL_TIMEOUT_SECONDS)
        ok = started.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        logger.warning('event=batch_worker_mps outcome=unavailable reason=daemon_start_failed')
        shutil.rmtree(root, ignore_errors=True)
        yield {}
        return
    limit = os.getenv(MPS_CLIENT_MEMORY_ENV, '').strip().upper()
    if limit and _MEMORY_LIMIT.match(limit):
        try:
            capped = run(
                [binary],
                input=f'set_default_device_pinned_mem_limit 0 {limit}\n'.encode(),
                env=daemon_env,
                capture_output=True,
                timeout=CONTROL_TIMEOUT_SECONDS,
            )
            ok = capped.returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        logger.info('event=batch_worker_mps_memory_limit limit=%s outcome=%s', limit, 'set' if ok else 'failed')
    elif limit:
        logger.warning('event=batch_worker_mps_memory_limit outcome=invalid')
    logger.info('event=batch_worker_mps outcome=started processes=%d', processes)
    try:
        yield env
    finally:
        # Children have drained and exited by now; quit lets the daemon release the device.
        try:
            run([binary], input=b'quit\n', env=daemon_env, capture_output=True, timeout=CONTROL_TIMEOUT_SECONDS)
        except (OSError, subprocess.SubprocessError):
            logger.warning('event=batch_worker_mps outcome=stop_failed')
        shutil.rmtree(root, ignore_errors=True)
