"""A deletion answers only once the stored AI profile is gone, and the new one is retried a few times."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from utils import ai_profile_refresh as refresh


@pytest.fixture
def waits(monkeypatch):
    waits = []
    monkeypatch.setattr(refresh._after_deletion, 'schedule', lambda item, delay: waits.append((item, delay)))
    monkeypatch.setattr(refresh, 'deletion_mark', lambda uid: None)
    return waits


@pytest.mark.parametrize(('owed', 'expected'), [(True, [(('u', 1), 60.0)]), (False, [])])
def test_a_refresh_is_scheduled_only_when_a_profile_is_owed(monkeypatch, waits, owed, expected):
    monkeypatch.setattr(refresh.users_db, 'forget_ai_user_profile', lambda uid, cid: owed)
    refresh.forget_profile_after_deletion('u', 'c')
    assert waits == expected


def test_a_failed_removal_answers_503(monkeypatch, waits):
    def fail(uid, cid):
        raise TimeoutError

    monkeypatch.setattr(refresh.users_db, 'forget_ai_user_profile', fail)
    with pytest.raises(HTTPException) as error:
        refresh.forget_profile_after_deletion('u', 'c')
    assert error.value.status_code == 503 and waits == []


@pytest.mark.parametrize(
    ('outcome', 'again'),
    [
        ('written', False),
        ('fresh', False),
        ('compute_denied', False),
        ('locked', True),
        ('superseded', True),
        (refresh.RefreshError('ai_profile_synthesis_failed'), True),
        (refresh.RefreshError('ai_profile_insufficient_data'), False),
        (refresh.ConversationEffectSourceChanged(), True),
        (refresh.ConversationEffectFenced(), False),
        (OSError(), True),
    ],
)
def test_only_a_passing_failure_is_tried_again(monkeypatch, waits, outcome, again):
    def run(uid, source):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(refresh, '_refresh_under_cooldown', run)
    refresh._refresh_after_deletion('u', 1)
    assert waits == ([(('u', 2), 60.0)] if again else [])
    waits.clear()
    refresh._refresh_after_deletion('u', refresh.MAX_ATTEMPTS_AFTER_DELETION)
    assert waits == []
    # The slot is free again after every outcome.
    assert all(refresh._automatic_slots.acquire(blocking=False) for _ in range(refresh.MAX_CONCURRENT_AUTOMATIC))
    for _ in range(refresh.MAX_CONCURRENT_AUTOMATIC):
        refresh._automatic_slots.release()


def test_the_switch_stops_the_new_profile_but_not_the_removal(monkeypatch, waits):
    removed = []
    monkeypatch.setenv(refresh.KILL_SWITCH_ENV, 'false')
    monkeypatch.setattr(refresh.users_db, 'forget_ai_user_profile', lambda uid, cid: removed.append(cid) or True)
    refresh.forget_profile_after_deletion('u', 'c')
    assert removed == ['c'] and refresh._refresh_after_deletion('u', 1) == 'disabled'


def test_an_answer_keeps_every_conversation_it_cites():
    from utils.chat_citations import cited_conversations

    few, many = [{'id': str(i)} for i in range(5)], [SimpleNamespace(id=str(i)) for i in range(7)]
    assert cited_conversations(few) == {}
    assert cited_conversations(many) == {'cited_conversation_ids': [str(i) for i in range(7)]}
