"""What is written or removed: a new recap after a deletion, and the deletion of the account. Firestore emulator.

Run: firebase emulators:exec --only firestore --project demo-omi \\
  "cd backend && .venv/bin/python -m pytest tests/integration/test_recap_rewrite_emulator.py"
"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import daily_summaries, user_data_deletion
from database.conversation_markers import ConversationMarkersUnavailable
from database.users import delete_collection_recursive
from models.memories import Evidence, MemoryCategory, MemoryDB
from routers import users
from tests.support.recap_accounts import (  # noqa: F401 - the fixtures are used by name
    GONE,
    HIDDEN,
    KEPT,
    LIVE,
    MIXED,
    STATES,
    account,
    http,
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


def fact(text, *sources):
    """A memory made from these conversations."""
    when = datetime(2026, 12, 20, 10, tzinfo=timezone.utc)
    return MemoryDB(
        id=f'{text} {len(sources)}',
        uid='synthetic-owner',
        content=text,
        category=MemoryCategory.interesting,
        created_at=when,
        updated_at=when,
        conversation_id=sources[-1] if sources else None,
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
    for name in ('enforce_chat_quota', 'require_generated_compute', 'get_generic_cache', 'set_generic_cache'):
        monkeypatch.setattr(users, name, MagicMock(return_value=None))
    monkeypatch.setattr(external_integrations, 'require_generated_compute', MagicMock())
    for module in (external_integrations, background):
        monkeypatch.setattr(module, 'get_user_name', lambda *_a, **_k: 'Synthetic Owner')
    return given


@pytest.mark.parametrize('recorded_inputs', [True, False])
@pytest.mark.parametrize('depth', ['normal', 'deep'])
@pytest.mark.parametrize('state', HIDDEN)
def test_a_recap_written_again_uses_nothing_of_a_gone_conversation(
    account, http, model, monkeypatch, state, depth, recorded_inputs
):
    gone = {path: {**recorded(GONE), **row} if path.endswith('/source') else row for path, row in STATES[state].items()}
    when = datetime(2026, 12, 20, 11, tzinfo=timezone.utc)
    account.user.update({'daily_summary_depth': depth})
    account.put({**gone, 'conversations/live': recorded(KEPT)})
    account.put(
        {
            f'action_items/{key}': {'description': text, 'conversation_id': key, 'created_at': when, 'completed': False}
            for key, text in (('live', KEPT), ('source', GONE))
        }
    )
    facts = [
        fact(GONE, 'source'),
        fact(GONE, 'source', 'live'),
        fact('Synthetic fact of the day', 'live'),
        fact('Synthetic fact added by hand'),
    ]
    monkeypatch.setattr(MemoryService, 'read', lambda *_a, **_k: facts)
    background.clear_prompt_data_cache()
    how = {'coverage_basis': 'finished_conversations_in_no_earlier_recap'} if recorded_inputs else {}
    account.recap(**MIXED, **how)

    # The second time nothing in the stored recap names the gone conversation any more.
    for _ in range(2):
        answer = http.post('/v1/users/daily-summaries/recap/regenerate')
        assert answer.status_code == 200, answer.text
        stored = account.user.collection('daily_summaries').document('recap').get().to_dict()
        assert KEPT in model[-1] and stored['headline'] == KEPT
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
def scheduled(account, day, monkeypatch):
    """The job completes a recap of the day that was stored as failed."""
    for name in ('try_acquire_daily_summary_lock', 'generated_compute_allowed'):
        monkeypatch.setattr(recap_job, name, lambda *_a, **_k: True)
    monkeypatch.setattr(recap_job, 'release_daily_summary_lock', lambda *_a: None)
    talk = {'text': KEPT, 'speaker': 'SPEAKER_00', 'speaker_id': 0, 'is_user': False, 'start': 0.0, 'end': 9.0}
    account.put({'conversations/live': {**recorded(KEPT), 'transcript_segments': [talk]}})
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


def test_the_scheduled_recap_is_not_stored_after_a_deletion(account, day, scheduled):
    day.append(DELETED_MEANWHILE)

    with pytest.raises(ConversationMarkersUnavailable):
        scheduled()

    assert not list(account.user.collection('daily_summaries').stream())


def test_a_deletion_while_the_text_is_written_keeps_it_from_the_owner(account, http, day):
    row = account.recap(**LIVE)
    day.append(DELETED_MEANWHILE)

    answer = http.post('/v1/users/daily-summaries/recap/regenerate')

    assert (answer.status_code, KEPT in answer.text) == (503, False)
    assert account.user.collection('daily_summaries').document('recap').get().to_dict() == row
    assert http.get('/v1/users/daily-summaries/recap').status_code == 404


@pytest.mark.parametrize('when', ['never', 'while it is written', 'after it was stored'])
def test_the_test_recap_is_not_sent_after_a_deletion(account, http, day, monkeypatch, when):
    sent = MagicMock()
    monkeypatch.setattr(users, 'send_notification', sent)
    monkeypatch.setattr(users.notification_db, 'get_all_tokens', lambda _uid: ['token'])
    if when == 'while it is written':
        day.append(DELETED_MEANWHILE)
    if when == 'after it was stored':
        store = daily_summaries.create_daily_summary
        monkeypatch.setattr(
            daily_summaries,
            'create_daily_summary',
            lambda *args: (store(*args), account.put(DELETED_MEANWHILE))[0],
        )

    answer = http.post('/v1/users/daily-summary-settings/test', json={'date': '2026-12-20'})

    assert (answer.status_code, sent.call_count) == ((200, 1) if when == 'never' else (503, 0)), answer.text
    stored = len(list(account.user.collection('daily_summaries').stream()))
    assert stored == (when != 'while it is written')


def test_an_earlier_recap_with_a_missing_source_does_not_block_every_later_one(account):
    account.recap('found', date='2026-12-18', headline=KEPT, **LIVE, earlier_recap_refs=[])
    account.recap('missing', date='2026-12-19', headline=GONE, **LIVE, earlier_recap_refs=[])
    account.user.collection('daily_summaries').document('missing').update({'conversation_refs': [{'id': 'source'}]})
    account.put({'deleted_conversations/unrelated': {}})

    text, sources = external_integrations._deep_reflection_context(account.uid, '2026-12-20')

    assert (KEPT in text, GONE in text, sources) == (True, False, ['live'])


def test_deleting_the_account_removes_recaps_and_old_episodes(account, monkeypatch):
    account.recap()
    account.put({'episodes/old': {'composed_notes': KEPT}, 'daily_summary_generation/day': {}})
    left = lambda: {
        row.id for name in ('daily_summaries', 'episodes') for row in account.user.collection(name).stream()
    }
    assert left() == {'recap', 'old'}

    from database import batch_pipeline_purge

    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda uid: None)  # its own emulator proofs
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_a: None)
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda _key: None)
    monkeypatch.setattr(user_data_deletion, 'invalidate_public_approved_apps_cache', lambda: None)
    user_data_deletion.purge_user_subtree(account.uid, account.client, delete_collection_recursive)

    assert left() == set()
