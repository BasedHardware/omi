"""The Support command that sets, shows and takes back the time an owner deleted."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from config import deleted_time as rule
from config.deleted_time import Account, Span
from database import deleted_time as stored, deleted_time_changes
from scripts.support import ops
from tests.unit.fixtures.deleted_time import before, switch_on
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.observability.deleted_time import Site
from utils.support import deleted_time as command

UID = 'uid-deleted-time'
PLACE = ('users', UID, 'deletion_times', 'current')
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
DAY = 86400.0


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
        if '--apply' in flags and '--revision' not in flags:
            flags = (*flags, '--revision', str(self.document['revision']))
        assert ops.main([*argv, 'deleted-time', action, uid, *flags], firestore_client=self.audit) == 0
        printed = self._capsys.readouterr().out
        assert uid not in printed
        return json.loads(printed)

    @property
    def document(self) -> dict[str, Any]:
        return self.store.rows.get(PLACE) or {'revision': 0, 'spans': [], 'passes': [], 'lifted': [], 'items': []}


EVERYTHING = ('--everything', '--before', '2026-12-24T10:00Z')
PERIOD = ('--from', '2026-11-01T00:00Z', '--before', '2026-11-05T00:00Z')
BORDER = datetime(2026, 12, 24, 10, tzinfo=timezone.utc)


@pytest.fixture
def operator(monkeypatch, capsys) -> Operator:
    return Operator(monkeypatch, capsys)


def test_set_is_a_dry_run_until_apply(operator):
    looked = operator.run('set', *EVERYTHING)
    assert looked['dry_run'] is True and operator.document['spans'] == []
    assert looked['before']['revision'] == 0
    operator.run('set', *EVERYTHING, '--apply')
    assert operator.document['spans'] == [
        {'start': None, 'end': BORDER, 'set_at': NOW, 'case': '1234', 'set_by': 'support'}
    ]
    assert operator.run('set', *EVERYTHING, '--apply')['changed'] is False
    operator.run('set', *PERIOD, '--apply')
    shown = operator.run('show')
    assert shown['revision'] == 2 and len(shown['spans']) == 2 and shown['switch'] == 'on'
    assert datetime.fromisoformat(shown['erase_nothing_before']) == NOW + timedelta(hours=1)
    assert any('live connection' in note for note in shown['notes'])
    assert rule.parse(operator.document).spans[0] == Span(None, BORDER.timestamp())


@pytest.mark.parametrize(
    'flags,message',
    [
        (('--everything', '--before', '2026-12-26T09:01Z'), 'at least 24 hours ago'),
        (('--everything', '--before', '2026-12-25T09:01Z'), 'at least 24 hours ago'),
        (('--from', '2026-11-05T00:00Z', '--before', '2026-11-05T00:00Z'), 'before the end'),
    ],
)
def test_set_refuses_a_time_that_would_hold_new_sound_and_an_empty_one(operator, flags, message):
    with pytest.raises(command.DeletedTimeCommandError, match=message):
        operator.run('set', *flags, '--apply')
    assert operator.document['spans'] == []


def test_what_is_recorded_from_the_moment_of_set_on_never_waits(operator):
    operator.run('set', '--everything', '--before', '2026-12-25T09:00Z', '--apply')
    account = rule.parse(operator.document)
    assert rule.judge(account, NOW.timestamp(), 60.0, trusted=True) == 'keep'
    assert rule.judge(account, NOW.timestamp() - 1, 60.0, trusted=True) == 'hold'


@pytest.mark.parametrize(
    'flags',
    [
        ('--before', '2026-12-25T10:00Z'),
        (*PERIOD, '--everything'),
        ('--everything',),
        ('--everything', '--before', '2026-12-25T10:00'),  # no time zone
    ],
)
def test_set_must_say_exactly_what_was_deleted(operator, flags):
    with pytest.raises(SystemExit):
        operator.run('set', *flags, '--apply')


def test_a_change_needs_the_state_somebody_looked_at(operator):
    argv = ['--ticket', '1234', '--actor', 'support', '--reason', 'asked', '--agent', 'vm', 'deleted-time']
    with pytest.raises(command.DeletedTimeCommandError, match='look first'):
        ops.main([*argv, 'set', UID, *EVERYTHING, '--apply'], firestore_client=operator.audit)
    operator.run('set', *PERIOD, '--apply')
    for action, flags in (('set', EVERYTHING), ('lift', ('--index', '0')), ('let-through', PERIOD)):
        with pytest.raises(command.DeletedTimeCommandError, match='changed since you looked'):
            operator.run(action, *flags, '--revision', '0', '--apply')
    assert operator.document['revision'] == 1


def test_lift_takes_one_back_and_lets_through_what_waited(operator):
    operator.run('set', *EVERYTHING, '--apply')
    with pytest.raises(command.DeletedTimeCommandError, match='no such span'):
        operator.run('lift', '--index', '1', '--apply')
    assert operator.run('lift', '--index', '0')['changed'] is True and len(operator.document['spans']) == 1
    operator.run('lift', '--index', '0', '--apply')
    account = rule.parse(operator.document)
    assert account == Account((), (), (Span(None, BORDER.timestamp()),))
    assert rule.let_through(account, BORDER.timestamp() - 100 * DAY, 60.0)
    taken = operator.run('show')['taken_back']
    assert [(one['index'], one['start'], one['case']) for one in taken] == [(0, None, '1234')]
    # Set again, the newer word counts.
    operator.run('set', *EVERYTHING, '--apply')
    account = rule.parse(operator.document)
    assert account.spans == (Span(None, BORDER.timestamp()),)
    assert rule.judge(account, BORDER.timestamp() - 100 * DAY, 60.0, trusted=True) == 'hold'


def test_lift_opens_only_the_time_it_takes_back(operator):
    """Reviewer's case: a period inside "everything". Each of the two stands for itself."""
    operator.run('set', *EVERYTHING, '--apply')
    operator.run('set', *PERIOD, '--apply')
    inside = datetime(2026, 11, 2, tzinfo=timezone.utc).timestamp()

    def answer(at: float) -> tuple[str, bool]:
        account = rule.parse(operator.document)
        return rule.judge(account, at, 60.0, trusted=True).value, rule.let_through(account, at, 60.0)

    operator.run('lift', '--index', '1', '--apply')
    assert operator.document['passes'] == []
    assert answer(inside) == ('hold', True) and answer(inside - 9 * DAY) == ('hold', False)
    # The other way round: the short one still stands when the long one is gone.
    operator.run('set', *PERIOD, '--apply')
    operator.run('lift', '--index', '0', '--apply')
    assert answer(inside)[0] == 'hold' and answer(inside - 9 * DAY) == ('keep', True)
    operator.run('lift', '--index', '0', '--apply')
    assert answer(inside) == ('keep', True) and answer(BORDER.timestamp() + 9 * DAY) == ('keep', False)


