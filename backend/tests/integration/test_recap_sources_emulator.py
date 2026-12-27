"""A recap follows its sources on every path that reads one, on the Firestore emulator.

Run: firebase emulators:exec --only firestore --project demo-omi \\
  "cd backend && .venv/bin/python -m pytest tests/integration/test_recap_sources_emulator.py"
"""

import os
import random
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.cloud import firestore
from google.cloud.firestore_v1.aggregation import AggregationQuery
from prometheus_client import REGISTRY

from database import batch_pipeline_purge, conversation_tombstones, daily_summaries, recap_sources
from database.recap_sources import OUTSIDE, OWNER
from database.conversation_markers import ConversationMarkersUnavailable, PartialMarkerCheck
from routers import users
from tests.support.recap_accounts import (  # noqa: F401 - the fixtures are used by name
    BY_THE_OWNER,
    DAY,
    DELETED,
    GONE,
    HIDDEN,
    KEPT,
    LIVE,
    MANY_DELETIONS,
    MERGED_BY_HAND,
    MERGED_EARLIER,
    MISSING,
    MIXED,
    OTHER,
    OWNER_PATHS,
    SENT,
    STATES,
    THERE,
    UNCLEAR,
    account,
    billed,
    chat,
    deliver,
    entries,
    http,
    reads,
    sent,
)
from utils.conversations import media_disclosure
from utils.daily_summary_validation import read_daily_summary_page
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import other as mcp
from utils.observability import merge_markers
from utils.other import notifications as recap_job
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

pytestmark = pytest.mark.integration


def for_owner(shown):
    return {shown[path] for path in OWNER_PATHS}


def for_others(shown):
    return {told for path, told in shown.items() if path not in OWNER_PATHS}


def told(account, http):
    """For each path, whether it shows the words of the conversation that is there, and of the other one."""
    return {path: (KEPT in text, GONE in text) for path, text in reads(account, http).items()}


@pytest.mark.parametrize('state', STATES)
def test_every_path_leaves_out_what_came_from_a_gone_source(account, http, sent, state):
    account.put(STATES[state])
    account.put({'deleted_conversations/unrelated': {}})
    row = account.recap()
    whole, leaves = state not in HIDDEN, state in SENT
    named = lambda states: {'source'} if state in states else set()
    assert recap_sources.check_sources(account.uid, {'source', 'live'})[:3] == (named(DELETED), named(MISSING), True)

    shown = told(account, http)

    assert for_owner(shown) == {(True, whole)}, shown
    # The developer API and MCP follow the rule of the link: all of it or nothing.
    assert for_others(shown) == {(leaves, leaves)}, shown
    link = http.get('/v1/daily-summaries/recap/shared').status_code
    link_opens = link == 200
    assert (link == 503) == (state in UNCLEAR)
    if state in UNCLEAR:
        counted = lambda: sum(merge_markers.UNCLEAR.labels(why=why)._value.get() for why in UNCLEAR[state])
        before = counted()
        nobody_else_gets_it(account, http)
        assert counted() == before + 4  # once for each request
    can_share = http.patch('/v1/users/daily-summaries/recap/visibility?value=shared').status_code == 200
    assert can_share == (whole and link_opens)
    assert http.patch('/v1/users/daily-summaries/recap/visibility?value=private').status_code == 200
    assert (http.patch('/v1/users/daily-summaries/recap/visibility?value=shared').status_code == 200) == can_share
    assert http.patch('/v1/users/daily-summaries/recap/visibility?value=private').status_code == 200
    account.user.collection('daily_summaries').document('recap').update({'visibility': 'shared'})
    # Hiding never changes what is stored.
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row
    deliver(account, row)
    # The rule for sending is the rule of the link.
    assert (len(sent.posts), len(sent.pushes)) == (leaves, leaves) == (link_opens, link_opens)
    sent.kept.assert_not_called()


def test_what_is_left_of_a_recap(account):
    account.put(DELETED['marker'])
    account.recap(**MIXED, window_start='2026-12-19T20:00:00+00:00', earlier_recap_refs=[{'id': 'live'}])

    assert daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER) == {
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

    left = daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER)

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
    assert daily_summaries.get_daily_summary_by_date(account.uid, '2026-12-11', reader=OWNER)['id'] == '1 whole'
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


def read_of_recaps(monkeypatch):
    """The ids of the recaps that a query hands out from now on."""
    seen, real = [], firestore.Query.stream

    def stream(self, *args, **options):
        for doc in real(self, *args, **options):
            if self._parent.id == 'daily_summaries':
                seen.append(doc.id)
            yield doc

    monkeypatch.setattr(firestore.Query, 'stream', stream)
    return seen


@pytest.mark.parametrize('reader', [OWNER, OUTSIDE])
def test_a_page_reads_no_more_recaps_of_a_day_than_it_shows(account, monkeypatch, reader):
    for number in range(12):
        account.recap(f'{number:02}', **LIVE)
    account.recap('the day before', date='2026-12-19', **LIVE)
    seen = read_of_recaps(monkeypatch)

    for limit in (1, 3):
        seen.clear()
        assert len(daily_summaries.get_daily_summaries(account.uid, limit=limit, reader=reader)) == len(seen) == limit


def test_a_page_reads_on_only_to_find_the_whole_recap_of_the_day(account, monkeypatch):
    account.put(DELETED['marker'])
    rows = ['z a part', 'y a part', 'x whole', 'w whole', 'v a part']  # as the query hands them out
    for name in rows:
        account.recap(name, **(LIVE if 'whole' in name else MIXED))
    account.recap('the day before', date='2026-12-19')
    account.recap('two days before', date='2026-12-18', **LIVE)
    seen = read_of_recaps(monkeypatch)
    page = lambda limit, offset=0: [
        row['id'] for row in daily_summaries.get_daily_summaries(account.uid, limit, offset, reader=OWNER)
    ]
    everything = ['x whole', 'w whole', 'the day before', 'two days before']

    assert page(10) == everything
    seen.clear()
    assert page(1) == ['x whole']
    assert seen == [*rows, 'the day before']
    assert [page(1, offset) for offset in range(5)] == [[name] for name in everything] + [[]]
    assert page(2, 1) == everything[1:3]


