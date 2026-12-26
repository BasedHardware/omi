"""A recap follows its sources on every path that reads one, on the Firestore emulator.

Run: firebase emulators:exec --only firestore --project demo-omi \\
  "cd backend && .venv/bin/python -m pytest tests/integration/test_recap_sources_emulator.py"
"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.cloud import firestore

from database import batch_pipeline_purge, conversation_tombstones, daily_summaries, recap_sources
from tests.support.recap_accounts import (  # noqa: F401 - the fixtures are used by name
    DAY,
    DELETED,
    GONE,
    HIDDEN,
    KEPT,
    LIVE,
    MERGED_BY_HAND,
    MERGED_EARLIER,
    MISSING,
    MIXED,
    OTHER,
    STATES,
    THERE,
    account,
    chat,
    entries,
    http,
    reads,
)
from utils import notifications as push, webhooks
from utils.llm import external_integrations
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import other as mcp
from utils.other import notifications as recap_job
from utils.other.list_budget import ListReadBudget

pytestmark = pytest.mark.integration


@pytest.fixture
def sent(account, monkeypatch):
    """What reaches the phone and the owner's webhook."""
    out = SimpleNamespace(pushes=[], posts=[], kept=MagicMock(), before_post=lambda: None)

    def deliver(messages):
        out.pushes.append(messages)
        return SimpleNamespace(responses=[SimpleNamespace(success=True) for _ in messages])

    monkeypatch.setattr(push, '_send_messages', deliver)

    class Receiver:
        async def post(self, url, **options):
            out.posts.append(options['json'])
            out.before_post()
            return httpx.Response(out.status)

    out.status = 200
    breaker = MagicMock()
    breaker.allow_request.return_value = True
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda *a: True)
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', lambda *a: 'https://receiver.example.test/hook')
    monkeypatch.setattr(webhooks, 'get_webhook_circuit_breaker', lambda url: breaker)
    monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: Receiver())
    monkeypatch.setattr(webhooks, 'safe_request_targets', lambda url: [(url, {'headers': {}, 'extensions': {}})])
    monkeypatch.setattr(webhooks, 'record_dev_webhook_success', MagicMock())
    monkeypatch.setattr(webhooks, 'record_dev_webhook_failure', MagicMock(return_value=False))
    monkeypatch.setattr(webhooks, 'enqueue_dev_webhook_dlq', out.kept)
    monkeypatch.setenv('DEV_WEBHOOK_RETRY_DELAYS', '0')
    return out


def deliver(account, row):
    try:
        recap_job._deliver_current_day_summary(account.uid, DAY, row, ['token'])
    except RuntimeError:
        pass  # nothing was sent; the job writes the day again
    asyncio.run(webhooks.day_summary_webhook(account.uid, str(row), row))


@pytest.mark.parametrize('state', STATES)
def test_every_path_leaves_out_what_came_from_a_gone_source(account, http, sent, state):
    account.put(STATES[state])
    account.put({'deleted_conversations/unrelated': {}})
    row = account.recap()
    whole, leaves = state not in HIDDEN, state in THERE
    named = lambda states: {'source'} if state in states else set()
    assert recap_sources.check_sources(account.uid, {'source', 'live'}) == (named(DELETED), named(MISSING), True)

    shown = {path: (KEPT in text, GONE in text) for path, text in reads(account, http).items()}

    assert set(shown.values()) == {(True, whole)}, shown
    link_opens = http.get('/v1/daily-summaries/recap/shared').status_code == 200
    can_share = http.patch('/v1/users/daily-summaries/recap/visibility?value=shared').status_code == 200
    assert can_share == (whole and link_opens)
    assert http.patch('/v1/users/daily-summaries/recap/visibility?value=private').status_code == 200
    account.user.collection('daily_summaries').document('recap').update({'visibility': 'shared'})
    # Hiding never changes what is stored.
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row
    whole_day = daily_summaries.get_daily_summary_by_date(account.uid, DAY)
    assert whole_day == (row if whole else None)

    deliver(account, row)
    # A recap leaves the server only if every source was found.
    assert (len(sent.posts), len(sent.pushes)) == (leaves, leaves)
    sent.kept.assert_not_called()


