"""The change log: one BigQuery row per processed event, queried by event time.

BigQuery, not Firestore, holds the log. A Firestore log collection indexed on a
monotonically increasing time hot-spots above ~500 writes/s (prod peaks near
2,300/s), and a log in the target database would itself be copied by reverse mode.
The REST API (``google.auth`` + ``requests``) keeps the backend's dependency set
unchanged.

``GroupCommitLog`` batches rows from concurrent requests into one insertAll call
and releases each request only after its batch is stored, so an event is never
acked before its path is durable in the log.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional, Sequence

logger = logging.getLogger(__name__)

SCHEMA = [
    {'name': 'path', 'type': 'STRING', 'mode': 'REQUIRED'},
    {'name': 'event_time', 'type': 'TIMESTAMP', 'mode': 'REQUIRED'},
    {'name': 'logged_at', 'type': 'TIMESTAMP', 'mode': 'REQUIRED'},
    {'name': 'source_db', 'type': 'STRING', 'mode': 'REQUIRED'},
    {'name': 'target_db', 'type': 'STRING', 'mode': 'REQUIRED'},
    {'name': 'outcome', 'type': 'STRING', 'mode': 'REQUIRED'},
    {'name': 'event_id', 'type': 'STRING'},
    {'name': 'detail', 'type': 'STRING'},
    {'name': 'copy_ms', 'type': 'INTEGER'},
]
PARTITION_EXPIRATION_DAYS = 30
INSERT_CHUNK = 500


def rfc3339(value: dt.datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc).isoformat().replace('+00:00', 'Z')


_RFC3339 = re.compile(r'^(?P<head>[^.]+?)(?:\.(?P<frac>\d+))?(?P<tz>Z|[+-]\d{2}:\d{2})?$')


def parse_time(text: str) -> dt.datetime:
    """RFC 3339 with or without fractional seconds or offset; always returns aware UTC.

    Fractions beyond microseconds (Eventarc sends nanoseconds) are truncated.
    """
    match = _RFC3339.match(text.strip())
    if match is None:
        raise ValueError(f'not an RFC 3339 time: {text!r}')
    frac = match['frac']
    tz = match['tz'] or ''
    normalized = match['head'] + (f'.{frac[:6].ljust(6, "0")}' if frac else '') + ('+00:00' if tz == 'Z' else tz)
    value = dt.datetime.fromisoformat(normalized)
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


@dataclass(frozen=True)
class LogRow:
    path: str
    event_time: dt.datetime
    logged_at: dt.datetime
    source_db: str
    target_db: str
    outcome: str  # written | deleted | failed | ignored | reconciled-written | reconciled-deleted
    event_id: Optional[str] = None
    detail: Optional[str] = None
    copy_ms: Optional[int] = None

    def as_json(self) -> dict[str, Any]:
        row: dict[str, Any] = {
            'path': self.path,
            'event_time': rfc3339(self.event_time),
            'logged_at': rfc3339(self.logged_at),
            'source_db': self.source_db,
            'target_db': self.target_db,
            'outcome': self.outcome,
        }
        if self.event_id is not None:
            row['event_id'] = self.event_id
        if self.detail is not None:
            row['detail'] = self.detail[:1000]
        if self.copy_ms is not None:
            row['copy_ms'] = self.copy_ms
        return row


class BigQueryChangeLog:
    """insertAll writes and jobs.query reads on ``project.dataset.table``."""

    def __init__(self, project: str, dataset: str, table: str = 'changes', session: Any = None, location: str = 'US'):
        self.project = project
        self.dataset = dataset
        self.table = table
        self.location = location
        self._session = session

    @property
    def session(self) -> Any:
        if self._session is None:
            import google.auth
            from google.auth.transport.requests import AuthorizedSession

            credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/bigquery'])
            self._session = AuthorizedSession(credentials)
        return self._session

    @property
    def fqtn(self) -> str:
        return f'`{self.project}.{self.dataset}.{self.table}`'

    def _url(self, suffix: str) -> str:
        return f'https://bigquery.googleapis.com/bigquery/v2/projects/{self.project}/{suffix}'

    def ensure(self) -> None:
        """Create the dataset and the day-partitioned, path-clustered table if missing."""
        r = self.session.post(
            self._url('datasets'),
            json={
                'datasetReference': {'projectId': self.project, 'datasetId': self.dataset},
                'location': self.location,
            },
            timeout=60,
        )
        if r.status_code not in (200, 409):
            raise RuntimeError(f'dataset create: {r.status_code} {r.text[:500]}')
        body = {
            'tableReference': {'projectId': self.project, 'datasetId': self.dataset, 'tableId': self.table},
            'schema': {'fields': SCHEMA},
            'timePartitioning': {
                'type': 'DAY',
                'field': 'event_time',
                'expirationMs': str(PARTITION_EXPIRATION_DAYS * 86400 * 1000),
            },
            'clustering': {'fields': ['source_db', 'path']},
        }
        r = self.session.post(self._url(f'datasets/{self.dataset}/tables'), json=body, timeout=60)
        if r.status_code not in (200, 409):
            raise RuntimeError(f'table create: {r.status_code} {r.text[:500]}')

    def insert(self, rows: Sequence[LogRow]) -> None:
        """Store rows; raises on any rejected row so the caller's events are redelivered."""
        for start in range(0, len(rows), INSERT_CHUNK):
            chunk = rows[start : start + INSERT_CHUNK]
            payload = {
                'skipInvalidRows': False,
                'ignoreUnknownValues': False,
                'rows': [
                    {'json': row.as_json(), **({'insertId': f'{row.event_id}:{row.outcome}'} if row.event_id else {})}
                    for row in chunk
                ],
            }
            r = self.session.post(
                self._url(f'datasets/{self.dataset}/tables/{self.table}/insertAll'), json=payload, timeout=60
            )
            if r.status_code != 200:
                raise RuntimeError(f'insertAll: {r.status_code} {r.text[:500]}')
            errors = r.json().get('insertErrors')
            if errors:
                raise RuntimeError(f'insertAll rejected {len(errors)} row(s): {str(errors)[:500]}')

    def query(self, sql: str, params: Sequence[dict[str, Any]] = (), page_rows: int = 50000) -> Iterator[list[Any]]:
        """Run a standard-SQL query; yields each row as a list of string cells."""
        body = {
            'query': sql,
            'useLegacySql': False,
            'parameterMode': 'NAMED',
            'queryParameters': list(params),
            'maxResults': page_rows,
            'timeoutMs': 120000,
            'location': self.location,
        }
        r = self.session.post(self._url('queries'), json=body, timeout=180)
        if r.status_code != 200:
            raise RuntimeError(f'query: {r.status_code} {r.text[:500]}')
        data = _checked(r.json())
        job = data['jobReference']
        while not data.get('jobComplete'):
            time.sleep(1)
            data = self._results(job, None, page_rows)
        total = int(data.get('totalRows', 0))
        seen = 0
        while True:
            for row in data.get('rows', []):
                seen += 1
                yield [cell.get('v') for cell in row['f']]
            token = data.get('pageToken')
            if not token:
                break
            data = self._results(job, token, page_rows)
        # A failed or truncated read must never look like "no changed paths".
        if seen != total:
            raise RuntimeError(f'query returned {seen} of {total} rows')

    def _results(self, job: dict[str, Any], token: Optional[str], page_rows: int) -> dict[str, Any]:
        params: dict[str, Any] = {
            'maxResults': page_rows,
            'timeoutMs': 60000,
            'location': job.get('location', self.location),
        }
        if token:
            params['pageToken'] = token
        r = self.session.get(self._url(f'queries/{job["jobId"]}'), params=params, timeout=120)
        if r.status_code != 200:
            raise RuntimeError(f'getQueryResults: {r.status_code} {r.text[:500]}')
        return _checked(r.json())

    def paths_since(
        self, source_db: str, target_db: str, since: dt.datetime, until: Optional[dt.datetime] = None
    ) -> list[str]:
        """Distinct paths whose events fall in [since, until), for this copy direction."""
        sql = (
            f'SELECT path FROM {self.fqtn} WHERE event_time >= @since AND event_time < @until '
            'AND source_db = @source AND target_db = @target '
            "AND outcome NOT IN ('ignored') GROUP BY path"
        )
        until = until or dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)
        params = [
            _ts_param('since', since),
            _ts_param('until', until),
            _str_param('source', source_db),
            _str_param('target', target_db),
        ]
        return [row[0] for row in self.query(sql, params)]

    def lag_summary(self, source_db: str, since: dt.datetime, until: Optional[dt.datetime] = None) -> dict[str, Any]:
        """Event-to-copied lag (logged_at - event_time) percentiles and outcome counts."""
        until = until or dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)
        sql = (
            'SELECT COUNT(*), COUNT(DISTINCT path), '
            'APPROX_QUANTILES(TIMESTAMP_DIFF(logged_at, event_time, MILLISECOND), 100), '
            "COUNTIF(outcome = 'written'), COUNTIF(outcome = 'deleted'), COUNTIF(outcome = 'failed'), "
            'MIN(event_time), MAX(event_time), APPROX_QUANTILES(copy_ms, 100) '
            f'FROM {self.fqtn} WHERE event_time >= @since AND event_time < @until AND source_db = @source '
            "AND outcome IN ('written', 'deleted', 'failed')"
        )
        params = [_ts_param('since', since), _ts_param('until', until), _str_param('source', source_db)]
        rows = list(self.query(sql, params))
        if not rows:
            return {}
        r = rows[0]

        def q(cells: Any, pct: int) -> Optional[int]:
            if not cells:
                return None
            values = [c['v'] if isinstance(c, dict) else c for c in cells]
            v = values[min(pct, len(values) - 1)]
            return int(v) if v is not None else None

        return {
            'rows': int(r[0]),
            'paths': int(r[1]),
            'lag_ms_p50': q(r[2], 50),
            'lag_ms_p95': q(r[2], 95),
            'lag_ms_p99': q(r[2], 99),
            'lag_ms_max': q(r[2], 100),
            'written': int(r[3]),
            'deleted': int(r[4]),
            'failed': int(r[5]),
            'first_event': _bq_time(r[6]),
            'last_event': _bq_time(r[7]),
            'copy_ms_p50': q(r[8], 50),
            'copy_ms_p99': q(r[8], 99),
        }


