"""What a new recap is made from, how it is saved, and the deletion of the account. Firestore emulator.

Run: firebase emulators:exec --only firestore --project demo-omi \\
  "cd backend && .venv/bin/python -m pytest tests/integration/test_recap_rewrite_emulator.py"
"""

import json
import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import NotFound, ServiceUnavailable
from google.cloud import firestore

from database import daily_summaries, recap_sources, user_data_deletion
from database.conversation_markers import ConversationMarkersUnavailable
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.users import delete_collection_recursive
from models.memories import Evidence, MemoryCategory, MemoryDB
from routers import users
from tests.support.recap_accounts import (  # noqa: F401 - the fixtures are used by name
    DAY,
    GONE,
    HIDDEN,
    KEPT,
    LIVE,
    MIXED,
    STATES,
    UNCLEAR,
    account,
    billed,
    deliver,
    http,
    sent,
)
from utils.conversations.v3 import daily_synthesis
from utils.llm import external_integrations
from utils.llms import memory as background
from utils.memory.memory_service import MemoryService
from utils.other import notifications as recap_job

pytestmark = pytest.mark.integration


def recorded(text):
    """A finished conversation of the day."""
    start = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
    return {
        'created_at': start,
        'started_at': start,
        'finished_at': start + timedelta(minutes=45),
        'discarded': False,
        'status': 'completed',
        'transcript_segments': [],
        'structured': {'title': text, 'overview': text, 'emoji': '🎯', 'category': 'other'},
    }


def talked(text):
    talk = {'text': text, 'speaker': 'SPEAKER_00', 'speaker_id': 0, 'is_user': False, 'start': 0.0, 'end': 9.0}
    return {**recorded(text), 'transcript_segments': [talk]}


def fact(text, *sources, by_hand=False, when=datetime(2026, 12, 20, 10, tzinfo=timezone.utc)):
    """A memory made from these conversations."""
    return MemoryDB(
        id=f'{text} {len(sources)}',
        uid='synthetic-owner',
        content=text,
        category=MemoryCategory.interesting,
        created_at=when,
        updated_at=when,
        conversation_id=sources[-1] if sources else None,
        manually_added=by_hand,
        evidence=[
            Evidence.from_source(
                source_id=key,
                source_type='conversation',
                source_signal='transcribed',
                extractor_id='synthetic',
                extractor_version='1',
            )
            for key in sources
        ],
    )


NOT_FOR_A_NEW_RECAP = {
    **{state: STATES[state] for state in (*HIDDEN, *UNCLEAR)},
    'from before the pairing': {'conversations/source': {'pre_pairing_quarantined': True}},
    'something from before the pairing went into it': {
        'conversations/source': {'sync_merged_from': ['donor']},
        'conversations/donor': {'deleted': True, 'sync_merged_into': 'source', 'pre_pairing_quarantined': True},
    },
    'one of its recordings was deleted': {
        'conversations/source': {'v3_recording_ids': ['recording']},
        'deleted_conversations/recording': {},
    },
}


@pytest.fixture
def meanwhile():
    """What is stored while the model writes a recap."""
    return []


@pytest.fixture
def model(account, monkeypatch, meanwhile):
    """Writes every recap the same way and keeps what it was given."""
    given = []
    answer = {
        'headline': KEPT,
        'overview': KEPT,
        'day_narrative': KEPT,
        'day_emoji': '🎯',
        'highlights': [{'topic': KEPT, 'emoji': '🎯', 'summary': KEPT, 'conversation_numbers': [1]}],
        'threads': [{'ids': ['1'], 'title': KEPT, 'one_liner': KEPT}],
    }

    def invoke(prompt):
        given.append(str(prompt))
        for change in meanwhile:
            account.put(change)
        return SimpleNamespace(content=json.dumps(answer))

    for module in (external_integrations, daily_synthesis):
        monkeypatch.setattr(module, 'get_llm', lambda *_a, **_k: SimpleNamespace(invoke=invoke))
    cache = ('get_generic_cache', 'set_generic_cache', 'delete_generic_cache')
    nothing = ('enforce_chat_quota', 'require_generated_compute', *cache)
    for module, name in [*((users, name) for name in nothing), (external_integrations, 'require_generated_compute')]:
        monkeypatch.setattr(module, name, MagicMock(return_value=None))
    for module in (external_integrations, background):
        monkeypatch.setattr(module, 'get_user_name', lambda *_a, **_k: 'Synthetic Owner')
    return given


@pytest.fixture
def remembered(monkeypatch):
    """The facts of the account. A test adds its own."""
    facts = []
    monkeypatch.setattr(MemoryService, 'read', lambda *_a, **_k: facts)
    return facts


@pytest.fixture
def phone(monkeypatch):
    """The account has a phone that gets the push."""
    monkeypatch.setattr(users.notification_db, 'get_all_tokens', lambda _uid: ['token'])


