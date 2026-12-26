"""The operators' list of accounts whose hidden speech no timer erases: the command that sends it, and the wipe."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from database import owner_data_registry, timed_erasure_keeps as keeps
from scripts.support import ops
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore
from utils.support import timed_erasure_keeps as command

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
FIRST, SECOND, THIRD, STRANGER = (letter * 28 for letter in 'ABCD')


class Rows:
    """The one collection, with the calls that the list uses."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.fail_after: int | None = None

    def collection(self, name: str) -> Rows:
        assert name == keeps.COLLECTION
        return self

    def select(self, fields: list[str]) -> Rows:
        assert fields == []
        return self

    def stream(self, **_limits: Any) -> list[Any]:
        return [SimpleNamespace(id=uid) for uid in self.rows]

    def document(self, uid: str) -> Any:
        def write(change: Any) -> None:
            if self.fail_after is not None:
                if not self.fail_after:
                    raise ConnectionError(f'users/{uid}')
                self.fail_after -= 1
            change()

        return SimpleNamespace(
            get=lambda **_: SimpleNamespace(exists=uid in self.rows, to_dict=lambda: self.rows.get(uid)),
            set=lambda row, **_: write(lambda: self.rows.update({uid: row})),
            delete=lambda **_: write(lambda: self.rows.pop(uid)),
        )

    def kept(self) -> set[str]:
        return set(self.rows) - {keeps.SENT}


class Operator:
    """Runs the real command line."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], folder: Path) -> None:
        self.store, self.audit, self.now = Rows(), FakeFirestore(), NOW
        self._capsys, self._file = capsys, folder / 'list.csv'
        monkeypatch.setattr(ops, '_adc_principal', lambda: 'operator')
        monkeypatch.setattr(command, '_firestore_client', lambda: self.store)
        monkeypatch.setattr(command, '_now', lambda: self.now)

    def send(self, *uids: str, flags: tuple[str, ...] = ('--apply',), text: str | None = None) -> Any:
        rows = ''.join(f'{uid},open_case,{number}\n' for number, uid in enumerate(uids))
        self._file.write_text('uid,reason_code,case_id\n' + rows if text is None else text, encoding='utf-8')
        argv = ['--ticket', '1234', '--actor', 'support', '--reason', 'daily list', '--agent', 'vm']
        ops.main([*argv, 'timed-erasure-keeps', 'send', '--file', str(self._file), *flags], firestore_client=self.audit)
        printed = self._capsys.readouterr().out
        assert not any(uid in printed + repr(self.audit.docs) for uid in (FIRST, SECOND, THIRD))
        answer = json.loads(printed)
        assert answer.pop('apply') is not answer['dry_run'] and answer.pop('action_id')
        return answer

    def why(self, uid: str, later: timedelta = timedelta(0)) -> str | None:
        return keeps.why_kept(uid, self.now + later, firestore_client=self.store)


@pytest.fixture
def operator(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> Operator:
    return Operator(monkeypatch, capsys, tmp_path)


def test_a_list_counts_for_three_days_and_a_dry_run_sends_nothing(operator: Operator) -> None:
    counts = {'hours_since_last_send': None, 'accounts': 2, 'rows_without_account': 2, 'added': 2, 'removed': 0}
    assert operator.send(FIRST, SECOND, FIRST, '', ' ', flags=()) == {'dry_run': True, **counts}
    assert operator.store.rows == {} and operator.why(FIRST) == operator.why(STRANGER) == 'no_list'

    assert operator.send(FIRST, SECOND, FIRST, '', ' ') == {'dry_run': False, **counts}
    assert operator.store.kept() == {FIRST, SECOND} and operator.store.rows[keeps.SENT] == {
        'sent_at': NOW,
        'accounts': 2,
    }
    assert operator.why(FIRST) == 'listed' and operator.why(STRANGER) is None
    assert operator.why(STRANGER, timedelta(days=3)) == 'no_list' and operator.why(FIRST, timedelta(days=3)) == 'listed'

    operator.now += timedelta(days=3)
    again = operator.send(FIRST, SECOND)
    assert (again['added'], again['hours_since_last_send']) == (0, 72.0)
    assert operator.why(STRANGER) is None, 'the same list again is a fresh one'


def test_many_accounts_leave_the_list_only_when_that_was_meant(operator: Operator) -> None:
    others = [letter * 28 for letter in 'EFGHIJ']
    operator.send(FIRST, *others)
    before = dict(operator.store.rows)
    for flags in ((), ('--apply',), ('--apply', '--removing', '5'), ('--apply', '--removing', '7')):
        with pytest.raises(command.TimedErasureKeepsError):
            operator.send(FIRST, flags=flags)
        assert operator.store.rows == before
    operator.send(FIRST, flags=('--apply', '--removing', '6'))
    assert operator.store.kept() == {FIRST}
    # A few leave every day, when their case is closed.
    operator.send(FIRST, *others[:5])
    assert operator.send(FIRST)['removed'] == 5 and operator.store.kept() == {FIRST}


@pytest.mark.parametrize(
    'text', ['', 'uid,reason\n', 'account\n' + FIRST, 'uid\nnot found\n', f'uid\n{FIRST}\n{SECOND[:9]}\n']
)
def test_a_broken_file_is_refused(operator: Operator, text: str) -> None:
    operator.send(FIRST, SECOND)
    before = dict(operator.store.rows)
    with pytest.raises(command.TimedErasureKeepsError):
        operator.send(text=text)
    assert operator.store.rows == before


@pytest.mark.parametrize('sent', [None, 'yesterday', 5, datetime(2026, 12, 26, 9, 0)])
def test_a_time_that_cannot_be_read_makes_no_list_fresh_and_the_next_send_repairs_it(
    operator: Operator, sent: Any
) -> None:
    operator.store.rows[keeps.SENT] = {'sent_at': sent}
    assert operator.why(STRANGER) == 'no_list'
    assert operator.send(FIRST)['hours_since_last_send'] is None
    assert operator.why(STRANGER) is None


def test_a_send_that_stopped_half_way_makes_no_list_fresh(operator: Operator) -> None:
    operator.store.fail_after = 1
    with pytest.raises(command.TimedErasureKeepsError, match='ConnectionError'):
        operator.send(FIRST, SECOND)
    assert keeps.SENT not in operator.store.rows and operator.why(STRANGER) == 'no_list'
    operator.store.fail_after = None
    assert operator.send(FIRST, SECOND)['added'] == 1
    assert operator.why(STRANGER) is None


def test_the_account_wipe_erases_the_row(monkeypatch: pytest.MonkeyPatch) -> None:
    declared = [store for store in owner_data_registry.owner_stores() if store[0] == keeps.COLLECTION]
    monkeypatch.setattr(owner_data_registry, 'owner_stores', lambda: declared)
    rows = {FIRST: {}, SECOND: {}}

    def document(uid: str) -> Any:
        return SimpleNamespace(
            collections=lambda: iter(()),
            delete=lambda: rows.pop(uid, None),
            get=lambda: SimpleNamespace(exists=uid in rows),
        )

    client = SimpleNamespace(collection=lambda name: SimpleNamespace(document=document))
    assert owner_data_registry.remaining_owner_records(FIRST, client) == [keeps.COLLECTION]
    owner_data_registry.erase_owner_records(FIRST, client, lambda *_args, **_kwargs: None)
    assert owner_data_registry.remaining_owner_records(FIRST, client) == [] and list(rows) == [SECOND]