def test_what_is_left_of_a_recap(account):
    account.put(DELETED['marker'])
    account.recap(**MIXED, window_start='2026-12-19T20:00:00+00:00', earlier_recap_refs=[{'id': 'live'}])

    assert daily_summaries.get_daily_summary(account.uid, 'recap') == {
        'id': 'recap',
        'date': DAY,
        'visibility': 'shared',
        'created_at': f'{DAY}T20:00:00+00:00',
        'window_start': '2026-12-19T20:00:00+00:00',
        **LIVE,
        'stats': {
            'watching_minutes': 7,
            'total_conversations': 1,
            'total_duration_minutes': 10,
            'action_items_count': 1,
        },
    }


@pytest.mark.parametrize('sources', [None, [], ['a/b'], ['live', 'a/b'], ['live', None], 'live'])
def test_an_entry_that_cannot_be_tied_to_its_conversations_is_left_out(account, sources):
    account.put(DELETED['marker'])
    untied = {'topic': GONE, 'summary': GONE, 'conversation_ids': sources}
    fields = {**entries(KEPT, 'live'), 'headline': GONE}
    fields['highlights'] = [*fields['highlights'], untied]
    fields['conversation_refs'] = [*fields['conversation_refs'], {'id': 'source'}]
    account.recap(**fields)

    left = daily_summaries.get_daily_summary(account.uid, 'recap')

    assert left['highlights'] == LIVE['highlights']
    assert GONE not in str(left)


@pytest.mark.parametrize('field', [*LIVE, 'earlier_recap_refs'])
def test_every_list_that_names_a_source_counts(account, http, field):
    account.put(DELETED['marker'])
    others = {name: LIVE[name] for name in LIVE if name != field}
    account.recap(**others, **{field: OTHER.get(field) or [{'id': 'source'}]}, headline=GONE)

    # A recap written with an earlier one at hand has nothing that is surely free of it.
    assert (KEPT in str(reads(account, http)), GONE in str(reads(account, http))) == (
        field != 'earlier_recap_refs',
        False,
    )


@pytest.mark.parametrize('field', ['conversation_refs', 'locations'])
def test_a_recap_with_no_text_left_is_hidden(account, http, field):
    account.put(DELETED['marker'])
    account.recap(**{**OTHER, field: LIVE[field]})

    assert not [path for path, text in reads(account, http).items() if KEPT in text or GONE in text]


def test_one_gone_source_changes_only_its_own_recap(account, http):
    account.put(DELETED['marker'])
    account.recap('gone', **OTHER)
    account.recap('kept', date='2026-12-19', **LIVE)
    account.recap('names none', date='2026-12-18', stats={'total_conversations': 0})

    rows = http.get('/v1/users/daily-summaries').json()['summaries']

    assert [row['id'] for row in rows] == ['kept', 'names none']


def test_a_whole_recap_replaces_an_incomplete_one_of_its_day(account, http):
    account.put(DELETED['marker'])
    for number in range(1, 4):
        account.recap(f'{number} a part', date=f'2026-12-1{number}')
        account.recap(f'{number} whole', date=f'2026-12-1{number}', **LIVE)
    account.recap('only a part', date='2026-12-10')
    days = ['3 whole', '2 whole', '1 whole', 'only a part']
    page = lambda limit, offset: [
        row['id'] for row in http.get(f'/v1/users/daily-summaries?limit={limit}&offset={offset}').json()['summaries']
    ]

    assert page(10, 0) == days
    assert [page(1, offset) for offset in range(5)] == [[day] for day in days] + [[]]
    assert page(2, 1) == days[1:3]
    assert daily_summaries.get_daily_summary_by_date(account.uid, '2026-12-11', or_part=True)['id'] == '1 whole'
    assert http.post('/v1/users/daily-summaries', json={'date': '2026-12-11'}).json()['id'] == '1 whole'


