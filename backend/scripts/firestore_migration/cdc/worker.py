"""Cloud Run receiver for Eventarc ``google.cloud.firestore.document.v1.written`` events.

Per event: copy the latest source version of the path to the target (or delete it
there), then append one row to the change log, then ack. The event payload is not
decoded: only the path and time are used, and the copy re-reads the source.

Status codes are the retry contract with Eventarc (Pub/Sub push):
- 200 after the copy and its log row are both stored.
- 200 with outcome ``failed`` for a permanent copy error: retrying cannot help, and
  the logged path is re-copied (and reported) by ``cli.py reconcile``.
- 503 for a transient copy error (logged first as ``failed``, so the path is covered
  even if redelivery never succeeds) or when the log write itself fails.
- 204 for events from another database (a misrouted trigger); counted and dropped.

Config (env): CDC_SOURCE_DB, CDC_TARGET_DB (``project/database``), CDC_LOG_PROJECT,
CDC_LOG_DATASET, CDC_LOG_TABLE (default ``changes``), CDC_REWRITE_REFERENCES (default ``1``:
point source-database references at the target, as import does; ``0`` keeps them),
CDC_VERIFY_AFTER_WRITE (``1`` to enable), PORT (default 8080).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import socket
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Mapping, Optional

from .changelog import LogRow, parse_time
from .docio import Copier
from .paths import Database, event_database, event_document_path, parse_database

logger = logging.getLogger('cdc.worker')


class EventProcessor:
    """Framework-free event handling, so tests drive it without HTTP."""

    def __init__(
        self,
        copier: Copier,
        append_log: Callable[[LogRow], None],
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc),
    ) -> None:
        self.copier = copier
        self.append_log = append_log
        self.now = now
        self.stats: Counter[str] = Counter()
        self._stats_lock = threading.Lock()

    @property
    def source(self) -> Database:
        return self.copier.source

    @property
    def target(self) -> Database:
        return self.copier.target

    def _count(self, key: str, n: int = 1) -> None:
        with self._stats_lock:
            self.stats[key] += n

    def handle(self, headers: Mapping[str, str]) -> tuple[int, str]:
        try:
            path = event_document_path(headers)
        except ValueError as exc:
            self._count('bad_event')
            logger.error('unparseable event: %s', exc)
            return 400, f'bad event: {exc}'
        lower = {k.lower(): v for k, v in headers.items()}
        db = event_database(headers)
        if db is not None and db != self.source:
            self._count('ignored_other_database')
            return 204, f'event from {db}, not {self.source}'
        try:
            event_time = parse_time(lower['ce-time']) if lower.get('ce-time') else self.now()
        except ValueError:
            event_time = self.now()
        event_id = lower.get('ce-id')

        started = time.monotonic()
        result = self.copier.copy_paths([path])
        copy_ms = int((time.monotonic() - started) * 1000)
        self._count('source_reads', result.read)
        self._count('rechecked', result.rechecked)

        if path in result.transient or path in result.failed:
            transient = path in result.transient
            detail = result.transient.get(path) or result.failed.get(path)
            outcome = 'failed'
        else:
            transient = False
            detail = None
            outcome = 'deleted' if result.deleted else 'written'
        row = LogRow(
            path=path,
            event_time=event_time,
            logged_at=self.now(),
            source_db=self.source.name,
            target_db=self.target.name,
            outcome=outcome,
            event_id=event_id,
            detail=detail,
            copy_ms=copy_ms,
        )
        try:
            self.append_log(row)
        except Exception as exc:  # noqa: BLE001 - any log failure means redeliver
            self._count('log_errors')
            logger.warning('change log append failed for %s: %s', path, exc)
            return 503, 'change log unavailable'
        self._count(outcome)
        if transient:
            self._count('transient')
            return 503, f'transient: {detail}'
        if outcome == 'failed':
            logger.error('permanent copy failure for %s: %s', path, detail)
        return 200, outcome


def _make_handler(processor: EventProcessor) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
            return  # Cloud Run request logs already record each request

        def _reply(self, code: int, body: str) -> None:
            data = body.encode()
            self.send_response(code)
            self.send_header('Content-Type', 'text/plain')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - stdlib name
            if self.path.startswith('/healthz'):
                self._reply(200, 'ok')
            elif self.path.startswith('/stats'):
                with processor._stats_lock:
                    self._reply(200, json.dumps(dict(processor.stats)))
            else:
                self._reply(404, 'not found')

        def do_POST(self) -> None:  # noqa: N802 - stdlib name
            length = int(self.headers.get('Content-Length') or 0)
            if length:
                self.rfile.read(length)  # the payload is not used; drain it
            try:
                code, body = processor.handle(dict(self.headers.items()))
            except Exception as exc:  # noqa: BLE001 - always answer, so Eventarc retries cleanly
                logger.exception('event handling failed')
                code, body = 500, f'error: {type(exc).__name__}'
            self._reply(code, body)

    return Handler


def _report_loop(processor: EventProcessor, every_s: float = 60.0) -> None:
    """One line per minute with cumulative counts (the change log holds every event)."""
    while True:
        time.sleep(every_s)
        with processor._stats_lock:
            snapshot = dict(processor.stats)
        logger.info(
            'fs-migrate-cdc stats %s',
            json.dumps(
                {
                    'source_db': processor.source.name,
                    'target_db': processor.target.name,
                    'instance': socket.gethostname(),
                    **snapshot,
                }
            ),
        )


class Server(ThreadingHTTPServer):
    # The stdlib default listen backlog is 5. Cloud Run opens many connections at
    # once under load; with backlog 5 the extras were reset and surfaced as 503
    # "malformed response or connection error", which Pub/Sub then retried only
    # after its 10 s minimum backoff (dev run 2026-12-02: p99 lag 16 s).
    request_queue_size = 1024
    daemon_threads = True


def rewrite_references_enabled(env: Mapping[str, str]) -> bool:
    # Import rewrites references to the target database (measured in dev 2026-12-03), and verify.py fails a
    # target reference that still names the source, so the copies must match: rewrite unless told not to.
    return env.get('CDC_REWRITE_REFERENCES', '1') != '0'


def build_from_env(env: Mapping[str, str] = os.environ) -> tuple[EventProcessor, Any]:
    from .changelog import BigQueryChangeLog, GroupCommitLog
    from .docio import GapicDocStore

    source = parse_database(env['CDC_SOURCE_DB'])
    target = parse_database(env['CDC_TARGET_DB'])
    log = BigQueryChangeLog(
        env.get('CDC_LOG_PROJECT', source.project), env['CDC_LOG_DATASET'], env.get('CDC_LOG_TABLE', 'changes')
    )
    group = GroupCommitLog(
        log.insert,
        max_rows=int(env.get('CDC_LOG_BATCH_ROWS', '500')),
        max_wait_s=float(env.get('CDC_LOG_BATCH_WAIT_S', '0.2')),
    )
    copier = Copier(
        GapicDocStore(),
        source,
        target,
        rewrite_references=rewrite_references_enabled(env),
        verify_after_write=env.get('CDC_VERIFY_AFTER_WRITE') == '1',
    )
    return EventProcessor(copier, group.append), group


def main() -> int:
    """Serve until killed. ``cdc.main`` configures the shared logging first."""
    processor, _group = build_from_env()
    port = int(os.environ.get('PORT', '8080'))
    server = Server(('0.0.0.0', port), _make_handler(processor))
    threading.Thread(target=_report_loop, args=(processor,), daemon=True).start()
    logger.info('fs-migrate-cdc %s -> %s listening on :%d', processor.source, processor.target, port)
    server.serve_forever()
    return 0
