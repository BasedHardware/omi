"""The time an account's owner deleted: the rule, the list in memory and the upload door."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import runpy
import threading
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock

from fastapi import UploadFile
from fastapi.responses import JSONResponse
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers
from google.cloud.firestore_v1.types import BatchGetDocumentsResponse, Document
import pytest

from config import deleted_time as rule
from config.deleted_time import NOTHING, SETTLED_SECONDS, Account, DeletedTimeUnreadable, Span
from database import deleted_time as stored
from tests.unit.fixtures.deleted_time import before, nothing_can_be_listed, switch_on, switch_on_unreadable
from utils.observability.deleted_time import ACCOUNTS, ALARMS, UNREADABLE, VERDICTS, Alarm, Site, alarm
from utils.sync import deleted_time_door as door, waiting_uploads
from utils.sync.upload_response_attribution import attribute

CASES = json.loads((Path(__file__).parents[1] / 'fixtures' / 'deleted_time_cases.json').read_text())
UID = 'uid-deleted-time'
PLACE = ('users', UID, 'deletion_times', 'current')
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
DAY = 86400.0


def counted(site: Site, verdict: str) -> float:
    return VERDICTS.labels(site.value, verdict)._value.get()


def alarms(kind: Alarm) -> float:
    return ALARMS.labels(kind.value)._value.get()


# ------------------------------------------------------------------ the rule


@pytest.mark.parametrize('case', CASES, ids=[case['name'] for case in CASES])
def test_the_rule_shared_with_go(case):
    account = Account(*(tuple(Span(**row) for row in case[name]) for name in ('spans', 'passes', 'lifted')))
    account = replace(account, items=frozenset({'it'} if case.get('item') else ()))
    assert rule.judge(account, case['start'], case['seconds'], trusted=case['trusted'], item='it') == case['verdict']


@pytest.mark.parametrize('raw,expected', [(None, 'off'), ('', 'off'), ('off', 'off'), ('on', 'on')])
def test_only_the_exact_words_turn_it_on(monkeypatch, raw, expected):
    monkeypatch.delenv('DELETED_TIME_ENABLED', raising=False)
    if raw is not None:
        monkeypatch.setenv('DELETED_TIME_ENABLED', raw)
    assert rule.mode() == expected


@pytest.mark.parametrize('word', ['count', 'ON', ' on ', 'OFF', 'onn', 'true', '1', 'yes'])
def test_any_other_word_stops_the_process(monkeypatch, word):
    """Go refuses the same words (deleted_time_test.go)."""
    monkeypatch.setenv('DELETED_TIME_ENABLED', word)
    with pytest.raises(ValueError):
        runpy.run_path(rule.__file__)


def row(**change: Any) -> dict:
    return {'start': None, 'end': NOW, **change}


@pytest.mark.parametrize(
    'document',
    [
        {},
        *({'version': version, 'spans': []} for version in (0, 2, 3, True, 1.0, '1', None)),  # Go refuses the same
        {'version': 1},
        {'version': 1, 'spans': ['x']},
        {'version': 1, 'spans': [row(end=None)]},
        {'version': 1, 'spans': [row(start=NOW)]},
        {'version': 1, 'spans': [row(start='yesterday')]},
        {'version': 1, 'spans': [row(end=NOW.replace(tzinfo=None))]},
        {'version': 1, 'spans': [{'end': NOW}]},  # no start is not "everything"
        {'version': 1, 'spans': [row(end='2026-12-26T09:00:00Z')]},
        {'version': 1, 'spans': [], 'passes': [row(end=None)]},
        {'version': 1, 'spans': [], 'passes': None},
        {'version': 1, 'spans': [], 'lifted': None},
        {'version': 1, 'spans': [], 'lifted': [row(end=None)]},
    ],
)
def test_an_unclear_document_is_never_read_as_nothing_deleted(document):
    with pytest.raises(DeletedTimeUnreadable):
        rule.parse(document)


def test_no_document_means_nothing_was_deleted():
    assert rule.parse(None) == rule.parse({'version': 1, 'spans': []}) == NOTHING


# ------------------------------------------------------------------ the list in memory


class Process:
    """One process on a clock the test moves. The list is asked for when the test says so."""

    def __init__(self) -> None:
        self.now, self.listed, self.error = 1000.0, {'with': before(500.0), 'damaged': None}, None
        self.alone = Mock(return_value=NOTHING)
        self.borders = stored.Borders(self.load, self.alone, clock=lambda: self.now)
        self.borders.start = Mock()  # no thread

    def load(self) -> dict[str, Account | None]:
        if self.error:
            raise self.error
        return dict(self.listed)


@pytest.fixture
def process(monkeypatch):
    monkeypatch.setattr(stored, 'FIRST_LIST_SECONDS', 0.0)
    return Process()


def test_a_healthy_process_answers_from_memory(process):
    assert process.borders.refresh()
    assert process.borders.of('with') == before(500.0) and process.borders.of('without') == NOTHING
    assert ACCOUNTS._value.get() == 2
    with pytest.raises(DeletedTimeUnreadable):
        process.borders.of('damaged')
    process.alone.assert_not_called()


def test_a_failed_refresh_keeps_the_last_list_and_raises_an_alarm(process, caplog):
    process.borders.refresh()
    process.error, seen = RuntimeError(f'cannot list users/{UID}'), alarms(Alarm.REFRESH_FAILED)
    process.now += stored.LEASE_SECONDS
    assert not process.borders.refresh()
    assert process.borders.of('with') == before(500.0)
    assert alarms(Alarm.REFRESH_FAILED) == seen + 1
    assert 'event=deleted_time_alarm kind=refresh_failed exception_type=RuntimeError' in caplog.text
    assert UID not in caplog.text
    process.alone.assert_not_called()


def test_a_new_time_holds_everywhere_after_two_and_a_half_minutes_whatever_fails(process):
    """Go has the same number (deleted_time_test.go). A process with an older list asks for the account itself."""
    assert stored.LEASE_SECONDS == 150.0
    process.borders.refresh()
    process.error, process.alone.return_value = TimeoutError(), before(900.0)
    process.now += 150.0
    assert process.borders.of('without') == NOTHING
    process.now += 0.1
    assert process.borders.of('without') == before(900.0)


def test_only_without_a_recent_list_one_account_is_looked_up(process):
    process.borders.refresh()
    process.now, seen = process.now + stored.LEASE_SECONDS + 1, alarms(Alarm.DIRECT_LOOKUP)
    process.alone.return_value = before(700.0)
    assert process.borders.of('without') == process.borders.of('with') == before(700.0)
    assert alarms(Alarm.DIRECT_LOOKUP) == seen + 1  # once, not for every request
    # An account that has none is served as always, and only one that cannot be read has to come back.
    process.alone.return_value = NOTHING
    assert process.borders.of('without') == NOTHING
    process.borders.refresh()
    process.alone.reset_mock()
    assert process.borders.of('without') == NOTHING
    process.alone.assert_not_called()
    process.now += stored.LEASE_SECONDS + 1
    process.alone.side_effect = None
    process.borders.of('without')
    assert alarms(Alarm.DIRECT_LOOKUP) == seen + 2


async def test_both_reads_failing_pauses_even_an_unlisted_upload_by_default(process, monkeypatch):
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    monkeypatch.setattr(stored, 'borders', process.borders)
    assert process.borders.refresh()
    process.now += stored.LEASE_SECONDS + 1
    process.error = process.alone.side_effect = TimeoutError()
    seen = alarms(Alarm.OLD_LIST)
    for uid in ('without', 'with'):
        reply = await door.check(uid, [file(name(time.time()))], device=None, platform='ios', app_version=None)
        assert reply.answer.status_code == 429 and reply.answer.headers['Retry-After'] == '60'
        assert reply.answer.headers['X-Omi-Rate-Limit-Reason'] == 'backfill_capacity'
    assert alarms(Alarm.OLD_LIST) == seen


@pytest.fixture
def opted_in(process):
    process.borders = stored.Borders(process.load, process.alone, clock=lambda: process.now, allow_old_list=True)
    process.borders.start = Mock()
    return process


@pytest.mark.parametrize('failure', [TimeoutError(), DeletedTimeUnreadable(stored.NO_ANSWER)])
def test_an_outage_of_both_looks_stops_nobody_who_has_no_deleted_time(opted_in, failure):
    """Reviewer's case. The last list still holds everybody on it, and an operator hears of it for as long as it lasts."""
    opted_in.borders.refresh()
    opted_in.now, seen = opted_in.now + 1800, alarms(Alarm.OLD_LIST)
    opted_in.error = opted_in.alone.side_effect = failure
    for tries in (1, 2):
        assert not opted_in.borders.refresh()
        for _ in range(3):
            assert opted_in.borders.of('without') == NOTHING and opted_in.borders.of('with') == before(500.0)
        assert alarms(Alarm.OLD_LIST) == seen + tries
    with pytest.raises(DeletedTimeUnreadable):
        opted_in.borders.of('damaged')
    # The new list counts at once, and an account that says something unclear is never read from the old one.
    opted_in.alone.side_effect = DeletedTimeUnreadable('version')
    with pytest.raises(DeletedTimeUnreadable):
        opted_in.borders.of('without')
    opted_in.error = None
    opted_in.borders.refresh()
    assert opted_in.borders.of('without') == NOTHING and alarms(Alarm.OLD_LIST) == seen + 2