@pytest.mark.parametrize(
    'other',
    [
        {'status': 'failed'},
        {'status': 'pending', 'headline': KEPT},
        {'headline': ' ', 'highlights': [{'topic': '', 'summary': None, 'conversation_ids': ['live']}]},
    ],
)
def test_a_recap_that_was_never_finished_replaces_nothing(account, http, other):
    account.put(DELETED['marker'])
    account.recap('a part')
    account.recap('b other', **other)

    assert 'a part' in [row['id'] for row in http.get('/v1/users/daily-summaries').json()['summaries']]
    assert http.post('/v1/users/daily-summaries', json={'date': DAY}).json()['id'] == 'a part'
    if 'status' in other:  # chat takes the newest record of a day that has no status, as before
        assert KEPT in chat(account)


def test_a_day_with_many_incomplete_recaps_still_finds_the_whole_one(account, http):
    account.put(DELETED['marker'])
    for number in range(8):
        account.recap(f'{number} a part')
    account.recap('9 whole', **LIVE)

    assert [row['id'] for row in http.get('/v1/users/daily-summaries').json()['summaries']] == ['9 whole']
    assert http.post('/v1/users/daily-summaries', json={'date': DAY}).json()['id'] == '9 whole'


def test_an_entry_without_words_keeps_no_recap_and_an_unknown_length_is_not_zero(account):
    account.put(DELETED['marker'])
    task = {'description': ' ', 'source_conversation_id': 'live'}
    account.recap('no words', **{**OTHER, 'action_items': [task]})
    account.recap('no length', date='2026-12-19', **{**MIXED, 'conversation_refs': [{'id': 'live', 'title': KEPT}]})

    assert daily_summaries.get_daily_summary(account.uid, 'no words') is None
    stats = daily_summaries.get_daily_summary(account.uid, 'no length')['stats']
    assert 'total_duration_minutes' not in stats and stats['total_conversations'] == 1


def test_a_field_nobody_knows_never_brings_words_back(account, http):
    account.put(DELETED['marker'])
    fields = entries(KEPT, 'live')
    for rows in fields.values():
        rows[0]['a_field_added_later'] = GONE
    fields['action_items'][0]['id'] = 'task'
    account.recap(
        **{**fields, 'conversation_refs': [*fields['conversation_refs'], {'id': 'source', 'title': GONE}]},
        carry_conversation_ids=['live', 'source'],
    )

    left = daily_summaries.get_daily_summary(account.uid, 'recap')

    assert GONE not in str(left)
    assert left['action_items'][0]['id'] == 'task'
    assert left['carry_conversation_ids'] == ['live']


def test_which_conversations_stood_behind_earlier_recaps_is_for_the_server_only(account, http, sent):
    row = account.recap(**LIVE, earlier_recap_refs=[{'id': 'live'}])

    shown = {**reads(account, http), 'shared': http.get('/v1/daily-summaries/recap/shared').text}
    deliver(account, row)
    recap_job._deliver_day_summary_webhook(account.uid, row)

    assert not [path for path, text in shown.items() if 'earlier_recap_refs' in text]
    assert len(sent.posts) == 2 and 'earlier_recap_refs' not in str(sent.posts[1])
    assert 'earlier_recap_refs' not in str(sent.posts[0]['summary_json'])


@pytest.mark.parametrize('state', [state for state in STATES if 'deleted_conversations/' not in str(STATES[state])])
def test_an_account_without_a_deletion_marker_costs_one_small_read_as_before(account, monkeypatch, state):
    account.put(STATES[state])
    row = account.recap()
    more = MagicMock(side_effect=AssertionError('must not run'))
    monkeypatch.setattr(recap_sources, '_follow_merges', more)

    assert daily_summaries.get_daily_summary(account.uid, 'recap') == row
    assert daily_summaries.get_daily_summaries(account.uid) == [row]


