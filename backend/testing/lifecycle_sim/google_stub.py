"""Storage and Cloud Tasks for the Go worker, over loopback HTTP and the bench's files.

Python code reaches the same files through ``utils.other.local_storage`` and the same tasks through ``TaskQueue``,
so both languages see one bucket and one queue. A ``FaultPlan`` file can fail one of the Go worker's requests, or kill
the worker just before or just after one takes effect.
"""

from __future__ import annotations

import base64
from contextlib import suppress
from email import message_from_bytes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit

from google.api_core.exceptions import PreconditionFailed
from google.cloud.exceptions import NotFound

from utils.other.local_storage import LocalStorageClient

COMMIT = 'Firestore commit'


def _reads_a_clock(part: str) -> bool:
    """Whether this part of a task name is the time in some unit: one wake a minute, or ``d495000`` for an hour."""
    number = part[1:] if part[:1].isalpha() else part
    return number.isdigit() and any(
        abs(int(number) * unit - time.time()) < 86400 for unit in (0.001, 1, 5, 10, 15, 30, 60, 300, 3600)
    )


class TaskQueue:
    """Named tasks as files. A name is taken forever, as in Cloud Tasks within its retention."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def create(self, name: str, queue: str, path: str, payload: dict, schedule_at: float | None = None) -> bool:
        row = {'name': name, 'queue': queue, 'path': path, 'payload': payload, 'schedule_at': schedule_at or 0}
        pending = self.root / f'.{os.getpid()}-{threading.get_ident()}'
        pending.write_text(json.dumps({**row, 'deliveries': 0, 'done': False}))
        try:
            os.link(pending, self.root / f'{name}.json')
            return True
        except FileExistsError:
            return False
        finally:
            pending.unlink()

    def rows(self) -> list[dict]:
        return [{**json.loads(path.read_text()), 'file': path.name} for path in sorted(self.root.glob('*.json'))]

    def wait(self, seconds: float) -> None:
        """Tasks come due, and a name built from the clock is free again: the next one has a later clock in it."""
        for row in self.rows():
            if row['schedule_at'] and not row['done']:
                self.update({**row, 'schedule_at': row['schedule_at'] - seconds})
            if any(_reads_a_clock(part) for part in row['name'].split('-')):
                (self.root / row['file']).rename(self.root / f"{row['name']}~{time.time_ns()}.json")

    def update(self, row: dict) -> None:
        path = self.root / row['file']
        path.with_suffix('.tmp').write_text(json.dumps(row))
        path.with_suffix('.tmp').replace(path)

    def clear(self) -> None:
        for path in self.root.glob('*.json'):
            path.unlink()


class FaultPlan:
    """At most one fault, at the nth request or Firestore commit: ``{'at': n, 'mode': mode, 'pid': worker}``.

    ``before`` and ``after`` kill the worker around it, ``error`` refuses it, and ``lost`` loses its answer. A refused
    commit is refused until ``disarm``, because the Firestore client tries it again at once.
    """

    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()

    def arm(self, at: int, mode: str, pid: int, commit: bool = False) -> None:
        """``commit`` counts only Firestore commits, else everything counts."""
        plan = {'at': at, 'mode': mode, 'pid': pid, 'commit': commit}
        self.path.with_suffix('.tmp').write_text(json.dumps(plan))
        self.path.with_suffix('.tmp').replace(self.path)

    def disarm(self) -> None:
        self.path.unlink(missing_ok=True)

    def fired(self) -> list[str]:
        """What broke since the last call, for the story."""
        with suppress(FileNotFoundError):
            lines = self.path.with_suffix('.fired').read_text().splitlines()
            self.path.with_suffix('.fired').unlink()
            return lines
        return []

    def next(self, where: str) -> dict | None:
        with self.lock:
            try:
                plan = json.loads(self.path.read_text())
            except FileNotFoundError:
                return None
            if plan['commit'] and where != COMMIT:
                return None
            plan['at'] -= 1
            if plan['at'] > 0:
                self.arm(**plan)
                return None
            if where != COMMIT or plan['mode'] != 'error':
                self.disarm()
            with self.path.with_suffix('.fired').open('a') as log:
                log.write(f"{plan['mode']} {where}\n")
            return plan


class Handler(BaseHTTPRequestHandler):
    storage: LocalStorageClient
    tasks: TaskQueue
    faults: FaultPlan
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_args):
        pass

    def _reply(self, status: int, body: dict | bytes | None = None) -> None:
        raw = body if isinstance(body, bytes) else json.dumps(body if body is not None else {}).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/octet-stream' if isinstance(body, bytes) else 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> bytes:
        if self.headers.get('Transfer-Encoding') != 'chunked':
            return self.rfile.read(int(self.headers.get('Content-Length') or 0))
        body = b''
        while size := int(self.rfile.readline(), 16):
            body += self.rfile.read(size)
            self.rfile.readline()
        self.rfile.readline()
        return body

    def _serve(self) -> None:
        body = self._body()
        if self.path == '/__bench/commit':  # the worker asks before each Firestore commit and breaks itself
            return self._reply(200, ((self.faults.next(COMMIT) or {}).get('mode') or '').encode())
        fault = self.faults.next(f'{self.command} {self.path[:80]}')
        if fault and fault['mode'] == 'before':
            os.kill(fault['pid'], signal.SIGKILL)
            return
        if fault and fault['mode'] == 'error':
            return self._reply(503, {'error': {'code': 503, 'message': 'injected'}})
        status, answer = self._answer(body)
        if fault and fault['mode'] == 'after':
            os.kill(fault['pid'], signal.SIGKILL)
            return
        if fault:  # the answer is lost
            self.close_connection = True
            return
        self._reply(status, answer)

    do_GET = do_POST = do_DELETE = _serve

    def _answer(self, body: bytes) -> tuple[int, dict | bytes | None]:
        target = urlsplit(self.path)
        query = {key: values[0] for key, values in parse_qs(target.query).items()}
        parts = target.path.strip('/').split('/')
        if parts[0] == 'v2':
            task = json.loads(body)['task']
            request = task['httpRequest']
            created = self.tasks.create(
                task['name'].rsplit('/', 1)[1],
                task['name'].split('/')[-3],
                urlsplit(request['url']).path,
                json.loads(base64.b64decode(request['body'])),
            )
            return (200, {'name': task['name']}) if created else (409, {'error': {'code': 409, 'message': 'exists'}})
        parts = parts[parts.index('b') :]
        bucket = self.storage.bucket(parts[1])
        match = query.get('ifGenerationMatch')
        try:
            if self.command == 'POST':
                return 200, self._insert(bucket, body, match)
            if len(parts) == 3:
                items = [self._properties(blob) for blob in bucket.list_blobs(prefix=query.get('prefix', ''))]
                return 200, {'items': items}
            generation = query.get('generation')
            blob = bucket.blob(unquote('/'.join(parts[3:])), generation=int(generation) if generation else None)
            if not blob.exists() or (generation and blob.generation != int(generation)):
                raise NotFound('no such object')
            if self.command == 'DELETE':
                blob.delete(if_generation_match=match)
                return 204, b''
            return 200, blob.download_as_bytes() if query.get('alt') == 'media' else self._properties(blob)
        except NotFound:
            return 404, {'error': {'code': 404, 'message': 'not found'}}
        except PreconditionFailed:
            return 412, {'error': {'code': 412, 'message': 'generation'}}

    def _insert(self, bucket, body: bytes, match: str | None) -> dict:
        head = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
        meta, media = message_from_bytes(head + body).get_payload()
        properties = json.loads(meta.get_payload(decode=True))
        blob = bucket.blob(properties['name'])
        blob.metadata = properties.get('metadata')
        blob.upload_from_string(
            media.get_payload(decode=True), if_generation_match=None if match is None else int(match)
        )
        return self._properties(blob)

    @staticmethod
    def _properties(blob) -> dict:
        return {
            'name': blob.name,
            'bucket': blob.bucket.name,
            'generation': str(blob.generation),
            'size': str(blob.size),
        }


def main() -> None:
    port, storage, state = int(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    Handler.storage = LocalStorageClient(storage)
    Handler.tasks = TaskQueue(state / 'tasks')
    Handler.faults = FaultPlan(state / 'go-fault.json')
    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()


if __name__ == '__main__':
    main()