def test_a_part_after_the_whole_recap_of_its_day_is_left_out_on_every_page(account, monkeypatch):
    account.put(DELETED['marker'])
    account.recap('only a part', date='2026-12-21')
    for name in ('z whole', 'y a part', 'x a part'):
        account.recap(name, **(LIVE if 'whole' in name else MIXED))
    account.recap('the day before', date='2026-12-19', **LIVE)
    seen = read_of_recaps(monkeypatch)
    page = lambda limit: [row['id'] for row in daily_summaries.get_daily_summaries(account.uid, limit, reader=OWNER)]

    assert page(2) == ['only a part', 'z whole']
    # The first day ended with 'z whole', and this one has its whole recap.
    assert seen == ['only a part', 'z whole']
    assert page(3) == ['only a part', 'z whole', 'the day before']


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

    assert daily_summaries.get_daily_summary(account.uid, 'no words', reader=OWNER) is None
    stats = daily_summaries.get_daily_summary(account.uid, 'no length', reader=OWNER)['stats']
    assert 'total_duration_minutes' not in stats and stats['total_conversations'] == 1


TYPED = {'id': 'typed', 'description': KEPT, 'source': 'manual', 'source_conversation_id': None, 'completed': False}


@pytest.mark.parametrize(
    'task, stays',
    [
        (TYPED, True),
        ({**TYPED, 'source_conversation_id': 'live'}, True),
        ({**TYPED, 'source_conversation_id': 'source'}, False),
        ({**TYPED, 'source_conversation_id': 'a/b'}, False),
        *(({**TYPED, 'source': origin}, False) for origin in ('conversation', 'chat', 'unknown', 'screenshot', None)),
    ],
)
def test_a_task_that_its_owner_typed_stays_with_them(account, http, task, stays):
    task = {**task, 'description': KEPT if stays else GONE}
    account.recap(**{**MIXED, 'action_items': [*MIXED['action_items'], task]})
    account.put(DELETED['marker'])

    shown = told(account, http)
    tasks = daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER)['action_items']

    assert {shown[path] for path in OWNER_PATHS} == {(True, False)}, shown
    assert [item['description'] for item in tasks] == [KEPT] * (2 if stays else 1)
    assert (tasks[-1].get('id'), tasks[-1].get('source')) == (
        ('typed', 'manual' if task == {**TYPED, 'description': KEPT} else None) if stays else (None, None)
    )
    assert for_others(shown) == {(False, False)}


def test_a_task_alone_is_no_recap(account):
    account.put(DELETED['marker'])
    account.recap(**{**OTHER, 'highlights': [], 'action_items': [TYPED]})

    assert daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER) is None


@pytest.mark.parametrize(
    'carried, left_over', [(['live', 'source'], ['live']), ('live', None), (['live', {'id': 'source'}], ['live'])]
)
def test_a_field_nobody_knows_never_brings_words_back(account, carried, left_over):
    account.put(DELETED['marker'])
    fields = entries(KEPT, 'live')
    for rows in fields.values():
        rows[0]['a_field_added_later'] = GONE
    fields['action_items'][0]['id'] = 'task'
    account.recap(
        **{**fields, 'conversation_refs': [*fields['conversation_refs'], {'id': 'source', 'title': GONE}]},
        carry_conversation_ids=carried,
    )

    left = daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER)

    assert GONE not in str(left)
    assert left['action_items'][0]['id'] == 'task'
    assert left.get('carry_conversation_ids') == left_over


LATER = datetime(2026, 12, 25, tzinfo=timezone.utc)
UNLISTED = {key: value for key, value in LIVE.items() if key != 'conversation_refs'}
MALFORMED = [
    *({'earlier_recap_refs': value} for value in (7, 'live', {'id': 'live'}, [None], [{'id': ['live']}], [{'id': 7}])),
    *({'conversation_refs': value} for value in ('live', {'id': 'live'}, ['live'], [{'title': KEPT}], [{'id': 7}])),
    *({'conversation_refs': [*LIVE['conversation_refs'], {'id': value}]} for value in ('', None, 'a/b', ['live'])),
    *({'highlights': [{'topic': KEPT, 'conversation_ids': value}]} for value in ('live', 7, ['a/b'], [{'id': 'live'}])),
    *({'locations': [{'conversation_id': value}]} for value in (['live'], 7, '..', {'id': 'live'})),
    *({name: 'live'} for name in LIVE),
]


def deleted(day, when=LATER):
    """The marker of a conversation of this day, deleted then."""
    return {'deleted_conversations/unrelated': {'deleted_at': when, 'started_at': f'{day}T10:00:00+00:00'}}


# Nothing deleted, or nothing that this recap can hold words of.
NOT_ABOUT_IT = [{}, deleted('2026-12-01'), deleted(DAY, datetime(2026, 12, 19, tzinfo=timezone.utc))]


@pytest.mark.parametrize('markers', NOT_ABOUT_IT, ids=['none', 'another day', 'before it was written'])
@pytest.mark.parametrize('stored', MALFORMED, ids=str)
def test_what_nobody_can_look_up_closes_a_recap_only_for_the_outside(account, http, sent, stored, markers):
    if 'earlier_recap_refs' in stored and markers == deleted('2026-12-01'):
        markers = {}  # it can hold words of any day, see below
    account.put(markers)
    row = account.recap(**{**LIVE, **stored})

    assert http.get('/v1/daily-summaries/recap/shared').status_code == (503 if 'earlier_recap_refs' in stored else 404)
    deliver(account, row)
    assert (sent.posts, sent.pushes) == ([], [])
    shown = told(account, http)
    assert for_others(shown) == {(False, False)}
    assert daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER) == row
    assert daily_summaries.get_daily_summaries(account.uid, reader=OWNER) == [row]
    assert daily_summaries.get_daily_summary_by_date(account.uid, DAY, reader=OWNER) == row


@pytest.mark.parametrize('stored', MALFORMED, ids=str)
def test_what_nobody_can_look_up_can_be_what_was_deleted_later(account, stored):
    account.put(deleted('2026-12-01' if 'earlier_recap_refs' in stored else DAY))
    fields = {**LIVE, **stored}
    account.recap(**fields, headline=GONE)

    left = daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER)

    assert daily_summaries.get_daily_summaries(account.uid, reader=OWNER) == ([left] if left else [])
    if 'earlier_recap_refs' in stored:
        assert left is None
    else:
        readable = lambda name: LIVE[name] if LIVE[name][0] in list(fields[name]) else []
        assert {name: left.get(name, []) for name in LIVE} == {name: readable(name) for name in LIVE}
        assert GONE not in str(left)


def test_an_old_recap_with_only_titles_stays_with_its_owner(account, http):
    account.recap(headline=KEPT, overview=KEPT, conversation_refs=[{'title': 'From before refs had an id'}])

    shown = told(account, http)

    assert {shown[path] for path in OWNER_PATHS} == {(True, False)}
    assert for_others(shown) == {(False, False)}


