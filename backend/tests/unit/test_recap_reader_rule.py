"""A recap says no more of a conversation than its owner is shown."""

from datetime import timedelta

import pytest

from database.conversation_markers import ConversationMarkersUnavailable
from routers import users
from tests.unit.test_recording_reader_visibility import AT, UID, store  # noqa: F401
from tests.unit.test_share_email_reader_rule import CUT, UNCUT, _said, cards, unreadable  # noqa: F401
from utils.conversations.media_disclosure import visible_cards
from utils.other import notifications, recap_window


class _Made(Exception):
    """The recap's input. Nothing after it is of interest here."""


@pytest.fixture
def recap(cards, monkeypatch):
    def made(rows):
        raise _Made([_said(row) for row in rows])

    for module in (users, notifications):
        monkeypatch.setattr(module, 'deserialize_conversations', made)
        monkeypatch.setattr(module.daily_summaries_db, 'get_daily_summary_by_date', lambda *_, **__: None)
    monkeypatch.setattr(recap_window.daily_summaries_db, 'get_daily_summaries', lambda *_, **__: [])
    for name in ('require_generated_compute', 'enforce_chat_quota', 'set_generic_cache', 'delete_generic_cache'):
        monkeypatch.setattr(users, name, lambda *_, **__: None)
    monkeypatch.setattr(users, 'get_generic_cache', lambda *_: None)
    monkeypatch.setattr(users.notification_db, 'get_user_time_zone', lambda uid: None)
    monkeypatch.setattr(users.notification_db, 'get_all_tokens', lambda uid: ['token'])
    monkeypatch.setattr(notifications, 'try_acquire_daily_summary_lock', lambda *_, **__: True)
    monkeypatch.setattr(notifications, 'release_daily_summary_lock', lambda *_: None)


def _refs(**fields):
    return {
        'id': 's',
        'date': '2026-01-01',
        'conversation_refs': [{'id': i} for i in ('card', 'whole', 'gone')],
        **fields,
    }


def _scheduled(current):
    day = AT, AT + timedelta(days=1)
    return notifications._generate_and_store_daily_summary(UID, '2026-01-01', *day, current=current)


def _regenerated(summary, monkeypatch):
    monkeypatch.setattr(users.daily_summaries_db, 'get_daily_summary', lambda *_: summary)
    return users.regenerate_daily_summary('s', uid=UID)


@pytest.mark.parametrize(
    'make',
    [
        pytest.param(lambda _: _scheduled(True), id='the evening recap'),
        pytest.param(lambda _: _scheduled(False), id='a missed day'),
        pytest.param(lambda patch: _regenerated(_refs(), patch), id='made again for its day'),
        pytest.param(
            lambda patch: _regenerated(_refs(coverage_basis=recap_window.COVERAGE_BASIS), patch),
            id='made again from its own conversations',
        ),
        pytest.param(lambda _: users.test_daily_summary(uid=UID), id='asked for as a test'),
    ],
)
def test_a_recap_is_made_from_what_its_owner_is_shown(recap, monkeypatch, make):
    with pytest.raises(_Made) as made:
        make(monkeypatch)
    assert made.value.args[0] == [CUT, UNCUT]


def test_no_recap_is_made_from_conversations_that_cannot_be_checked(recap, unreadable):
    with pytest.raises(ConversationMarkersUnavailable):
        _scheduled(False)


def test_a_recap_holds_what_only_its_owner_is_shown(recap, store):
    store._rows['whole']['v3_recording_ids'] = ['whole-source', 'lost']
    assert visible_cards(UID, [store._rows['whole']]) == []
    with pytest.raises(_Made) as made:
        _scheduled(False)
    assert made.value.args[0] == [CUT, UNCUT]