def outage(monkeypatch, account, broken, *, how='fails', times=99):
    """The named reads fail from now on. Returns the calls that hit it."""
    hits = []

    def bad(answer):
        hits.append(broken)
        if len(hits) > times:
            return answer()
        if how == 'fails':
            raise ServiceUnavailable('synthetic outage')
        return list(answer())[1:]

    if broken == 'merges by hand':
        real_select = firestore.Query.select

        def select(self, fields):
            query = real_select(self, fields)
            if fields != [recap_sources.MERGED_BY_HAND]:
                return query
            return SimpleNamespace(limit=lambda _n: SimpleNamespace(stream=lambda **_k: bad(lambda: ())))

        monkeypatch.setattr(firestore.Query, 'select', select)
    elif broken == 'any marker':
        real_probe = recap_sources.has_markers
        monkeypatch.setattr(recap_sources, 'has_markers', lambda *a, **k: bad(lambda: real_probe(*a, **k)))
    else:
        real = account.client.get_all
        monkeypatch.setattr(
            account.client,
            'get_all',
            lambda refs, *a, **k: (
                bad(lambda: real(refs, *a, **k)) if refs[0].parent.id == broken else real(refs, *a, **k)
            ),
        )
    return hits


@pytest.mark.parametrize('how', ['fails', 'leaves one out'])
@pytest.mark.parametrize('broken', ['conversations', 'merges by hand'])
def test_a_recap_whose_sources_cannot_be_looked_up_stays_but_goes_nowhere(
    account, http, sent, monkeypatch, broken, how
):
    if (broken, how) == ('merges by hand', 'leaves one out'):
        pytest.skip('a query has no fixed number of answers')
    account.put({} if broken == 'merges by hand' else THERE['stored'])
    account.put({'deleted_conversations/unrelated': {}})
    row = account.recap()
    hits = outage(monkeypatch, account, broken, how=how)

    shown = {path: (KEPT in text, GONE in text) for path, text in reads(account, http).items()}

    assert hits and set(shown.values()) == {(True, True)}, shown
    assert daily_summaries.get_daily_summaries(account.uid) == [row]
    if broken == 'conversations':
        # The public link has its own check.
        assert http.get('/v1/daily-summaries/recap/shared').status_code == 503
        assert http.patch('/v1/users/daily-summaries/recap/visibility?value=shared').status_code == 503
    deliver(account, row)
    assert (sent.pushes, sent.posts) == ([], [])


def test_a_deletion_on_record_counts_even_if_nothing_else_can_be_read(account, http, monkeypatch):
    account.put(DELETED['marker'])
    account.recap()
    outage(monkeypatch, account, 'conversations')

    shown = {path: (KEPT in text, GONE in text) for path, text in reads(account, http).items()}

    assert set(shown.values()) == {(True, False)}, shown


@pytest.mark.parametrize('broken', ['any marker', 'deleted_conversations'])
def test_without_the_deletion_records_every_path_says_try_again_as_before(account, http, sent, monkeypatch, broken):
    account.put({**THERE['stored'], 'deleted_conversations/unrelated': {}})
    row = account.recap()
    outage(monkeypatch, account, broken)

    for path in (
        '/v1/users/daily-summaries',
        '/v1/users/daily-summaries/recap',
        '/v1/users/daily-summaries/search?query=synthetic',
        '/v1/dev/user/daily-summaries',
        '/v1/dev/user/daily-summaries/recap',
    ):
        response = http.get(path)
        assert (response.status_code, 'Synthetic' in response.text) == (503, False), path
    assert http.post('/v1/users/daily-summaries', json={'date': DAY}).status_code == 503
    for days in ({'start_date': DAY, 'end_date': DAY}, {}):
        with pytest.raises(ToolExecutionError) as error:
            mcp.get_daily_summaries(account.uid, days)
        assert error.value.http_status == 503
    assert 'could not be read right now' in chat(account)
    deliver(account, row)
    assert (sent.pushes, sent.posts) == ([], [])