def test_a_recap_that_names_nothing_anybody_can_look_up_is_hidden_after_a_deletion(account):
    account.put(deleted(DAY))
    account.recap(**{**LIVE, **{name: [{'topic': GONE, 'conversation_id': 7}] for name in LIVE}})

    assert daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER) is None


@pytest.mark.parametrize('value', [None, '', []])
def test_an_entry_that_names_no_conversation_is_no_mistake(account, http, sent, value):
    entry = {'topic': KEPT, 'summary': KEPT, 'conversation_ids': value or []}
    row = account.recap(
        **{**LIVE, 'highlights': [entry], 'locations': [{'conversation_id': value or None}], 'action_items': None}
    )

    assert for_others(told(account, http)) == {(True, False)}
    assert http.get('/v1/daily-summaries/recap/shared').status_code == 200
    deliver(account, row)
    assert (len(sent.posts), len(sent.pushes)) == (1, 1)


@pytest.mark.parametrize('refs', [{}, {'conversation_refs': []}, {'conversation_refs': None}], ids=str)
def test_a_recap_that_does_not_list_its_conversations_goes_by_its_day(account, http, sent, refs):
    row = account.recap(**UNLISTED, **refs)
    link = lambda: http.get('/v1/daily-summaries/recap/shared').status_code
    another_day = {'deleted_at': LATER, 'started_at': '2026-12-01T10:00:00+00:00'}
    account.put({'deleted_conversations/another day': another_day})
    assert (set(told(account, http).values()), link()) == ({(True, False)}, 200)

    account.put({'deleted_conversations/unknown': {**another_day, 'started_at': f'{DAY}T10:00:00+00:00'}})

    shown = told(account, http)
    assert (for_others(shown), link()) == ({(False, False)}, 404)
    assert {shown[path] for path in OWNER_PATHS if path != 'chat'} == {(True, False)}
    assert http.patch('/v1/users/daily-summaries/recap/visibility?value=shared').status_code == 404
    deliver(account, row)
    assert (sent.posts, sent.pushes) == ([], [])


def job(account, row):
    """The daily job's push. True if it is done with the day, False if it tries again."""
    try:
        recap_job._deliver_current_day_summary(account.uid, DAY, row, ['token'])
    except (RuntimeError, ConversationMarkersUnavailable):
        return False
    return True


def test_a_push_is_tried_again_only_if_that_can_help(account, sent, monkeypatch):
    account.put({'conversations/source': {'pairing_pending': True}})
    row = account.recap()
    # The next try would find the same recap.
    assert (job(account, row), sent.pushes) == (True, [])

    # The next try writes a new one.
    account.put(DELETED['marker'])
    assert (job(account, row), sent.pushes) == (False, [])

    whole = account.recap(**LIVE)
    with monkeypatch.context() as broken:
        outage(broken, account, 'conversations')
        assert (job(account, whole), sent.pushes) == (False, [])
    assert (job(account, whole), len(sent.pushes)) == (True, 1)


@pytest.mark.parametrize('when', ['never', 'while it is written', 'the check fails'])
def test_a_recap_made_from_the_settings_follows_the_same_check(account, http, sent, monkeypatch, when):
    def write(*_args, **_options):
        if when == 'while it is written':
            account.put({'deleted_conversations/live': {}})
        return {'id': 'made', 'date': DAY, 'headline': KEPT, 'overview': KEPT, **LIVE}

    row = {'id': 'live', 'is_locked': False}
    for name, stand_in in {
        'require_generated_compute': MagicMock(),
        'deserialize_conversations': lambda rows: rows,
        '_memories_learned_payload': lambda *_args: [],
        'generate_comprehensive_daily_summary': write,
    }.items():
        monkeypatch.setattr(users, name, stand_in)
    monkeypatch.setattr(users.notification_db, 'get_all_tokens', lambda _uid: ['token'])
    monkeypatch.setattr(users.conversations_db, 'get_conversations', lambda *_args, **_options: [row])
    if when == 'the check fails':
        outage(monkeypatch, account, 'conversations')

    answer = http.post('/v1/users/daily-summary-settings/test', json={'date': DAY})

    assert (answer.status_code, len(sent.pushes)) == ((200, 1) if when == 'never' else (503, 0)), answer.text


@pytest.mark.parametrize('records, there', [(499, True), (500, False)])
def test_a_recap_without_a_list_is_closed_behind_too_many_deletions(account, records, there):
    account.recap(**UNLISTED)
    long_ago = {'deleted_at': LATER, 'started_at': '2026-11-01T10:00:00+00:00'}
    account.put({f'deleted_conversations/{n}': long_ago for n in range(records)})

    assert bool(daily_summaries.get_daily_summary(account.uid, 'recap', reader=OUTSIDE)) == there
    assert bool(daily_summaries.get_daily_summary(account.uid, 'recap', public=True)) == there


@pytest.mark.parametrize('minutes, there', [(-61, True), (-59, False)])
def test_only_a_deletion_after_the_recap_was_written_counts(account, minutes, there):
    account.recap(**UNLISTED)  # written at 20:00
    deleted_at = datetime(2026, 12, 20, 20, tzinfo=timezone.utc) + timedelta(minutes=minutes)
    account.put({'deleted_conversations/gone': {'deleted_at': deleted_at, 'started_at': f'{DAY}T10:00:00+00:00'}})

    assert bool(daily_summaries.get_daily_summary(account.uid, 'recap', public=True)) == there


def test_a_recap_written_after_the_deletion_stays_beside_one_from_before(account):
    account.recap('before', **UNLISTED)
    account.recap('after', **{**UNLISTED, 'created_at': '2026-12-25T20:00:00+00:00'})
    deleted_at = datetime(2026, 12, 22, tzinfo=timezone.utc)
    account.put({'deleted_conversations/gone': {'deleted_at': deleted_at, 'started_at': f'{DAY}T10:00:00+00:00'}})

    rows = daily_summaries.get_daily_summaries(account.uid, reader=OUTSIDE)

    assert [row['id'] for row in rows] == ['after']


@pytest.mark.parametrize('refs', [7, 'live', [None], [{'id': ['live']}], [{'id': 7}]], ids=str)
def test_a_recap_from_earlier_ones_nobody_can_look_up_is_hidden_after_a_deletion(account, http, refs):
    account.put(DELETED['marker'])
    account.recap(**MIXED, earlier_recap_refs=refs)

    assert set(told(account, http).values()) == {(False, False)}


