"""Focus-session days are the user's calendar day, not UTC's (#15161).

GET /v1/focus-sessions and /v1/focus-stats scope ``created_at`` to midnight in
the requesting user's stored zone. Under UTC midnight, a Los Angeles session at
21:00 local (04:00 UTC the next morning) fell on the following day's list and
was missing from the day's totals, while a session at 20:00 local on the 19th
(03:00 UTC on the 20th) showed up on the 20th instead.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import database.focus_sessions as focus_db

LA = ZoneInfo('America/Los_Angeles')
# The user checks the app at 21:30 local on 2026-09-20 (04:30 UTC on the 21st).
CHECK_INSTANT = datetime(2026, 9, 21, 4, 30, tzinfo=timezone.utc)


class _FakeDoc:
    def __init__(self, doc_id, payload):
        self.id = doc_id
        self._payload = payload

    def to_dict(self):
        return self._payload


_SESSIONS = [
    # 21:00 local on 2026-09-20 in Los Angeles == 04:00 UTC on 2026-09-21.
    _FakeDoc(
        'sess-la-evening',
        {
            'status': 'focused',
            'app_or_site': 'Xcode',
            'description': 'Late deep work',
            'created_at': datetime(2026, 9, 21, 4, 0, tzinfo=timezone.utc),
            'duration_seconds': 1800,
        },
    ),
    # 20:00 local on 2026-09-19 in Los Angeles == 03:00 UTC on 2026-09-20.
    _FakeDoc(
        'sess-utc-morning',
        {
            'status': 'distracted',
            'app_or_site': 'YouTube',
            'description': 'Distracted the previous local evening',
            'created_at': datetime(2026, 9, 20, 3, 0, tzinfo=timezone.utc),
            'duration_seconds': 300,
        },
    ),
]


class _FakeQuery:
    """Applies the created_at window the production query asked Firestore for."""

    def __init__(self, docs, filters):
        self._docs = docs
        self._filters = list(filters)

    def where(self, filter=None):
        return _FakeQuery(self._docs, self._filters + [filter])

    def offset(self, value):
        return self

    def limit(self, value):
        return self

    def stream(self):
        kept = []
        for doc in self._docs:
            created_at = doc.to_dict()['created_at']
            if all(self._matches(created_at, f) for f in self._filters):
                kept.append(doc)
        return sorted(kept, key=lambda d: d.to_dict()['created_at'], reverse=True)

    @staticmethod
    def _matches(value, flt):
        if flt.field_path != 'created_at':
            return True
        if flt.op_string == '>=':
            return value >= flt.value
        if flt.op_string == '<':
            return value < flt.value
        raise AssertionError(f'unexpected filter operator {flt.op_string!r}')


class _FakeCollection:
    def __init__(self, docs):
        self._docs = docs

    def order_by(self, field, direction=None):
        return _FakeQuery(self._docs, [])


def test_focus_sessions_and_stats_scope_to_the_users_local_day(monkeypatch):
    monkeypatch.setenv('ENCRYPTION_SECRET', 'x' * 32)
    import database.notifications as notifications_db
    import routers.focus_sessions as focus_router

    # The stored user zone drives the day boundary.
    monkeypatch.setattr(notifications_db, 'resolve_user_timezone', lambda uid: 'America/Los_Angeles')
    monkeypatch.setattr(focus_db, '_user_col', lambda uid, collection, client=None: _FakeCollection(_SESSIONS))

    class _FixedNow(datetime):
        @classmethod
        def now(cls, tz=None):
            return CHECK_INSTANT if tz is None else CHECK_INSTANT.astimezone(tz)

    monkeypatch.setattr(focus_db, 'datetime', _FixedNow)

    listed = focus_router.get_focus_sessions(limit=100, offset=0, date='2026-09-20', uid='uid-la')
    # The 21:00 local session belongs to the 20th; the 03:00 UTC one does not.
    assert [session.id for session in listed] == ['sess-la-evening']

    stats = focus_router.get_focus_stats(date=None, uid='uid-la')
    assert stats['date'] == '2026-09-20'
    assert stats['session_count'] == 1
    assert stats['focused_count'] == 1
    assert stats['focused_minutes'] == 30
    assert stats['distracted_count'] == 0

    previous_day = focus_router.get_focus_stats(date='2026-09-19', uid='uid-la')
    assert previous_day['distracted_count'] == 1
    assert previous_day['session_count'] == 1

    # An undated list keeps its old behavior and never resolves the zone.
    zone_lookups = []
    monkeypatch.setattr(
        notifications_db, 'resolve_user_timezone', lambda uid: zone_lookups.append(uid) or 'America/Los_Angeles'
    )
    undated = focus_router.get_focus_sessions(limit=100, offset=0, date=None, uid='uid-la')
    assert [session.id for session in undated] == ['sess-la-evening', 'sess-utc-morning']
    assert zone_lookups == []
