"""Compact readers that have only a stored display or an excerpt."""

from database import home_feed, processing_attention
from tests.unit.test_home_feed import conversation, drain, store as store
from tests.unit.test_pending_work import CONV_PATH, UID, attention_query, create_item, database as database


def test_compact_home_withholds_display_until_review(store):
    store.put('users/u/conversations/c', conversation(v3_list_review=True, user_title='Heading'))
    drain(store)
    (card,) = home_feed.feed('u', firestore_client=store)['items']
    assert card['detail_id'] == 'c'
    assert not any(card[field] for field in ('title', 'preview', 'emoji', 'summary_available'))


def test_pending_work_keeps_status_without_copied_title(database, monkeypatch):
    database.rows[CONV_PATH].update(v3_list_review=True, user_title='Heading')
    item = create_item(database)
    attention_query(database, monkeypatch, [item])
    (shown,) = processing_attention.list_items(UID, firestore_client=database)
    assert shown['id'] == item and shown['title'] is None