def test_a_recap_that_does_not_list_its_conversations_is_never_sent(account, sent):
    deliver(account, account.recap(**UNLISTED))

    assert (sent.posts, sent.pushes) == ([], [])


def test_an_earlier_source_that_is_missing_leaves_only_the_owner_the_recap(account, http, sent):
    account.put(DELETED['marker'])
    row = account.recap(**LIVE, earlier_recap_refs=[{'id': 'never stored'}])

    shown = told(account, http)
    assert (for_owner(shown), for_others(shown)) == ({(True, False)}, {(False, False)})
    assert http.get('/v1/daily-summaries/recap/shared').status_code == 404
    deliver(account, row)
    assert (sent.posts, sent.pushes) == ([], [])


UNTRUSTED = {'pre_pairing_quarantined': True}
# Nobody knows yet whether these are the owner's.
WAITING = ({'pairing_pending': True}, {'home_hidden_reason': 'pairing_pending'}, {'capture_time_trust': 'untrusted'})
GONE_INTO = {'deleted': True, 'sync_merged_into': 'source'}


@pytest.mark.parametrize(
    'documents',
    [
        {'conversations/source': UNTRUSTED},
        {'conversations/source': {'sync_merged_from': ['donor']}, 'conversations/donor': GONE_INTO | UNTRUSTED},
        {'conversations/source': GONE_INTO | {'sync_merged_into': 'other'}, 'conversations/other': UNTRUSTED},
        {
            'conversations/other': MERGED_BY_HAND | {'sync_merged_from': ['donor']},
            'conversations/donor': GONE_INTO | UNTRUSTED,
        },
        {
            'deleted_conversations/source': {'sync_merged_into': 'other'},
            'conversations/other': {'v3_recording_ids': ['recording']},
            'conversations/recording': UNTRUSTED,
        },
        {'conversations/source': {'v3_recording_ids': ['recording']}, 'conversations/recording': UNTRUSTED},
    ],
    ids=[
        'itself',
        'merged into it',
        'what it was merged into',
        'behind a merge by hand',
        'a recording behind a merge',
        'a recording',
    ],
)
@pytest.mark.parametrize('markers', [{}, {'deleted_conversations/unrelated': {}}], ids=['no marker', 'a marker'])
@pytest.mark.parametrize('mark', [UNTRUSTED, *WAITING], ids=str)
def test_a_marked_source_is_closed_for_all_and_a_waiting_one_only_for_the_outside(
    account, http, sent, monkeypatch, documents, mark, markers
):
    # Whether the account is newer than the recording: that date is not in Firestore.
    monkeypatch.setattr(media_disclosure.pairing, 'resolve_pairing_anchor', lambda *_args, **_options: None)
    put = {path: {**row, **(mark if row.get('pre_pairing_quarantined') else {})} for path, row in documents.items()}
    if mark in WAITING:
        put = {path: {k: v for k, v in row.items() if k != 'pre_pairing_quarantined'} for path, row in put.items()}
    account.put({**put, **markers})
    row = account.recap()

    shown = told(account, http)
    assert (for_owner(shown), for_others(shown)) == ({(True, mark in WAITING)}, {(False, False)}), shown
    assert http.get('/v1/daily-summaries/recap/shared').status_code == 404
    deliver(account, row)
    assert (sent.posts, sent.pushes) == ([], [])
    assert recap_sources.hidden_conversations(account.uid, {'source', 'live', 'a/b'}) == {'source'}

    monkeypatch.setattr(recap_sources, 'OWNER_KEEPS_WHAT_IS_UNPROVEN', False)
    shown = told(account, http)
    assert (for_owner(shown), for_others(shown)) == ({(True, False)}, {(False, False)})


def only_the_owner_keeps_the_rest(account, http):
    shown = told(account, http)
    assert (for_owner(shown), for_others(shown)) == ({(True, False)}, {(False, False)}), shown


def test_the_mark_counts_by_its_reason_alone(account, http):
    account.put({'conversations/source': {'home_hidden_reason': 'pre_account_untrusted_capture'}})
    account.recap()

    only_the_owner_keeps_the_rest(account, http)


@pytest.mark.parametrize('others', [{}, MANY_DELETIONS], ids=['few deletions', 'many deletions'])
@pytest.mark.parametrize('mark', [UNTRUSTED, {'home_hidden_reason': 'pre_account_untrusted_capture'}], ids=str)
@pytest.mark.parametrize(
    'documents',
    [
        {
            'conversations/source': GONE_INTO | {'sync_merged_into': 'other'} | UNTRUSTED,
            'deleted_conversations/source': {'sync_merged_into': 'other'},
            'conversations/other': {},
        },
        {
            'conversations/source': {'deleted': True} | UNTRUSTED,
            'deleted_conversations/source': {'kept_by_merge': True},
            'conversations/other': MERGED_BY_HAND,
        },
        {
            'conversations/source': {'sync_merged_from': ['donor']},
            'conversations/donor': GONE_INTO | UNTRUSTED,
            'deleted_conversations/donor': {'sync_merged_into': 'source'},
        },
    ],
    ids=['by the server', 'by hand', 'merged into it'],
)
def test_a_merge_does_not_lift_the_mark(account, http, documents, mark, others):
    plain = lambda row: {k: v for k, v in row.items() if k not in UNTRUSTED}
    account.put(
        {path: {**plain(row), **mark} if UNTRUSTED.items() <= row.items() else row for path, row in documents.items()}
    )
    account.put(others)
    account.recap()

    only_the_owner_keeps_the_rest(account, http)


@pytest.mark.parametrize('markers', [{}, {'deleted_conversations/unrelated': {}}], ids=['no marker', 'a marker'])
@pytest.mark.parametrize(
    'source',
    [
        {'v3_audio_erased': True},
        {'v3_audio_purge_pending': True},
        {'owner_uid': 'someone-else'},
        {'id': 'another'},
        {'v3_recording_ids': ['never stored']},
        {'v3_recording_ids': 'recording'},
        {'v3_recording_ids': ['a/b']},
        {'sync_merged_from': ['never stored']},
        {'sync_merged_from': {'live': True}},
        {'external_data': {'merge_metadata': {'source_conversation_ids': [7]}}},
    ],
    ids=str,
)
def test_whatever_closes_the_link_closes_all_that_leaves_the_server(account, http, sent, source, markers):
    account.put({'conversations/source': source, **markers})
    row = account.recap()

    shown = told(account, http)
    assert (for_owner(shown), for_others(shown)) == ({(True, True)}, {(False, False)})
    assert http.get('/v1/daily-summaries/recap/shared').status_code == 404
    deliver(account, row)
    assert (sent.posts, sent.pushes) == ([], [])


