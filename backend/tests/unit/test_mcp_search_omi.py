"""``search_omi`` over an invented person: one call answers, and never reads past the credential's scopes."""

import os
from types import SimpleNamespace

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import jsonschema
import pytest

from config.mcp_scopes import MCP_DEFAULT_API_KEY_SCOPES
from testing.evals import mcp_ten_questions as person
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import search_omi
from utils.mcp_server.payloads import tool_result_payload
from utils.mcp_server.registry import TOOLS_BY_NAME, execute_tool, listed_tools
from utils.memory.read_resilience import MemoryReadAdmissionDenied


@pytest.fixture(autouse=True)
def store():
    with person.invented_person():
        yield


def ask(scopes=MCP_DEFAULT_API_KEY_SCOPES, **arguments):
    result = execute_tool(person.UID, 'search_omi', arguments, auth_context=person.read_context(scopes))
    jsonschema.validate(tool_result_payload(result)['structuredContent'], TOOLS_BY_NAME['search_omi'].output_schema)
    return result


def day(days_ago):
    return person._at(days_ago).date().isoformat()


def test_a_decision_comes_with_the_talk_it_was_made_in():
    found = ask(query='wholesale pricing')
    assert '35%' in found['facts'][0]['text']
    assert found['conversations'][0]['id'] == 't_pricing_new'
    # The older idea is there too, dated, so the reader can tell which one stands.
    assert [talk['when'][:10] for talk in found['conversations']] == [day(9), day(41)]


def test_a_changed_fact_is_returned_with_the_newer_one():
    """The newer fact shares only a name with the question; the outdated one must not be the only answer."""
    found = ask(query='sister lives city')
    assert {fact['id'] for fact in found['facts']} == {'m_elena_old', 'm_elena_new'}
    assert {fact['id']: fact['date'] for fact in found['facts']}['m_elena_new'] == day(17)


def test_a_detail_said_in_passing_is_quoted_with_who_said_it():
    (talk,) = ask(query='Elena recommended restaurant')['conversations']
    assert any('Elena:' in line and 'Tamada' in line for line in talk['said'])


def test_words_only_ever_spoken_are_found():
    """No title or summary says it, so the transcripts are read."""
    talk, *_rest = ask(query='newsletter boxes supplier wrote Thursday', start_date=day(1), end_date=day(1))[
        'conversations'
    ]
    assert any('Thursday' in line for line in talk['said'])


def test_nothing_found_says_what_was_covered():
    found = ask(query='dentist wisdom tooth')
    assert not (found['facts'] or found['conversations'] or found['tasks'])
    assert found['words_not_found'] == ['dentist', 'wisdom', 'tooth']
    assert 'Nothing here is about this' in found['coverage'] and 'since' in found['coverage']


def test_a_day_and_the_present():
    yesterday = ask(start_date=day(1), end_date=day(1))
    assert {'t_yday_am', 't_yday_pm', 't_yday_eve'} <= {talk['id'] for talk in yesterday['conversations']}
    assert {task['id'] for task in yesterday['tasks']} == {'a_coat', 'a_thermocouple'}
    now = ask()
    assert 'ceramics' in now['about'] and now['goals'] and all(not task['done'] for task in now['tasks'])


def test_a_long_period_pages_to_its_end():
    seen, cursor = [], {}
    for _ in range(10):
        page = ask(start_date=day(45), end_date=day(1), **cursor)
        seen += [talk['id'] for talk in page['conversations']]
        if 'next_cursor' not in page:
            break
        cursor = {'cursor': page['next_cursor']}
    assert len(seen) == len(set(seen)) == len(person.corpus.TALKS + person.corpus.noise())


@pytest.mark.parametrize('arguments', [{'query': 'Marcus'}, {}, {'start_date': '2020-01-01'}])
def test_other_records_need_their_own_scope(monkeypatch, arguments):
    def refuse(*_args, **_kwargs):
        raise AssertionError('read without the scope')

    monkeypatch.setattr(search_omi, 'MemoryService', refuse)
    monkeypatch.setattr(search_omi.mcp_action_items, 'search_action_items', refuse)
    monkeypatch.setattr(search_omi.action_items_db, 'get_action_items', refuse)
    monkeypatch.setattr(search_omi.goals_db, 'get_all_goals', refuse)
    monkeypatch.setattr(search_omi.users_db, 'get_ai_user_profile', refuse)
    monkeypatch.setattr(search_omi.users_db, 'get_people_by_ids', refuse)
    found = ask(scopes=['conversations.read'], **arguments)
    assert not found.get('facts') and not found.get('tasks') and not found.get('goals') and 'about' not in found
    assert 'tasks' in found['not_searched']


def test_the_memory_scope_alone_is_not_the_memory_grant(monkeypatch):
    monkeypatch.setattr(
        search_omi, 'authorize_memory_external_default_memory_read', lambda *a, **k: SimpleNamespace(allowed=False)
    )
    found = ask(query='Marcus')
    assert found['facts'] == [] and 'facts' in found['not_searched']


def test_busy_facts_do_not_take_the_rest_of_the_answer_with_them(monkeypatch):
    def busy(*_args, **_kwargs):
        raise MemoryReadAdmissionDenied()

    monkeypatch.setattr(search_omi.MemoryService, 'search', busy)
    found = ask(query='Marcus')
    assert found['conversations'] and 'facts (busy, ask again shortly)' in found['not_searched']


def test_a_locked_conversation_gives_away_neither_summary_nor_words(monkeypatch):
    real = search_omi.search_conversation_hits

    def locked(*args, **kwargs):
        hits = real(*args, **kwargs)
        for row in hits.conversations:
            row['is_locked'] = True
        return hits

    monkeypatch.setattr(search_omi, 'search_conversation_hits', locked)
    found = ask(query='Marcus dishwasher')
    assert found['conversations']
    for talk in found['conversations']:
        assert 'paid plan' in talk['summary'] and 'said' not in talk and 'with' not in talk


def test_bad_requests_are_named():
    for arguments in ({'query': 'x' * 201}, {'query': 7}, {'cursor': 'abc'}, {'query': 'Marcus', 'cursor': 'abc'}):
        with pytest.raises(ToolExecutionError) as error:
            ask(**arguments)
        assert error.value.code == -32602


def test_a_memories_only_connection_keeps_its_own_search():
    names = {tool['name'] for tool in listed_tools(['memories.read'])}
    assert 'search_memories' in names and 'search_omi' not in names
    assert 'search_memories' not in {tool['name'] for tool in listed_tools(['memories.read', 'conversations.read'])}


def test_older_clients_can_still_call_a_retired_tool():
    context = person.read_context(MCP_DEFAULT_API_KEY_SCOPES)
    assert TOOLS_BY_NAME['search_memories'].retired
    assert 'search_memories' not in {tool['name'] for tool in person.listed_tools()}
    assert execute_tool(person.UID, 'search_memories', {'query': 'Marcus'}, auth_context=context)['memories']
