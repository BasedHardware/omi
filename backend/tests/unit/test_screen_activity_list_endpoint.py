"""Firestore bounds for screen activity reads."""

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from datetime import datetime  # noqa: E402

from database import screen_activity as screen_activity_db  # noqa: E402


class _RecordingFirestore:
    """Minimal Firestore stand-in that records the range filters a query applies."""

    def __init__(self, filters):
        self._filters = filters

    def collection(self, *a, **k):
        return self

    def document(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def where(self, filter=None, **k):
        self._filters.append((filter.field_path, filter.op_string, filter.value))
        return self

    def limit(self, *a, **k):
        return self

    def stream(self):
        return iter(())


def test_single_day_query_applies_exact_day_firestore_boundaries(monkeypatch):
    filters = []
    monkeypatch.setattr(screen_activity_db, 'db', _RecordingFirestore(filters))
    screen_activity_db.get_screen_activity('u1', datetime(2026, 7, 3), datetime(2026, 7, 3, 23, 59, 59, 999999))

    ts_bounds = {op: val for (field, op, val) in filters if field == 'timestamp'}
    assert ts_bounds['>='] == '2026-07-03 00:00:00.000'
    # inclusive same-day end; must not reach 2026-07-04
    assert ts_bounds['<='] == '2026-07-03 23:59:59.999'
