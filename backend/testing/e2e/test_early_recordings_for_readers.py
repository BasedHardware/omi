"""The same two recordings for whatever reads them on the account's behalf: chat tools, apps, summaries, prompts.

``test_early_recordings.py`` holds the routes a person opens. Here ``early`` never lends its words to an answer,
and ``later`` always does, so an empty result cannot pass.
"""

import time
from datetime import timedelta
from types import SimpleNamespace

import pytest

from early_recording_fixture import CLOSED, MARK, PAIRED, UID, WORD, account, row

pytestmark = pytest.mark.usefixtures('account')


class Reached(Exception):
    """The rows a slow or paid next step was called with."""


@pytest.fixture()
def stop_at(monkeypatch):
    def patch(module, name):
        def reached(*args, **_kwargs):
            raise Reached(args)

        monkeypatch.setattr(module, name, reached)

    return patch


@pytest.fixture()
def found(monkeypatch):
    """The search index answers with both recordings."""

    def patch(module):
        monkeypatch.setattr(module, 'keyword_search_conversation_ids', lambda **_options: ['early', 'later'])

    return patch


def only_later(answer):
    text = str(answer)
    assert 'harbor' in text and WORD not in text, text


def test_chat_tools_that_list():
    from utils.retrieval.tool_services.conversations import get_conversations_text
    from utils.retrieval.tools.conversation_tools import get_conversations_tool

    turn = {'configurable': {'user_id': UID}}
    for answer in (
        get_conversations_text(UID, max_transcript_segments=-1),
        get_conversations_tool.func(max_transcript_segments=-1, config=turn),
    ):
        only_later(answer)


def test_chat_tools_that_search(found):
    from utils.retrieval.tool_services import conversations as service
    from utils.retrieval.tools import conversation_tools as tools

    found(service)
    found(tools)
    turn = {'configurable': {'user_id': UID}}
    only_later(service.search_conversations_text(UID, 'talk', max_transcript_segments=-1))
    only_later(tools.search_conversations_tool.func(query='talk', max_transcript_segments=-1, config=turn))
    for name, hidden in (('early', True), ('later', False)):
        reference = f'conversation:{name}'
        for answer in (
            service.search_conversations_text(UID, reference, max_transcript_segments=-1),
            tools.search_conversations_tool.func(query=reference, max_transcript_segments=-1, config=turn),
        ):
            assert WORD not in answer and ('harbor' in answer) != hidden, answer


def test_searches_for_spoken_words():
    from utils.mcp_server.handlers.transcripts import search_transcripts
    from utils.retrieval.tool_services.transcript_search import search_saved_transcripts_text

    only_later(search_saved_transcripts_text(UID, 'said'))
    only_later(search_transcripts(UID, {'query': 'said'}))


def test_the_developer_routes(account, client, monkeypatch):
    from database.dev_api_key import create_dev_key
    import routers.developer as routes

    # A category says what was talked about.
    for words in ('', '&include_transcript=true'):
        listed = account(f'/v1/dev/user/conversations?categories=health{words}', 'dev')
        assert [shown['id'] for shown in listed.json()] == ['later'], listed.text

    asked = []
    monkeypatch.setattr(routes, 'search_conversations', lambda *_a, **_k: {'items': [{'id': 'early'}, {'id': 'later'}]})
    monkeypatch.setattr(routes, 'qa_rag', lambda *args, **_options: asked.append(args) or 'answer')
    key, _ = create_dev_key(UID, 'fixture', scopes=['conversations:read'])
    answer = client.post('/v1/dev/user/ask', headers={'Authorization': f'Bearer {key}'}, json={'question': 'what'})
    assert answer.status_code == 200, answer.text
    assert [source['id'] for source in answer.json()['sources']] == ['later']
    only_later(asked)


def test_the_page_of_conversations_with_tasks(client, auth_headers):
    answer = client.post('/v1/conversations/with-tasks/page', headers=auth_headers, json={})
    assert answer.status_code == 200, answer.text
    only_later(answer.text)


def test_a_follow_up_question(client, auth_headers):
    answer = client.delete('/v1/joan/early/followup-question', headers=auth_headers)
    assert (answer.status_code, answer.json()) == (404, CLOSED)


def test_day_recaps(stop_at, monkeypatch):
    from utils.other import notifications, recap_window

    recap = {'window_start': PAIRED, 'conversation_refs': [{'id': 'early'}, {'id': 'later'}]}
    only_later(recap_window.recorded_rows(UID, recap))

    monkeypatch.setattr(notifications, 'generated_compute_allowed', lambda *_a, **_k: True)
    monkeypatch.setattr(notifications, 'try_acquire_daily_summary_lock', lambda *_a: True)
    stop_at(notifications, 'deserialize_conversations')
    with pytest.raises(Reached) as read:
        notifications._generate_and_store_daily_summary(
            UID, '2026-12-02', PAIRED - timedelta(days=9), PAIRED + timedelta(days=9)
        )
    only_later(read.value)