class Waiting:
    """``users/{uid}/deletion_held`` in the order of its names, as Firestore gives it."""

    def __init__(self, rows: dict[str, dict[str, Any]], after: str = '', count: int | None = None) -> None:
        self.rows, self.after, self.count = rows, after, count

    def order_by(self, field: str) -> 'Waiting':
        assert field == '__name__'
        return self

    def limit(self, count: int) -> 'Waiting':
        return Waiting(self.rows, self.after, count)

    def start_after(self, cursor: dict[str, Any]) -> 'Waiting':
        return Waiting(self.rows, cursor['__name__'].id, self.count)

    def document(self, item: str) -> Any:
        return SimpleNamespace(id=item, get=lambda **_: SimpleNamespace(to_dict=lambda: self.rows.get(item)))

    def stream(self) -> Any:
        names = [one for one in sorted(self.rows) if one > self.after][: self.count]
        return iter([SimpleNamespace(id=one, to_dict=lambda one=one: self.rows[one]) for one in names])


@pytest.fixture
def waiting(monkeypatch) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    monkeypatch.setattr(deleted_time_changes, '_rows', lambda _client, uid: Waiting(rows if uid == UID else {}))
    return rows


def waits(what: str = 'file', start: float | None = None, **given: Any) -> dict[str, Any]:
    seconds, reason = (60.0 if start else None), ('deleted_time' if start else 'no_sure_date')
    return {
        'what': what,
        'start': start,
        'seconds': seconds,
        'device': 'ios_1',
        'reason': reason,
        'last_at': NOW,
        **given,
    }


def test_a_person_finds_what_waits_and_lets_one_file_through(operator, waiting):
    operator.run('set', *EVERYTHING, '--apply')
    at = BORDER.timestamp() - DAY
    waiting['1'] = waits(start=at, reason='no_sure_date')
    waiting['2'] = waits(
        'connection', at, seconds=None, own_provider=True, source='desktop', last_at=NOW - timedelta(1)
    )
    found = operator.run('held')
    one, connection = found['held']
    assert found['complete'] is True and one['waits'] is True and one['reason'] == 'no_sure_date' and 'item' not in one
    assert connection['what'] == 'connection' and 'waits' not in connection and connection['own_provider'] is True
    operator.run('let-through', '--from', one['from'], '--before', one['before'], '--apply')
    assert operator.run('held')['held'][0]['waits'] is False
    account = rule.parse(operator.document)
    assert rule.judge(account, at + 120, 60.0, trusted=True) == 'hold'
    # The owner asks again for a time around it: the newer word counts. Elsewhere it changes nothing.
    operator.run('set', *PERIOD, '--apply')
    assert rule.judge(rule.parse(operator.document), at, 60.0, trusted=True) == 'keep'
    operator.run('set', '--everything', '--before', '2026-12-24T12:00Z', '--apply')
    assert operator.document['passes'] == []
    assert rule.judge(rule.parse(operator.document), at, 60.0, trusted=True) == 'hold'


