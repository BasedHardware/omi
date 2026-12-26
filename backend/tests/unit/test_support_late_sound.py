"""The operator command that shows sound a deletion hid (utils/support/late_sound.py)."""

from argparse import Namespace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import account_deletion_marker
from database.support_actions import ActionContext, ActionRecord
from utils.support import late_sound


@pytest.fixture
def command(monkeypatch):
    done = []
    when = [datetime(2026, 12, 25, hour, tzinfo=timezone.utc) for hour in (8, 9, 10, 11, 12)]
    mark = {'client_session_id': None, 'created_at': when[2], 'started_at': when[2], 'finished_at': when[3]}
    marks = [
        dict(mark, id='gone'),
        dict(mark, id='no end is known', created_at=when[1], started_at=when[1], finished_at=None),
        dict(mark, id='ended before', started_at=when[0], finished_at=when[1]),
        dict(mark, id='began after', started_at=when[4], finished_at=when[4]),
        dict(mark, id='shown already', late_sound_shown_at=when[4]),
        {key: value for key, value in dict(mark, id='cleared by the server').items() if key != 'client_session_id'},
    ]
    monkeypatch.setattr(late_sound, '_firestore_client', lambda: 'client')
    monkeypatch.setattr(late_sound.deleted_intervals, 'marks_created_between', lambda *a: marks)
    monkeypatch.setattr(late_sound.deleted_intervals, 'show_late_sound', lambda c, u, *ids: done.append(ids))
    rows = [{'id': 'copy', 'recording': True}, {'id': 'gone', 'recording': True, 'deleted': True}, {'id': 'card'}]
    monkeypatch.setattr(late_sound.deleted_intervals, 'rows_between', lambda *a: done.append(a[2:]) or rows)
    monkeypatch.setattr(late_sound.triggers, 'changed', lambda uid, id, source: done.append(('plan', id)))
    monkeypatch.setattr(late_sound.batch_go_privacy, 'show_late_sound', lambda *a: done.append('go') or 2)
    account = {'refuses': False}
    monkeypatch.setattr(late_sound, 'shows_nothing', lambda c, u: account['refuses'])
    settled = {'uid': True}
    monkeypatch.setattr(late_sound.hidden_speech_deletions, 'settle', lambda c, u: settled[u])

    def run(
        first='2026-12-25T10:00:00+00:00',
        last='2026-12-25T11:00:00+00:00',
        deletion_owed=False,
        refuses=False,
        **options
    ):
        settled['uid'], account['refuses'] = not deletion_owed, refuses
        context = ActionContext(ticket='t', actor='a', reason='r', agent='g', **options)
        return late_sound.show(Namespace(uid='uid', first=first, last=last), context, ActionRecord(action_id='1')), done

    return run


def test_the_command_opens_the_deletions_of_that_time_before_it_asks_for_the_sound(command):
    assert command() == ({'deletions_to_open': 2}, [])
    counts, done = command(apply=True)
    # Opened marks hide nothing more, so the recordings of all their time are planned again: up to 4 h without an end.
    whole = tuple(datetime(2026, 12, 25, hour, tzinfo=timezone.utc) for hour in (9, 13))
    assert done == [whole, (['gone', 'no end is known'], ['copy']), ('plan', 'copy'), 'go']
    assert counts == {'deletions_to_open': 2, 'recordings_planned_again': 1, 'sessions_to_publish': 2}


def test_the_command_does_not_count_a_recording_that_its_owner_deleted(command, monkeypatch):
    """The builder makes no conversation of it, so nothing of it comes back."""
    rows = [{'id': 'copy', 'recording': True}, {'id': 'own', 'recording': True, 'v3_owner_deleted': True}]
    monkeypatch.setattr(late_sound.deleted_intervals, 'rows_between', lambda *a: rows)
    counts, done = command(apply=True)
    assert counts['recordings_planned_again'] == 1 and [step for step in done if step[0] == 'plan'] == [
        ('plan', 'copy')
    ]
    assert 'v3_owner_deleted' in late_sound.deleted_intervals.ROW_FIELDS


def test_a_repeat_after_an_error_plans_the_same_recordings_again(command, monkeypatch):
    """The first run opened the marks and then failed, so they are open already."""
    command(apply=True)
    marks = late_sound.deleted_intervals.marks_created_between()
    monkeypatch.setattr(
        late_sound.deleted_intervals,
        'marks_created_between',
        lambda *a: [{**mark, 'late_sound_shown_at': mark['created_at']} for mark in marks],
    )
    counts, done = command(apply=True)
    assert done[4:] == [done[0], ([], ['copy']), ('plan', 'copy'), 'go']
    assert counts == {'deletions_to_open': 0, 'recordings_planned_again': 1, 'sessions_to_publish': 2}


def test_the_command_opens_nothing_when_it_cannot_plan_everything_again(command, monkeypatch):
    monkeypatch.setattr(late_sound.deleted_intervals, 'ROW_PAGE', 3)
    with pytest.raises(late_sound.LateSoundError):
        command(apply=True)
    assert len(command()[1]) == 1, 'only the read'


def test_the_command_waits_for_what_the_person_deleted_since(command):
    assert command(deletion_owed=True) == ({'deletions_to_open': 2}, [])
    with pytest.raises(late_sound.LateSoundError):
        command(deletion_owed=True, apply=True)
    assert command() == ({'deletions_to_open': 2}, [])  # it opened no deletion and asked for no sound


@pytest.mark.parametrize('apply', [False, True])
def test_the_command_opens_nothing_for_an_account_that_can_be_shown_nothing(command, apply):
    with pytest.raises(late_sound.LateSoundError):
        command(refuses=True, apply=apply)
    assert command() == ({'deletions_to_open': 2}, [])  # it opened no deletion and asked for no sound


OFF = {'private_cloud_sync_enabled': False}
E2EE = {'data_protection_level': 'e2ee'}


@pytest.mark.parametrize(
    ('user', 'deletion', 'nothing'),
    [
        ({}, None, False),
        (OFF, None, False),
        (E2EE, None, True),
        ({**OFF, **E2EE}, None, True),
        ({'migration_status': {'status': 'running'}}, None, True),
        (None, None, True),
        ({}, 'pending_deletion', True),
        ({}, 'running', True),
        ({}, 'cancelled', False),
    ],
)
def test_an_account_that_refuses_go_is_shown_nothing(monkeypatch, user, deletion, nothing):
    asked = []
    status = lambda uid, **options: asked.append((uid, options)) or deletion
    monkeypatch.setattr(account_deletion_marker, 'get_user_deletion_wipe_status', status)
    client = MagicMock()
    row = SimpleNamespace(exists=user is not None, to_dict=lambda: user)
    client.collection.return_value.document.return_value.get.return_value = row
    assert late_sound.shows_nothing(client, 'shown') is nothing
    assert asked == [('shown', {'firestore_client': client, 'fresh': True})]  # not from the cache


@pytest.mark.parametrize(
    'first,last',
    [
        ('2026-12-25T10:00:00+00:00', '2026-12-25T10:00:00+00:00'),
        ('2026-12-25T10:00:00+00:00', '2026-12-27T10:00:00+00:00'),
        ('2026-12-25T10:00:00', '2026-12-25T11:00:00'),
        ('yesterday', 'today'),
    ],
)
def test_the_command_refuses_an_unclear_time(command, first, last):
    with pytest.raises(late_sound.LateSoundError):
        command(first, last, apply=True)