@pytest.mark.parametrize('broken', ['any marker', 'deleted_conversations', 'conversations', 'merges by hand'])
def test_one_failed_read_is_tried_again(account, sent, monkeypatch, broken):
    state = 'merged by hand' if broken == 'merges by hand' else 'stored'
    account.put({**THERE[state], 'deleted_conversations/unrelated': {}})
    row = account.recap()
    hits = outage(monkeypatch, account, broken, times=1)

    # Without the real answer nothing leads from this source to the conversation it was merged into.
    assert recap_sources.summary_is_whole(account.uid, row) == (broken != 'merges by hand')
    assert len(hits) >= 2


@pytest.mark.parametrize('merge', [MERGED_BY_HAND, MERGED_EARLIER, {'sync_merged_from': ['source']}])
def test_the_deletion_of_a_merged_conversation_keeps_what_it_was_made_of(account, monkeypatch, merge):
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda *_a, **_k: None)  # its own proofs
    account.put({'conversations/other': merge})
    account.recap()

    conversation_tombstones.record_deletion(account.uid, 'other')
    account.user.collection('conversations').document('other').delete()

    marker = account.user.collection('deleted_conversations').document('other').get().to_dict()
    assert 'source' in marker['merged_source_ids'] and 'external_data' not in marker
    assert GONE not in str(daily_summaries.get_daily_summary(account.uid, 'recap'))


def test_after_one_failure_a_list_does_not_wait_for_each_recap(account, monkeypatch):
    account.put({**THERE['stored'], 'deleted_conversations/unrelated': {}})
    days = [f'2026-11-{day:02}' for day in range(1, 29)]
    for day in days:
        account.recap(day, date=day)
    hits = outage(monkeypatch, account, 'conversations')

    assert len(daily_summaries.get_daily_summaries(account.uid, limit=28)) == 28
    assert len(hits) == 2
    mcp.get_daily_summaries(account.uid, {'start_date': days[0], 'end_date': days[-1]})
    assert len(hits) == 4


@pytest.mark.parametrize('documents, complete', [(400, True), (40, False), (8, False)])
def test_following_merges_never_uses_up_what_a_list_may_read(account, documents, complete):
    account.put(THERE['merged by hand, only the job names it'])
    account.put({'deleted_conversations/unrelated': {}})
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 60, max_documents=documents)

    found = recap_sources.check_sources(account.uid, {'source', 'live'}, budget=budget)

    assert found == (set(), set(), complete)
    assert budget.remaining_documents >= documents // 2 - 3


def test_a_deletion_between_two_webhook_attempts_stops_the_second(account, sent):
    account.put(THERE['stored'])
    row = account.recap()
    sent.status = 503
    sent.before_post = lambda: account.put({'deleted_conversations/source': {}})

    deliver(account, row)

    assert len(sent.posts) == 1
    sent.kept.assert_not_called()


def test_a_deletion_reaches_the_deep_recaps_that_used_that_day_and_no_later_ones(account, http):
    days = ['14 Monday', '15 Tuesday', '16 Wednesday', '17 Thursday', '18 Friday', '19 Saturday']
    for day in days:
        number, name = day.split()
        date = f'2026-12-{number}'
        account.put({f'conversations/{name}': {}})
        _, earlier = external_integrations._deep_reflection_context(account.uid, date)
        account.recap(
            name, date, headline=name, **entries(KEPT, name), earlier_recap_refs=[{'id': key} for key in earlier]
        )
    listed = lambda: [row['id'] for row in http.get('/v1/users/daily-summaries').json()['summaries']]
    assert listed() == ['Saturday', 'Friday', 'Thursday', 'Wednesday', 'Tuesday', 'Monday']

    account.put({'deleted_conversations/Monday': {}})

    # Tuesday to Thursday were written with Monday's recap at hand. Friday was not.
    assert listed() == ['Saturday', 'Friday']