@pytest.fixture
def limited(monkeypatch):
    """Sets one of the limits of the check."""
    return lambda limit, value: monkeypatch.setattr(recap_sources, limit, value)


@pytest.fixture
def deleted_at(account, monkeypatch):
    """Puts a deletion right before or right after one step. None takes the record away."""

    def at(step, change, *, after=False):
        real = getattr(daily_summaries, step)

        def with_deletion(*args, **options):
            if not after:
                account.put(change)
            result = real(*args, **options)
            if after:
                account.put(change)
            return result

        monkeypatch.setattr(daily_summaries, step, with_deletion)

    return at


@pytest.mark.parametrize('recorded_inputs', [True, False])
@pytest.mark.parametrize('depth', ['normal', 'deep'])
@pytest.mark.parametrize('state', NOT_FOR_A_NEW_RECAP)
def test_a_recap_written_again_uses_nothing_of_a_gone_conversation(
    account, http, model, remembered, state, depth, recorded_inputs
):
    gone = {
        path: {**recorded(GONE), **row} if path.endswith('/source') else row
        for path, row in NOT_FOR_A_NEW_RECAP[state].items()
    }
    when = datetime(2026, 12, 20, 11, tzinfo=timezone.utc)
    account.user.update({'daily_summary_depth': depth})
    account.put({**gone, 'conversations/live': recorded(KEPT)})
    account.put(
        {
            f'action_items/{key}': {'description': text, 'conversation_id': key, 'created_at': when, 'completed': False}
            for key, text in (('live', KEPT), ('source', GONE))
        }
    )
    remembered += [
        fact(GONE, 'source'),
        fact(GONE, 'source', 'live'),
        fact('Synthetic fact of the day', 'live'),
        fact('Synthetic fact added by hand', by_hand=True),
    ]
    background.clear_prompt_data_cache()
    how = {'coverage_basis': 'finished_conversations_in_no_earlier_recap'} if recorded_inputs else {}
    account.recap(**MIXED, **how)

    # The second time nothing in the stored recap names the gone conversation any more.
    for _ in range(2):
        answer = http.post('/v1/users/daily-summaries/recap/regenerate')
        assert answer.status_code == 200, answer.text
        stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
        assert KEPT in model[-1] and stored['headline'] == KEPT
        assert stored['visibility'] == 'private'  # its link was closed, and a new text doesn't open it
        assert [task['description'] for task in stored['action_items']] == [KEPT]
        assert len(stored['memories_learned']) == 2
        assert GONE not in str((model, stored)) + answer.text
        assert http.get('/v1/users/daily-summaries/recap').json()['overview'] == KEPT
    assert ('Synthetic fact added by hand' in model[-1]) == (depth == 'deep')


@pytest.fixture
def day(account, model, meanwhile):
    """A day of one conversation, and what happens while its recap is written."""
    background.clear_prompt_data_cache()
    account.put({'conversations/live': recorded(KEPT)})
    return meanwhile


@pytest.mark.parametrize('visibility', ['shared', 'private'])
@pytest.mark.parametrize('state', ['marker', 'record missing', 'stored'])
def test_a_new_text_never_opens_a_closed_link(account, http, day, state, visibility):
    account.put(STATES[state])
    account.recap(**{**MIXED, 'visibility': visibility})
    link = lambda: http.get('/v1/daily-summaries/recap/shared').status_code
    before = link()

    answer = http.post('/v1/users/daily-summaries/recap/regenerate')

    assert (answer.status_code, answer.json()['overview']) == (200, KEPT)
    assert before == link() == (200 if (state, visibility) == ('stored', 'shared') else 404)
    if visibility == 'shared':
        assert http.patch('/v1/users/daily-summaries/recap/visibility?value=shared').status_code == 200
        assert link() == 200


DELETED_MEANWHILE = {'deleted_conversations/live': {}}


@pytest.fixture
def its_turn(monkeypatch):
    """No other worker has the day, and the account may have a recap."""
    for name in ('try_acquire_daily_summary_lock', 'release_daily_summary_lock', 'generated_compute_allowed'):
        monkeypatch.setattr(recap_job, name, lambda *_a, **_k: True)


@pytest.fixture
def scheduled(account, day, its_turn):
    """The job completes a recap of the day that was stored as failed."""
    account.put({'conversations/live': talked(KEPT)})
    start = datetime(2026, 12, 20, tzinfo=timezone.utc)
    return lambda: recap_job._generate_and_store_daily_summary(
        account.uid, '2026-12-20', start, start + timedelta(days=1)
    )


@pytest.mark.parametrize('state, visibility', [('record missing', 'private'), ('stored', 'shared')])
def test_the_scheduled_recap_never_opens_a_closed_link(account, scheduled, state, visibility):
    account.put(STATES[state])
    account.recap(**{**MIXED, 'status': 'failed'})

    written, _, declined = scheduled()

    assert declined is None and written['id'] == 'recap'
    stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
    assert (stored['overview'], stored['visibility'], stored['status']) == (KEPT, visibility, 'generated')


