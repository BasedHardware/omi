from types import SimpleNamespace
from unittest.mock import MagicMock

from database import conversations as db


def test_metadata_projection_is_opt_in_and_legacy_inline_pixels_survive():
    client = MagicMock()
    photos = client.collection().document().collection().document().collection()
    inline = {'id': 'legacy', 'base64': 'aW1hZ2U='}
    photos.stream.return_value = [SimpleNamespace(to_dict=lambda: inline)]
    assert db.get_conversation_photos('u', 'c', firestore_client=client) == [inline]
    photos.select.assert_not_called()
    photos.limit.assert_not_called()

    metadata = {'id': 'frame', 'data_protection_level': 'enhanced', 'storage_id': 'object'}
    projected = photos.select.return_value
    projected.limit.return_value.stream.return_value = [SimpleNamespace(to_dict=lambda: metadata)]
    assert db.get_conversation_photos('u', 'c', include_pixels=False, limit=1, firestore_client=client) == [metadata]
    photos.select.assert_called_once_with(
        ['id', 'storage_id', 'content_type', 'description', 'created_at', 'discarded', 'data_protection_level']
    )
    projected.limit.assert_called_once_with(1)


def test_deletion_fetches_references_only(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(db, 'db', client)
    photos = client.collection().document().collection().document().collection()
    photos.select.return_value.stream.return_value = [SimpleNamespace(reference='ref')]
    assert db.delete_conversation_photos('u', 'c') == 1
    photos.select.assert_called_once_with([])
    client.batch().delete.assert_called_once_with('ref')
    client.batch().commit.assert_called_once_with()
