"""An abandoned gRPC stream must never wait for the channel lock in the thread that collects it (SCA-11400)."""

import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import grpc
from grpc import _channel

from database.grpc_stream_cleanup import install_stream_cleanup

install_stream_cleanup()

BACKEND = Path(__file__).resolve().parents[2]


class _Call:
    """Cancelling needs the channel lock, as in cygrpc."""

    def __init__(self, channel_lock):
        self.channel_lock = channel_lock
        self.cancelled = []
        self.done = threading.Event()

    def cancel(self, code, details):
        with self.channel_lock:
            self.cancelled.append((code, threading.current_thread().name))
        self.done.set()


def _state(code=None):
    return SimpleNamespace(condition=threading.Condition(), code=code, details=None, cancelled=False)


def _abandon(state, call):
    stream = _channel._MultiThreadedRendezvous(state, call, None, None)
    del stream


def test_abandoning_a_stream_returns_while_another_thread_holds_the_channel_lock():
    channel_lock = threading.Lock()
    state, call = _state(), _Call(channel_lock)
    with channel_lock:
        collector = threading.Thread(target=_abandon, args=(state, call), daemon=True)
        collector.start()
        collector.join(5)
        assert not collector.is_alive()
        assert call.cancelled == []
    assert call.done.wait(5)
    assert [name for _, name in call.cancelled] == ['grpc-stream-cleanup']
    with state.condition:
        assert (state.code, state.cancelled) == (grpc.StatusCode.CANCELLED, True)


def test_a_finished_stream_is_not_cancelled():
    finished, later = _Call(threading.Lock()), _Call(threading.Lock())
    _abandon(_state(grpc.StatusCode.OK), finished)
    _abandon(_state(), later)
    assert later.done.wait(5)  # the queue has drained past the finished stream
    assert finished.cancelled == []


def test_a_failed_cancel_does_not_stop_later_ones():
    broken, later = _Call(threading.Lock()), _Call(threading.Lock())
    broken.cancel = lambda *_: 1 / 0
    _abandon(_state(), broken)
    _abandon(_state(), later)
    assert later.done.wait(5)


def _run(script):
    done = subprocess.run([sys.executable, '-c', script], cwd=BACKEND, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


def test_importing_the_firestore_client_installs_it_without_starting_a_thread():
    assert _run(
        'import threading; before = threading.active_count(); import database._client; from grpc import _channel; '
        'print(threading.active_count() - before, _channel._MultiThreadedRendezvous.__del__.__module__)'
    ) == ['0', 'database.grpc_stream_cleanup']


def test_a_forked_child_cancels_its_own_streams():
    assert _run(
        'import os, threading\n'
        'from types import SimpleNamespace as N\n'
        'from grpc import _channel\n'
        'from database.grpc_stream_cleanup import install_stream_cleanup\n'
        'install_stream_cleanup(); install_stream_cleanup()\n'
        'def cancels():\n'
        '    done = threading.Event()\n'
        '    state = N(condition=threading.Condition(), code=None, details=None, cancelled=False)\n'
        '    _channel._MultiThreadedRendezvous(state, N(cancel=lambda *_: done.set()), None, None)\n'
        '    return done.wait(10)\n'
        'assert cancels() and cancels()\n'
        "assert sum(t.name == 'grpc-stream-cleanup' for t in threading.enumerate()) == 1\n"
        'child = os.fork()\n'
        'if not child: os._exit(0 if cancels() else 1)\n'
        "print('child', os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]))"
    ) == ['child', '0']