def test_open_loops(stop_at, monkeypatch):
    from utils.open_loops import daily

    monkeypatch.setattr(daily, 'open_loops_enabled', lambda: True)
    stop_at(daily, 'day_extractions')
    with pytest.raises(Reached) as read:
        daily.run_daily_pass(
            UID, date_str='2026-12-02', start_utc=PAIRED - timedelta(days=9), end_utc=PAIRED + timedelta(days=9)
        )
    only_later(read.value)


def test_the_year_in_review(monkeypatch):
    from utils.wrapped import generate_2025 as wrapped

    read = []

    def reached(rows):
        read.append(rows)
        raise Reached

    monkeypatch.setattr(wrapped, 'YEAR_2025_END', PAIRED + timedelta(days=9))
    monkeypatch.setattr(wrapped, 'generated_compute_allowed', lambda *_a, **_k: True)
    monkeypatch.setattr(wrapped, 'deserialize_conversations', reached)
    try:
        wrapped.generate_wrapped_2025(UID)
    except Reached:
        pass
    only_later(read)


def test_the_first_summaries_push():
    from database.summary_ready_push import get_early_conversation, get_first_conversations

    assert [conversation.id for conversation in get_first_conversations(UID, 5)] == ['later']
    assert get_early_conversation(UID, 'early') is None
    assert get_early_conversation(UID, 'later').title == 'harbor'


def test_earlier_meetings_in_a_new_summary(live_user):
    from utils.conversations.meeting_context_pack import _gather_prior_meetings
    from utils.conversations.meeting_participants import MeetingRoster, RosterEntry
    from utils.summary_context.composer_default_context import ReadBudget
    from utils.summary_context.composer_default_context_io import prior

    said = [
        {'id': 's1', 'text': 'x', 'speaker': 'SPEAKER_01', 'speaker_id': 1, 'person_id': 'p', 'start': 0.0, 'end': 9.0}
    ]
    labels = {'speakers': {'1': {'person_id': 'p', 'speaker_id': 1}}}
    row(
        'early',
        PAIRED - timedelta(days=3),
        capture_time_trust='untrusted',
        **MARK,
        transcript_segments=said,
        manual_speaker_assignments=labels,
    )
    row('later', PAIRED + timedelta(days=1), 'harbor', transcript_segments=said, manual_speaker_assignments=labels)
    now = PAIRED + timedelta(days=2)
    roster = MeetingRoster((RosterEntry('Pat', None, None, 'human', 'fixture', 'p'),), None, False)
    only_later(_gather_prior_meetings(UID, SimpleNamespace(id='new'), roster, now, None))

    new = [{'id': 'new', 'started_at': now, 'finished_at': now + timedelta(hours=1)}]
    cards = prior(UID, new, ['p'], ReadBudget(deadline=time.monotonic() + 60))
    assert [card['conversation_id'] for card in cards] == ['later']


def test_entity_pages(account, monkeypatch):
    from utils import entity_pages

    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    page, _withheld = entity_pages._entity_page_conversation_page(UID)
    assert set(page) == {'later'}
    assert account('/v1/conversations/early/entities').status_code == 404
    assert account('/v1/conversations/later/entities').status_code == 200


def test_failed_summaries(account, live_user):
    from database.processing_attention import SIZE_QUARANTINE

    items = live_user.collection('processing_attention_items')
    started = PAIRED - timedelta(days=3)
    row('early', started, structured={'title': WORD}, **MARK)
    row('later', PAIRED + timedelta(days=1), structured={'title': 'harbor'})
    row('early-source', started, recording=True, v3_pending=True, **MARK)
    item = {
        'kind': 'conversation_summary_failed',
        'active': True,
        'seen': False,
        'generation': 'g',
        'title': None,
        'started_at': started,
        'duration_seconds': 60,
        'failure_code': 'provider_error',
        'retryable': True,
        'created_at': PAIRED,
        'retry': {'state': 'none', 'operation_id': None},
    }
    for cid in ('early', 'later'):
        items.document(cid).set({**item, 'id': cid, 'conversation_id': cid})
    source = {'id': 'early-source', 'conversation_id': 'early-source', 'failure_code': SIZE_QUARANTINE}
    items.document('early-source').set({**item, **source})

    answer = account('/v1/attention-items')
    assert answer.status_code == 200, answer.text
    assert [(card['conversation_id'], card['title']) for card in answer.json()['items']] == [('later', 'harbor')]
    assert all(items.document(cid).get().to_dict()['active'] for cid in ('early', 'early-source'))


def test_questions_about_voices(live_user, stop_at, monkeypatch):
    from utils.speaker_tag_prompts import service

    live_user.collection('speaker_tag_prompts').document('state').set(
        {
            'ignored_voices': {
                name: {'conversation_id': name, 'speaker_id': 0, 'ignored_at': PAIRED} for name in ('early', 'later')
            }
        }
    )
    assert [voice.conversation_title for voice in service.list_ignored_voices(UID).voices] == ['harbor']

    live_user.set({'speaker_tag_prompts_enabled': True}, merge=True)
    monkeypatch.setattr(service, 'PROMPT_WINDOW', timedelta(days=9))
    stop_at(service, 'select_prompts')
    with pytest.raises(Reached) as read:
        service.get_prompts(UID, PAIRED + timedelta(days=2))
    only_later(read.value)
