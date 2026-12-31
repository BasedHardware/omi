"""Firestore bounds for screen activity reads."""

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

from database import screen_activity as screen_activity_db  # noqa: E402


class _RecordingFirestore:
    """Minimal Firestore stand-in that records the range filters a query applies."""

    def __init__(self, filters, rows=()):
        self._filters = filters
        self.rows = rows
        self.requested_limit = None
        self.collection_names = []

    def collection(self, *a, **k):
        self.collection_names.append(a[0])
        return self

    def document(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def where(self, filter=None, **k):
        self._filters.append((filter.field_path, filter.op_string, filter.value))
        return self

    def limit(self, count):
        self.requested_limit = count
        return self

    def stream(self):
        return iter(
            SimpleNamespace(id=str(index), to_dict=lambda row=row: dict(row))
            for index, row in enumerate(self.rows[: self.requested_limit])
        )


def test_summary_single_day_applies_exact_day_firestore_boundaries(monkeypatch):
    filters = []
    monkeypatch.setattr(screen_activity_db, 'db', _RecordingFirestore(filters))
    screen_activity_db.get_screen_activity_summary('u1', datetime(2026, 7, 3), datetime(2026, 7, 3, 23, 59, 59, 999999))

    ts_bounds = {op: val for (field, op, val) in filters if field == 'timestamp'}
    assert ts_bounds['>='] == '2026-07-03 00:00:00.000'
    # inclusive same-day end; must not reach 2026-07-04
    assert ts_bounds['<='] == '2026-07-03 23:59:59.999'


@pytest.mark.parametrize('row_count', [0, 2, 5000, 5001])
def test_summary_preserves_sample_coverage_and_excludes_lookahead(monkeypatch, row_count):
    # Synthetic uneven observations: neither row counts nor first/last bounds measure usage.
    rows = [
        {'appName': 'Editor', 'timestamp': '2026-07-03 01:00:00.000', 'windowTitle': 'Example'}
        for _ in range(min(row_count, 5000))
    ]
    if rows:
        rows[-1]['timestamp'] = '2026-07-03 12:00:00.000'
    if row_count > 5000:
        rows.append({'appName': 'Later app', 'timestamp': '2026-07-03 23:00:00.000'})
    client_db = _RecordingFirestore([], rows)
    monkeypatch.setattr(screen_activity_db, 'db', client_db)
    result = screen_activity_db.get_screen_activity_summary(
        'u1', datetime(2026, 7, 3), datetime(2026, 7, 3, 23, 59, 59, 999999)
    )
    assert result['total_screenshots'] == min(row_count, 5000)
    assert result['coverage'] == {
        'source': 'synced_screen_activity',
        'row_limit': 5000,
        'truncated': row_count > 5000,
        'first_observed_at': '2026-07-03 01:00:00.000' if rows else None,
        'last_observed_at': '2026-07-03 12:00:00.000' if rows else None,
        'capture_completeness': 'unknown',
        'devices': (
            [
                {
                    'device_id': 'unknown',
                    'first_observed_at': '2026-07-03 01:00:00.000',
                    'last_observed_at': '2026-07-03 12:00:00.000',
                    'synced_through': None,
                }
            ]
            if rows
            else []
        ),
    }
    assert client_db.requested_limit == 5001
    assert client_db.collection_names == ['users', 'screen_activity']
    assert 'Later app' not in result['apps']
    assert sum(app['count'] for app in result['apps'].values()) == min(row_count, 5000)