def test_a_list_that_is_older_than_half_an_hour_decides_nothing(opted_in):
    """Security's limit: a time that was set meanwhile may be unknown here for no longer than this. Go names the same number."""
    opted_in.borders.refresh()
    opted_in.now, seen = opted_in.now + 1801, alarms(Alarm.OLD_LIST)
    opted_in.error = opted_in.alone.side_effect = TimeoutError()
    for uid in ('without', 'with'):
        with pytest.raises(DeletedTimeUnreadable):
            opted_in.borders.of(uid)
    assert alarms(Alarm.OLD_LIST) == seen


def test_a_process_that_never_had_a_list_guesses_nothing(opted_in):
    opted_in.error = opted_in.alone.side_effect = TimeoutError()
    opted_in.borders.refresh()
    seen = alarms(Alarm.OLD_LIST)
    with pytest.raises(DeletedTimeUnreadable):
        opted_in.borders.of('without')
    assert alarms(Alarm.OLD_LIST) == seen


def test_a_slow_list_is_as_old_as_its_question(process):
    listed = process.load

    def slow():
        process.now += stored.LEASE_SECONDS + 1
        return listed()

    process.borders._load = slow
    process.borders.refresh()
    process.borders.of('without')
    process.alone.assert_called_once_with('without')


def test_a_new_process_waits_for_its_first_list(monkeypatch):
    """The upload that comes first must not go through while the list is on its way."""
    ready = threading.Event()

    def load():
        ready.wait(5)
        return {'with': before(500.0)}

    borders = stored.Borders(load, Mock(side_effect=AssertionError('looked up')))
    threading.Timer(0.05, ready.set).start()
    assert borders.of('with') == before(500.0)


