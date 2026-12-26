"""Regression: publishing a private app must not orphan its keyed data.

`update_app_visibility_in_db` used to delete the app document and recreate it
under a new ULID when a '-private' id went public. Firestore has no cascades, so
`apps/{id}/reviews`, `apps/{id}/api_keys`, usage history, per-user installed
entries, and the Redis reviews mirror stayed keyed to the dead id — every
integration 401'd and ratings reset.

The fix updates `private` in place: the document id never changes, so every
subcollection and mirror keeps resolving.
"""

import pytest

from database import apps
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


@pytest.mark.parametrize('private', [True, False])
def test_visibility_preserves_document_and_children(monkeypatch, private):
    key = ('plugins_data', 'app-private')
    child = (*key, 'reviews', 'user')
    db = StrictFirestore({key: dict(id=key[1], uid='owner', private=not private, name='App'), child: {'score': 4}})
    monkeypatch.setattr(apps, 'get_firestore_client', lambda: db)
    apps.update_app_visibility_in_db(key[1], private)
    assert db.rows[key]['private'] is private
    assert db.rows[key]['uid'] == 'owner'
    assert db.rows[child] == {'score': 4}
    assert not db.transactions[0].deletes
    assert db.rows['marketplace_drafts', key[1]]['status'] == ('private' if private else 'under-review')
