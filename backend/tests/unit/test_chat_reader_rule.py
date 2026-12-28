"""The owner's chat reads of a conversation what the page of that conversation shows, and no more."""

import pytest

from database import conversations as conversations_db
from database.conversation_disclosure import UNMARKED
from tests.unit.test_integration_deleted_pieces import SPEECH, _merge
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from tests.unit.test_share_email_reader_rule import WHOLE, cards, unreadable  # noqa: F401
from utils.conversations import chat_cards
from utils.conversations.media_disclosure import visible_cards, without_named_lines
from utils.other.list_budget import ListReadBudgetExhausted
from utils.retrieval.tool_services import conversations as text
from utils.retrieval.tools import conversation_tools as tools

DELETED = [line for line in WHOLE if line != 'retained']
LINES = {'max_transcript_segments': -1, 'include_transcript': True}


def _tool(tool, scope=None, **asked):
    settings = {'user_id': UID, 'user_timezone': 'UTC', 'conversations_collected': [], 'chat_scope': scope}
    return tool.invoke({**LINES, **asked}, config={'configurable': settings})


READS = {
    'the list': lambda cid: _tool(tools.get_conversations_tool),
    'the list of one': lambda cid: _tool(tools.get_conversations_tool, {'conversation_id': cid}),
    'a search': lambda cid: _tool(tools.search_conversations_tool, query='speech'),
    'a search in one': lambda cid: _tool(tools.search_conversations_tool, {'conversation_id': cid}, query='speech'),
    'a named one': lambda cid: _tool(tools.search_conversations_tool, query=f'conversation:{cid}'),
    'the list as text': lambda cid: text.get_conversations_text(UID, **LINES),
    'a search as text': lambda cid: text.search_conversations_text(UID, 'speech', **LINES),
}


@pytest.fixture
def people(monkeypatch):
    for module in (tools, text):
        monkeypatch.setattr(module, 'get_user_name', lambda *_, **__: 'User')
        monkeypatch.setattr(module.users_db, 'get_people_by_ids', lambda *_: [])


@pytest.fixture(params=READS)
def read(request, cards, people, monkeypatch):
    """One read of the chat that finds ``cid`` alone."""

    def read(cid):
        monkeypatch.setattr(conversations_db, 'get_conversations', lambda *_, **__: cards(cid))
        for module in (tools, text):
            monkeypatch.setattr(module, 'keyword_search_conversation_ids', lambda **_: [cid])
        return READS[request.param](cid)

    return read


def test_the_chat_does_not_read_what_was_deleted_beside_a_conversation(read):
    answer = read('card')
    assert 'retained' in answer and not [line for line in DELETED if line in answer]


def test_the_chat_reads_a_whole_conversation(read):
    answer = read('whole')
    assert all(line in answer for line in WHOLE)


def test_the_chat_does_not_read_a_conversation_whose_words_are_all_gone(read, store):
    whole = store._rows['whole']
    gone = {'conversation_id': 'past', 'start': whole['started_at'], 'end': whole['finished_at']}
    store._rows['whole-source']['deleted_spans'] = [gone]
    answer = read('whole')
    assert not [line for line in WHOLE if line in answer]


def test_the_chat_says_so_when_a_conversation_cannot_be_checked(read, unreadable):
    answer = read('whole')
    assert not [line for line in WHOLE if line in answer] and 'rror' in answer


def test_a_conversation_without_recordings_costs_no_read(monkeypatch):
    monkeypatch.setattr(chat_cards, 'visible_cards', None)
    row = {'id': 'plain', 'transcript_segments': []}
    assert chat_cards.page_rows(UID, [row], [row]) == [row]


def test_the_rows_stay_in_their_order(cards):
    plain = {'id': 'plain'}
    rows = [*cards('whole', 'gone'), plain, *cards('card')]
    assert [row['id'] for row in chat_cards.page_rows(UID, rows, rows)] == ['whole', 'plain', 'card']


def test_the_stored_row_is_asked_about_whatever_its_copy_has_lost(cards):
    copy = {**cards('card')[0], 'transcript_segments': [], 'started_at': None}
    [shown] = chat_cards.page_rows(UID, cards('card'), [copy])
    assert [line['text'] for line in shown['transcript_segments']] == ['retained']


def test_the_owner_still_reads_a_conversation_merged_from_a_deleted_one(cards, store):
    """An app gets nothing of it. The chat is the owner's own."""
    store._rows['whole']['external_data'] = _merge('past')
    store.tombstones.add('past')
    (row,) = cards('whole')
    assert visible_cards(UID, [row]) == [] and chat_cards.page_rows(UID, [row], [row]) == [row]


def test_a_named_line_and_a_deleted_time_are_both_left_out(cards, store):
    """The history rule has taken the named line out already. What is left still has to be checked."""
    named = next(line['id'] for line in SPEECH if line['text'] in DELETED)
    store._rows['card'][UNMARKED] = [{'conversation_id': 'past', 'ids': [named]}]
    (row,) = cards('card')
    (shown,) = chat_cards.page_rows(UID, [row], [without_named_lines(row)])
    assert [line['text'] for line in shown['transcript_segments']] == ['retained']


def test_only_what_the_chat_reads_costs_a_read(cards, people, monkeypatch):
    asked = []
    monkeypatch.setattr(tools, 'MAX_CONVERSATIONS_FOR_LLM', 1)
    monkeypatch.setattr(tools, 'page_rows', lambda uid, stored, kept: asked.append([row['id'] for row in kept]) or kept)
    _tool(tools.get_conversations_tool)
    assert asked == [['card']]


def test_too_many_reads_stop_the_answer(cards, monkeypatch):
    monkeypatch.setattr(chat_cards, 'MAX_DOCUMENTS', 1)
    rows = cards('whole', 'card')
    with pytest.raises(ListReadBudgetExhausted):
        chat_cards.page_rows(UID, rows, rows)
