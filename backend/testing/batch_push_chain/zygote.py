"""Forks writing instances from one process that has already imported the product.

Importing the serving role costs seconds of CPU per process; a test starts and restarts many instances.
Each forked child is an ordinary separate OS process (own memory, own event loop, own Firestore and Redis
connections, killable on its own): no client, thread or loop exists in this process when it forks.

Protocol, one JSON object per line: stdin ``{"config": {...}, "log": "<path>"}``; stdout
``{"pid": <n>, "port": <n>}``.
The first stdout line is ``{"ready": true, "threads": <n>}``. Children are reaped here; the driver
watches a child through its pid and its port.

Usage: python -m testing.batch_push_chain.zygote
"""

import json
import os
import signal
import socket
import sys
import threading

from testing.batch_push_chain import instance


def _reap(*_):
    while True:
        try:
            pid, _status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def _child(request: dict, listener: socket.socket) -> None:
    code = 1
    try:
        os.setsid()
        for name in (signal.SIGCHLD, signal.SIGTERM, signal.SIGINT):
            signal.signal(name, signal.SIG_DFL)
        log = os.open(request['log'], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.dup2(log, 1)
        os.dup2(log, 2)
        os.close(null)
        os.close(log)
        instance.run(request['config'], listener)
        code = 0
    except BaseException as error:  # the child must never return into the zygote's loop
        print(f'instance failed: {type(error).__name__}: {error}', file=sys.stderr, flush=True)
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)


def main() -> None:
    signal.signal(signal.SIGCHLD, _reap)
    out = sys.stdout
    out.write(json.dumps({'ready': True, 'threads': threading.active_count()}) + '\n')
    out.flush()
    for line in sys.stdin:
        if not line.strip():
            continue
        request = json.loads(line)
        # The kernel picks and reserves the port in one operation. Closing the zygote's
        # copy leaves the child holding the bind through Uvicorn startup.
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', request['config']['port']))
            port = listener.getsockname()[1]
            pid = os.fork()
            if pid == 0:
                _child(request, listener)
        out.write(json.dumps({'pid': pid, 'port': port}) + '\n')
        out.flush()


if __name__ == '__main__':
    main()