@pytest.mark.parametrize('by_owner', BY_THE_OWNER, ids=str)
@pytest.mark.parametrize(
    'documents',
    [
        {'deleted_conversations/source': {'sync_merged_into': 'other'}, 'conversations/other': {}},
        {
            'conversations/source': {'sync_merged_from': ['donor']},
            'deleted_conversations/donor': {'sync_merged_into': 'source'},
        },
    ],
    ids=['itself', 'merged into it'],
)
@pytest.mark.parametrize('broken', [{}, {'conversation_id': 'of another'}], ids=['whole marker', 'broken marker'])
def test_a_merge_keeps_no_words_that_the_owner_deleted_later(account, http, documents, by_owner, broken):
    account.put(documents)
    account.recap()
    assert for_owner(told(account, http)) == {(True, True)}

    marker = next(path for path in documents if path.startswith('deleted_conversations/'))
    account.put({marker: {**documents[marker], **by_owner, **broken}})

    only_the_owner_keeps_the_rest(account, http)
    assert http.get('/v1/daily-summaries/recap/shared').status_code == 404


@pytest.mark.parametrize('by_owner', [{}, *BY_THE_OWNER], ids=str)
def test_the_day_of_one_that_was_merged_and_then_deleted_counts(account, by_owner):
    account.recap(**UNLISTED)
    marker = {'started_at': f'{DAY}T10:00:00+00:00', 'sync_merged_into': 'live', 'deleted_at': LATER}
    account.put({'deleted_conversations/merged': {**marker, **by_owner}})

    for reader in ({'reader': OUTSIDE}, {'public': True}):
        assert bool(daily_summaries.get_daily_summary(account.uid, 'recap', **reader)) == (not by_owner)


@pytest.mark.parametrize('state', [*MISSING, *THERE])
def test_the_deletion_of_something_else_changes_nothing(account, http, sent, state):
    account.put(STATES[state])
    row = account.recap()

    def outcome():
        before = len(sent.posts), len(sent.pushes)
        deliver(account, row)
        return len(sent.posts) - before[0], len(sent.pushes) - before[1], told(account, http)

    alone = outcome()
    account.put({'deleted_conversations/unrelated': {}})

    assert alone == outcome()
    assert alone[0] == alone[1] == (state in SENT)


@pytest.mark.parametrize('merged', [0, 3])
def test_an_owner_with_nothing_deleted_waits_only_for_small_questions(account, monkeypatch, merged):
    account.put({f'conversations/merged-{n}': {'deleted': True, 'sync_merged_into': 'live'} for n in range(merged)})
    row = account.recap(**LIVE)
    more = MagicMock(side_effect=AssertionError('must not run'))
    monkeypatch.setattr(account.client, 'get_all', more)

    assert daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER) == row
    assert daily_summaries.get_daily_summaries(account.uid, reader=OWNER) == [row]


def test_many_merges_do_not_hide_a_deletion_behind_them(account, http):
    merged = {'deleted': True, 'sync_merged_into': 'live'}
    account.put({f'conversations/a-merged-{n:02}': merged for n in range(30)})
    account.put(DELETED['marked as deleted, no marker'])
    account.recap()

    only_the_owner_keeps_the_rest(account, http)


def test_a_list_asks_about_the_account_once(account, monkeypatch):
    account.put({f'conversations/{day}': {} for day in range(1, 29)})
    for day in range(1, 29):
        account.recap(f'{day}', date=f'2026-11-{day:02}', **entries(KEPT, f'{day}'))
    asked = MagicMock(side_effect=recap_sources._within_reach)
    monkeypatch.setattr(recap_sources, '_within_reach', asked)

    assert len(daily_summaries.get_daily_summaries(account.uid, limit=28, reader=OWNER)) == 28
    assert asked.call_count == 1


def one_of_each_link(pick, names):
    """An account of a few conversations that were merged, marked and deleted at random."""
    some = lambda: pick.sample(names, pick.choice([0, 0, 0, 1, 1, 2]))
    into = lambda: pick.choice([{}, {}, {'sync_merged_into': pick.choice(names)}])
    put = {}
    for name in names:
        kind = pick.choice(['stored', 'stored', 'stored', 'stored', 'marked as deleted', 'recorded', 'missing'])
        if kind in ('stored', 'marked as deleted'):
            put[f'conversations/{name}'] = {
                **pick.choice([{}, {}, {}, {'v3_recording_ids': some()}, {'sync_merged_from': some()}]),
                **pick.choice([{}, {}, {'external_data': {'merge_metadata': {'source_conversation_ids': some()}}}]),
                **pick.choice([{}, {}, {'external_data': {'merge_metadata': {'earlier_source_ids': some()}}}]),
                **into(),
                **pick.choice([{}] * 9 + [UNTRUSTED]),
                **(
                    {'deleted': True, **pick.choice([{}, {'v3_rederive_live_undone': 'run'}])}
                    if kind != 'stored'
                    else {}
                ),
            }
        if kind == 'recorded' or pick.random() < 0.05:
            put[f'deleted_conversations/{name}'] = {
                **into(),
                **pick.choice([{}, {}, {'kept_by_merge': True}]),
                **pick.choice([{}] * 8 + [{'kept_by_merge': 'yes'}, {'conversation_id': 'another'}]),
                **pick.choice([{}, {}, *BY_THE_OWNER[:2], BY_THE_OWNER[-1]]),
                **pick.choice([{}, {'merged_source_ids': some()}]),
            }
    for n in range(pick.choice([0, 0, 1])):
        put[f'/conversation_finalization_jobs/job-{n}'] = {
            'uid': 'synthetic-owner',
            'kind': 'conversation_merge',
            'phase': 'source_cleanup',
            'status': 'completed',
            'merge_target_id': pick.choice(names),
            'conversation_ids': some(),
        }
    return put


@pytest.mark.parametrize('seed', range(int(os.getenv('RECAP_RANDOM_ACCOUNTS', '60'))))
def test_starting_from_the_deletions_finds_what_looking_up_every_source_finds(account, seed):
    names = [f'c-{n}' for n in range(8)]
    account.put(one_of_each_link(random.Random(seed), names))

    everything = recap_sources.check_sources(account.uid, set(names))
    reached = recap_sources._within_reach(account.uid, most=99, client=account.client, budget=None)

    assert everything.complete and reached is not None
    assert everything.gone <= reached
    assert recap_sources.check_sources(account.uid, set(names) & reached).gone == everything.gone