@pytest.mark.parametrize('state', ['something from before the pairing went into it', *UNCLEAR])
def test_the_scheduled_recap_uses_nothing_of_a_gone_conversation(account, model, scheduled, state):
    for path, row in NOT_FOR_A_NEW_RECAP[state].items():
        words = talked(GONE) if path in ('conversations/source', 'conversations/donor') else {}
        account.put({path: {**words, **row}})

    written, created, _ = scheduled()

    assert created and [ref['id'] for ref in written['conversation_refs']] == ['live']
    assert KEPT in model[-1] and GONE not in str((model, written))


def test_the_scheduled_recap_is_not_stored_after_a_deletion(account, day, scheduled):
    day.append(DELETED_MEANWHILE)

    with pytest.raises(ConversationMarkersUnavailable):
        scheduled()

    assert not list(account.user.collection('daily_summaries').stream())


@pytest.mark.parametrize(
    'change, owner_sees',
    [(DELETED_MEANWHILE, 404), ({'conversations/live': {'deleted': True, 'v3_rederive_live_undone': 'run'}}, 200)],
)
def test_a_source_that_goes_while_the_text_is_written_stops_the_new_text(account, http, day, change, owner_sees):
    row = account.recap(**LIVE)
    day.append(change)

    answer = http.post('/v1/users/daily-summaries/recap/regenerate')

    assert (answer.status_code, KEPT in answer.text) == (503, False)
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row
    assert http.get('/v1/users/daily-summaries/recap').status_code == owner_sees


@pytest.mark.parametrize('path', ['regenerate', 'scheduled'])
def test_a_deletion_between_the_check_and_the_write_stops_the_write(account, http, day, scheduled, deleted_at, path):
    deleted_at('ready_to_store', DELETED_MEANWHILE, after=True)
    if path == 'scheduled':
        with pytest.raises(ConversationMarkersUnavailable):
            scheduled()
        assert not list(account.user.collection('daily_summaries').stream())
        return
    row = account.recap(**LIVE)
    assert http.post('/v1/users/daily-summaries/recap/regenerate').status_code == 503
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row


def test_a_recap_made_on_request_is_read_back(account, http, scheduled, deleted_at):
    deleted_at('create_daily_summary', DELETED_MEANWHILE, after=True)

    answer = http.post('/v1/users/daily-summaries', json={'date': '2026-12-20'})

    assert (answer.status_code, KEPT in answer.text) == (503, False)


@pytest.fixture
def retry(account, scheduled, monkeypatch):
    """The job comes back to a recap that was stored and not delivered."""
    for name, answer in {'_display_date_for_now': date(2026, 12, 20), '_run_open_loops_daily_pass': None}.items():
        monkeypatch.setattr(recap_job, name, MagicMock(return_value=answer))
    start = datetime(2026, 12, 20, tzinfo=timezone.utc)
    given = lambda *_a: (start, [account.user.collection('conversations').document('live').get().to_dict()])
    monkeypatch.setattr(recap_job.recap_window, 'uncovered_inputs', given)
    return lambda: recap_job._send_summary_notification((account.uid, ['token'], 'UTC', None, True, True))


@pytest.mark.parametrize('state', ['marker', 'record missing', 'waiting', 'stored'])
def test_a_retry_never_replaces_the_stored_text(account, model, retry, sent, state):
    account.put({**STATES, 'waiting': {'conversations/source': {'pairing_pending': True}}}[state])
    row = account.recap(**MIXED)

    retry()
    retry()

    stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
    stored.pop('notification_delivery_completed', None)
    assert stored == row
    # Only a deletion on record hides the text from the owner too. Then the day gets another one, which is sent.
    assert (len(model), len(sent.pushes)) == {'marker': (1, 1), 'stored': (0, 1)}.get(state, (0, 0))
    told = [message.notification.body for messages in sent.pushes for message in messages]
    assert told == {'marker': [KEPT], 'stored': [GONE]}.get(state, [])


@pytest.mark.parametrize('state', ['marker', 'record missing'])
def test_a_recap_that_was_sent_is_not_sent_again(account, http, model, retry, sent, state):
    account.put(STATES[state])
    row = account.recap(**MIXED, notification_delivery_completed=True)

    retry()
    retry()

    assert (sent.pushes, sent.posts) == ([], [])
    # Only a deletion on record hides something from the owner. Then a whole recap takes the place of what is left.
    assert (len(model) > 0) == (state == 'marker')
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row
    [shown] = http.get('/v1/users/daily-summaries').json()['summaries']
    assert shown['overview'] == (KEPT if state == 'marker' else GONE)


def test_a_retry_with_nothing_left_to_write_from_sends_nothing(account, model, retry, sent):
    account.put(DELETED_MEANWHILE)
    account.recap(**LIVE)

    retry()

    assert (sent.pushes, sent.posts, model) == ([], [], [])


