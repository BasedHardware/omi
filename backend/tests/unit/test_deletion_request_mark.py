"""The mark on an account whose owner asked for deletion: the operator command, who a mass send leaves out, the wipe."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from database import account_deletion_marker, deletion_requests, legal_holds, owner_data_registry
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.support_actions import SupportActionError
from scripts.support import ops
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils import mass_sends
from utils.support import deletion_requests as command

UID, OTHER = 'uid-asked', 'uid-other'
MARK = ('deletion_requests', UID)
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc)


class Operator:
    """Runs the real CLI. The marks live in ``store``, the audit records in ``audit``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self.store = StrictFirestore({('users', UID): {'language': 'en'}}, require_begun=True)
        self.audit = FakeFirestore()
        self.now = NOW
        self._capsys = capsys
        monkeypatch.setattr(ops, '_adc_principal', lambda: 'operator')
        monkeypatch.setattr(command, '_firestore_client', lambda: self.store)
        monkeypatch.setattr(command, '_now', lambda: self.now)

    def run(self, action: str, *flags: str, uid: str = UID, ticket: str = '1234', actor: str = 'support') -> Any:
        argv = ['--ticket', ticket, '--actor', actor, '--reason', 'asked in writing', '--agent', 'vm']
        whole = ['--whole-account'] if action == 'set' else []
        assert ops.main([*argv, 'deletion-request', action, uid, *whole, *flags], firestore_client=self.audit) == 0
        printed = self._capsys.readouterr().out
        assert uid not in printed
        return json.loads(printed)

    @property
    def mark(self) -> Any:
        return self.store.rows.get(MARK)


