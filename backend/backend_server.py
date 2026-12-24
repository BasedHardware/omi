"""Image entrypoint for the shared backend and the backend-sync opt-in."""

import logging
import multiprocessing
import os
import shutil
import signal
import tempfile
import time
from contextlib import ExitStack
from multiprocessing.connection import wait
from socket import socket

from prometheus_client.multiprocess import mark_process_dead
from uvicorn import Config, Server

from config.batch_pipeline_refused_speech import refused_speech_dir
from config.backend_sync_workers import STAGING_SYNC_SERVICE, opted_in, sidecar_port
from omi_logging import configure_logging

configure_logging(os.environ.get('K_SERVICE') or 'backend', default_format='text', access_policy='platform')

logger = logging.getLogger(__name__)
_WORKER_COUNT = 2
_REQUEST_DRAIN_SECONDS = 5
_PROCESS_DRAIN_SECONDS = 8
_MAX_REPLACEMENTS = 8


def _serve(app: str, port: int, listener: socket) -> None:
    server = Server(
        Config(
            app,
            host='0.0.0.0',
            port=port,
            loop='uvloop',
            timeout_graceful_shutdown=_REQUEST_DRAIN_SECONDS,
            log_config=None,
        )
    )
    server.run(sockets=[listener])


def run_workers(app: str, port: int) -> None:
    # The default exec path does not need the two-worker scrape runtime.
    from utils.sync.worker_metrics import remove_worker_socket, start_scrape_server

    with tempfile.TemporaryDirectory(prefix='omi-sync-', dir='/tmp') as directory, ExitStack() as cleanup:
        # Spawned workers import Prometheus afresh with this directory in their environment.
        os.environ['OMI_SYNC_WORKER_DIRECTORY'] = directory
        os.environ['PROMETHEUS_MULTIPROC_DIR'] = directory
        cleanup.callback(os.environ.pop, 'OMI_SYNC_WORKER_DIRECTORY')
        cleanup.callback(os.environ.pop, 'PROMETHEUS_MULTIPROC_DIR')
        stopping = False

        def request_shutdown(_sig, _frame):
            nonlocal stopping
            stopping = True

        for sig in (signal.SIGTERM, signal.SIGINT):
            cleanup.callback(signal.signal, sig, signal.signal(sig, request_shutdown))

        listener = Config(app, host='0.0.0.0', port=port, log_config=None).bind_socket()
        cleanup.callback(listener.close)
        if scrape_port := sidecar_port():
            start_scrape_server(directory, scrape_port, cleanup)
        context = multiprocessing.get_context('spawn')
        workers = {}
        replacements = 0

        def launch_worker():
            worker = context.Process(target=_serve, args=(app, port, listener))
            worker.start()
            workers[worker.sentinel] = worker

        def reap_worker(worker):
            worker.join()
            if worker.pid is not None:
                mark_process_dead(worker.pid, path=directory)
                remove_worker_socket(directory, worker.pid)
                # A killed worker cannot remove its own audio links.
                shutil.rmtree(refused_speech_dir(worker.pid), ignore_errors=True)
            worker.close()

        try:
            for _ in range(_WORKER_COUNT):
                if not stopping:
                    launch_worker()
            while not stopping:
                for exited in wait(list(workers), timeout=0.2):
                    worker = workers.pop(exited)
                    logger.warning('backend-sync worker exited pid=%s status=%s', worker.pid, worker.exitcode)
                    reap_worker(worker)
                    if stopping:
                        break
                    # Keep retained counter/histogram files bounded and fail the instance after repeated exits.
                    replacements += 1
                    if replacements > _MAX_REPLACEMENTS:
                        raise RuntimeError('backend-sync worker replacement budget exhausted')
                    launch_worker()
        finally:
            listener.close()
            deadline = time.monotonic() + _PROCESS_DRAIN_SECONDS
            for worker in workers.values():
                if worker.is_alive():
                    worker.terminate()
            for worker in workers.values():
                worker.join(max(0, deadline - time.monotonic()))
                if worker.is_alive():
                    worker.kill()
                reap_worker(worker)


def main() -> None:
    if os.environ.get('K_SERVICE') == STAGING_SYNC_SERVICE:
        from utils.staging_fence import StagingFenceError, assert_staging_isolation, is_staging

        if not is_staging():
            raise StagingFenceError([('deployment', 'OMI_DEPLOYMENT')])
        assert_staging_isolation()
    if not opted_in():
        # Preserve the original executable and PID 1 signal behavior on the shared image.
        os.execvp(
            'uvicorn',
            [
                'uvicorn',
                'main:app',
                '--host',
                '0.0.0.0',
                '--port',
                '8080',
                '--loop',
                'uvloop',
                '--timeout-graceful-shutdown',
                '60',
            ],
        )
    run_workers('main:app', int(os.environ.get('PORT', '8080')))


if __name__ == '__main__':
    main()