@pytest.mark.parametrize('depth', ['normal', 'deep'])
def test_a_new_recap_uses_only_facts_of_its_own_conversations(account, http, day, model, remembered, depth):
    account.user.update({'daily_summary_depth': depth})
    account.put({'conversations/other': {}})
    account.recap('earlier', date='2026-12-19', **{**LIVE, 'headline': 'Synthetic earlier recap', 'overview': GONE})
    goal = {'title': 'Synthetic goal', 'is_active': True, 'created_at': datetime(2026, 12, 1, tzinfo=timezone.utc)}
    account.put({'goals/one': goal})
    facts = {
        'Synthetic of today': fact('Synthetic of today', 'live'),
        'Synthetic by hand': fact('Synthetic by hand', by_hand=True),
        'Synthetic of another day': fact('Synthetic of another day', 'other'),
        'Synthetic of both days': fact('Synthetic of both days', 'other', 'live'),
        'Synthetic of nowhere': fact('Synthetic of nowhere', 'a/b'),
        'Synthetic without a source': fact('Synthetic without a source'),
        'Synthetic by hand earlier': fact(
            'Synthetic by hand earlier', by_hand=True, when=datetime(2026, 12, 19, 23, 59, tzinfo=timezone.utc)
        ),
        'Synthetic by hand later': fact(
            'Synthetic by hand later', by_hand=True, when=datetime(2026, 12, 21, tzinfo=timezone.utc)
        ),
    }
    remembered += facts.values()
    account.recap(**LIVE)

    answer = http.post('/v1/users/daily-summaries/recap/regenerate')

    assert answer.status_code == 200, answer.text
    used = [text for text in facts if re.search(rf'{text}(?! earlier| later)', model[-1])]
    assert used == (['Synthetic of today', 'Synthetic by hand'] if depth == 'deep' else [])
    assert ('Synthetic goal' in model[-1]) == (depth == 'deep')
    assert 'Synthetic earlier recap' not in model[-1] and GONE not in model[-1]
    stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
    # The card has the same rule as the text.
    shown = {'Synthetic of today', 'Synthetic by hand'}
    assert {entry['content'] for entry in stored['memories_learned']} == shown
    # An older version would hand unknown fields to everybody.
    assert not {'earlier_recap_refs', 'source_conversation_ids'} & set(str(stored).replace("'", ' ').split())


def test_nothing_of_a_discarded_conversation_goes_in(account, http, day, model):
    account.put({'conversations/noise': {**recorded(GONE), 'discarded': True}})
    account.recap(**LIVE, coverage_basis='finished_conversations_in_no_earlier_recap')
    refs = [{'id': 'noise'}, {'id': 'live'}]
    account.user.collection('daily_summaries').document('recap').update({'conversation_refs': refs})

    assert http.post('/v1/users/daily-summaries/recap/regenerate').status_code == 200

    stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
    assert GONE not in str((model, stored))
    assert [entry['conversation_ids'] for entry in stored['highlights']] == [['live']]


def test_a_discarded_conversation_is_not_even_looked_up(account, billed):
    account.put({'conversations/noise': {'discarded': True}})
    rows = [{'id': 'live'}, {'id': 'noise', 'discarded': True}]

    assert recap_sources.usable_conversations(account.uid, rows) == rows[:1]
    assert billed.reads == 2


def test_a_day_of_discarded_conversations_gets_no_recap(account, http, day, model):
    account.put({'conversations/live': {**recorded(GONE), 'discarded': True}})
    account.recap(**LIVE, coverage_basis='finished_conversations_in_no_earlier_recap')

    assert (http.post('/v1/users/daily-summaries/recap/regenerate').status_code, model) == (400, [])


@pytest.mark.parametrize('sharing, link', [('private', 404), ('shared', 200)])
def test_a_new_text_keeps_what_was_stored_while_it_was_written(account, http, day, sharing, link):
    row = account.recap(**{**LIVE, 'visibility': 'shared' if sharing == 'private' else 'private'})
    day.append({'daily_summaries/recap': {**row, 'visibility': sharing, 'notification_delivery_completed': True}})

    assert http.post('/v1/users/daily-summaries/recap/regenerate').status_code == 200

    stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
    assert (stored['overview'], stored['visibility'], stored['notification_delivery_completed']) == (
        KEPT,
        sharing,
        True,
    )
    assert http.get('/v1/daily-summaries/recap/shared').status_code == link


WAITING = {'conversations/source': {**recorded(GONE), 'pairing_pending': True}}
ALL_INPUTS = {'coverage_basis': 'finished_conversations_in_no_earlier_recap'}