def a_long_list(account, deletions):
    """25 recaps, each from 10 conversations with a recording of their own."""
    batch = account.client.bulk_writer()
    put = lambda name, key, row: batch.set(account.user.collection(name).document(key), row)
    for day in range(1, 26):
        names = [f'{day}-{n}' for n in range(10)]
        for name in names:
            put('conversations', name, {'v3_recording_ids': [f'of {name}']})
            put('conversations', f'of {name}', {})
        refs = [{'id': name, 'title': KEPT} for name in names]
        row = {'id': f'{day}', 'date': f'2026-11-{day:02}', **LIVE, 'conversation_refs': refs}
        put('daily_summaries', row['id'], {**row, 'highlights': [], 'created_at': f'{row["date"]}T20:00:00+00:00'})
    for n in range(deletions):
        put('deleted_conversations', f'other-{n}', {})
    batch.close()


@pytest.mark.parametrize('deletions, most', [(0, 30), (1, 40), (100, 170), (249, 355), (300, 410), (600, 555)])
def test_what_the_list_costs_its_owner_after_deletions(account, billed, deletions, most):
    a_long_list(account, deletions)
    billed.reads = 0

    assert len(read_daily_summary_page(account.uid, limit=25, offset=0)) == 25

    assert billed.reads <= most


def counted_reads(route):
    """The pages and the documents that the metrics have for this list."""
    value = lambda name, **labels: REGISTRY.get_sample_value(name, {'route': route, **labels}) or 0
    return value('list_read_requests_total', outcome='complete'), value('list_read_documents_total')


@pytest.mark.parametrize('deletions, logged', [(0, False), (300, True)])
@pytest.mark.parametrize('route', ['daily_summaries', 'developer_daily_summaries', 'mcp_daily_summaries'])
def test_the_reads_of_a_page_are_counted(account, http, billed, caplog, route, deletions, logged):
    a_long_list(account, deletions)
    pages, documents = counted_reads(route)
    caplog.set_level('INFO')
    billed.reads = 0

    if route == 'mcp_daily_summaries':
        assert len(mcp.get_daily_summaries(account.uid, {'limit': 25})['daily_summaries']) == 25
    else:
        path = '/v1/users/daily-summaries' if route == 'daily_summaries' else '/v1/dev/user/daily-summaries'
        assert len(http.get(f'{path}?limit=25').json()['summaries']) == 25

    now = counted_reads(route)
    assert now[0] - pages == 1
    # The account of the reader is looked up as well, before the list.
    assert 0 <= billed.reads - (now[1] - documents) <= 30
    lines = [record.getMessage() for record in caplog.records if 'daily_summary_page_reads' in record.getMessage()]
    reader = {'daily_summaries': 'owner', 'developer_daily_summaries': 'outside'}.get(route)
    if reader and (logged or reader == 'outside'):
        assert lines == [f'event=daily_summary_page_reads reader={reader} documents={now[1] - documents:.0f} recaps=25']
    else:
        assert lines == []


@pytest.mark.parametrize('deletions', [0, 300])
def test_what_a_page_costs_that_leaves_the_server(account, http, billed, deletions):
    a_long_list(account, deletions)
    billed.reads = 0

    assert len(http.get('/v1/dev/user/daily-summaries?limit=25').json()['summaries']) == 25

    # 250 conversations and 250 recordings, and a count for 30 of them at a time instead of a look for each marker.
    assert billed.reads <= 555


def test_a_deletion_is_found_wherever_it_stands_in_a_long_list(account, http):
    a_long_list(account, 0)
    names = sorted(f'{day}-{n}' for day in range(1, 26) for n in range(10))
    # Their rows are still there, so only the marker says it. Markers are counted for 30 at a time.
    deleted = {names[0], names[30], names[-1]}
    account.put({f'deleted_conversations/{name}': {} for name in deleted})

    assert recap_sources.hidden_conversations(account.uid, set(names)) == deleted
    ids = lambda path: {recap['id'] for recap in http.get(f'{path}?limit=25').json()['summaries']}
    touched = {name.split('-')[0] for name in deleted}
    assert ids('/v1/dev/user/daily-summaries') == {f'{day}' for day in range(1, 26)} - touched
    # Each recap has entries from one more conversation, so its owner keeps all 25, without what was deleted.
    page = http.get('/v1/users/daily-summaries?limit=25').json()['summaries']
    assert len(page) == 25
    assert {ref['id'] for recap in page for ref in recap['conversation_refs']} == set(names) - deleted


def outage(monkeypatch, account, broken, *, how='fails', times=99):
    """The named reads fail from now on. Returns the calls that hit it."""
    hits = []

    def bad(answer):
        hits.append(broken)
        if len(hits) > times:
            return answer()
        if how == 'fails':
            raise ServiceUnavailable('synthetic outage')
        return sorted(answer(), key=lambda doc: doc.id)[:-1]

    if broken == 'merges by hand':
        real_select = firestore.Query.select

        def select(self, fields):
            query = real_select(self, fields)
            if fields != [recap_sources.MERGED_BY_HAND]:
                return query
            return SimpleNamespace(limit=lambda _n: SimpleNamespace(stream=lambda **_k: bad(lambda: ())))

        monkeypatch.setattr(firestore.Query, 'select', select)
    else:
        queries = [(firestore.Query, 'stream'), (AggregationQuery, 'get')]
        broken_ones = {
            'fails': [(firestore.Client, 'get_all'), *(queries if broken == 'deleted_conversations' else ())],
            'leaves one out': [(firestore.Client, 'get_all')],
            'leaves one out of a query': queries[:1],
        }
        for owner, name in broken_ones[how]:
            monkeypatch.setattr(owner, name, failing(getattr(owner, name), broken, bad))
    return hits


def failing(real, broken, bad):
    """This kind of read, failing for one collection."""

    def read(self, *args, **options):
        parent = args[0][0].parent if args else getattr(self, '_nested_query', self)._parent
        answer = lambda: real(self, *args, **options)
        return bad(answer) if parent.id == broken else answer()

    return read


@pytest.mark.parametrize('others', [{}, MANY_DELETIONS], ids=['few deletions', 'many deletions'])
def test_a_query_that_answers_short_never_brings_words_back(account, http, monkeypatch, others):
    account.put({**DELETED['marker'], **others})
    account.recap()
    outage(monkeypatch, account, 'deleted_conversations', how='leaves one out of a query')

    text = http.get('/v1/users/daily-summaries').text + http.get('/v1/users/daily-summaries/recap').text

    assert KEPT in text and GONE not in text


@pytest.fixture
def reported(monkeypatch):
    """The checks that did not get all they asked for."""
    calls = MagicMock()
    monkeypatch.setattr(recap_sources, 'record_fallback', calls)
    return calls


