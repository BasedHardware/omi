"""Statement deltas from a separate observer database on the private cluster."""

from contextlib import contextmanager
import json
import os
import re
import subprocess

_DATABASES = {'python_frozen': 'batch_python_frozen', 'python_base': 'batch_python_base', 'go': 'batch_go'}
_SNAPSHOT = """
SELECT json_build_object(
    'epoch', info.stats_reset,
    'dealloc', info.dealloc,
    'commit', db.xact_commit,
    'rollback', db.xact_rollback,
    'query', COALESCE((
        SELECT json_object_agg(queryid, json_build_array(calls, rows))
        FROM (
            SELECT queryid, sum(calls) AS calls, sum(rows) AS rows
            FROM pg_stat_statements
            WHERE dbid = db.datid AND toplevel
            GROUP BY queryid
        ) AS fingerprints
    ), '{}'::json)
)
FROM pg_stat_statements_info AS info
CROSS JOIN pg_stat_database AS db
WHERE db.datname = :'side_db';
"""


class PostgresMeter:
    def __init__(self, side: str):
        self._db = _DATABASES[side]
        self._socket = os.environ['BATCH_METER_SOCKET']
        if not re.fullmatch(r'/tmp/batch-meter\.[a-zA-Z0-9]+', self._socket):
            raise ValueError('Postgres meter requires with-metered-postgres.sh')
        self._psql = os.environ['BATCH_METER_PSQL']
        self.url = f'postgresql://postgres@/{self._db}?host={self._socket}'
        self._active = False
        self._delta = None

    def _snapshot(self):
        result = subprocess.run(
            [
                self._psql,
                '-XAt',
                '-v',
                'ON_ERROR_STOP=1',
                '-v',
                f'side_db={self._db}',
                '--dbname',
                f'postgresql://postgres@/postgres?host={self._socket}',
            ],
            input=_SNAPSHOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return json.loads(result.stdout)

    @contextmanager
    def window(self):
        """Seed before entry and close product sessions before exit to publish xact stats."""
        if self._active:
            raise RuntimeError('Postgres measurement already active')
        self._delta = None
        before = self._snapshot()
        self._active = True
        try:
            yield
        except BaseException:
            self._active = False
            raise
        else:
            self._active = False
            self._delta = _difference(before, self._snapshot())

    def snapshot(self):
        if self._delta is None or self._active:
            raise RuntimeError('Postgres snapshot requires a completed window')
        return self._delta


def _difference(before, after):
    if (before['epoch'], before['dealloc']) != (after['epoch'], after['dealloc']):
        raise RuntimeError('pg_stat_statements reset or evicted fingerprints during replay')
    if before['query'].keys() - after['query'].keys():
        raise RuntimeError('Postgres fingerprints disappeared during replay')
    fingerprints = []
    for fingerprint, (calls, rows) in after['query'].items():
        old_calls, old_rows = before['query'].get(fingerprint, (0, 0))
        if calls < old_calls or rows < old_rows or (calls == old_calls and rows != old_rows):
            raise RuntimeError('Postgres statement counters regressed during replay')
        if calls > old_calls:
            fingerprints.append({'query_id': fingerprint, 'statements': calls - old_calls, 'rows': rows - old_rows})
    fingerprints.sort(key=lambda row: (-row['statements'], row['query_id']))
    commits = after['commit'] - before['commit']
    rollbacks = after['rollback'] - before['rollback']
    if commits < 0 or rollbacks < 0:
        raise RuntimeError('Postgres transaction counters regressed during replay')
    return {
        'statements': sum(row['statements'] for row in fingerprints),
        'rows': sum(row['rows'] for row in fingerprints),
        'committed_transactions': commits,
        'rolled_back_transactions': rollbacks,
        'top_fingerprints': fingerprints[:10],
    }
