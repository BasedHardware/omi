"""Read attribution for the synthetic ordinary-sync replay."""

from collections import Counter
import sys
from threading import Lock


class ReadSources:
    def __init__(self):
        self._counts = Counter()
        self._lock = Lock()

    def record(self, resource, call_site):
        _, separator, path = (resource or '').partition('/documents/')
        with self._lock:
            self._counts[path if separator else '', call_site] += 1

    def rows(self):
        with self._lock:
            return [
                {'path': path, 'call_site': site, 'count': count}
                for (path, site), count in sorted(self._counts.items())
            ]


def python_read_site():
    frame = sys._getframe(1)
    while frame:
        module = frame.f_globals.get('__name__', '')
        if module.split('.')[0] in {'database', 'utils', 'routers', 'llm_gateway', 'testing'} and module not in {
            'database.firestore_document_probe',
            'testing.finalization_replay.metrics',
            __name__,
        }:
            return f'{module}::{frame.f_code.co_qualname}'
        frame = frame.f_back
    return ''


def attributed(rows, count):
    return sum(row['count'] for row in rows) == count and all(
        row['path'].strip() and all(row['call_site'].partition('::')) and row['count'] > 0 for row in rows
    )