@pytest.fixture
def fetched(account, monkeypatch):
    """The names of the documents that were asked for by name."""
    names, api = [], account.client._firestore_api
    real = api.batch_get_documents
    monkeypatch.setattr(
        api,
        'batch_get_documents',
        lambda request, **options: (names.extend(request['documents']), real(request=request, **options))[1],
    )
    return names


def nobody_else_gets_it(account, http):
    """Programs of others are told to come back later."""
    for path in ('/v1/dev/user/daily-summaries', '/v1/dev/user/daily-summaries/recap'):
        response = http.get(path)
        assert (response.status_code, 'Synthetic' in response.text) == (503, False), path
        assert response.headers['Retry-After'] == '60'
    for days in ({'start_date': DAY, 'end_date': DAY}, {}):
        with pytest.raises(ToolExecutionError) as error:
            mcp.get_daily_summaries(account.uid, days)
        assert error.value.http_status == 503


@pytest.mark.parametrize('how', ['fails', 'leaves one out'])
@pytest.mark.parametrize('broken', ['conversations', 'merges by hand'])
def test_a_recap_whose_sources_cannot_be_looked_up_stays_but_goes_nowhere(
    account, http, sent, reported, monkeypatch, broken, how
):
    if (broken, how) == ('merges by hand', 'leaves one out'):
        pytest.skip('a query has no fixed number of answers')
    account.put({} if broken == 'merges by hand' else THERE['stored'])
    account.put(MANY_DELETIONS)
    row = account.recap()
    hits = outage(monkeypatch, account, broken, how=how)

    shown = {
        'list': http.get('/v1/users/daily-summaries').text,
        'detail': http.get('/v1/users/daily-summaries/recap').text,
        'search': http.get('/v1/users/daily-summaries/search?query=synthetic').text,
        'create': http.post('/v1/users/daily-summaries', json={'date': DAY}).text,
        'chat': chat(account),
    }
    assert hits and all(KEPT in text and GONE in text for text in shown.values()), shown
    assert {call.kwargs['to_mode'] for call in reported.call_args_list} == {'markers_only'}
    assert daily_summaries.get_daily_summaries(account.uid, reader=OWNER) == [row]
    if broken == 'conversations':
        nobody_else_gets_it(account, http)
        assert http.get('/v1/daily-summaries/recap/shared').status_code == 503
        assert http.patch('/v1/users/daily-summaries/recap/visibility?value=shared').status_code == 503
    deliver(account, row)
    assert (sent.pushes, sent.posts) == ([], [])


@pytest.mark.parametrize('state', ['marker', 'merged by hand into a deleted one that is removed'])
def test_a_deletion_on_record_counts_even_if_nothing_else_can_be_read(account, http, monkeypatch, state):
    account.put(DELETED[state])
    account.recap()
    outage(monkeypatch, account, 'conversations')

    text = http.get('/v1/users/daily-summaries').text + http.get('/v1/users/daily-summaries/recap').text

    assert KEPT in text and GONE not in text
    nobody_else_gets_it(account, http)


def test_if_the_small_question_fails_every_source_is_looked_up(account, http, monkeypatch):
    account.put(DELETED['marked as deleted, no marker'])
    account.recap()
    real = firestore.Query.stream
    failed = []

    def stream(self, *args, **options):
        if 'field_path: "deleted"' in str(self._field_filters):
            failed.append(1)
            raise ServiceUnavailable('synthetic outage')
        return real(self, *args, **options)

    monkeypatch.setattr(firestore.Query, 'stream', stream)

    only_the_owner_keeps_the_rest(account, http)
    assert failed


@pytest.mark.parametrize('others', [{}, MANY_DELETIONS], ids=['few deletions', 'many deletions'])
def test_without_the_deletion_records_the_owner_keeps_the_recap_and_nobody_else_gets_it(
    account, http, sent, reported, monkeypatch, others
):
    account.put({**THERE['stored'], 'deleted_conversations/unrelated': {}, **others})
    row = account.recap()
    outage(monkeypatch, account, 'deleted_conversations')

    shown = {path: http.get(f'/v1/users/daily-summaries{path}') for path in ('', '/recap', '/search?query=synthetic')}
    shown['create'] = http.post('/v1/users/daily-summaries', json={'date': DAY})
    assert {(answer.status_code, KEPT in answer.text, GONE in answer.text) for answer in shown.values()} == {
        (200, True, True)
    }
    assert KEPT in chat(account)
    assert {call.kwargs['to_mode'] for call in reported.call_args_list} == {'unchecked'}
    nobody_else_gets_it(account, http)
    assert http.get('/v1/daily-summaries/recap/shared').status_code == 503
    assert http.patch('/v1/users/daily-summaries/recap/visibility?value=shared').status_code == 503
    deliver(account, row)
    assert (sent.pushes, sent.posts) == ([], [])


@pytest.mark.parametrize('named', ['live', 'a/b'], ids=['one can be looked up', 'none can'])
def test_an_owner_keeps_an_old_recap_if_nobody_can_say_what_was_deleted_later(account, monkeypatch, named):
    row = account.recap(**{**entries(KEPT, named), 'conversation_refs': [{'title': KEPT}]})
    outage(monkeypatch, account, 'deleted_conversations')

    assert daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER) == row


def test_a_deletion_found_before_the_records_fail_still_counts(account, monkeypatch):
    names = [f'there-{n:02}' for n in range(40)]
    account.put({**{f'conversations/{name}': {} for name in names}, 'deleted_conversations/there-00': {}})
    account.recap(**{**LIVE, 'conversation_refs': [{'id': name, 'title': name} for name in names]})
    real = recap_sources.deleted_ids

    def partly(uid, ids, **options):
        found = real(uid, ids, **options)
        raise PartialMarkerCheck(set(ids), found)

    monkeypatch.setattr(recap_sources, 'deleted_ids', partly)

    left = daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER)

    assert [ref['id'] for ref in left['conversation_refs']] == names[1:]


def test_after_the_records_failed_a_list_does_not_wait_for_each_recap(account, monkeypatch):
    account.put({'deleted_conversations/unrelated': {}})
    for day in range(1, 29):
        account.put({f'conversations/{day}': {}})
        account.recap(f'{day}', date=f'2026-11-{day:02}', **entries(KEPT, f'{day}'))
    hits = outage(monkeypatch, account, 'deleted_conversations')

    assert len(daily_summaries.get_daily_summaries(account.uid, limit=28, reader=OWNER)) == 28
    assert len(hits) == 4  # two questions, each asked twice