async def test_the_event_loop_never_waits_for_a_list(monkeypatch):
    process = Process()
    process.borders.refresh()
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    monkeypatch.setattr(stored, 'borders', process.borders)
    monkeypatch.setattr(stored, 'run_blocking', Mock(side_effect=AssertionError('left the loop')))
    assert await stored.account_async('with') == before(500.0) and await stored.account_async('x') == NOTHING


@pytest.mark.parametrize('off', ['off', '', None])
async def test_off_asks_for_nothing(monkeypatch, off):
    monkeypatch.delenv('DELETED_TIME_ENABLED', raising=False)
    if off is not None:
        monkeypatch.setenv('DELETED_TIME_ENABLED', off)
    monkeypatch.setattr(stored, 'borders', None)
    stored.start()
    assert stored.account(UID) == await stored.account_async(UID) == NOTHING
    assert not stored.holds(UID, {'capture_at': 1.0}, Site.SEND)
    await stored.watch_connection(UID, device='d', source='omi', own_provider=False)


def test_the_list_names_the_owners_and_keeps_a_damaged_one():
    client = MagicMock()

    def doc(uid, document, path='users/{}/deletion_times/current'):
        return SimpleNamespace(reference=SimpleNamespace(path=path.format(uid)), to_dict=lambda: document)

    good = {'version': 1, 'spans': [row()]}
    client.collection_group.return_value.stream.return_value = [
        doc('a', good),
        doc('b', {'version': 2}),
        # The query finds the name anywhere. Only this one place counts.
        doc('b', good, 'users/{}/deletion_times/earlier'),
        doc('c', {'version': 2}, 'users/{}/deletion_times/earlier'),
        doc('d', good, 'teams/{}/deletion_times/current'),
        doc('e', good, 'users/{}/devices/x/deletion_times/current'),
        doc('f', good, 'deletion_times/current'),
    ]
    assert stored.list_accounts(client) == {'a': rule.parse(good), 'b': None}
    client.collection_group.assert_called_once_with('deletion_times')


AT = f'projects/synthetic/databases/(default)/documents/users/{UID}/deletion_times/current'
DOCUMENT = {'version': 1, 'spans': [row()]}


@pytest.mark.parametrize(
    'answer,expected',
    [
        ([{'found': Document(name=AT, fields=_helpers.encode_dict(DOCUMENT))}], rule.parse(DOCUMENT)),
        ([{'missing': AT}], NOTHING),
        ([], DeletedTimeUnreadable),
        ([{}], ValueError),  # only a time
        ([{'missing': AT.replace(UID, 'somebody')}], ValueError),
    ],
)
def test_only_an_answer_that_names_the_document_counts(monkeypatch, answer, expected):
    monkeypatch.setattr(stored, 'FIRST_LIST_SECONDS', 0.0)
    client = firestore.Client(project='synthetic', credentials=AnonymousCredentials())
    get = Mock(side_effect=lambda **_: iter([BatchGetDocumentsResponse(one, read_time=NOW) for one in answer]))
    monkeypatch.setattr(client, '_firestore_api_internal', SimpleNamespace(batch_get_documents=get))
    monkeypatch.setattr(stored, 'get_data_plane_firestore_client', lambda: client)
    if isinstance(expected, type):
        with pytest.raises(expected):
            stored._read_account(UID)
        with pytest.raises(DeletedTimeUnreadable):
            stored.Borders(Mock(side_effect=TimeoutError()), stored._read_account).of(UID)
    else:
        assert stored._read_account(UID) == expected