def test_the_same_request_again_ends_what_was_let_through(operator, waiting, monkeypatch):
    """Reviewer's case. Its hour before erasing starts again too: the servers must learn of it."""
    operator.run('set', *EVERYTHING, '--apply')
    waiting['1'] = waits('text')
    operator.run('let-through', '--from', '2026-11-02T10:00Z', '--before', '2026-11-02T10:02Z', '--apply')
    operator.run('let-through', '--item', '1', '--apply')
    assert len(operator.document['passes']) == len(operator.document['items']) == 1
    later = NOW + timedelta(hours=3)
    monkeypatch.setattr(command, '_now', lambda: later)
    again = operator.run('set', *EVERYTHING, '--apply', ticket='5678')
    assert again['changed'] is True and datetime.fromisoformat(
        again['after']['erase_nothing_before']
    ) == later + timedelta(hours=1)
    assert operator.document['passes'] == operator.document['items'] == []
    assert [(one['end'], one['case']) for one in operator.document['spans']] == [(BORDER, '5678')]
    assert operator.run('set', *EVERYTHING, '--apply')['changed'] is False


def test_two_times_with_the_same_end_are_two(operator):
    operator.run('set', *EVERYTHING, '--apply')
    operator.run('set', '--from', '2026-12-01T00:00Z', '--before', '2026-12-24T10:00Z', '--apply')
    assert [one['start'] is None for one in operator.document['spans']] == [True, False]


def test_a_dry_run_shows_everything_that_a_time_would_open(operator, waiting):
    """Reviewer's case: the same minute from another device, and a short file just after it."""
    operator.run('set', *EVERYTHING, '--apply')
    at = datetime(2026, 11, 2, 10, tzinfo=timezone.utc).timestamp()
    waiting['1'] = waits(start=at)
    waiting['2'] = waits(start=at, device='android_2')
    waiting['3'] = waits(start=at + 61, seconds=2.0)
    waiting['4'] = waits(start=at + 61)  # runs past it
    waiting['5'] = waits('connection', at)
    waiting['6'] = waits(start=at + 1, seconds=5.0, reason='too_old')
    waiting['7'] = waits(start=BORDER.timestamp() + 9 * DAY)  # does not wait any more
    first = next(one for one in operator.run('held')['held'] if one['device'] == 'ios_1' and one['seconds'] == 60.0)
    looked = operator.run('let-through', '--from', first['from'], '--before', first['before'])
    assert looked['dry_run'] is True and operator.document['passes'] == []
    assert [(one['device'], one['seconds']) for one in looked['opens']] == [
        ('ios_1', 60.0),
        ('android_2', 60.0),
        ('ios_1', 2.0),
        ('ios_1', 5.0),
    ]


def test_what_has_no_time_is_let_through_by_its_name(operator, waiting):
    operator.run('set', *EVERYTHING, '--apply')
    waiting['1'], waiting['2'], waiting['3'] = waits('text'), waits('text'), waits('connection')
    waiting['4'], waiting['5'] = waits(start=BORDER.timestamp() - DAY), waits(start=BORDER.timestamp(), seconds=None)
    assert [one.get('item') for one in operator.run('held')['held']] == ['1', '2', None, None, '5']
    done = operator.run('let-through', '--item', '1', '--apply')
    assert [one['item'] for one in done['opens']] == ['1'] and done['after']['items_let_through'][0]['case'] == '1234'
    account = rule.parse(operator.document)
    assert [rule.judge(account, None, None, trusted=False, item=item).value for item in '12'] == ['keep', 'hold']
    assert operator.run('let-through', '--item', '1', '--apply')['changed'] is False
    for item, message in (('4', 'has a time'), ('3', 'nothing with this name'), ('9', 'nothing with this name')):
        with pytest.raises(command.DeletedTimeCommandError, match=message):
            operator.run('let-through', '--item', item, '--apply')
    for flags in (('--item', '1', *PERIOD), ('--from', '2026-11-01T00:00Z'), ('--before', '2026-11-01T00:00Z'), ()):
        with pytest.raises(command.DeletedTimeCommandError, match='name one item|needs both'):
            operator.run('let-through', *flags)