@pytest.mark.parametrize('recorded_inputs', [True, False])
def test_a_recording_that_waits_for_its_proof_stays_in_the_recap_of_its_owner(
    account, http, day, model, sent, recorded_inputs
):
    when = datetime(2026, 12, 20, 11, tzinfo=timezone.utc)
    account.put({**WAITING, 'conversations/other': {'pairing_pending': True}})
    for key in ('source', 'other'):
        account.put({f'action_items/{key}': {'description': key, 'conversation_id': key, 'created_at': when}})
    account.recap(**MIXED, **(ALL_INPUTS if recorded_inputs else {}))

    for _ in range(2):
        answer = http.post('/v1/users/daily-summaries/recap/regenerate')
        assert answer.status_code == 200, answer.text
        assert KEPT in model[-1] and GONE in model[-1]
        assert {ref['id'] for ref in answer.json()['conversation_refs']} == {'live', 'source'}
        assert {task['description'] for task in answer.json()['action_items']} == {'source', 'other'}

    stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
    deliver(account, stored)
    assert (sent.pushes, sent.posts) == ([], [])
    assert http.get('/v1/daily-summaries/recap/shared').status_code == 404


def test_a_recap_that_is_sent_leaves_out_what_waits_for_its_proof(account, model, retry, scheduled, sent):
    when = datetime(2026, 12, 20, 11, tzinfo=timezone.utc)
    account.put({**WAITING, 'action_items/one': {'description': GONE, 'conversation_id': 'source', 'created_at': when}})

    written, created, _ = scheduled()
    retry()

    assert created and [ref['id'] for ref in written['conversation_refs']] == ['live']
    assert GONE not in str((model, written)) and len(sent.pushes) == 1


@pytest.fixture
def nights(account, day, model, its_turn):
    """The nightly job, once per day. Moves the recordings and recaps back by the days between."""
    account.put({'conversations/live': None})
    now = datetime.now(timezone.utc)

    def night(number):
        """Night 0 is the last one, today."""
        date_of_night = (now - timedelta(days=number)).replace(hour=0, minute=0, second=0, microsecond=0)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return (datetime.now(timezone.utc) - timedelta(days=number)).astimezone(tz)

        with pytest.MonkeyPatch.context() as patch:
            for module in (recap_job, recap_sources):
                patch.setattr(module, 'datetime', Clock)
            written, _, declined = recap_job._generate_and_store_daily_summary(
                account.uid, f'{date_of_night:%Y-%m-%d}', date_of_night, date_of_night + timedelta(days=1), current=True
            )
        return [ref['id'] for ref in written['conversation_refs']] if written else declined

    def record(key, days_ago, **fields):
        start = now - timedelta(days=days_ago, hours=1)
        times = {'created_at': start, 'started_at': start, 'finished_at': start + timedelta(minutes=9)}
        account.put({f'conversations/{key}': {**talked(KEPT), **times, **fields}})

    return SimpleNamespace(run=night, record=record)


def left_out(caplog):
    return [line.split('proof ')[1] for line in caplog.messages if 'event=daily_summary_waits_for_proof' in line]


@pytest.mark.parametrize('proven_after', [1, 2, 3])
def test_a_later_night_takes_a_recording_once_it_is_proven(account, nights, caplog, proven_after):
    caplog.set_level('INFO')
    nights.record('waited', 3, pairing_pending=True)
    for number in range(4):
        nights.record(f'day{number}', number)
    taken = {}
    for number in (3, 2, 1, 0):
        if 3 - number == proven_after:
            account.put({'conversations/waited': {'pairing_pending': False}}, merge=True)
        taken[number] = nights.run(number)

    nights_with_it = [number for number, ids in taken.items() if 'waited' in ids]

    if proven_after < 3:
        assert nights_with_it == [3 - proven_after]
        assert left_out(caplog) == ['later=1 lost=0'] * proven_after
    else:
        # The last night that looked back far enough was the one before. It said so.
        assert nights_with_it == []
        assert left_out(caplog) == ['later=1 lost=0', 'later=1 lost=0', 'later=0 lost=1']


def test_a_day_with_only_unproven_recordings_has_a_recap_that_is_not_sent(account, http, nights, sent, caplog):
    caplog.set_level('INFO')
    nights.record('waited', 0, pairing_pending=True)

    assert nights.run(0) == ['waited']

    [row] = [doc.to_dict() for doc in account.user.collection('daily_summaries').stream()]
    deliver(account, row)
    assert (sent.pushes, sent.posts, left_out(caplog)) == ([], [], [])
    assert http.get(f'/v1/users/daily-summaries/{row["id"]}').status_code == 200
    account.put({'conversations/waited': {'pairing_pending': False}}, merge=True)
    deliver(account, row)
    assert (len(sent.pushes), len(sent.posts)) == (1, 1)


def test_the_test_recap_of_such_a_day_is_in_the_list_and_not_sent(account, http, day, phone, sent):
    account.put({'conversations/live': {**recorded(KEPT), 'pairing_pending': True}})

    assert http.post('/v1/users/daily-summary-settings/test', json={'date': DAY}).status_code == 503

    assert (sent.pushes, sent.posts) == ([], [])
    assert len(http.get('/v1/users/daily-summaries').json()['summaries']) == 1