def test_the_operator_alert_counts_the_line_that_both_languages_write(caplog):
    root = Path(__file__).resolve().parents[3]
    metric = json.loads((root / 'backend/deploy/monitoring/deleted-time.metric.json').read_text())
    alert = json.loads((root / 'backend/deploy/monitoring/deleted-time.alert.json').read_text())
    line = metric['filter'].rsplit(' AND ', 1)[1].strip('"')
    alarm(Alarm.DIRECT_LOOKUP)
    assert line in caplog.text
    for source in ('apid/syncupload.go', 'workerd/session_deleted_time.go'):
        assert f'slog.Error("{line} kind="+kind' in (root / 'backend-go/cmd' / source).read_text()
    for condition in alert['conditions']:
        assert f'user/{metric["name"]}"' in condition['conditionThreshold']['filter']


# ------------------------------------------------------------------ a stored piece and a live connection


def test_a_piece_that_waits_is_listed_once_without_its_words(monkeypatch):
    held = switch_on(monkeypatch, {UID: before(10_000.0)})
    piece = {
        'segment_id': 's',
        'capture_at': 100.0,
        'duration_seconds': 60.0,
        'transcript': 'secret',
        'enqueued_at': 1.0,
    }
    piece['projection_binding'] = {'client_device_id': 'ios_1'}
    assert stored.holds(UID, piece, Site.SEND) and stored.holds(UID, piece, Site.GPU)
    (listed,) = held.of(UID)
    assert listed.pop('last_at')
    assert listed == {'what': 'piece', 'start': 100.0, 'seconds': 60.0, 'device': 'ios_1', 'reason': 'deleted_time'}
    assert stored.holds(UID, {**piece, 'capture_at': 10_000.0 + DAY - 1}, Site.SEND)
    assert not stored.holds(UID, {**piece, 'capture_at': 10_000.0 + DAY}, Site.SEND)
    assert not stored.holds('somebody', piece, Site.SEND)
    for doubt in ({'capture_time_trust': 'untrusted'}, {'capture_clock_reset': True}, {'capture_at': None}):
        assert stored.holds(UID, {**piece, 'capture_at': 10_000.0 + 9 * DAY, **doubt}, Site.SEND)
    for unknown in ({'capture_at': None}, {'capture_at': -1.0}, {'duration_seconds': 0.0}):  # no date, whoever sent it
        assert stored.holds(UID, {**piece, **unknown, 'segment_id': str(unknown)}, Site.SEND)
        assert held.of(UID)[-1]['reason'] == 'no_sure_date'


@pytest.mark.parametrize(
    'binding,waits',
    [
        ({'client_device_id': 'ios_1'}, False),
        ({'client_device_id': 'android_1', 'client_platform': 'android'}, False),
        ({'client_platform': 'ios'}, False),
        ({'client_device_id': 'macos_1'}, True),
        ({'client_device_id': 'ios_1', 'client_platform': 'macos'}, True),
        ({'client_device_id': 'windows_1', 'record_origin': True}, True),
        ({}, True),
        ({'client_device_id': 'macos_1', 'native_record': True}, False),
    ],
)
def test_an_upload_in_the_queue_is_proven_only_if_a_phone_sent_it(monkeypatch, binding, waits):
    """Reviewer's case: a Mac upload that was in before the time was set. What the server recorded live needs no mark."""
    held = switch_on(monkeypatch, {UID: before(10_000.0)})
    piece = {
        'segment_id': 's',
        'capture_at': 10_000.0 + 9 * DAY,
        'duration_seconds': 60.0,
        'enqueued_at': 1.0,
        'projection_binding': binding,
    }
    assert stored.holds(UID, piece, Site.GPU) is waits
    assert [one['reason'] for one in held.of(UID)] == (['no_sure_date'] if waits else [])
    # A person can let the single piece through.
    ((_, item),) = held.rows or {('', ''): None}
    opened = Account(before(10_000.0).spans, items=frozenset({item}))
    switch_on(monkeypatch, {UID: opened})
    assert not waits or not stored.holds(UID, piece, Site.GPU)