def _checked(data: dict[str, Any]) -> dict[str, Any]:
    """Raise when a query response carries a job error, even with HTTP 200."""
    error = data.get('errorResult') or (data.get('status') or {}).get('errorResult')
    if error or data.get('errors'):
        raise RuntimeError(f'query failed: {error or data.get("errors")}')
    return data


def _bq_time(cell: Any) -> Optional[str]:
    """BigQuery REST returns TIMESTAMP cells as epoch seconds in a string."""
    if cell is None:
        return None
    return rfc3339(dt.datetime.fromtimestamp(float(cell), dt.timezone.utc))


def _ts_param(name: str, value: dt.datetime) -> dict[str, Any]:
    return {
        'name': name,
        'parameterType': {'type': 'TIMESTAMP'},
        'parameterValue': {'value': rfc3339(value)},
    }


def _str_param(name: str, value: str) -> dict[str, Any]:
    return {'name': name, 'parameterType': {'type': 'STRING'}, 'parameterValue': {'value': value}}


class GroupCommitLog:
    """Batch concurrent ``append`` calls into one ``insert`` per flush window.

    ``append`` blocks until the row's batch is stored and raises if that insert
    failed, so the HTTP handler can return 503 and let Eventarc redeliver.
    """

    def __init__(
        self,
        insert: Callable[[Sequence[LogRow]], None],
        max_rows: int = 500,
        max_wait_s: float = 0.2,
        clock: Callable[[], float] = time.monotonic,
        flushers: int = 4,
    ) -> None:
        self._insert = insert
        self._max_rows = max_rows
        self._max_wait_s = max_wait_s
        self._clock = clock
        self._lock = threading.Condition()
        self._pending: list[tuple[LogRow, '_Slot']] = []
        self._first_at: Optional[float] = None
        self._closed = False
        self._threads = [
            threading.Thread(target=self._run, name=f'cdc-log-flush-{i}', daemon=True) for i in range(max(1, flushers))
        ]
        for thread in self._threads:
            thread.start()

    def append(self, row: LogRow, timeout: float = 60.0) -> None:
        slot = _Slot()
        with self._lock:
            if self._closed:
                raise RuntimeError('change log closed')
            self._pending.append((row, slot))
            if self._first_at is None:
                self._first_at = self._clock()
            if len(self._pending) >= self._max_rows:
                self._lock.notify_all()
        if not slot.done.wait(timeout):
            raise TimeoutError('change log flush timed out')
        if slot.error is not None:
            raise slot.error

    def _take(self) -> list[tuple[LogRow, '_Slot']]:
        with self._lock:
            while True:
                if self._pending:
                    due = (self._first_at or 0.0) + self._max_wait_s
                    remaining = due - self._clock()
                    if len(self._pending) >= self._max_rows or remaining <= 0 or self._closed:
                        batch = self._pending[: self._max_rows]
                        self._pending = self._pending[self._max_rows :]
                        self._first_at = self._clock() if self._pending else None
                        return batch
                    self._lock.wait(remaining)
                elif self._closed:
                    return []
                else:
                    self._lock.wait(1.0)

    def _run(self) -> None:
        while True:
            batch = self._take()
            if not batch:
                if self._closed:
                    return
                continue
            error: Optional[BaseException] = None
            try:
                self._insert([row for row, _ in batch])
            except BaseException as exc:  # noqa: BLE001 - handed to every waiter
                logger.warning('change log insert failed for %d row(s): %s', len(batch), exc)
                error = exc
            for _, slot in batch:
                slot.error = error
                slot.done.set()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._lock.notify_all()
        for thread in self._threads:
            thread.join(timeout=30)


class _Slot:
    __slots__ = ('done', 'error')

    def __init__(self) -> None:
        self.done = threading.Event()
        self.error: Optional[BaseException] = None