def test_programs_of_others_wait_if_the_deletions_of_many_sources_cannot_be_counted(account, http, monkeypatch):
    names = [f'there-{n:02}' for n in range(12)]
    account.put({f'conversations/{name}': {} for name in names})
    account.recap(**{**LIVE, 'conversation_refs': [{'id': name, 'title': KEPT} for name in names]})
    outage(monkeypatch, account, 'deleted_conversations')

    nobody_else_gets_it(account, http)


@pytest.mark.parametrize('broken', ['deleted_conversations', 'conversations', 'merges by hand'])
def test_one_failed_read_is_tried_again(account, sent, monkeypatch, broken):
    state = 'merged by hand' if broken == 'merges by hand' else 'stored'
    account.put({**THERE[state], **MANY_DELETIONS})
    row = account.recap()
    hits = outage(monkeypatch, account, broken, times=1)

    assert daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER) == row
    assert len(hits) >= 2
    if broken in ('deleted_conversations', 'conversations'):
        hits.clear()
        assert recap_sources.summary_is_whole(account.uid, row)
        assert len(hits) >= 2


def test_an_answer_that_leaves_a_source_out_is_asked_for_again(account, monkeypatch):
    account.put(DELETED['merged into a deleted one'])
    account.recap()
    hits = outage(monkeypatch, account, 'conversations', how='leaves one out', times=1)

    # Taken as it is, that answer would lead nowhere and the source would count as still there.
    assert recap_sources.check_sources(account.uid, {'source', 'live'})[:3] == ({'source'}, set(), True)
    assert len(hits) >= 2


def test_finding_the_hidden_ones_reads_each_conversation_once(account, fetched):
    names = [f'{side}-{n}' for n in range(6) for side in ('before', 'there')]
    account.put({**{f'conversations/{name}': {} for name in names}, **DELETED['marker']})
    account.put({'deleted_conversations/a gone one': {}, 'deleted_conversations/z gone one': {}})
    gone = {'a gone one', 'source', 'z gone one'}

    assert recap_sources.hidden_conversations(account.uid, {*gone, *names}) == gone

    assert fetched and len(fetched) == len(set(fetched))


@pytest.mark.parametrize('merge', [MERGED_BY_HAND, MERGED_EARLIER, {'sync_merged_from': ['source']}])
def test_the_deletion_of_a_merged_conversation_keeps_what_it_was_made_of(account, monkeypatch, merge):
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda *_a, **_k: None)  # its own proofs
    account.put({'conversations/other': merge})
    account.recap()

    conversation_tombstones.record_deletion(account.uid, 'other')
    account.user.collection('conversations').document('other').delete()

    marker = account.user.collection('deleted_conversations').document('other').get().to_dict()
    assert marker['merged_source_ids'].count('source') == 1
    # The purge keeps its own list of ids. Nothing else of the merge stays.
    rest = {key: value for key, value in marker.items() if key not in ('merged_source_ids', 'unresolved_source_ids')}
    assert 'source' not in str(rest.values())
    assert GONE not in str(daily_summaries.get_daily_summary(account.uid, 'recap', reader=OWNER))


def test_merges_by_hand_are_found_for_any_number_of_sources(account):
    names = [f'removed-{n:02}' for n in range(65)]
    into = lambda name: {'external_data': {'merge_metadata': {'source_conversation_ids': [name]}}}
    account.put({f'conversations/of {name}': into(name) for name in names[:-1]})
    account.put({'deleted_conversations/unrelated': {}})

    assert recap_sources.check_sources(account.uid, set(names)) == (set(), {names[-1]}, True)


def test_a_missing_conversation_is_noticed_among_any_number(account):
    names = [f'there-{n:02}' for n in range(64)]
    account.put({f'conversations/{name}': {} for name in names})
    refs = lambda ids: [{'id': name, 'title': KEPT} for name in ids]
    account.recap('whole', date='2026-12-18', **{**LIVE, 'conversation_refs': refs(names)})
    account.recap('missing', date='2026-12-19', **{**LIVE, 'conversation_refs': refs([*names, 'zz never stored'])})

    rows = daily_summaries.get_daily_summaries(account.uid, reader=OUTSIDE)

    assert [(row['id'], len(row['conversation_refs'])) for row in rows] == [('whole', 64)]


def test_a_list_reads_each_source_once_and_stops_at_its_limit(account, fetched):
    account.put({'deleted_conversations/unrelated': {}})
    for day in range(1, 29):
        account.recap(f'{day}', date=f'2026-11-{day:02}', **LIVE)
    page = lambda documents: daily_summaries.get_daily_summaries(
        account.uid,
        limit=28,
        reader=OUTSIDE,
        read_budget=ListReadBudget(deadline_monotonic=time.monotonic() + 60, max_documents=documents),
    )

    assert len(page(40)) == 28
    assert sorted(name.rsplit('/', 2)[1] for name in fetched) == ['conversations', 'deleted_conversations']
    with pytest.raises((ListReadBudgetExhausted, ConversationMarkersUnavailable)):
        page(29)


def test_after_one_failure_a_list_does_not_wait_for_each_recap(account, monkeypatch):
    account.put({f'deleted_conversations/unrelated-{n}': {} for n in range(40)})  # so every source is looked up
    for day in (f'2026-11-{day:02}' for day in range(1, 29)):
        account.put({f'conversations/{day}': {}})
        account.recap(day, date=day, **entries(KEPT, day))
    hits = outage(monkeypatch, account, 'conversations')

    assert len(daily_summaries.get_daily_summaries(account.uid, limit=28, reader=OWNER)) == 28
    assert len(hits) == 2  # asked twice for the first 25 recaps, and not for the rest


@pytest.mark.parametrize('documents, complete', [(400, True), (40, False), (8, False)])
def test_following_merges_never_uses_up_what_a_list_may_read(account, documents, complete):
    account.put(THERE['merged by hand, only the job names it'])
    account.put({'deleted_conversations/unrelated': {}})
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 60, max_documents=documents)

    found = recap_sources.check_sources(account.uid, {'source', 'live'}, budget=budget)

    assert found[:3] == (set(), set(), complete)
    assert budget.remaining_documents >= documents // 2 - 3


def test_a_deletion_between_two_webhook_attempts_stops_the_second(account, sent):
    account.put(THERE['stored'])
    row = account.recap()
    sent.status = 503
    sent.before_post = lambda: account.put({'deleted_conversations/source': {}})

    deliver(account, row)

    assert len(sent.posts) == 1
    sent.kept.assert_not_called()