@pytest.mark.parametrize(
    'came,waits',
    [
        ({'enqueued_at': 50_000.0 + SETTLED_SECONDS}, False),
        ({'enqueued_at': 50_000.0 + SETTLED_SECONDS - 1}, True),
        ({'enqueued_at': None}, True),
        ({'enqueued_at': '2026'}, True),
        ({'enqueued_at': 90_000.0, 'held_accepted_at': 90_000.0}, False),
        ({'enqueued_at': 90_000.0, 'held_accepted_at': 40_000.0}, True),  # a hold kept it first
    ],
)
def test_an_upload_from_before_the_time_was_set_proves_nothing(monkeypatch, came, waits):
    """Security's case: a phone from before 1.0.571 does not mark the clocks it guesses, and only the door sees its version."""
    end, piece = datetime.fromtimestamp(10_000.0, timezone.utc), {'segment_id': 's', 'duration_seconds': 60.0, **came}
    piece.update(capture_at=10_000.0 + 9 * DAY, projection_binding={'client_device_id': 'ios_1'})
    first, last = (datetime.fromtimestamp(at, timezone.utc) for at in (20_000.0, 50_000.0))
    row = {'start': None, 'end': end}
    account = rule.parse({'version': 1, 'spans': [{**row, 'set_at': last}, {**row, 'set_at': first}]})
    held = switch_on(monkeypatch, {UID: account})
    assert stored.holds(UID, piece, Site.GPU) is waits
    assert [one['reason'] for one in held.of(UID)] == (['no_sure_date'] if waits else [])
    # What the server recorded itself needs no arrival. A time that says not when it was set proves no upload.
    assert not stored.holds(UID, {**piece, 'projection_binding': {'native_record': True}}, Site.GPU)
    switch_on(monkeypatch, {UID: rule.parse({'version': 1, 'spans': [row]})})
    assert stored.holds(UID, piece, Site.GPU)


def test_a_piece_that_cannot_be_listed_is_asked_for_again_soon(monkeypatch):
    """No person would find it. So it neither goes on nor waits for one."""
    switch_on(monkeypatch, {UID: before(10_000.0)})
    nothing_can_be_listed(monkeypatch)
    seen = alarms(Alarm.NOT_LISTED)
    with pytest.raises(DeletedTimeUnreadable):
        stored.holds(UID, {'segment_id': 's', 'capture_at': 100.0, 'duration_seconds': 60.0}, Site.SEND)
    assert alarms(Alarm.NOT_LISTED) == seen + 1


async def test_the_first_live_connection_of_each_device_calls_the_operator(monkeypatch):
    accounts = {UID: before(10_000.0)}
    held, seen = switch_on(monkeypatch, accounts), alarms(Alarm.FIRST_CONNECTION)

    async def connect(uid: str, device: str) -> None:
        close = await stored.watch_connection(uid, device=device, source='desktop', own_provider=True)
        close()
        await asyncio.gather(*asyncio.all_tasks() - {asyncio.current_task()})

    for device in ('mac_1', 'mac_1', 'ios_1'):
        await connect(UID, device)
    assert alarms(Alarm.FIRST_CONNECTION) == seen + 2
    assert [(r['what'], r['device'], r['own_provider']) for r in held.of(UID)] == [
        ('connection', 'mac_1', True),
        ('connection', 'ios_1', True),
    ]
    # Setting a time asks again, also the same one after a part of it was let through (reviewer's case).
    for _ in range(2):
        accounts[UID] = replace(before(10_000.0), since=time.time())
        stored.borders.refresh()
        for _ in range(2):
            await connect(UID, 'mac_1')
    assert alarms(Alarm.FIRST_CONNECTION) == seen + 4
    # Nobody else starts a task.
    monkeypatch.setattr(stored, 'start_background_task', Mock(side_effect=AssertionError('a task')))
    await stored.watch_connection('somebody', device='mac_1', source='desktop', own_provider=True)


# ------------------------------------------------------------------ the upload door


def name(at: float, part: str = '') -> str:
    return f'audio_phone_opus_16000_1_fs320_{part}{int(at)}.bin'


def file(title: str, *, frames: int = 3000, raw: bytes | None = None) -> UploadFile:
    """A minute of opus: 20 ms in each frame."""
    return UploadFile(BytesIO(raw if raw is not None else b'\x02\x00\x00\x00ab' * frames), filename=title)


@pytest.fixture
def account(monkeypatch):
    """An account that deleted everything ten days ago."""
    now = time.time()
    accounts = {UID: before(now - 10 * DAY)}
    return SimpleNamespace(accounts=accounts, held=switch_on(monkeypatch, accounts), now=now)


async def ask(*files: UploadFile, platform: str = 'ios', version: str | None = '1.0.620+1900') -> door.Door:
    return await door.check(UID, files, device='ios_1', platform=platform, app_version=version)


async def status(*files: UploadFile, **given: Any) -> int | None:
    answer = (await ask(*files, **given)).answer
    return answer and answer.status_code


