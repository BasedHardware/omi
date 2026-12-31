"""Bounded goal reads must retain legacy goals without creation dates."""

import database.goals as goals_db_module


class _FakeDoc:
    def __init__(self, doc_id, payload):
        self.id = doc_id
        self._payload = payload

    def to_dict(self):
        return dict(self._payload)


class _FakeCollection:
    """Streams the given docs; records whether a query-level order/limit was pushed down
    (it must NOT be — that is the legacy-goal-dropping shape this fix avoids)."""

    def __init__(self, docs, calls):
        self._docs = docs
        self.calls = calls

    def collection(self, _name):
        return self

    def document(self, _name):
        return self

    def where(self, **kwargs):
        self.calls.append(('where', kwargs))
        return self

    def order_by(self, field, direction=None):
        self.calls.append(('order_by', field, direction))
        return self

    def limit(self, count):
        self.calls.append(('limit', count))
        return self

    def stream(self):
        return iter(self._docs)


def _docs(count):
    from datetime import datetime, timedelta, timezone

    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        _FakeDoc(
            f'g{index}',
            {'created_at': base + timedelta(days=index), 'is_active': True, 'status': 'background'},
        )
        for index in range(count)
    ]


def test_get_all_goals_bounded_page_is_the_newest_goals():
    calls = []
    client = _FakeCollection(_docs(50), calls)

    result = goals_db_module.get_all_goals('u1', include_inactive=True, limit=5, firestore_client=client)

    # Newest first: the docs were streamed oldest-first, so the page must be the LAST five
    # ids in reverse creation order — proving the sort ran before the slice.
    assert [g['id'] for g in result] == ['g49', 'g48', 'g47', 'g46', 'g45']
    # And the bound was never pushed into the query, where order_by('created_at') would
    # exclude legacy goals lacking the field.
    assert not any(call[0] in ('order_by', 'limit') for call in calls)


def test_get_all_goals_keeps_legacy_goals_without_created_at():
    calls = []
    dated = _docs(3)
    legacy = _FakeDoc('legacy', {'is_active': True, 'status': 'background'})  # no created_at
    client = _FakeCollection(dated + [legacy], calls)

    result = goals_db_module.get_all_goals('u1', include_inactive=True, limit=10, firestore_client=client)

    # The dateless legacy goal is retained (a query-level order_by would have dropped it)
    # and sorts deterministically last.
    assert [g['id'] for g in result] == ['g2', 'g1', 'g0', 'legacy']


def test_get_all_goals_bounds_still_apply_over_legacy_goals():
    client = _FakeCollection(_docs(2) + [_FakeDoc('legacy', {'is_active': True, 'status': 'background'})], [])

    result = goals_db_module.get_all_goals('u1', include_inactive=True, limit=2, firestore_client=client)

    # Dated goals fill the page first; the dateless one only appears when room remains.
    assert [g['id'] for g in result] == ['g1', 'g0']


def test_get_all_goals_stays_unbounded_for_existing_callers():
    calls = []
    client = _FakeCollection(_docs(50), calls)

    result = goals_db_module.get_all_goals('u1', include_inactive=True, firestore_client=client)

    assert not any(call[0] in ('limit', 'order_by') for call in calls)
    assert len(result) == 50
