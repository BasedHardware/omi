"""Margin 50 row #20: a conversation the v3 builder creates stores has_photos False.

database.helpers.with_photos skips the photos subcollection query only when the stored row says
``has_photos: False``; builder-created rows never carried it, so every later read of them paid one query.
"""

from database import conversations_v3 as store
from tests.unit import test_conversations_v3_commit_readback as readback

# Shared fixture and helpers from the commit readback suite (pytest finds fixtures by module attribute).
strict, UID, commit, planned = readback.strict, readback.UID, readback.commit, readback.planned


def stored(client, cid):
    return client.rows[('users', UID, 'conversations', cid)]


def test_new_rows_store_no_photos_marker(strict, monkeypatch):
    monkeypatch.delenv('CONVERSATIONS_V3_NEW_ROW_PHOTO_MARKER', raising=False)
    commit(strict, planned(2, text_bytes=10))
    assert [stored(strict, f'c{i}')['has_photos'] for i in range(2)] == [False, False]


def test_planned_marker_is_kept(strict, monkeypatch):
    monkeypatch.delenv('CONVERSATIONS_V3_NEW_ROW_PHOTO_MARKER', raising=False)
    rows = planned(1, text_bytes=10)
    rows[0]['has_photos'] = True
    commit(strict, rows)
    assert stored(strict, 'c0')['has_photos'] is True


def test_kill_switch_restores_unmarked_rows(strict, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_NEW_ROW_PHOTO_MARKER', 'off')
    commit(strict, planned(1, text_bytes=10))
    assert 'has_photos' not in stored(strict, 'c0')


def test_recording_source_is_not_marked(strict, monkeypatch):
    # Only documents this commit creates get the marker; the existing source recording is left alone.
    monkeypatch.delenv('CONVERSATIONS_V3_NEW_ROW_PHOTO_MARKER', raising=False)
    commit(strict, planned(1, text_bytes=10))
    assert 'has_photos' not in strict.rows[('users', UID, 'conversations', 'r')]
    assert store.new_row_photo_marker_enabled() is True