def test_the_days_a_recap_looks_back_are_those_that_the_report_counts():
    assert recap_sources._LAST_CHANCE == recap_job.recap_window.LOOKBACK - timedelta(days=1)


EXCLUDED = {'conversations/source': {**recorded(GONE), 'content_kind': 'media'}}


@pytest.fixture
def media_left_out(monkeypatch):
    """Recordings of a film are no input. The recap doesn't name them."""
    out = lambda _uid, row, *, consumer: getattr(row, 'content_kind', None) == 'media'
    for module in (users, recap_job, external_integrations):
        monkeypatch.setattr(module, 'exclude_from_derived', out)


@pytest.mark.parametrize('way', ['regenerate', 'test recap'])
def test_the_card_has_no_fact_of_a_conversation_the_recap_does_not_name(
    account, http, day, phone, sent, remembered, media_left_out, way
):
    account.put(EXCLUDED)
    remembered += [fact(GONE, 'source'), fact('Synthetic of today', 'live')]
    account.recap(**MIXED, **ALL_INPUTS)
    if way == 'regenerate':
        made = http.post('/v1/users/daily-summaries/recap/regenerate').json()['id']
    else:
        made = http.post('/v1/users/daily-summary-settings/test', json={'date': DAY}).json()['summary_id']

    stored = account.user.collection('daily_summaries').document(made).get().to_dict()

    assert [ref['id'] for ref in stored['conversation_refs']] == ['live']
    assert [entry['content'] for entry in stored['memories_learned']] == ['Synthetic of today']


def test_a_day_with_nothing_to_write_from_keeps_its_recap(account, http, day, model, media_left_out):
    account.put({**EXCLUDED, 'conversations/live': {**recorded(KEPT), 'content_kind': 'media'}})
    row = account.recap(**MIXED, **ALL_INPUTS)

    assert http.post('/v1/users/daily-summaries/recap/regenerate').status_code == 400
    assert http.post('/v1/users/daily-summary-settings/test', json={'date': DAY}).status_code == 400

    assert model == [] and users.delete_generic_cache.call_count == 1
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row


UNLISTED = {'headline': KEPT, 'overview': KEPT, 'highlights': LIVE['highlights']}
DAY_DELETION = {'deleted_at': datetime(2026, 12, 22, tzinfo=timezone.utc)}


@pytest.mark.parametrize(
    'old, change, opens',
    [
        (MIXED, None, True),
        (MIXED, {'deleted_conversations/unrelated': {}}, True),
        (MIXED, {'deleted_conversations/source': {'owner_deleted': True}}, False),
        (MIXED, {'deleted_conversations/donor': {'sync_merged_into': 'source', 'owner_deleted': True}}, False),
        (MIXED, {'daily_summaries/recap': {**MIXED, **LIVE, 'date': DAY, 'visibility': 'shared'}}, False),
        (UNLISTED, None, True),
        (UNLISTED, {'deleted_conversations/forgotten': DAY_DELETION}, False),
    ],
)
def test_a_deletion_right_before_the_write_closes_the_old_link(account, http, day, deleted_at, old, change, opens):
    account.put({'conversations/source': {'sync_merged_from': ['donor']}})
    account.put({'deleted_conversations/donor': {'sync_merged_into': 'source'}})
    account.recap(**old)
    link = lambda: http.get('/v1/daily-summaries/recap/shared').status_code
    assert link() == 200
    deleted_at('ready_to_store', change or {}, after=True)

    answer = http.post('/v1/users/daily-summaries/recap/regenerate')

    assert (answer.status_code, answer.json()['overview']) == (200, KEPT)
    stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
    assert (link(), stored['visibility']) == ((200, 'shared') if opens else (404, 'private'))


@pytest.mark.parametrize('step', ['ready_to_store', 'set_for_account'])
@pytest.mark.parametrize('path', ['regenerate', 'scheduled'])
def test_a_recap_deleted_while_it_is_written_again_does_not_come_back(
    account, http, day, scheduled, deleted_at, path, step
):
    account.recap(**LIVE, **({} if path == 'regenerate' else {'status': 'failed'}))
    deleted_at(step, {'daily_summaries/recap': None})

    if path == 'regenerate':
        assert http.post('/v1/users/daily-summaries/recap/regenerate').status_code == 404
    else:
        with pytest.raises(NotFound):
            scheduled()

    assert not list(account.user.collection('daily_summaries').stream())


ANY_DELETION = {'deleted_conversations/unrelated': {}}


