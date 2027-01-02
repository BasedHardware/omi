"""The tasks a recap lists are those of conversations that an app could read whole."""

from unittest.mock import Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import conversation_markers, conversations as conversations_db
from database.conversation_markers import ConversationMarkersUnavailable
from database.transcript_pointer import MultipartPointerReadExpired
from routers import users
from tests.unit.test_recap_reader_rule import _refs, _regenerated, recap  # noqa: F401
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from tests.unit.test_share_email_reader_rule import cards, unreadable  # noqa: F401
from utils.conversations import outgoing, recap_cards
from utils.conversations.media_disclosure import visible_cards
from utils.other import recap_window
from utils.other.list_budget import ListReadBudget


def _task(cid):
    return {'id': f'of {cid}', 'conversation_id': cid, 'description': 'synthetic'}


def test_a_recap_lists_the_tasks_of_what_it_shows_whole(cards, store, monkeypatch):
    monkeypatch.setattr(
        conversations_db,
        'get_conversations_by_id_without_photos',
        lambda uid, ids, include_discarded, read_budget, markers_asked_later, verify_transcript: cards(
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


def _sourced(name, *sources, cid=None):
    refs = [{'kind': 'conversation', 'id': key} for key in sources]
    return {'id': name, 'conversation_id': cid, 'description': 'synthetic', 'provenance': refs}


def test_a_recap_checks_the_other_sources_of_a_task_like_the_task_list(monkeypatch, source_documents):
    asked = []
    monkeypatch.setattr(
        conversation_markers, 'deleted_ids', lambda uid, ids, **_: asked.extend(ids) or {'gone'} & set(ids)
    )
    tasks = [
        _sourced('one', 'gone'),
        _sourced('two', 'gone', 'there'),
        _sourced('made by hand'),
        _sourced('three', 'there'),
    ]
    assert [task['id'] for task in recap_window.tasks_as_shown(UID, tasks)] == ['two', 'made by hand', 'three']
    assert set(asked) == {'gone', 'there'}


def test_a_recap_stops_when_the_other_sources_cannot_be_checked(monkeypatch):
    monkeypatch.setattr(conversation_markers, 'deleted_ids', Mock(side_effect=ConversationMarkersUnavailable()))
    with pytest.raises(ConversationMarkersUnavailable):
        recap_window.tasks_as_shown(UID, [_sourced('one', 'gone')])


@pytest.mark.parametrize('error', [ServiceUnavailable('synthetic'), MultipartPointerReadExpired('synthetic')])
def test_tasks_whose_conversations_cannot_be_read_stop_the_recap(monkeypatch, error):
    monkeypatch.setattr(conversations_db, 'get_conversations_by_id_without_photos', Mock(side_effect=error))
    with pytest.raises(ConversationMarkersUnavailable):
        recap_window.tasks_as_shown(UID, [_task('whole')])


def test_the_tasks_of_a_recap_share_one_limit_of_reads(cards, monkeypatch):
    budgets = []

    def read(uid, ids, include_discarded, read_budget, markers_asked_later, verify_transcript):
        budgets.append(read_budget)
        return cards(*ids)

    def checked(uid, rows, budget):
        budgets.append(budget)
        return visible_cards(uid, rows, budget=budget)

    monkeypatch.setattr(conversations_db, 'get_conversations_by_id_without_photos', read)
    monkeypatch.setattr(recap_cards, 'visible_cards', checked)
    assert recap_window.tasks_as_shown(UID, [_task('whole')]) == [_task('whole')]
    assert len(budgets) == 2 and budgets[0] is budgets[1]


def test_the_conversations_and_the_tasks_of_a_recap_have_a_whole_limit_each(cards, monkeypatch):
    allowed = []
    monkeypatch.setattr(
        outgoing, 'ListReadBudget', lambda **limits: allowed.append(limits['max_documents']) or ListReadBudget(**limits)
    )
    monkeypatch.setattr(recap_cards, 'visible_cards', lambda uid, rows, budget: rows)
    monkeypatch.setattr(conversations_db, 'get_conversations_by_id_without_photos', lambda uid, ids, **_: cards(*ids))
    recap_window.as_shown(UID, cards('whole'))
    recap_window.tasks_as_shown(UID, [_task('whole')])
    assert allowed == [outgoing.MAX_DOCUMENTS] * 2


def test_the_tasks_of_a_recap_need_no_more_reads_than_the_limit(cards, monkeypatch):
    def read(uid, ids, include_discarded, read_budget, markers_asked_later, verify_transcript):
        read_budget.charge(len(ids))
        return cards(*ids)

    monkeypatch.setattr(conversations_db, 'get_conversations_by_id_without_photos', read)
    monkeypatch.setattr(outgoing, 'MAX_DOCUMENTS', 0)
    with pytest.raises(ConversationMarkersUnavailable) as refused:
        recap_window.tasks_as_shown(UID, [_task('whole')])
    assert refused.value.budget_or_timeout


def test_a_recap_whose_tasks_cannot_be_read_can_be_asked_for_again_at_once(recap, monkeypatch):
    monkeypatch.setattr(users, 'deserialize_conversations', lambda rows: rows)
    monkeypatch.setattr(users, '_memories_learned_payload', lambda *_: [])
    monkeypatch.setattr(
        users, 'generate_comprehensive_daily_summary', Mock(side_effect=ConversationMarkersUnavailable())
    )
    monkeypatch.setattr(users, 'bound_daily_summary_conversations', lambda uid, day, rows: rows)
    with pytest.raises(ConversationMarkersUnavailable):
        _regenerated(_refs(), monkeypatch)
    assert recap.waits == [] and [key for key, _ in recap.waited] == [f'daily_summary_regen:{UID}:s']
