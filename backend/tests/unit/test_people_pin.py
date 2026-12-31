from datetime import datetime, timezone


from database import people as people_db
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

NOW = datetime(2026, 9, 30, 12, tzinfo=timezone.utc)
PATH = ('users', 'u', 'people', 'p1')


def test_pin_and_unpin_stamp_pinned_at():
    store = StrictFirestore()
    store.rows[PATH] = {'id': 'p1', 'name': 'Maya Chen'}
    pinned = people_db.set_person_pinned('u', 'p1', True, now=NOW, firestore_client=store)
    assert pinned.pinned is True and pinned.pinned_at == NOW
    assert store.rows[PATH]['pinned'] is True and store.rows[PATH]['pinned_at'] == NOW
    # Pinning again is a no-op that keeps the original timestamp.
    later = datetime(2026, 10, 1, tzinfo=timezone.utc)
    assert people_db.set_person_pinned('u', 'p1', True, now=later, firestore_client=store).pinned_at == NOW
    unpinned = people_db.set_person_pinned('u', 'p1', False, now=later, firestore_client=store)
    assert unpinned.pinned is False and store.rows[PATH]['pinned_at'] is None
    assert people_db.set_person_pinned('u', 'missing', True, firestore_client=store) is None


def test_pin_cannot_access_another_users_person():
    store = StrictFirestore()
    store.rows[PATH] = {'id': 'p1', 'name': 'Maya Chen'}
    assert people_db.set_person_pinned('other', 'p1', True, firestore_client=store) is None
    assert 'pinned' not in store.rows[PATH]
