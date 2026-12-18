"""NVIDIA MPS for the batch worker's pump processes (SCA-5987).

Without MPS, the pod's worker processes time-slice the L4: one CUDA context
runs at a time, so one process's small kernels cannot fill the gaps another
leaves. With an MPS control daemon in the pod, every worker process is an MPS
client and their kernels run concurrently. On the dev L4 bench (public corpus,
2 x depth 4) this was +6% at 2 processes and +32% at 3, with bit-identical
outputs (data/run-2026-11-30-gpu-efficiency/sweepA-result.md in omi-workspace).

The supervisor starts the daemon before it spawns the children and passes the
pipe directory through their environment. Anything that stops the daemon from
starting leaves two workers on plain time-slicing. Three or more need a cap.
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
# Optional for two processes. Three or more MPS clients require a cap;
# a long-unit dev bench measured 4.73 GiB allocated per process with a 7G cap never reached.
MPS_CLIENT_MEMORY_ENV = 'BATCH_PIPELINE_MPS_CLIENT_MEMORY_LIMIT'
MPS_MEMORY_LIMIT = re.compile(r'^[1-9][0-9]{0,4}[MG]$')
CONTROL = 'nvidia-cuda-mps-control'
# GKE mounts the node driver's userspace tools here in GPU containers.
DRIVER_BIN = '/usr/local/nvidia/bin'
CONTROL_TIMEOUT_SECONDS = 30
MPS_DIRECTORY_ENV = ('CUDA_MPS_PIPE_DIRECTORY', 'CUDA_MPS_LOG_DIRECTORY')


def mps_enabled() -> bool:
    """Default on; off/false/0/no disables (kill switch)."""
    return os.getenv(MPS_ENABLED_ENV, 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def _unavailable(cause: str, require_limit: bool) -> None:
    if require_limit:
        raise RuntimeError(f'Batch worker requires a working MPS daemon and memory cap: {cause}')
    # The supervisor exports children’s metrics only. Its startup log is the readback signal.
    logger.warning('event=batch_worker_mps outcome=unavailable reason=%s', cause)


@contextmanager
def mps_daemon(
    processes: int,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    which: Callable[..., str | None] = shutil.which,
) -> Iterator[dict[str, str]]:
    """Run one MPS daemon and yield its client environment."""
    if processes < 2 or not mps_enabled():
        yield {}
        return

    require_limit = processes >= 3
    limit = os.getenv(MPS_CLIENT_MEMORY_ENV, '').strip().upper()
    valid_limit = MPS_MEMORY_LIMIT.fullmatch(limit) is not None
    if require_limit and not valid_limit:
        raise RuntimeError(f'{MPS_CLIENT_MEMORY_ENV} must contain a valid cap for {processes} MPS clients')

    binary = which(CONTROL) or which(CONTROL, path=DRIVER_BIN)
    if binary is None:
        _unavailable('no_control_binary', require_limit)
        yield {}
        return

    root = None
    try:
        root = tempfile.mkdtemp(prefix='omi-mps-')
        env: dict[str, str] = dict(zip(MPS_DIRECTORY_ENV, (os.path.join(root, 'pipe'), os.path.join(root, 'log'))))
        for path in env.values():
            os.makedirs(path, exist_ok=True)
    except OSError:
        if root is not None:
            shutil.rmtree(root, ignore_errors=True)
        _unavailable('pipe_directory_failed', require_limit)
        yield {}
        return

    daemon_env = {**os.environ, **env}

    def control(command: bytes | None = None) -> subprocess.CompletedProcess | None:
        argv = [binary, '-d'] if command is None else [binary]
        try:
            return run(argv, input=command, env=daemon_env, capture_output=True, timeout=CONTROL_TIMEOUT_SECONDS)
        except (OSError, subprocess.SubprocessError):
            return None

    try:
        started = control()
        if started is not None and started.returncode == 0:
            if valid_limit:
                capped = control(f'set_default_device_pinned_mem_limit 0 {limit}\n'.encode())
                # The legacy command interface can print an error from the daemon.
                # A successful set is silent; treat other replies as unconfirmed.
                accepted = (
                    capped is not None
                    and capped.returncode == 0
                    and not (capped.stdout or b'').strip()
                    and not (capped.stderr or b'').strip()
                )
                logger.info(
                    'event=batch_worker_mps_memory_limit limit=%s outcome=%s', limit, 'set' if accepted else 'failed'
                )
                if require_limit and not accepted:
                    _unavailable('memory_limit_failed', require_limit)
            elif limit:
                logger.warning('event=batch_worker_mps_memory_limit outcome=invalid')
            logger.info('event=batch_worker_mps outcome=started processes=%d', processes)
            yield env
            return
    finally:
        stopped = control(b'quit\n')
        if stopped is None or stopped.returncode != 0:
            logger.warning('event=batch_worker_mps outcome=stop_failed')
        shutil.rmtree(root, ignore_errors=True)

    _unavailable('daemon_start_failed', require_limit)
    yield {}