async def test_old_sound_stays_on_the_phone_whatever_its_age_and_is_listed(account):
    seen, old = counted(Site.UPLOAD, 'hold'), account.now - 400 * DAY
    answer = (await ask(file(name(old)), file(name(account.now - 11 * DAY)))).answer
    assert answer.status_code == 409
    assert json.loads(answer.body) == {
        'code': 'record_capture_conflict',
        'detail': 'Retain local audio',
        'retryable': False,
    }
    assert counted(Site.UPLOAD, 'hold') == seen + 2
    await ask(file(name(old)))  # the phone asks again each day
    rows = sorted(account.held.of(UID), key=lambda one: one['start'])
    assert len(rows) == 2 and rows[0].pop('last_at')
    assert rows[0] == {
        'what': 'file',
        'start': float(int(old)),
        'seconds': 60.0,
        'device': 'ios_1',
        'reason': 'deleted_time',
    }


async def test_sound_from_a_day_after_the_border_goes_on(account):
    """A clock can be so far off without anybody noticing. Nearer than that nothing says on which side it is."""
    border = float(int(account.now)) - 10 * DAY
    account.accounts[UID] = before(border)
    stored.borders.refresh()
    assert [await status(file(name(border + at))) for at in (-1, 0, DAY - 1, DAY)] == [409, 409, 409, None]


@pytest.mark.parametrize(
    'platform,version,answer',
    [
        ('ios', '1.0.571+1480', None),  # the first that marks a file whose time it guessed
        ('android', '1.0.571+1480', None),
        ('ios', '1.0.570+1470', 409),
        ('android', None, 409),
        ('macos', '1.0.620+1900', 409),  # dates what it loads from a recorder with the time of the load
        ('windows', '1.0.620+1900', 409),
        (None, '1.0.620+1900', 409),
    ],
)
async def test_a_time_is_only_proven_by_an_app_that_marks_the_ones_it_guessed(account, platform, version, answer):
    """The same new recording. What is not proven is not published, and nothing tells the phone to erase it."""
    new = file(name(account.now - 3600))
    assert await status(new, platform=platform, version=version) == answer
    assert [one['reason'] for one in account.held.of(UID)] == ([] if answer is None else ['no_sure_date'])


async def test_a_clock_that_runs_ahead_proves_nothing(account):
    """Up to a day ahead passes as a well-dated upload elsewhere."""
    answers = [await status(file(name(account.now - 60 + ahead))) for ahead in (0, 590, 620, 7200)]
    assert answers == [None, None, 409, 409]


async def test_a_file_that_cannot_be_listed_comes_again_soon(account, monkeypatch):
    nothing_can_be_listed(monkeypatch)
    answer = (await ask(file(name(account.now - 11 * DAY)))).answer
    assert answer.status_code == 429 and answer.headers['X-Omi-Rate-Limit-Reason'] == 'backfill_capacity'


async def test_the_length_of_a_file_counts(account):
    """A file that starts before a deleted period and runs into its margin is held whole."""
    start = float(int(account.now)) - 30 * DAY
    account.accounts[UID] = Account((Span(start, start + DAY),))
    stored.borders.refresh()
    assert await status(file(name(start - DAY - 60))) is None  # ends exactly where the margin starts
    assert await status(file(name(start - DAY - 60), frames=3001)) == 409


@pytest.mark.parametrize(
    'platform,version,answer,new',
    [
        ('ios', '1.0.573+1500', 413, None),
        ('android', '1.0.620+1900', 413, None),
        ('ios', '1.0.572+1490', 409, None),  # gives its files up on a 413
        ('ios', None, 409, 409),
        ('macos', '1.0.620+1900', 409, 409),
    ],
)
async def test_an_upload_that_is_part_old_is_sent_again_one_by_one(account, platform, version, answer, new):
    mixed = [file(name(account.now - 40 * DAY)), file(name(account.now - 60))]
    given = {'platform': platform, 'version': version}
    assert await status(*mixed, **given) == answer
    assert [await status(part, **given) for part in mixed] == [409, new]


@pytest.mark.parametrize('doubted', ['clock_run', 'before_2024', 'future', 'no_date', 'cut_off'])
async def test_sound_without_a_sure_date_or_length_is_held(account, doubted):
    now = account.now
    files = {
        'clock_run': file(name(now - 60, 'clke7_')),
        'before_2024': file(name(86400)),
        'future': file(name(now + 300 * DAY)),
        'no_date': file('audio_phone.bin'),
        'cut_off': file(name(now - 60), raw=b'\x02\x00\x00\x00a'),
    }
    assert await status(files[doubted]) == 409
    assert [one['reason'] for one in account.held.of(UID)] == ['no_sure_date']


