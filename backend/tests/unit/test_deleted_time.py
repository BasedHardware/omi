"""The time an account's owner deleted: the rule, the stored time, the upload door and the Support command."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
from typing import Any
from unittest.mock import Mock

import pytest

from config import deleted_time as rule
from config.deleted_time import DeletedSpan, DeletedTimeUnreadable, Mode, Verdict
from database import deleted_time as stored
from scripts.support import ops
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import deleted_time_counts
from utils.observability.deleted_time import UNREADABLE, VERDICTS, Site
from utils.support import deleted_time as command
from utils.sync import deleted_time_door as door

CASES = json.loads((Path(__file__).parents[1] / 'fixtures' / 'deleted_time_cases.json').read_text())
UID = 'uid-deleted-time'
PLACE = ('users', UID, 'deletion_times', 'current')
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
DAY = 86400.0


def spans_of(rows: list[dict]) -> tuple[DeletedSpan, ...]:
    return tuple(DeletedSpan(**row) for row in rows)


def counted(site: Site, mode: str, verdict: str) -> float:
    return VERDICTS.labels(site.value, mode, verdict)._value.get()


# ------------------------------------------------------------------ the rule


@pytest.mark.parametrize('case', CASES, ids=[case['name'] for case in CASES])
def test_the_rule_shared_with_go(case):
    spans = spans_of(case['spans'])
    verdict = rule.judge(spans, case['start'], case['seconds'], trusted=case['trusted'], now=case['now'])
    assert verdict == case['verdict']


@pytest.mark.parametrize('case', CASES, ids=[case['name'] for case in CASES])
def test_the_door_never_says_more_than_the_measured_length_would(case):
    if case['trusted'] and case['seconds'] <= 0:
        return  # a file always has a length
    order = [Verdict.KEEP, Verdict.HOLD, Verdict.REFUSE]
    at_door = rule.judge_file(spans_of(case['spans']), case['start'], trusted=case['trusted'], now=case['now'])
    assert order.index(at_door) <= order.index(Verdict(case['verdict']))


def test_a_file_is_refused_only_far_from_kept_time():
    now = 1_800_000_000.0
    span = DeletedSpan(None, now, now, verified=True)
    judged = {back: rule.judge_file([span], now - back, trusted=True, now=now) for back in (60, 121, DAY - 1, DAY)}
    assert judged == {60: Verdict.KEEP, 121: Verdict.HOLD, DAY - 1: Verdict.HOLD, DAY: Verdict.REFUSE}


@pytest.mark.parametrize(
    'raw,expected', [(None, 'off'), ('', 'off'), ('count', 'count'), (' ON ', 'on'), ('yes', 'off')]
)
def test_only_the_exact_words_turn_it_on(monkeypatch, raw, expected):
    monkeypatch.delenv('DELETED_TIME_MODE', raising=False)
    if raw is not None:
        monkeypatch.setenv('DELETED_TIME_MODE', raw)
    assert rule.mode() == expected


def row(**change: Any) -> dict:
    return {'start': None, 'end': NOW, 'set_at': NOW, 'verified': False, **change}


@pytest.mark.parametrize(
    'document',
    [
        {},
        {'version': 2, 'spans': []},
        {'version': 1},
        {'version': 1, 'spans': ['x']},
        {'version': 1, 'spans': [row(end=None)]},
        {'version': 1, 'spans': [row(end=NOW + timedelta(seconds=1))]},  # reaches past the moment it was set
        {'version': 1, 'spans': [row(start=NOW)]},
        {'version': 1, 'spans': [row(start='yesterday')]},
        {'version': 1, 'spans': [row(end=NOW.replace(tzinfo=None))]},
        {'version': 1, 'spans': [row(verified='yes')]},
    ],
)
def test_an_unclear_time_is_never_read_as_nothing_deleted(document):
    with pytest.raises(DeletedTimeUnreadable):
        rule.parse_spans(document)


def test_no_document_means_nothing_was_deleted():
    assert rule.parse_spans(None) == ()
    assert rule.parse_spans({'version': 1, 'spans': []}) == ()


# ------------------------------------------------------------------ the upload door


def name(at: float, part: str = '') -> str:
    return f'audio_phone_opus_16000_1_fs320_{part}{int(at)}.bin'


@pytest.fixture
def account(monkeypatch):
    """An account that deleted everything ten days ago."""
    now = time.time()
    spans = [DeletedSpan(None, now - 10 * DAY, now - 10 * DAY)]
    read = Mock(side_effect=lambda uid: tuple(spans))
    monkeypatch.setattr(door, 'read_spans', read)
    monkeypatch.setenv('DELETED_TIME_MODE', 'on')
    return spans, read, now


def body(response) -> dict:
    return json.loads(response.body)


async def test_old_sound_stays_on_the_phone(account):
    _, _, now = account
    before = counted(Site.UPLOAD, 'on', 'hold')
    answer = await door.answer(UID, [name(now - 40 * DAY), name(now - 11 * DAY)])
    assert answer.status_code == 409
    assert body(answer) == {'code': 'record_capture_conflict', 'detail': 'Retain local audio', 'retryable': False}
    assert counted(Site.UPLOAD, 'on', 'hold') == before + 2


async def test_new_sound_goes_on_from_the_first_second(account):
    _, _, now = account
    assert await door.answer(UID, [name(now - 10 * DAY + 1)]) is None
    assert await door.answer(UID, [name(now - 60)]) is None


async def test_an_upload_that_is_part_old_goes_on_to_the_exact_check(account):
    _, _, now = account
    assert await door.answer(UID, [name(now - 40 * DAY), name(now - 60)]) is None


@pytest.mark.parametrize('doubted', ['clock_run', 'before_2024', 'future', 'no_date'])
async def test_sound_without_a_sure_date_is_held_even_when_verified(account, monkeypatch, doubted):
    spans, _, now = account
    spans[:] = [DeletedSpan(None, now - 10 * DAY, now - 10 * DAY, verified=True)]
    names = {
        'clock_run': name(now - 40 * DAY, 'clke7_'),
        'before_2024': name(86400),
        'future': name(now + 3 * DAY),
        'no_date': 'audio_phone.bin',
    }
    assert (await door.answer(UID, [names[doubted]])).status_code == 409
    monkeypatch.setattr(door.time, 'time', lambda: now + 51 * DAY)
    if doubted != 'future':  # by then that date has passed
        assert await door.answer(UID, [names[doubted]]) is None


async def test_only_verified_time_ends_an_upload(account):
    spans, _, now = account
    spans[:] = [DeletedSpan(None, now - 10 * DAY, now - 10 * DAY, verified=True)]
    answer = await door.answer(UID, [name(now - 40 * DAY)])
    assert answer.status_code == 200
    assert body(answer) == {
        'new_memories': [],
        'updated_memories': [],
        'failed_segments': 0,
        'total_segments': 0,
        'errors': [],
    }
    # One file too near to kept time keeps the whole upload on the phone.
    assert (await door.answer(UID, [name(now - 40 * DAY), name(now - 10 * DAY - 600)])).status_code == 409


async def test_a_deleted_period_leaves_older_and_newer_sound_alone(account):
    spans, _, now = account
    spans[:] = [DeletedSpan(now - 30 * DAY, now - 20 * DAY, now - 10 * DAY)]
    answers = [await door.answer(UID, [name(now - days * DAY)]) for days in (31, 25, 15)]
    assert [answer and answer.status_code for answer in answers] == [None, 409, None]


async def test_counting_changes_no_answer(account, monkeypatch):
    _, read, now = account
    monkeypatch.setenv('DELETED_TIME_MODE', 'count')
    before = counted(Site.UPLOAD, 'count', 'hold')
    assert await door.answer(UID, [name(now - 40 * DAY)]) is None
    assert counted(Site.UPLOAD, 'count', 'hold') == before + 1
    read.side_effect = RuntimeError(UID)
    assert await door.answer(UID, [name(now - 40 * DAY)]) is None


async def test_off_reads_nothing(account, monkeypatch):
    _, read, now = account
    monkeypatch.setenv('DELETED_TIME_MODE', 'off')
    assert await door.answer(UID, [name(now - 40 * DAY)]) is None
    read.assert_not_called()


async def test_an_unread_time_asks_the_phone_to_come_back(account, caplog):
    _, read, now = account
    before = counted(Site.UPLOAD, 'on', UNREADABLE)
    read.side_effect = RuntimeError(f'cannot read users/{UID}')
    answer = await door.answer(UID, [name(now - 60)])
    assert answer.status_code == 503 and answer.headers['Retry-After']
    assert counted(Site.UPLOAD, 'on', UNREADABLE) == before + 1 and UID not in caplog.text


def test_the_text_counter_never_raises(monkeypatch, caplog):
    monkeypatch.setenv('DELETED_TIME_MODE', 'on')
    spans = (DeletedSpan(None, NOW.timestamp(), NOW.timestamp()),)
    monkeypatch.setattr(deleted_time_counts, 'read_spans', lambda uid, firestore_client=None: spans)
    before = counted(Site.TEXT, 'on', 'hold')
    old = NOW - timedelta(days=2)
    deleted_time_counts.count(UID, old, old + timedelta(minutes=5), site=Site.TEXT)
    assert counted(Site.TEXT, 'on', 'hold') == before + 1
    monkeypatch.setattr(deleted_time_counts, 'read_spans', Mock(side_effect=RuntimeError(UID)))
    deleted_time_counts.count(UID, old, None, site=Site.TEXT)
    assert UID not in caplog.text


# ------------------------------------------------------------------ the Support command


class Operator:
    def __init__(self, monkeypatch, capsys) -> None:
        self.store = StrictFirestore({('users', UID): {'language': 'en'}}, require_begun=True)
        self.audit, self._capsys = FakeFirestore(), capsys
        monkeypatch.setattr(ops, '_adc_principal', lambda: 'operator')
        monkeypatch.setattr(command, '_firestore_client', lambda: self.store)
        monkeypatch.setattr(command, '_now', lambda: NOW)

    def run(self, action: str, *flags: str, uid: str = UID, ticket: str = '1234', actor: str = 'support') -> Any:
        argv = ['--ticket', ticket, '--actor', actor, '--reason', 'asked in writing', '--agent', 'vm']
        assert ops.main([*argv, 'deleted-time', action, uid, *flags], firestore_client=self.audit) == 0
        printed = self._capsys.readouterr().out
        assert uid not in printed
        return json.loads(printed)

    @property
    def spans(self) -> list[dict]:
        return (self.store.rows.get(PLACE) or {'spans': []})['spans']


EVERYTHING = ('--everything', '--before', '2026-12-25T10:00Z')
PERIOD = ('--from', '2026-11-01T00:00Z', '--before', '2026-11-05T00:00Z')
LOOKED = ('--index', '0', '--revision')


@pytest.fixture
def operator(monkeypatch, capsys) -> Operator:
    return Operator(monkeypatch, capsys)


def test_set_is_a_dry_run_until_apply_and_starts_unverified(operator):
    assert operator.run('set', *EVERYTHING)['dry_run'] is True and operator.spans == []
    operator.run('set', *EVERYTHING, '--apply')
    assert operator.spans == [
        {
            'start': None,
            'end': datetime(2026, 12, 25, 10, tzinfo=timezone.utc),
            'set_at': NOW,
            'verified': False,
            'case': '1234',
            'set_by': 'support',
        }
    ]
    assert operator.run('set', *EVERYTHING, '--apply')['changed'] is False
    operator.run('set', *PERIOD, '--apply')
    assert [span['start'] is None for span in operator.spans] == [True, False]
    assert operator.run('show')['revision'] == 2
    assert stored.read_spans(UID, firestore_client=operator.store) == rule.parse_spans(operator.store.rows[PLACE])


@pytest.mark.parametrize(
    'flags,message',
    [
        (('--everything', '--before', '2026-12-26T09:01Z'), 'future'),
        (('--from', '2026-11-05T00:00Z', '--before', '2026-11-05T00:00Z'), 'before the end'),
    ],
)
def test_set_refuses_a_future_or_empty_time(operator, flags, message):
    with pytest.raises(command.DeletedTimeCommandError, match=message):
        operator.run('set', *flags, '--apply')
    assert operator.spans == []


@pytest.mark.parametrize('flags', [('--before', '2026-12-25T10:00Z'), (*PERIOD, '--everything'), ('--everything',)])
def test_set_must_say_a_period_or_everything(operator, flags):
    with pytest.raises(SystemExit):
        operator.run('set', *flags, '--apply')


def test_a_time_without_a_zone_is_refused(operator):
    with pytest.raises(SystemExit):
        operator.run('set', '--everything', '--before', '2026-12-25T10:00', '--apply')


def test_lift_needs_the_state_somebody_looked_at(operator):
    operator.run('set', *EVERYTHING, '--apply')
    with pytest.raises(command.DeletedTimeCommandError, match='changed since you looked'):
        operator.run('lift', *LOOKED, '0', '--apply')
    with pytest.raises(command.DeletedTimeCommandError, match='no such span'):
        operator.run('lift', '--index', '1', '--revision', '1', '--apply')
    assert operator.run('lift', *LOOKED, '1')['changed'] is True and len(operator.spans) == 1
    operator.run('lift', *LOOKED, '1', '--apply')
    assert operator.spans == [] and stored.read_spans(UID, firestore_client=operator.store) == ()


def test_verify_needs_a_second_person_and_the_clock(operator):
    operator.run('set', *EVERYTHING, '--apply')
    with pytest.raises(command.DeletedTimeCommandError, match='second person'):
        operator.run('verify', *LOOKED, '1', '--clock-was-right', '--apply')
    with pytest.raises(SystemExit):
        operator.run('verify', *LOOKED, '1', '--apply', actor='lead')
    operator.run('verify', *LOOKED, '1', '--clock-was-right', '--apply', actor='lead')
    assert (operator.spans[0]['verified'], operator.spans[0]['verified_by']) == (True, 'lead')


def test_an_unknown_account_and_one_being_deleted_are_refused(operator):
    with pytest.raises(command.DeletedTimeCommandError, match='no such account'):
        operator.run('set', *EVERYTHING, '--apply', uid='uid-other')
    operator.store.rows[('account_deletions', UID)] = {'wipe_status': 'pending'}
    with pytest.raises(command.DeletedTimeCommandError, match='already started'):
        operator.run('set', *EVERYTHING, '--apply')
    assert operator.spans == []


def test_nothing_else_is_written_and_no_account_is_named(operator, monkeypatch):
    operator.store.rows[('legal_holds', UID)] = {'active': True}
    operator.run('set', *EVERYTHING, '--apply')
    assert set(operator.store.rows) == {('users', UID), ('legal_holds', UID), PLACE}
    monkeypatch.setattr(command, '_firestore_client', Mock(side_effect=RuntimeError(f'cannot read users/{UID}')))
    with pytest.raises(command.DeletedTimeCommandError) as refused:
        operator.run('show')
    assert UID not in str(refused.value) and UID not in str(list(operator.audit.docs.values()))


@pytest.mark.parametrize('ticket,actor', [('the owner', 'support'), ('1234', 'someone@example.com')])
def test_words_and_addresses_are_not_stored(operator, ticket, actor):
    with pytest.raises(command.DeletedTimeCommandError):
        operator.run('set', *EVERYTHING, '--apply', ticket=ticket, actor=actor)
    assert operator.spans == []
