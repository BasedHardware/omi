"""Released list readers and account erasure after list projection retirement."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import batch_pipeline_purge, user_data_deletion
from database.enrichment_outbox_schema import ENRICHMENT_OUTBOX_COLLECTION
from database import owner_data_registry


@pytest.fixture(autouse=True)
def _no_declared_root_stores(monkeypatch):
    # The fakes here model users/{uid} only; test_owner_data_registry_emulator covers the declared stores.
    monkeypatch.setattr(owner_data_registry, 'owner_stores', lambda: ())


def test_account_erasure_clears_retired_list_data_even_when_user_root_is_missing(monkeypatch):
    rows = {
        'list_serving_versions': {'conversations': {}, 'action_items': {}},
        'conversation_list_rows': {'one': {}},
        'action_item_list_rows': {'one': {}},
        'conversations': {'one': {}},
        'action_items': {'one': {}},
        'recording_facts': {'fact': {'conversation_id': 'one'}},
    }

    deleted = []

    def delete(name, key):
        deleted.append((name, key))
        rows.get(name, {}).pop(key, None)

    def collection(name):
        return SimpleNamespace(
            id=name,
            document=lambda key: SimpleNamespace(delete=lambda: delete(name, key)),
            list_documents=lambda: (SimpleNamespace(id=key) for key in rows.get(name, ())),
        )

    root = SimpleNamespace(
        id='owner',
        get=lambda: SimpleNamespace(exists=False),
        collection=collection,
        collections=lambda: [SimpleNamespace(id=name) for name in rows],
    )
    client = SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda key: root))
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda uid: None)
    monkeypatch.setattr(user_data_deletion, '_creator_owned_apps', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, '_creator_drafts', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'reviewed_app_ids_by_uid', lambda _uid, _client: [])
    outbox = MagicMock()

    def data_plane_collection(name):
        if name == ENRICHMENT_OUTBOX_COLLECTION:
            return outbox
        return SimpleNamespace(
            document=lambda key: SimpleNamespace(
                collections=lambda: [],
                delete=lambda: None,
                collection=lambda _: SimpleNamespace(list_documents=lambda: []),
            )
        )

    monkeypatch.setattr(
        user_data_deletion,
        'get_data_plane_firestore_client',
        lambda: SimpleNamespace(
            collection=data_plane_collection,
            get_all=lambda refs, *, field_paths: iter(()),
        ),
    )
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_a: None)
    monkeypatch.setattr(user_data_deletion, 'read_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset())

    def recursive(subcollection, **kwargs):
        rows[subcollection.id].clear()

    retirements = []
    monkeypatch.setattr(
        user_data_deletion,
        'purge_finalization_jobs',
        lambda uid, client: retirements.append((uid, client)),
    )
    monkeypatch.setattr(user_data_deletion, 'purge_keyed_notes_attempts', lambda uid, data_plane: None)
    monkeypatch.setattr(user_data_deletion, 'purge_selfheal_pilot_rows', lambda uid, client: None)
    assert user_data_deletion.purge_user_subtree('owner', client, recursive)['status'] == 'ok'
    assert retirements == [('owner', client)]
    assert all(not values for values in rows.values())
    assert ('list_serving_versions', 'conversations') in deleted
    assert ('list_serving_versions', 'action_items') in deleted