def busy_day(account, count):
    """Conversations of one day, each made of its own recording, in an account with a deletion."""
    start = datetime(2026, 12, 20, tzinfo=timezone.utc)
    account.put(ANY_DELETION)
    writer = account.client.batch()
    for n in range(count):
        when = start + timedelta(minutes=n)
        row = {**recorded(f'Synthetic number {n}'), 'started_at': when, 'created_at': when, 'id': f'c{n}'}
        rows = account.user.collection('conversations')
        writer.set(rows.document(f'c{n}'), {**row, 'v3_recording_ids': [f'r{n}']})
        writer.set(rows.document(f'r{n}'), {'id': f'r{n}'})
        if n % 200 == 199 or n == count - 1:
            writer.commit()
            writer = account.client.batch()
    return [{'id': f'c{n}', 'started_at': start + timedelta(minutes=n)} for n in range(count)]


def test_a_day_of_300_conversations_and_recordings_is_complete(account, http, model, sent):
    busy_day(account, 300)
    account.user.collection('conversations').document('live').delete()
    account.recap(**LIVE)
    account.user.collection('daily_summaries').document('recap').delete()
    account.recap(date=DAY, headline=KEPT, stats={})
    spent = []
    real = recap_sources._allow

    def allow(documents):
        spent.append(real(documents))
        return spent[-1]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(recap_sources, '_allow', allow)
        answer = http.post('/v1/users/daily-summaries/recap/regenerate')
        assert answer.status_code == 200, answer.text
        stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
        deliver(account, stored)

    assert {ref['id'] for ref in stored['conversation_refs']} == {f'c{n}' for n in range(300)}
    assert (len(sent.pushes), len(sent.posts)) == (1, 1)
    assert sum(budget.max_documents for budget in spent) <= 5_000
    assert sum(budget.docs_scanned for budget in spent) <= 3_000


def test_a_day_too_long_to_check_keeps_the_newest(account, limited, caplog):
    rows = busy_day(account, 60)
    limited('_DAY', 110)

    kept = recap_sources.usable_conversations(account.uid, rows)

    assert [row['id'] for row in kept] == [f'c{n}' for n in range(10, 60)]
    assert 'daily_summary_input_unchecked' in caplog.text


@pytest.mark.parametrize('limit, value', [('_CHECK_SECONDS', 0.0), ('_DAY', 1)])
def test_a_day_that_cannot_be_checked_is_not_written(account, http, day, model, limited, limit, value):
    account.put(ANY_DELETION)
    row = account.recap(**LIVE)
    limited(limit, value)

    assert http.post('/v1/users/daily-summaries/recap/regenerate').status_code == 503

    assert model == []
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row


@pytest.mark.parametrize('limit, kept', [(250, ['by hand', 'another']), (1, ['by hand'])])
def test_a_task_goes_before_the_recap_does(account, http, day, limited, limit, kept):
    when = datetime(2026, 12, 20, 11, tzinfo=timezone.utc)
    account.put({**ANY_DELETION, 'conversations/another': {}, 'deleted_conversations/gone': {}})
    for text, source in {
        'by hand': None,
        'another': 'another',
        'deleted': 'gone',
        'missing': 'x',
        'odd': 'a/b',
    }.items():
        task = {'description': text, 'conversation_id': source, 'created_at': when, 'completed': False}
        account.put({f'action_items/{text.replace(" ", "-")}': task})
    limited('_TASKS', limit)
    account.recap(**LIVE)

    answer = http.post('/v1/users/daily-summaries/recap/regenerate')

    assert (answer.status_code, answer.json()['overview']) == (200, KEPT)
    assert sorted(task['description'] for task in answer.json()['action_items']) == sorted(kept)


@pytest.mark.parametrize('known_deletions', [{}, ANY_DELETION])
@pytest.mark.parametrize('gone', ['live', 'recording', 'donor'])
def test_the_write_asks_for_everything_the_check_found(account, http, day, deleted_at, known_deletions, gone):
    made_of = {'v3_recording_ids': ['recording'], 'sync_merged_from': ['donor']}
    account.put(
        {
            **known_deletions,
            'conversations/live': {**recorded(KEPT), **made_of},
            'conversations/recording': {},
            'conversations/donor': {'deleted': True, 'sync_merged_into': 'live'},
        }
    )
    row = account.recap(**LIVE)
    deleted_at('ready_to_store', {f'deleted_conversations/{gone}': {}}, after=True)

    assert http.post('/v1/users/daily-summaries/recap/regenerate').status_code == 503
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row


@pytest.mark.parametrize('change', [{'owner_deleted': True}, {'sync_merged_into': 'elsewhere'}])
def test_a_merged_one_that_its_owner_deletes_meanwhile_stops_the_write(account, http, day, deleted_at, change):
    marker = {'sync_merged_into': 'live'}
    account.put({'conversations/live': {**recorded(KEPT), 'sync_merged_from': ['donor']}})
    account.put({'deleted_conversations/donor': marker})
    row = account.recap(**LIVE)
    again = lambda: http.post('/v1/users/daily-summaries/recap/regenerate').status_code
    with pytest.MonkeyPatch.context() as before:
        before.setattr(daily_summaries, 'update_daily_summary', MagicMock(return_value=True))
        assert again() == 200
    deleted_at('ready_to_store', {'deleted_conversations/donor': {**marker, **change}}, after=True)

    assert again() == 503
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row