def test_a_file_that_is_too_old_waits_also_after_the_time_was_taken_back(operator, waiting):
    operator.run('set', '--everything', '--before', '2026-09-01T00:00Z', '--apply')
    waiting['1'] = waits(start=NOW.timestamp() - 61 * DAY, reason='too_old')
    operator.run('lift', '--index', '0', '--apply')
    (shown,) = operator.run('held')['held']
    assert shown['waits'] is True
    done = operator.run('let-through', '--from', shown['from'], '--before', shown['before'], '--apply')
    assert len(done['opens']) == 1 and operator.run('held')['held'][0]['waits'] is False


def test_held_says_how_long_the_server_keeps_a_copy(operator, waiting):
    """The clock is the age of the stored copy, not when it was listed. A phone's file has no such end."""
    operator.run('set', *EVERYTHING, '--apply')
    stored = datetime(2026, 12, 20, 8, tzinfo=timezone.utc)
    waiting['1'] = {**waits('piece', BORDER.timestamp() - DAY), 'stored_at': stored}
    waiting['2'] = waits(start=BORDER.timestamp() - DAY)
    shown = {one['what']: one.get('copy_kept_until') for one in operator.run('held')['held']}
    assert shown == {'piece': str(stored + timedelta(days=7)), 'file': None}


def test_every_row_can_be_reached(operator, waiting):
    operator.run('set', *EVERYTHING, '--apply')
    waiting.update({f'{at:04}': waits('text') for at in range(1001)})
    pages, seen, more = 0, [], ()
    while True:
        found = operator.run('held', *more)
        pages, seen = pages + 1, seen + [one['item'] for one in found['held']]
        if found['complete']:
            break
        more = ('--after', found['next'])
    assert pages == 3 and seen == sorted(waiting)
    assert [one['item'] for one in operator.run('let-through', '--item', '1000')['opens']] == ['1000']


def test_a_person_can_decide_hundreds_of_times(operator, waiting):
    """Reviewer's case: the 51st was refused."""
    operator.run('set', *EVERYTHING, '--apply')
    first = datetime(2026, 11, 2, tzinfo=timezone.utc)

    def minute(at: int) -> tuple[str, ...]:
        begun = first + timedelta(minutes=2 * at)
        return '--from', begun.isoformat(), '--before', (begun + timedelta(minutes=1)).isoformat(), '--apply'

    for at in range(60):
        operator.run('let-through', *minute(at))
    assert len(operator.document['passes']) == 60
    many = [{**operator.document['passes'][0]} for _ in range(deleted_time_changes.MAX_ROWS)]
    operator.store.rows[PLACE] = {**operator.document, 'passes': many}
    with pytest.raises(command.DeletedTimeCommandError, match='too many times'):
        operator.run('let-through', *minute(60))
    # One longer time takes the place of all that lie inside it.
    operator.run('let-through', '--from', first.isoformat(), '--before', '2026-11-03T00:00Z', '--apply')
    assert len(operator.document['passes']) == 1


@pytest.mark.parametrize('off', ['off', '', None])
def test_only_show_is_left_while_the_switch_is_off(operator, monkeypatch, off):
    operator.run('set', *EVERYTHING, '--apply')
    was = json.dumps(operator.document, default=str)
    monkeypatch.delenv('DELETED_TIME_ENABLED') if off is None else monkeypatch.setenv('DELETED_TIME_ENABLED', off)
    assert operator.run('show')['switch'] == 'off'
    for asked in (('held',), ('set', *PERIOD, '--apply'), ('lift', '--index', '0'), ('let-through', *PERIOD)):
        with pytest.raises(SystemExit):
            operator.run(*asked)
    # Not from other code either.
    given = {'now': NOW, 'apply': True, 'client': operator.store, 'revision': 1}
    with pytest.raises(deleted_time_changes.DeletedTimeRefused, match='nothing is written'):
        deleted_time_changes.lift_span(UID, index=0, **given)
    assert json.dumps(operator.document, default=str) == was


def test_an_unknown_account_and_one_being_deleted_are_refused(operator):
    with pytest.raises(command.DeletedTimeCommandError, match='no such account'):
        operator.run('set', *EVERYTHING, '--apply', uid='uid-other')
    operator.store.rows[('account_deletions', UID)] = {'wipe_status': 'pending'}
    with pytest.raises(command.DeletedTimeCommandError, match='already started'):
        operator.run('set', *EVERYTHING, '--apply')
    assert operator.document['spans'] == []


