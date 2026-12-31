"""One L4. Start the graph server outside the capped PyAnnote MPS daemon."""

from http.client import HTTPConnection, HTTPException
import os
import signal
import subprocess
import sys
import time

from omi_logging import configure_logging

configure_logging('batch-pipeline-worker-cohere', default_format='text')


def server_ready():
    connection = HTTPConnection('127.0.0.1', 8000, timeout=3)
    try:
        connection.request('GET', '/health')
        return connection.getresponse().status == 200
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def main():
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # Do not pass worker credentials to the offline ASR process.
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {'HUGGINGFACE_TOKEN', 'ENCRYPTION_SECRET'} and not key.endswith('_API_KEY')
    }
    server = subprocess.Popen(['python3', '-m', 'diarizer.cohere2_vllm_server'], env=dict(env, HF_HUB_OFFLINE='1'))
    worker = None
    try:
        # The startup probe bounds cold start. No worker can claim a lease before ASR is ready.
        failures = 0
        while not stopping:
            if server.poll() is not None:
                raise RuntimeError('Cohere server exited')
            if worker is not None and worker.poll() is not None:
                raise RuntimeError('Cohere worker exited')
            if server_ready():
                failures = 0
                if worker is None and not stopping:
                    worker = subprocess.Popen([sys.executable, '-m', 'diarizer.cohere2_pod', '--pumps'])
            elif worker is not None:
                failures += 1
                if failures >= 3:
                    raise RuntimeError('Cohere server unhealthy')
            time.sleep(2)
    finally:
        # Preserve ASR until in-flight leases drain on normal pod termination.
        for process, timeout in ((worker, 425), (server, 30)):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == '__main__':
    if sys.argv[1:] == ['--pumps']:
        # Import CUDA dependencies only in the worker process, never in its parent.
        from diarizer.batch_pipeline_runtime import main as run_pumps

        run_pumps()
    else:
        main()