@pytest.mark.parametrize('answer', ['whole', 'one changed', 'one gone', 'one left out'])
def test_a_long_list_of_merged_ones_is_read_in_parts(account, http, day, monkeypatch, deleted_at, answer):
    names = [f'donor{number:03d}' for number in range(230)]
    account.put({'conversations/live': {**recorded(KEPT), 'sync_merged_from': names}})
    account.put({f'deleted_conversations/{name}': {'sync_merged_into': 'live'} for name in names})
    row = account.recap(**LIVE)
    changes = {'one changed': {'owner_deleted': True}, 'one gone': None}
    if answer in changes:
        deleted_at('ready_to_store', {'deleted_conversations/donor150': changes[answer]}, after=True)
    parts, real = [], firestore.Client.get_all

    def get_all(self, references, *args, **options):
        docs = list(real(self, references, *args, **options))
        if options.get('transaction') is not None and references[0].parent.id == 'deleted_conversations':
            parts.append(len(references))
            return [doc for doc in docs if answer != 'one left out' or doc.id != 'donor150']
        return docs

    monkeypatch.setattr(firestore.Client, 'get_all', get_all)

    code = http.post('/v1/users/daily-summaries/recap/regenerate').status_code

    assert code == (200 if answer == 'whole' else 503)
    assert (account.user.collection('daily_summaries').document('recap').get().to_dict() == row) == (code == 503)
    assert max(parts) <= 100 and (code == 503 or parts == 2 * [100, 100, 30])  # for the open link, for the text


def test_a_text_whose_sources_cannot_be_looked_up_is_not_stored(account):
    with pytest.raises(ConversationMarkersUnavailable):
        recap_sources.ready_to_store(account.uid, {**LIVE, 'highlights': 'live'}, client=account.client)


@pytest.mark.parametrize('sent_before', [True, False])
def test_the_schedule_does_not_send_a_day_again_after_the_test_recap(account, http, day, phone, sent, sent_before):
    account.recap(**LIVE, **({'notification_delivery_completed': True} if sent_before else {}))

    made = http.post('/v1/users/daily-summary-settings/test', json={'date': DAY}).json()['summary_id']

    stored = account.user.collection('daily_summaries').document(made).get().to_dict()
    assert bool(stored.get('notification_delivery_completed')) == sent_before


@pytest.mark.parametrize('way', ['schedule', 'test recap'])
def test_nothing_is_stored_or_sent_when_nobody_can_say_if_the_day_was_sent(
    account, http, day, scheduled, phone, monkeypatch, sent, way
):
    asked, real = [], firestore.Query.stream

    def stream(self, *args, **options):
        if self._parent.id != 'daily_summaries' or 'notification_delivery_completed' not in str(self._projection):
            return real(self, *args, **options)
        asked.append(options)
        raise ServiceUnavailable('synthetic outage')

    monkeypatch.setattr(firestore.Query, 'stream', stream)

    if way == 'schedule':
        with pytest.raises(ConversationMarkersUnavailable):
            scheduled()
    else:
        assert http.post('/v1/users/daily-summary-settings/test', json={'date': DAY}).status_code == 503

    assert (sent.pushes, list(account.user.collection('daily_summaries').list_documents())) == ([], [])
    assert asked == [{'timeout': 2.0, 'retry': FIRESTORE_NO_RETRY}]


@pytest.mark.parametrize('when', ['never', 'while it is written', 'after it was stored'])
def test_the_test_recap_is_not_sent_after_a_deletion(account, http, day, phone, deleted_at, sent, when):
    if when == 'while it is written':
        day.append(DELETED_MEANWHILE)
    if when == 'after it was stored':
        deleted_at('create_daily_summary', DELETED_MEANWHILE, after=True)

    answer = http.post('/v1/users/daily-summary-settings/test', json={'date': '2026-12-20'})

    assert (answer.status_code, len(sent.pushes)) == ((200, 1) if when == 'never' else (503, 0)), answer.text
    stored = len(list(account.user.collection('daily_summaries').stream()))
    assert stored == (when != 'while it is written')


def test_deleting_the_account_removes_recaps_and_old_episodes(account, monkeypatch):
    account.recap()
    account.put({'episodes/old': {'composed_notes': KEPT}, 'daily_summary_generation/day': {}})
    left = lambda: {
        row.id for name in ('daily_summaries', 'episodes') for row in account.user.collection(name).stream()
    }
    assert left() == {'recap', 'old'}

    from database import batch_pipeline_purge

    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda uid: None)  # its own emulator proofs
    for name in ('purge_plugin_user_state', 'delete_generic_cache', 'invalidate_public_approved_apps_cache'):
        monkeypatch.setattr(user_data_deletion, name, lambda *_a: None)
    user_data_deletion.purge_user_subtree(account.uid, account.client, delete_collection_recursive)

    assert left() == set()
