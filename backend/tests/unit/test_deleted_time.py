"""The time an account's owner deleted: the rule, the stored time, the upload door and the Support command."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock

from google.api_core.exceptions import Aborted, DeadlineExceeded
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers
from google.cloud.firestore_v1.types import BatchGetDocumentsResponse, Document
import pytest

from config import deleted_time as rule
from config.deleted_time import DeletedSpan, DeletedTimeUnreadable, Mode, Verdict
from database import deleted_time as stored, deleted_time_changes
from scripts.support import ops
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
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


def counted(site: Site, verdict: str) -> float:
    return VERDICTS.labels(site.value, verdict)._value.get()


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
    order = [Verdict.KEEP, Verdict.HOLD]
    at_door = rule.judge_file(spans_of(case['spans']), case['start'], trusted=case['trusted'], now=case['now'])
    assert order.index(at_door) <= order.index(Verdict(case['verdict']))


@pytest.mark.parametrize('raw,expected', [(None, 'off'), ('', 'off'), ('off', 'off'), ('on', 'on')])
def test_only_the_exact_words_turn_it_on(monkeypatch, raw, expected):
    monkeypatch.delenv('DELETED_TIME_ENABLED', raising=False)
    if raw is not None:
        monkeypatch.setenv('DELETED_TIME_ENABLED', raw)
    monkeypatch.setenv('DELETED_TIME_MODE', 'on')  # the name of an earlier draft
    assert rule.mode() == expected


@pytest.mark.parametrize('word', ['count', 'ON', ' on ', 'OFF', 'onn', 'true', '1', 'yes'])
def test_any_other_word_stops_the_process(monkeypatch, word):
    """Go refuses the same words (deleted_time_test.go)."""
    monkeypatch.setenv('DELETED_TIME_ENABLED', word)
    with pytest.raises(ValueError):
        rule.mode()
    with pytest.raises(ValueError):
        runpy.run_path(rule.__file__)


@pytest.mark.parametrize('off', ['off', '', None])
@pytest.mark.parametrize('stored_cuts', [None, True, [], [{'start': NOW, 'end': NOW}]])
def test_off_does_not_even_look_at_a_leftover_mark(monkeypatch, off, stored_cuts):
    monkeypatch.delenv('DELETED_TIME_ENABLED', raising=False)
    if off is not None:
        monkeypatch.setenv('DELETED_TIME_ENABLED', off)
    asked = []
    recording = Mock(get=lambda field: asked.append(field) or stored_cuts)
    assert rule.cut_spans(recording) is stored_cuts
    assert asked == ['deleted_spans']


def row(**change: Any) -> dict:
    return {'start': None, 'end': NOW, 'set_at': NOW, **change}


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
        {'version': 1, 'spans': [{'end': NOW, 'set_at': NOW}]},  # no start is not "everything"
        {'version': 1, 'spans': [row(end='2026-12-26T09:00:00Z')]},
        {'version': 1, 'spans': [row(set_at=NOW + timedelta(minutes=6))]},  # set by a clock that is wrong
    ],
)
def test_an_unclear_time_is_never_read_as_nothing_deleted(document):
    with pytest.raises(DeletedTimeUnreadable):
        rule.parse_spans(document, now=NOW.timestamp())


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
    monkeypatch.setattr(door, 'scoped_spans', read)
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    return spans, read, now


def body(response) -> dict:
    return json.loads(response.body)


async def test_old_sound_stays_on_the_phone(account):
    _, _, now = account
    before = counted(Site.UPLOAD, 'hold')
    answer = await door.answer(UID, [name(now - 40 * DAY), name(now - 11 * DAY)])
    assert answer.status_code == 409
    assert body(answer) == {'code': 'record_capture_conflict', 'detail': 'Retain local audio', 'retryable': False}
    assert counted(Site.UPLOAD, 'hold') == before + 2


async def test_new_sound_goes_on_from_the_first_second(account):
    _, _, now = account
    assert await door.answer(UID, [name(now - 10 * DAY + 1)]) is None
    assert await door.answer(UID, [name(now - 60)]) is None


async def test_an_upload_that_is_part_old_goes_on_to_the_exact_check(account):
    _, _, now = account
    assert await door.answer(UID, [name(now - 40 * DAY), name(now - 60)]) is None


@pytest.mark.parametrize('doubted', ['clock_run', 'before_2024', 'future', 'no_date'])
async def test_sound_without_a_sure_date_is_held(account, monkeypatch, doubted):
    _, _, now = account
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


async def test_a_deleted_period_leaves_older_and_newer_sound_alone(account):
    spans, _, now = account
    spans[:] = [DeletedSpan(now - 30 * DAY, now - 20 * DAY, now - 10 * DAY)]
    answers = [await door.answer(UID, [name(now - days * DAY)]) for days in (31, 25, 15)]
    assert [answer and answer.status_code for answer in answers] == [None, 409, None]


@pytest.mark.parametrize('off', ['off', '', None])
async def test_off_reads_nothing_and_says_nothing(account, monkeypatch, caplog, off):
    _, read, now = account
    monkeypatch.delenv('DELETED_TIME_ENABLED') if off is None else monkeypatch.setenv('DELETED_TIME_ENABLED', off)
    monkeypatch.setenv('DELETED_TIME_MODE', 'on')
    counts = Mock()
    monkeypatch.setattr(door, 'observe', counts)
    with caplog.at_level('DEBUG'):
        assert await door.answer(UID, [name(now - 40 * DAY)]) is None
    read.assert_not_called()
    counts.assert_not_called()
    assert not [record for record in caplog.records if record.name == door.__name__]


def test_the_counter_is_on_the_metrics_page_only_once_it_counts():
    """A new process: here another test may have counted already."""
    code = (
        'from prometheus_client import generate_latest as page; from utils.observability import deleted_time as d; '
        "print(b'deleted_time' in page()); d.observe(d.Site.UPLOAD, None); d.observe(d.Site.UPLOAD, None); "
        "print(b'verdict=\"unreadable\"} 2.0' in page())"
    )
    for switch, first in (('', 'False'), ('off', 'False'), ('on', 'True')):
        env = {**os.environ, 'DELETED_TIME_ENABLED': switch}
        done = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, check=True)
        assert done.stdout.split() == [first, 'True']


async def test_an_unread_time_asks_the_phone_to_come_back(account, caplog):
    _, read, now = account
    before = counted(Site.UPLOAD, UNREADABLE)
    read.side_effect = RuntimeError(f'cannot read users/{UID}')
    answer = await door.answer(UID, [name(now - 60)])
    assert answer.status_code == 503 and answer.headers['Retry-After']
    assert counted(Site.UPLOAD, UNREADABLE) == before + 1 and UID not in caplog.text


# ------------------------------------------------------------------ which accounts have one


class Accounts:
    """A list that can fail, on a clock the test moves."""

    def __init__(self) -> None:
        self.now, self.names, self.error, self.loads = 1000.0, frozenset({'with'}), None, 0
        self.scope = stored.AccountScope(self.load, clock=lambda: self.now)

    def load(self) -> frozenset[str] | None:
        self.loads += 1
        if self.error:
            raise self.error
        return self.names

    def after(self, seconds: float) -> tuple[bool, bool]:
        self.now += seconds
        return self.scope.clears('with'), self.scope.clears('without')


def test_only_the_accounts_on_the_list_need_a_lookup():
    accounts = Accounts()
    assert accounts.after(0) == (False, True) and accounts.after(30) == (False, True) and accounts.loads == 1
    accounts.names = frozenset({'with', 'without'})
    assert accounts.after(301) == (False, False)


def test_a_failing_list_still_clears_the_others_for_six_hours():
    accounts = Accounts()
    accounts.after(0)
    accounts.error = TimeoutError()
    assert accounts.after(3600) == (False, True)
    loads = accounts.loads
    assert accounts.after(10) == (False, True) and accounts.loads == loads
    assert not accounts.scope.clears('without', within=stored.SCOPE_SECONDS)
    assert accounts.after(6 * 3600) == (False, False)


@pytest.mark.parametrize('names,error', [(None, None), (frozenset(), RuntimeError('down'))])
def test_without_a_whole_list_every_account_is_looked_up(names, error):
    accounts = Accounts()
    accounts.names, accounts.error = names, error
    assert accounts.after(0) == (False, False)


@pytest.mark.parametrize('counted', [[[SimpleNamespace(value=2)]], [[SimpleNamespace(value=3)]], []])
def test_the_list_names_the_owners_and_must_be_whole(counted):
    """An answer that broke off, or none at all, would clear an account that has a deleted time."""
    client = MagicMock()
    group = client.collection_group.return_value
    owners = [SimpleNamespace(reference=SimpleNamespace(parent=SimpleNamespace(parent=Mock(id=uid)))) for uid in 'ab']
    group.select.return_value.limit.return_value.stream.return_value = owners
    group.count.return_value.get.return_value = counted
    if counted and counted[0][0].value == 2:
        assert stored.list_accounts(client) == {'a', 'b'}
        client.collection_group.assert_called_once_with('deletion_times')
        group.select.assert_called_once_with([])
    else:
        with pytest.raises(stored.DeletedTimeUnanswered):
            stored.list_accounts(client)
    group.select.return_value.limit.return_value.stream.return_value = owners * (stored.SCOPE_LIMIT // 2)
    assert stored.list_accounts(client) is None


# ------------------------------------------------------------------ what the database answers

AT = f'projects/synthetic/databases/(default)/documents/users/{UID}/deletion_times/current'
STORED = {'version': 1, 'spans': [{'start': None, 'end': NOW, 'set_at': NOW}]}


def found(name: str) -> BatchGetDocumentsResponse:
    return BatchGetDocumentsResponse({'found': Document(name=name, fields=_helpers.encode_dict(STORED))}, read_time=NOW)


def missing(name: str) -> BatchGetDocumentsResponse:
    return BatchGetDocumentsResponse({'missing': name}, read_time=NOW)


BROKEN = {
    'nothing': [],
    'only_a_time': [BatchGetDocumentsResponse(read_time=NOW)],
    'another_found': [found(AT.replace(UID, 'somebody'))],
    'another_missing': [missing(AT.replace(UID, 'somebody'))],
    'timeout': DeadlineExceeded('late'),
}


@pytest.fixture
def database(monkeypatch):
    """The real client over a transport that answers what the test says, for an account that is or is not listed."""

    def answers(given, *, listed: bool = True):
        client = firestore.Client(project='synthetic', credentials=AnonymousCredentials())
        get = Mock(side_effect=given) if isinstance(given, Exception) else Mock(side_effect=lambda **_: iter(given))
        monkeypatch.setattr(client, '_firestore_api_internal', SimpleNamespace(batch_get_documents=get))
        accounts = Accounts()
        accounts.names = frozenset({UID} if listed else ())
        monkeypatch.setattr(stored, 'scope', accounts.scope)
        return client, get

    return answers


def test_found_and_missing_are_the_only_answers(database):
    client, _ = database([found(AT)])
    assert stored.read_spans(UID, firestore_client=client) == rule.parse_spans(STORED)
    client, _ = database([missing(AT)])
    assert stored.read_spans(UID, firestore_client=client) == ()


@pytest.mark.parametrize('broken', BROKEN)
@pytest.mark.parametrize('read', [stored.read_spans, stored.scoped_spans])
def test_no_clear_answer_is_a_failed_read(database, broken, read):
    client, _ = database(BROKEN[broken])
    with pytest.raises((stored.DeletedTimeUnanswered, DeadlineExceeded)):
        read(UID, firestore_client=client)


@pytest.mark.parametrize('broken', BROKEN)
def test_an_account_without_one_never_suffers_from_a_failed_read(database, broken):
    client, get = database(BROKEN[broken], listed=False)
    assert stored.scoped_spans(UID, firestore_client=client) == ()
    get.assert_not_called()
    assert stored.read_spans(UID, firestore_client=client) == ()
    get.assert_called_once()


def test_a_transaction_that_must_start_again_is_told_so(database):
    client, _ = database(Aborted('contention'), listed=False)
    with pytest.raises(Aborted):
        stored.read_spans(UID, firestore_client=client)


def test_a_damaged_time_is_never_cleared_by_the_list(database):
    damaged = BatchGetDocumentsResponse({'found': Document(name=AT)}, read_time=NOW)
    client, _ = database([damaged], listed=False)
    with pytest.raises(DeletedTimeUnreadable):
        stored.read_spans(UID, firestore_client=client)


# ------------------------------------------------------------------ the Support command


class Operator:
    def __init__(self, monkeypatch, capsys) -> None:
        self.store = StrictFirestore({('users', UID): {'language': 'en'}}, require_begun=True)
        self.audit, self._capsys = FakeFirestore(), capsys
        monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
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


def test_set_is_a_dry_run_until_apply(operator):
    assert operator.run('set', *EVERYTHING)['dry_run'] is True and operator.spans == []
    operator.run('set', *EVERYTHING, '--apply')
    assert operator.spans == [
        {
            'start': None,
            'end': datetime(2026, 12, 25, 10, tzinfo=timezone.utc),
            'set_at': NOW,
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


@pytest.mark.parametrize('off', ['off', '', None])
def test_there_is_no_command_while_the_switch_is_off(operator, monkeypatch, off):
    operator.run('set', *EVERYTHING, '--apply')
    before, audits = json.dumps(operator.store.rows[PLACE], default=str), len(operator.audit.docs)
    monkeypatch.delenv('DELETED_TIME_ENABLED') if off is None else monkeypatch.setenv('DELETED_TIME_ENABLED', off)
    monkeypatch.setattr(command, '_firestore_client', Mock(side_effect=AssertionError('read')))
    for asked in (('show',), ('set', *PERIOD), ('set', *PERIOD, '--apply'), ('lift', *LOOKED, '1', '--apply')):
        with pytest.raises(SystemExit):
            operator.run(*asked)
    # Not from other code either.
    with pytest.raises(deleted_time_changes.DeletedTimeRefused, match='nothing is written'):
        deleted_time_changes.lift_span(UID, 0, revision=1, apply=True, client=operator.store)
    assert json.dumps(operator.store.rows[PLACE], default=str) == before and len(operator.audit.docs) == audits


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