async def test_one_file_that_a_person_let_through_goes_on_at_any_age(account):
    at = float(int(account.now)) - 95 * DAY
    account.accounts[UID] = before(account.now - 10 * DAY, (at - 5, at + 65))
    stored.borders.refresh()
    assert await too_old(file(name(at))) is None and await too_old(file(name(at, 'clke7_'))) is None
    assert await status(file(name(at + 60))) == 409


FINAL = JSONResponse(status_code=422, content={})


async def too_old(*files: UploadFile, **given: Any) -> int | None:
    """The answer to files that the age limit refuses and that have none of the ordinary exceptions."""
    asked = await ask(*files, **given)
    assert asked.answer is None
    answer = await door.past_limit(UID, asked, FINAL)
    return answer and answer.status_code


async def test_files_that_waited_pass_the_age_limit_once_the_time_is_taken_back(account):
    """In any order: the final answer to a newer file would make the phone give up the released one before it is sent."""
    account.accounts[UID] = Account((), (), (Span(None, account.now - 80 * DAY),))
    stored.borders.refresh()
    waited, other = file(name(account.now - 95 * DAY)), file(name(account.now - 60 * DAY))
    assert [await too_old(other), await too_old(waited), await too_old(waited, other)] == [409, None, 413]
    assert [one['reason'] for one in account.held.of(UID)] == ['too_old']


@pytest.mark.parametrize('sure', [True, False])
async def test_a_file_that_was_listed_keeps_its_right_to_come_in(account, sure):
    """Reviewer's case: an hour after the time, so in its margin. Waiting made it too old, and the time is taken back."""
    border = account.now - 90 * DAY
    account.accounts[UID] = before(border)
    stored.borders.refresh()
    waited, other = file(name(border + 3600, '' if sure else 'clke7_')), file(name(border + 9 * DAY))
    assert await status(waited) == 409
    account.accounts[UID] = Account((), (), (Span(None, border),))
    stored.borders.refresh()
    assert [await too_old(waited), await too_old(other), await too_old(waited, other)] == [None, 409, 413]
    assert await too_old(waited, other, version='1.0.572+1490') == 409
    assert sorted(one['reason'] for one in account.held.of(UID)) == [
        'deleted_time' if sure else 'no_sure_date',
        'too_old',
    ]


async def test_a_file_that_only_the_age_limit_refuses_is_listed_and_not_given_up(account):
    """Far outside the time, so nothing holds it. The final answer would make the phone give up older files with it."""
    account.accounts[UID] = before(account.now - 100 * DAY)
    stored.borders.refresh()
    other = file(name(account.now - 61 * DAY))
    for _ in range(3):  # asked again each day, and never by that a file that waited
        assert await too_old(other) == 409
    (listed,) = account.held.of(UID)
    assert listed['reason'] == 'too_old' and listed['seconds'] == 60.0
    account.accounts[UID] = Account((), (), (Span(None, account.now - 100 * DAY),))
    stored.borders.refresh()
    assert await too_old(other) == 409


async def test_a_refusal_for_age_is_no_reason_to_take_the_file_later(account):
    """Reviewer's case: the ledger of kept files lets a file in at a greater age. Only the deleted time earns that."""
    held = (await ask(file(name(account.now - 11 * DAY)))).answer
    account.accounts[UID] = before(account.now - 100 * DAY)
    stored.borders.refresh()
    aged = await door.past_limit(UID, await ask(file(name(account.now - 61 * DAY))), FINAL)
    assert held.body == aged.body and held.status_code == aged.status_code == 409  # the phone sees no difference
    assert waiting_uploads.proves_waiting(held) and not waiting_uploads.proves_waiting(aged)
    assert attribute(aged)[2] == 'deleted_time_too_old'


async def test_one_approval_opens_one_file_without_a_date(account):
    """Two recordings of a recorder that lost its clock can have one name, and two phones can send that name."""
    for title in ('audio_phone.bin', name(1000)):
        ours, theirs = file(title), file(title, frames=2999)
        account.held.rows.clear()
        assert [await status(ours), await status(theirs), await status(ours)] == [409, 409, 409]
        assert [one['start'] for one in account.held.of(UID)] == [None, None]
        (_, item), _ = account.held.rows
        account.accounts[UID] = Account(before(account.now - 10 * DAY).spans, items=frozenset({item}))
        stored.borders.refresh()
        assert [await status(ours), await status(theirs)] == [None, 409]
        other = await door.check(UID, [ours], device='ios_2', platform='ios', app_version='1.0.620+1900')
        assert other.answer.status_code == 409