@pytest.fixture
def operator(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Operator:
    return Operator(monkeypatch, capsys)


# ------------------------------------------------------------------ the command


def test_set_is_a_dry_run_until_apply(operator: Operator) -> None:
    result = operator.run('set')
    assert result['dry_run'] is True and result['changed'] is True and operator.mark is None
    result = operator.run('set', '--apply')
    assert result['dry_run'] is False and result['changed'] is True
    assert operator.mark == {'active': True, 'set_at': NOW, 'set_by': 'support', 'case': '1234', 'cleared_at': None}


def test_clear_is_a_dry_run_until_apply_and_keeps_when_it_was_set(operator: Operator) -> None:
    operator.run('set', '--apply')
    operator.now = LATER
    operator.run('clear')
    assert operator.mark['active'] is True
    operator.run('clear', '--apply')
    assert operator.mark == {'active': False, 'set_at': NOW, 'set_by': 'support', 'case': '1234', 'cleared_at': LATER}


def test_a_second_set_keeps_the_first_date_and_case_and_a_cleared_mark_can_be_set_again(operator: Operator) -> None:
    operator.run('set', '--apply')
    operator.now = LATER
    assert operator.run('set', '--apply', ticket='5678')['changed'] is False
    assert (operator.mark['set_at'], operator.mark['case']) == (NOW, '1234')
    operator.run('clear', '--apply')
    operator.run('set', '--apply', ticket='5678')
    assert operator.mark == {'active': True, 'set_at': LATER, 'set_by': 'support', 'case': '5678', 'cleared_at': None}


def test_no_case_number_no_mark(operator: Operator) -> None:
    with pytest.raises(SystemExit):
        ops.build_parser().parse_args(
            ['--actor', 'a', '--reason', 'r', 'deletion-request', 'set', UID, '--whole-account']
        )
    with pytest.raises(SupportActionError):
        operator.run('set', '--apply', ticket=' ')
    for ticket in ('none', 'owner1@example.com', 'the owner wrote 2 times'):
        with pytest.raises(command.DeletionRequestCommandError, match='case number'):
            operator.run('set', '--apply', ticket=ticket)
    assert operator.mark is None


def test_set_refuses_a_request_that_is_not_about_the_whole_account(
    operator: Operator, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ['--ticket', '1234', '--actor', 'a', '--reason', 'r', '--apply', 'deletion-request', 'set', UID]
    with pytest.raises(SystemExit):
        ops.main(argv, firestore_client=operator.audit)
    assert '--whole-account' in capsys.readouterr().err
    assert operator.mark is None and operator.audit.docs == {}


def test_an_email_address_is_not_stored_as_who_set_it(operator: Operator) -> None:
    with pytest.raises(command.DeletionRequestCommandError, match='not an email'):
        operator.run('set', '--apply', actor='someone@example.com')
    assert operator.mark is None


def test_set_refuses_an_unknown_account_and_a_deletion_that_already_started(operator: Operator) -> None:
    with pytest.raises(command.DeletionRequestCommandError, match='no such account'):
        operator.run('set', '--apply', uid=OTHER)
    operator.store.rows[('account_deletions', UID)] = {'wipe_status': 'pending'}
    with pytest.raises(command.DeletionRequestCommandError, match='already started'):
        operator.run('set', '--apply')
    assert operator.mark is None


def test_clear_refuses_an_account_without_an_active_mark(operator: Operator) -> None:
    with pytest.raises(command.DeletionRequestCommandError, match='no active mark'):
        operator.run('clear', '--apply')
    operator.run('set', '--apply')
    operator.run('clear', '--apply')
    with pytest.raises(command.DeletionRequestCommandError, match='no active mark'):
        operator.run('clear', '--apply')


def test_a_change_reads_only_inside_its_transaction(operator: Operator, monkeypatch: pytest.MonkeyPatch) -> None:
    # So a deletion that starts at the same moment makes the change run again, instead of leaving a mark behind.
    outside, get = [], StrictFirestoreDocument.get

    def spy(self: StrictFirestoreDocument, transaction: Any = None, **options: Any) -> Any:
        if transaction is None:
            outside.append(self.path[0])
        return get(self, transaction, **options)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', spy)
    operator.run('set', '--apply')
    operator.run('clear', '--apply')
    assert operator.mark['active'] is False and outside == []


def test_the_command_never_touches_a_legal_hold_or_the_deletion(operator: Operator) -> None:
    operator.store.rows[('legal_holds', UID)] = {'active': True}
    operator.run('set', '--apply')
    operator.run('clear', '--apply')
    assert operator.store.rows[('legal_holds', UID)] == {'active': True}
    assert {path[0] for path in operator.store.rows} == {'users', 'legal_holds', 'deletion_requests'}


def test_a_marked_account_still_passes_the_hold_and_the_deletion_check(operator: Operator) -> None:
    def checks() -> tuple[Any, ...]:
        store = operator.store
        legal_holds.assert_account_deletion_permitted(UID, firestore_client=store)  # raises on a hold
        return (
            legal_holds.read_legal_hold(UID, firestore_client=store),
            account_deletion_marker.read_account_deletion_marker(UID, firestore_client=store),
            account_deletion_marker.account_deletion_blocks_user_work(UID, firestore_client=store, fresh=True),
        )

    before = checks()
    assert before == (None, None, False)
    operator.run('set', '--apply')
    assert checks() == before
    assert operator.mark['active'] is True


def test_errors_and_the_audit_record_name_no_account(
    operator: Operator, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    operator.run('set', '--apply')

    def unreachable() -> Any:
        raise RuntimeError(f'cannot read deletion_requests/{UID}')

    monkeypatch.setattr(command, '_firestore_client', unreachable)
    with pytest.raises(command.DeletionRequestCommandError) as refused:
        operator.run('clear', '--apply')
    assert UID not in str(refused.value) and refused.value.__suppress_context__
    records = list(operator.audit.docs.values())
    assert [record['outcome'] for record in records] == ['succeeded', 'failed']
    assert UID not in str(records) and UID not in caplog.text


# ------------------------------------------------------------------ who a mass send leaves out


def _marks(rows: dict[str, dict[str, Any]], error: Exception | None = None) -> Any:
    def stream(*, retry: Any, timeout: float) -> Any:
        # ``retry=None`` crashes the SDK's stream on an error (database/firestore_retry.py).
        assert retry is FIRESTORE_NO_RETRY and 0 < timeout <= 10
        if error is not None:
            raise error
        return iter([SimpleNamespace(id=uid, to_dict=lambda row=row: row) for uid, row in rows.items()])

    return SimpleNamespace(collection=lambda name: {'deletion_requests': SimpleNamespace(stream=stream)}[name])


def test_a_mass_send_leaves_out_marked_accounts_only(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _marks({UID: {'active': True}, 'cleared': {'active': False}, 'broken': {}})
    monkeypatch.setattr(deletion_requests, 'account_deletion_firestore_client', lambda firestore_client=None: client)
    skip = mass_sends.skips()
    # A mark that does not say it was cleared still counts.
    assert [uid for uid in (UID, 'cleared', 'broken', OTHER) if skip(uid)] == [UID, 'broken']


def test_unreadable_marks_leave_everyone_out_and_are_counted_without_an_account(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client = _marks({}, error=RuntimeError(f'deletion_requests/{UID} unavailable'))
    monkeypatch.setattr(deletion_requests, 'account_deletion_firestore_client', lambda firestore_client=None: client)
    counted: list[dict[str, Any]] = []
    monkeypatch.setattr(mass_sends, 'record_fallback', lambda **event: counted.append(event))
    skip = mass_sends.skips()
    assert skip(UID) and skip(OTHER)
    assert [(event['from_mode'], event['to_mode'], event['outcome']) for event in counted] == [
        ('mass_send', 'mass_send_skipped', 'degraded')
    ]
    assert UID not in str(counted) and UID not in caplog.text


# ------------------------------------------------------------------ the wipe


@pytest.mark.parametrize('user_document_left', [False, True])
def test_nothing_writes_the_mark_again_after_the_wipe(operator: Operator, user_document_left: bool) -> None:
    # As the wipe leaves the account: no user document, no mark, a finished deletion (or only that, for a late write).
    operator.store.rows[('account_deletions', UID)] = {'wipe_status': 'completed'}
    if not user_document_left:
        del operator.store.rows[('users', UID)]
    before = dict(operator.store.rows)
    for action in ('set', 'clear'):
        with pytest.raises(command.DeletionRequestCommandError):
            operator.run(action, '--apply')
    # The deletion record is itself removed later; the missing user document still refuses.
    if not user_document_left:
        del before[('account_deletions', UID)], operator.store.rows[('account_deletions', UID)]
        with pytest.raises(command.DeletionRequestCommandError, match='no such account'):
            operator.run('set', '--apply')
    assert operator.store.rows == before


def test_the_account_wipe_erases_the_mark_and_verifies_it(monkeypatch: pytest.MonkeyPatch) -> None:
    # The declared entry, read from the real registry, without the other stores.
    declared = [store for store in owner_data_registry.owner_stores() if store[0] == deletion_requests.COLLECTION]
    monkeypatch.setattr(owner_data_registry, 'owner_stores', lambda: declared)
    rows = {UID: {'active': True}, OTHER: {'active': True}}

    def document(uid: str) -> Any:
        return SimpleNamespace(
            collections=lambda: iter(()),
            delete=lambda: rows.pop(uid, None),
            get=lambda: SimpleNamespace(exists=uid in rows),
        )

    client = SimpleNamespace(collection=lambda name: SimpleNamespace(document=document))
    assert owner_data_registry.remaining_owner_records(UID, client) == ['deletion_requests']
    owner_data_registry.erase_owner_records(UID, client, lambda *_args, **_kwargs: None)
    assert owner_data_registry.remaining_owner_records(UID, client) == [] and list(rows) == [OTHER]
