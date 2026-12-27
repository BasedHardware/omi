"""A recap can be shared and sent on, so it says no more of a conversation than an app could read."""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from database.conversation_markers import ConversationMarkersUnavailable
from routers import users
from tests.unit.test_recording_reader_visibility import AT, UID, store  # noqa: F401
from tests.unit.test_share_email_reader_rule import CUT, UNCUT, _said, cards, unreadable  # noqa: F401
from utils.conversations import recap_cards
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
    state = SimpleNamespace(released=[], waits=[], waited=[])
    for name in ('require_generated_compute', 'enforce_chat_quota'):
        monkeypatch.setattr(users, name, lambda *_, **__: None)
    monkeypatch.setattr(users, 'set_generic_cache', lambda key, *_, **__: state.waits.append(key))
    monkeypatch.setattr(users, 'delete_generic_cache', lambda key: state.waits.remove(key) or state.waited.append(key))
    monkeypatch.setattr(users, 'get_generic_cache', lambda *_: None)
    monkeypatch.setattr(users.notification_db, 'get_user_time_zone', lambda uid: None)
    monkeypatch.setattr(users.notification_db, 'get_all_tokens', lambda uid: ['token'])
    monkeypatch.setattr(notifications, 'try_acquire_daily_summary_lock', lambda *_, **__: True)
    monkeypatch.setattr(notifications, 'release_daily_summary_lock', lambda uid, day: state.released.append(day))
    return state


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
def test_a_recap_is_made_from_what_an_app_could_read(recap, monkeypatch, make):
    with pytest.raises(_Made) as made:
        make(monkeypatch)
    assert made.value.args[0] == [CUT, UNCUT]


@pytest.mark.parametrize('current', [True, False])
def test_no_recap_is_made_from_conversations_that_cannot_be_checked(recap, unreadable, current):
    with pytest.raises(ConversationMarkersUnavailable):
        _scheduled(current)
    assert recap.released == ['2026-01-01']  # The next tick may try again.


@pytest.mark.parametrize('basis', [None, recap_window.COVERAGE_BASIS])
def test_a_recap_that_could_not_be_made_again_can_be_asked_for_at_once(recap, unreadable, monkeypatch, basis):
    with pytest.raises(ConversationMarkersUnavailable):
        _regenerated(_refs(coverage_basis=basis), monkeypatch)
    assert recap.waits == [] and recap.waited == [f'daily_summary_regen:{UID}:s']


def _shown(cards):
    return [_said(card) for card in recap_window.as_shown(UID, cards('card', 'whole', 'gone'))]


def test_a_recap_leaves_out_what_only_its_owner_is_shown(cards, store):
    store._rows['whole']['v3_recording_ids'] = ['whole-source', 'lost']
    assert visible_cards(UID, cards('whole'), owner=True) and _shown(cards) == [CUT]


@pytest.mark.parametrize('kind', [{'kind': 'media'}, {'home_hidden': True}, {'content_kind': 'noise'}])
def test_a_reduced_conversation_stays_the_kind_it_was(cards, store, kind):
    store._rows['card'].update(kind)
    assert _shown(cards) == [UNCUT]
    store._rows['card']['user_title'] = 'kept by its owner'
    assert _shown(cards) == [CUT, UNCUT]


def test_the_kind_of_a_whole_conversation_is_left_to_the_recap(cards, store):
    store._rows['whole']['kind'] = 'media'
    assert _shown(cards) == [CUT, UNCUT]


def test_a_locked_conversation_costs_a_recap_nothing(cards, store, monkeypatch):
    store._rows['card'].update(is_locked=True, v3_recording_ids=[f'lost-{n}' for n in range(1001)])
    read, get_all = [], store.get_all
    monkeypatch.setattr(store, 'get_all', lambda refs, *a, **k: read.extend(refs) or get_all(refs, *a, **k))
    assert [card['id'] for card in recap_window.as_shown(UID, cards('card', 'whole'))] == ['card', 'whole']
    assert read and not [ref.path for ref in read if 'lost' in ref.path]


def test_a_recap_that_needs_too_many_reads_is_not_made(cards, monkeypatch):
    monkeypatch.setattr(recap_cards, 'MAX_DOCUMENTS', 3)
    with pytest.raises(ConversationMarkersUnavailable) as refused:
        _shown(cards)
    assert refused.value.budget_or_timeout


# The tasks it lists.


def _task(cid):
    return {'id': f'of {cid}', 'conversation_id': cid, 'description': 'synthetic'}


def test_a_recap_lists_the_tasks_of_what_it_shows_whole(cards, store, monkeypatch):
    monkeypatch.setattr(
        recap_window.conversations_db,
        'get_conversations_by_id_without_photos',
        lambda uid, ids, include_discarded: cards(
            *(cid for cid in ids if cid in store._rows and (include_discarded or not store._rows[cid]['discarded']))
        ),
    )
    store._rows['whole']['discarded'] = True
    tasks = [_task(cid) for cid in ('card', 'whole', 'gone', 'never stored', None)]
    assert [task['id'] for task in recap_window.tasks_as_shown(UID, tasks)] == ['of whole', 'of None']
    store._rows['whole']['is_locked'] = True
    assert [task['id'] for task in recap_window.tasks_as_shown(UID, tasks)] == ['of None']


def test_tasks_of_no_conversation_cost_a_recap_nothing(cards, unreadable):
    assert recap_window.tasks_as_shown(UID, [_task(None)]) == [_task(None)]