async def test_a_file_keeps_its_right_only_on_the_device_that_sent_it(account):
    border = account.now - 90 * DAY
    account.accounts[UID] = before(border)
    stored.borders.refresh()
    waited = file(name(border + 3600))
    assert await status(waited) == 409
    account.accounts[UID] = Account((), (), (Span(None, border),))
    stored.borders.refresh()
    other = await door.check(UID, [waited], device='ios_2', platform='ios', app_version='1.0.620+1900')
    assert (await door.past_limit(UID, other, FINAL)).status_code == 409
    assert await too_old(waited) is None


@pytest.mark.parametrize('broken', ['read', 'write'])
async def test_a_list_that_fails_never_gives_the_final_answer(account, monkeypatch, broken):
    account.accounts[UID] = before(account.now - 100 * DAY)
    stored.borders.refresh()
    asked = await ask(file(name(account.now - 61 * DAY)))
    if broken == 'read':
        monkeypatch.setattr(account.held, 'get_all', lambda *_, **__: iter(()))
    else:
        monkeypatch.setattr(account.held, 'batch', Mock(side_effect=TimeoutError()))
    answer = await door.past_limit(UID, asked, FINAL)
    assert answer.status_code == 429 and answer.headers['X-Omi-Rate-Limit-Reason'] == 'backfill_capacity'


async def test_somebody_else_costs_nothing(account, monkeypatch):
    monkeypatch.setattr(door, 'run_blocking', Mock(side_effect=AssertionError('files were read')))
    one = file(name(account.now - 400 * DAY))
    assert await door.check('somebody', [one], device=None, platform='ios', app_version=None) == door.Door()


async def test_an_unread_time_pauses_the_uploads_and_costs_no_file_a_try(monkeypatch, caplog):
    switch_on_unreadable(monkeypatch)
    seen = counted(Site.UPLOAD, UNREADABLE)
    answer = (await ask(file(name(time.time())))).answer
    assert answer.status_code == 429 and answer.headers['Retry-After'] == '60'
    assert answer.headers['X-Omi-Rate-Limit-Reason'] == 'backfill_capacity'
    assert counted(Site.UPLOAD, UNREADABLE) == seen + 1 and UID not in caplog.text


def test_production_does_not_opt_into_old_lists():
    assert not stored.borders._allow_old_list


async def test_refresh_finds_a_phone_that_is_still_connected(monkeypatch):
    accounts = {}
    rows = switch_on(monkeypatch, accounts)
    close = await stored.watch_connection(UID, device='phone', source='omi', own_provider=False)
    gone = await stored.watch_connection(UID, device='gone', source='omi', own_provider=False)
    gone()
    assert not rows.of(UID)
    for i in range(2):
        since = time.time()
        accounts[UID] = replace(before(since - DAY), since=since)
        await asyncio.to_thread(stored.borders.refresh)
        await asyncio.gather(*asyncio.all_tasks() - {asyncio.current_task()})
        assert [r['device'] for r in rows.of(UID)] == ['phone'] * (i + 1)
        assert rows.of(UID)[-1]['start'] == since
    accounts[UID] = replace(before(time.time() - DAY), since=time.time())
    close()  # disconnected after set but before refresh
    await asyncio.to_thread(stored.borders.refresh)
    await asyncio.gather(*asyncio.all_tasks() - {asyncio.current_task()})
    assert len(rows.of(UID)) == 3
    assert not stored.borders._connections


async def test_a_dated_file_with_unknown_length_needs_the_same_bytes(account):
    title = name(account.now - 15 * DAY)
    first = file(title, raw=b'\x02\x00\x00\x00abxx')
    assert await status(first) == 409
    ((_, item),) = account.held.rows
    assert account.held.of(UID)[0]['seconds'] is None
    account.accounts[UID] = Account(account.accounts[UID].spans, items=frozenset({item}))
    stored.borders.refresh()
    assert await status(first) is None
    assert first.file.tell() == 0
    assert await status(file(title, raw=b'\x02\x00\x00\x00cdxx')) == 409
    assert await status(file(title)) == 409


async def test_two_hours_can_cross_a_border_or_lie_wholly_after_it(account):
    border = account.now - 10 * DAY
    assert await status(file(name(border - 3600), frames=360000)) == 409
    assert await status(file(name(border + 2 * DAY), frames=360000)) is None


async def test_only_the_old_files_wait_for_age(account):
    account.accounts[UID] = before(account.now - 150 * DAY)
    stored.borders.refresh()
    old, older, fresh = [file(name(account.now - age)) for age in (95 * DAY, 96 * DAY, 600)]
    assert await too_old(old, fresh) == await too_old(fresh, old) == 413
    assert await too_old(old, fresh, version='1.0.572') == 409
    assert await too_old(old, older) == 409
    assert sorted(row['start'] for row in account.held.of(UID)) == [int(account.now - d * DAY) for d in (96, 95)]