def legal_hold(active: bool) -> dict[str, Any]:
    return {'schema_version': 'legal_hold.v1', 'uid': UID, 'active': active, 'issuer': 'admin', 'updated_at': NOW}


@pytest.mark.parametrize(
    'hold,message', [(legal_hold(True), 'under a legal hold'), ({'active': 'no'}, 'cannot be read')]
)
def test_no_time_is_set_under_a_legal_hold(operator, hold, message):
    operator.store.rows[('legal_holds', UID)] = hold
    for flags in (EVERYTHING, (*EVERYTHING, '--apply')):
        with pytest.raises(command.DeletedTimeCommandError, match=message):
            operator.run('set', *flags)
    assert operator.document['spans'] == []


def test_a_legal_hold_leaves_the_ways_that_let_sound_in(operator, waiting):
    operator.run('set', *EVERYTHING, '--apply')
    operator.store.rows[('legal_holds', UID)] = legal_hold(True)
    operator.run('let-through', *PERIOD, '--apply')
    operator.run('lift', '--index', '0', '--apply')
    assert operator.document['spans'] == []
    operator.store.rows[('legal_holds', UID)] = legal_hold(False)
    operator.run('set', *EVERYTHING, '--apply')
    assert len(operator.document['spans']) == 1


def test_a_legal_hold_that_lands_meanwhile_stops_the_change(operator, monkeypatch):
    """The hold is read in the transaction that writes, not before it."""
    seen = []
    ask = deleted_time_changes.assert_legal_hold_inactive_transaction
    monkeypatch.setattr(
        deleted_time_changes,
        'assert_legal_hold_inactive_transaction',
        lambda transaction, client, *, uid: (seen.append(transaction), ask(transaction, client, uid=uid)),
    )
    operator.run('set', *EVERYTHING, '--apply')
    assert seen and all(hasattr(one, 'set') for one in seen)


def test_nothing_else_is_written_and_no_account_is_named(operator, monkeypatch):
    operator.run('set', *EVERYTHING, '--apply')
    assert set(operator.store.rows) == {('users', UID), PLACE}
    monkeypatch.setattr(command, '_firestore_client', Mock(side_effect=RuntimeError(f'cannot read users/{UID}')))
    with pytest.raises((command.DeletedTimeCommandError, RuntimeError)) as refused:
        operator.run('show')
    assert UID not in str(refused.value) and UID not in str(list(operator.audit.docs.values()))


@pytest.mark.parametrize('ticket,actor', [('the owner', 'support'), ('1234', 'someone@example.com')])
def test_words_and_addresses_are_not_stored(operator, ticket, actor):
    with pytest.raises(command.DeletedTimeCommandError):
        operator.run('set', *EVERYTHING, '--apply', ticket=ticket, actor=actor)
    assert operator.document['spans'] == []


def test_a_time_that_is_none_never_hides_the_list(monkeypatch, operator, waiting):
    held = switch_on(monkeypatch, {UID: before(10_000.0)})
    for at, start in enumerate((math.nan, math.inf, 1e300)):
        assert stored.holds(UID, {'segment_id': str(at), 'capture_at': start, 'duration_seconds': 60.0}, Site.GPU)
    assert [(one['start'], one['seconds'], one['reason']) for one in held.of(UID)] == [(None, 60.0, 'no_sure_date')] * 3
    operator.run('set', *EVERYTHING, '--apply')
    for at, bad in enumerate((math.nan, math.inf, 1e300, 'text')):  # as another version could have written it
        waiting[str(at)] = {**waits('piece', 1.0), 'start': bad}
    waiting['9'] = waits(start=BORDER.timestamp() - DAY)
    shown = operator.run('held')['held']
    assert len(shown) == 5 and shown[-1]['from']
    assert [one['item'] for one in shown[:4]] == ['0', '1', '2', '3']


def test_review_keeps_the_copy_deadline_when_the_account_is_unreadable(operator, waiting):
    operator.run('set', *EVERYTHING, '--apply')
    operator.store.rows[PLACE]['spans'] = 'damaged'
    waiting['1'] = {**waits('piece', BORDER.timestamp() - DAY), 'stored_at': NOW, 'reason': 'account_unreadable'}
    result = operator.run('held')
    assert 'unreadable' in result['warning']
    (row,) = result['held']
    assert row['waits'] == 'unknown' and row['copy_kept_until'] == str(NOW + timedelta(days=7))
    with pytest.raises(command.DeletedTimeCommandError):
        operator.run('lift', '--index', '0', '--apply')
