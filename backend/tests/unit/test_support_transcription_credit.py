"""Support transcription credit: balance arithmetic, the resolver branch and the operator command."""

from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401,E402
from config.support_credit import FIELD  # noqa: E402
from models.users import PlanType  # noqa: E402
from testing.import_isolation import load_module_fresh, stub_modules  # noqa: E402
from utils import support_credit  # noqa: E402
from utils.support_credit import CreditUnreadable, Grant, parse_grants, remaining_by_grant, retained  # noqa: E402

_BACKEND = Path(__file__).resolve().parents[2]
BASIC = 18_000
DAY = 86_400


def at(value: str) -> int:
    return int(datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp())


def entry(granted: str, seconds: int = 108_000, days: int = 30, baseline: int = BASIC, allowance: int = BASIC):
    start = at(granted)
    return {
        'seconds': seconds,
        'granted_at': start,
        'expires_at': start + days * DAY,
        'baseline_seconds': baseline,
        'allowance_seconds': allowance,
    }


def no_past(month):
    raise AssertionError(f'unexpected past-month read {month}')


# --- arithmetic ----------------------------------------------------------------------------


def test_usage_before_the_grant_never_consumes_it():
    grants = parse_grants({'a': entry('2026-11-27T12:00', baseline=BASIC + 500)})
    left = remaining_by_grant(
        grants,
        uid='u',
        now=at('2026-11-27T13:00'),
        current_used=BASIC + 500,
        current_allowance=BASIC,
        month_used=no_past,
    )
    assert left == {'a': 108_000}


def test_usage_after_the_grant_in_the_same_month_consumes_it():
    grants = parse_grants({'a': entry('2026-11-27T12:00')})
    left = remaining_by_grant(
        grants,
        uid='u',
        now=at('2026-11-28T00:00'),
        current_used=BASIC + 3_600,
        current_allowance=BASIC,
        month_used=no_past,
    )
    assert left == {'a': 104_400}


def test_the_month_reset_does_not_regrant_spent_seconds():
    grants = parse_grants({'a': entry('2026-11-27T12:00')})
    reads = []

    def november(month):
        reads.append(month)
        return BASIC + 50_000

    left = remaining_by_grant(
        grants,
        uid='u',
        now=at('2026-12-05T00:00'),
        current_used=BASIC + 10_000,
        current_allowance=BASIC,
        month_used=november,
    )
    # 50,000 spent in November plus 10,000 over December's own allowance.
    assert left == {'a': 48_000}
    assert reads == [(2026, 11)]


def test_december_usage_within_the_renewed_allowance_spends_no_credit():
    grants = parse_grants({'a': entry('2026-11-27T12:00')})
    left = remaining_by_grant(
        grants,
        uid='u',
        now=at('2026-12-02T00:00'),
        current_used=9_000,
        current_allowance=BASIC,
        month_used=lambda m: BASIC,
    )
    assert left == {'a': 108_000}


def test_overage_is_allocated_once_in_grant_order():
    grants = parse_grants(
        {'later': entry('2026-11-27T14:00', seconds=7_200), 'first': entry('2026-11-27T12:00', seconds=3_600)}
    )
    left = remaining_by_grant(
        grants,
        uid='u',
        now=at('2026-11-28T00:00'),
        current_used=BASIC + 5_000,
        current_allowance=BASIC,
        month_used=no_past,
    )
    assert left == {'first': 0, 'later': 5_800}


def test_a_later_grant_never_regains_seconds_from_one_that_expired_before_it():
    # 'old' expires Nov 10; 'new' starts Nov 20 at 18,050 used. The 100 seconds over that
    # baseline happened after 'old' expired, so only 'new' can pay for them.
    old = entry('2026-11-01T00:00', seconds=100, days=9, baseline=BASIC)
    new = entry('2026-11-20T00:00', seconds=1_000, baseline=BASIC + 50)
    grants = parse_grants({'old': old, 'new': new})
    now = at('2026-11-28T00:00')
    left = remaining_by_grant(
        grants, uid='u', now=now, current_used=BASIC + 150, current_allowance=BASIC, month_used=no_past
    )
    assert left == {'old': 50, 'new': 900}
    assert support_credit.usable_seconds(grants, left, now) == 900


def test_where_expiry_falls_inside_a_segment_the_usable_grant_pays_first():
    # Both are live from the month start; 'old' expires mid-month with an unknown split.
    old = entry('2026-10-25T00:00', seconds=100, days=20)
    new = entry('2026-10-26T00:00', seconds=1_000)
    grants = parse_grants({'old': old, 'new': new})
    now = at('2026-11-20T00:00')
    left = remaining_by_grant(
        grants, uid='u', now=now, current_used=BASIC + 150, current_allowance=BASIC, month_used=lambda m: 0
    )
    assert left['new'] == 850
    assert support_credit.usable_seconds(grants, left, now) == 850


def test_a_past_month_uses_the_smallest_recorded_plan_allowance():
    grants = parse_grants(
        {
            # Granted on a 90,000-second plan, then the owner moved to Basic.
            'a': entry('2026-11-20T00:00', seconds=100_000, allowance=90_000, baseline=5_000),
            'b': entry('2026-11-21T00:00', seconds=100_000, baseline=6_000),
        }
    )
    left = remaining_by_grant(
        grants,
        uid='u',
        now=at('2026-12-02T00:00'),
        current_used=0,
        current_allowance=BASIC,
        month_used=lambda m: BASIC + 1_000,
    )
    # November is charged against 18,000 (the smaller), not 90,000.
    assert left == {'a': 99_000, 'b': 100_000}


def test_expired_grants_are_not_usable_and_pruned_when_nothing_live_needs_them():
    grants = parse_grants({'old': entry('2026-10-01T00:00', days=10)})
    now = at('2026-11-28T00:00')
    left = remaining_by_grant(
        grants, uid='u', now=now, current_used=BASIC, current_allowance=BASIC, month_used=lambda m: 0
    )
    assert support_credit.usable_seconds(grants, left, now) == 0
    assert retained(grants, now) == []


def test_an_expired_grant_overlapping_a_live_grants_month_is_retained():
    grants = parse_grants({'old': entry('2026-11-01T00:00', days=10), 'new': entry('2026-11-20T00:00')})
    kept = retained(grants, at('2026-11-28T00:00'))
    assert [grant.action_id for grant in kept] == ['old', 'new']


@pytest.mark.parametrize(
    'raw',
    [
        ['not', 'a', 'map'],
        {'a': {'seconds': 0, 'granted_at': 1, 'expires_at': 2}},
        {'a': {'seconds': 10, 'granted_at': 5, 'expires_at': 5}},
        {'a': {'seconds': 10, 'granted_at': 1, 'expires_at': 1 + 91 * DAY}},
        {'a': {'seconds': True, 'granted_at': 1, 'expires_at': 2}},
        {'a': 'oops'},
    ],
)
def test_malformed_credit_is_unreadable(raw):
    with pytest.raises(CreditUnreadable):
        parse_grants(raw)


def test_absent_credit_is_no_grants():
    assert parse_grants(None) == [] and parse_grants({}) == []


# --- the resolver --------------------------------------------------------------------------


@pytest.fixture(scope='module')
def sub():
    announcements_stub = ModuleType('database.announcements')
    announcements_stub.compare_versions = lambda a, b: 0
    client_stub = ModuleType('database._client')
    client_stub.get_customer_firestore_client = MagicMock()
    client_stub.run_transactional = MagicMock()
    # scripts.support.ops imports dsar_export, which reads these at import time while this stub is live.
    client_stub.get_data_plane_firestore_client = MagicMock()
    client_stub.get_firestore_client = MagicMock()
    fakes = {
        'database.announcements': announcements_stub,
        'database._client': client_stub,
        'database.users': ModuleType('database.users'),
        'database.user_usage': ModuleType('database.user_usage'),
    }
    with stub_modules(fakes):
        yield load_module_fresh('utils.subscription', os.path.join(str(_BACKEND), 'utils', 'subscription.py'))


def situate(monkeypatch, sub, *, used: int, credit=None, plan=PlanType.basic, read_error=None):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named

    enroll_everyone_named(monkeypatch)
    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', 'someone-else')
    monkeypatch.delenv('SUPPORT_TRANSCRIPTION_CREDIT_ENABLED', raising=False)
    monkeypatch.setattr(sub.users_db, 'is_byok_active', lambda uid: False, raising=False)
    monkeypatch.setattr(sub.users_db, 'get_existing_user_subscription', lambda uid: None, raising=False)
    monkeypatch.setattr(sub, 'get_byok_key', lambda provider: None)
    monkeypatch.setattr(
        sub.users_db, 'get_user_valid_subscription', lambda uid: SimpleNamespace(plan=plan), raising=False
    )
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', lambda uid: {'transcription_seconds': used})
    reads = []

    def read(uid, *, include_credit, **kwargs):
        if not include_credit:
            return None, None, None
        reads.append(uid)
        if read_error:
            raise read_error
        return None, credit, None

    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', read)
    monkeypatch.setattr(sub.time, 'time', lambda: at('2026-11-28T00:00'))
    return reads


def test_an_exhausted_user_with_credit_is_managed_by_the_credit(monkeypatch, sub):
    situate(monkeypatch, sub, used=BASIC + 3_600, credit={'a': entry('2026-11-27T12:00')})
    allowance = sub.resolve_transcription_allowance('uid')
    assert (allowance.mode, allowance.remaining_seconds, allowance.reason) == ('managed', 104_400, 'support_credit')
    assert allowance.limit_seconds == BASIC


def test_a_spent_credit_keeps_todays_exhausted_answer(monkeypatch, sub):
    situate(monkeypatch, sub, used=BASIC + 108_000, credit={'a': entry('2026-11-27T12:00')})
    allowance = sub.resolve_transcription_allowance('uid')
    assert (allowance.mode, allowance.reason) == ('on_device', 'plan_allowance_exhausted')


def test_a_failed_credit_read_is_retryable(monkeypatch, sub):
    situate(monkeypatch, sub, used=BASIC, read_error=RuntimeError('blip'))
    assert sub.resolve_transcription_allowance('uid').reason == 'allowance_unavailable'


def test_malformed_credit_is_retryable(monkeypatch, sub):
    situate(monkeypatch, sub, used=BASIC, credit={'a': 'oops'})
    assert sub.resolve_transcription_allowance('uid').reason == 'allowance_unavailable'


def test_unreadable_past_usage_for_a_valid_credit_is_transient(monkeypatch, sub):
    situate(monkeypatch, sub, used=BASIC, credit={'a': entry('2026-11-20T00:00')})
    monkeypatch.setattr(sub.time, 'time', lambda: at('2026-12-02T00:00'))
    monkeypatch.setattr(
        support_credit, 'past_month_used', lambda uid, month: (_ for _ in ()).throw(CreditUnreadable('x'))
    )
    allowance = sub.resolve_transcription_allowance('uid')
    assert (allowance.mode, allowance.reason) == ('on_device', 'allowance_unavailable')
    assert allowance.reason in sub.TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS


def test_grants_the_balance_no_longer_needs_cost_no_past_reads(monkeypatch, sub):
    situate(monkeypatch, sub, used=BASIC, credit={'old': entry('2026-09-01T00:00', days=10)})
    monkeypatch.setattr(support_credit, 'past_month_used', lambda uid, month: pytest.fail('read a past month'))
    assert sub.resolve_transcription_allowance('uid').reason == 'plan_allowance_exhausted'


def test_the_kill_switch_ignores_stored_credit(monkeypatch, sub):
    reads = situate(monkeypatch, sub, used=BASIC, credit={'a': entry('2026-11-27T12:00')})
    monkeypatch.setenv('SUPPORT_TRANSCRIPTION_CREDIT_ENABLED', 'false')
    assert sub.resolve_transcription_allowance('uid').reason == 'plan_allowance_exhausted'
    assert reads == []


def test_users_within_their_allowance_never_read_the_credit(monkeypatch, sub):
    reads = situate(monkeypatch, sub, plan=PlanType.plus, used=100, credit={'a': entry('2026-11-27T12:00')})
    assert sub.resolve_transcription_allowance('uid').reason == 'plan_within_allowance'
    assert reads == []


def test_a_caller_may_pass_the_credit_it_already_read(monkeypatch, sub):
    reads = situate(monkeypatch, sub, used=BASIC, credit=None)
    allowance = sub.resolve_transcription_allowance('uid', support_credit={'a': entry('2026-11-27T12:00')})
    assert allowance.reason == 'support_credit'
    assert reads == []


# --- the operator command ------------------------------------------------------------------


class FakeTx:
    def __init__(self):
        self.updates = []
        self.sets = []

    def update(self, ref, data):
        self.updates.append((ref, data))

    def set(self, ref, data):
        self.sets.append((ref, data))


@pytest.fixture
def cli(monkeypatch):
    from utils.support import transcription_credit as command

    state = SimpleNamespace(
        stored=None,
        held={'held_units': 6, 'held_seconds': 100_000, 'held_scan_truncated': False},
        allowance={'plan': 'basic', 'allowance_seconds': BASIC, 'used_seconds': BASIC, 'credit_usable_seconds': 0},
        tx=FakeTx(),
        deleting=False,
    )
    client = MagicMock()
    monkeypatch.setattr(command, '_firestore_client', lambda: client)
    monkeypatch.setattr(command, '_now', lambda: at('2026-11-28T00:00'))
    monkeypatch.setattr(command, '_stored', lambda client, uid, transaction=None: (True, state.stored))
    monkeypatch.setattr(command, '_held', lambda client, uid, namespace: dict(state.held))
    monkeypatch.setattr(command, '_allowance', lambda uid, raw, now: dict(state.allowance))
    monkeypatch.setattr(
        command,
        'account_deletion_document',
        lambda uid, firestore_client: MagicMock(**{'get.return_value.exists': state.deleting}),
    )

    def transact(client, body):
        result = body(state.tx)
        for _, data in state.tx.updates:
            if FIELD in data:
                state.stored = data[FIELD]
        return result

    monkeypatch.setattr(command, '_transact', transact)
    return SimpleNamespace(command=command, state=state)


def run(cli, *, apply=False, hours=30.0, allow_partial=False, days=30):
    args = argparse.Namespace(
        uid='uid-1', hours=hours, seconds=None, expires_days=days, allow_partial=allow_partial, namespace='ns'
    )
    ctx = SimpleNamespace(apply=apply)
    record = SimpleNamespace(action_id='20261128T000000Z-abc', summary={}, before_digest=None, after_digest=None)
    return cli.command.grant(args, ctx, record), record


def test_a_dry_run_reports_the_parked_audio_and_writes_nothing(cli):
    result, record = run(cli)
    assert result['dry_run'] and not result['apply_would_refuse']
    assert result['held_seconds'] == 100_000 and result['grant']['seconds'] == 108_000
    assert cli.state.tx.updates == []
    assert record.summary['covers_held'] is True


def test_apply_writes_one_grant_keyed_by_the_audit_action(cli):
    result, record = run(cli, apply=True)
    assert result['granted']
    assert list(cli.state.stored) == ['20261128T000000Z-abc']
    written = cli.state.stored['20261128T000000Z-abc']
    assert written['baseline_seconds'] == BASIC and written['expires_at'] - written['granted_at'] == 30 * DAY
    assert record.summary['granted'] is True


def test_a_grant_smaller_than_the_parked_audio_needs_allow_partial(cli):
    result, _ = run(cli, hours=1.0)
    assert result['apply_would_refuse']
    with pytest.raises(cli.command.CreditCommandError):
        run(cli, apply=True, hours=1.0)
    assert cli.state.stored is None
    result, _ = run(cli, apply=True, hours=1.0, allow_partial=True)
    assert result['granted']


def test_the_grant_refuses_a_pending_deletion_and_bad_windows(cli):
    with pytest.raises(cli.command.CreditCommandError):
        run(cli, days=91)
    cli.state.deleting = True
    with pytest.raises(cli.command.CreditCommandError):
        run(cli)


def test_a_concurrent_change_aborts_the_write(cli, monkeypatch):
    calls = []

    def stored(client, uid, transaction=None):
        calls.append(transaction)
        return True, ({'other': entry('2026-11-27T00:00')} if transaction is not None else None)

    monkeypatch.setattr(cli.command, '_stored', stored)
    with pytest.raises(cli.command.CreditCommandError):
        run(cli, apply=True)
    assert cli.state.tx.updates == []


def test_unlimited_plans_are_refused(cli):
    cli.state.allowance['allowance_seconds'] = None
    with pytest.raises(cli.command.CreditCommandError):
        run(cli)


def test_the_command_is_registered_in_the_operator_cli():
    from scripts.support import ops

    args = ops.build_parser().parse_args(
        ['--ticket', 'T', '--actor', 'A', '--reason', 'R', 'transcription-credit', 'grant', 'uid', '--hours', '2']
    )
    assert args.handler.__name__ == 'grant' and args.hours == 2.0 and args.expires_days == 30


def test_unreadable_usage_is_refused_because_there_is_no_baseline(cli):
    cli.state.allowance['used_seconds'] = None
    with pytest.raises(cli.command.CreditCommandError, match='baseline'):
        run(cli)


def test_a_truncated_parked_scan_never_proves_coverage(cli):
    cli.state.held.update(held_scan_truncated=True, held_seconds=1)
    result, _ = run(cli)
    assert result['apply_would_refuse'] and result['covers_held'] is False
    with pytest.raises(cli.command.CreditCommandError):
        run(cli, apply=True)
    assert run(cli, apply=True, allow_partial=True)[0]['granted']


def test_the_parked_scan_names_the_stage_it_needs(monkeypatch):
    from utils.support import transcription_credit as command

    monkeypatch.delenv('OMI_ENV_STAGE', raising=False)
    with pytest.raises(command.CreditCommandError, match='OMI_ENV_STAGE=prod'):
        command._held(MagicMock(), 'uid-1', 'batch_pipeline_prod')


def revoke(cli, grant, *, apply=False):
    args = argparse.Namespace(uid='uid-1', grant=grant)
    record = SimpleNamespace(action_id='20261129T000000Z-def', summary={}, before_digest=None, after_digest=None)
    return cli.command.revoke(args, SimpleNamespace(apply=apply), record), record


def test_revoke_dry_runs_then_deletes_only_that_grant(cli):
    from google.cloud import firestore
    from google.cloud.firestore_v1.field_path import FieldPath

    cli.state.stored = {'keep': entry('2026-11-20T00:00'), 'drop': entry('2026-11-27T00:00')}
    result, record = revoke(cli, 'drop')
    assert result['dry_run'] and cli.state.tx.updates == []
    assert record.summary['revoked_seconds'] == 108_000

    def apply_delete(client, body):
        body(cli.state.tx)
        ((_, patch),) = cli.state.tx.updates
        ((key, value),) = patch.items()
        assert FieldPath.from_string(key).parts == (FIELD, 'drop') and value is firestore.DELETE_FIELD
        cli.state.stored = {name: row for name, row in cli.state.stored.items() if name != 'drop'}

    cli.command._transact = apply_delete
    result, record = revoke(cli, 'drop', apply=True)
    assert result['revoked'] == 'drop' and list(cli.state.stored) == ['keep']


def test_revoke_removes_a_malformed_entry_and_refuses_unknown_keys(cli):
    cli.state.stored = {'bad': 'oops'}
    result, _ = revoke(cli, 'bad')
    assert result['would_revoke'] == {'bad': 'oops'}
    with pytest.raises(cli.command.CreditCommandError):
        revoke(cli, 'missing')


def test_status_reports_a_malformed_map_instead_of_failing(cli):
    cli.state.stored = {'bad': 'oops'}
    args = argparse.Namespace(uid='uid-1', namespace='ns')
    record = SimpleNamespace(action_id='x', summary={})
    result = cli.command.status(args, SimpleNamespace(apply=False), record)
    assert result['grants'][0]['stored_keys'] == ['bad'] and 'plan' not in result
    assert result['held_units'] == 6


def test_free_support_credit_spent_below_display_limit_does_not_renew(monkeypatch, sub):
    credit = {'a': entry('2026-11-27T12:00', seconds=60, baseline=0)}
    situate(monkeypatch, sub, used=60, credit=credit)
    assert sub.resolve_transcription_allowance('uid').reason == 'plan_allowance_exhausted'
    monkeypatch.setattr(sub.time, 'time', lambda: at('2026-12-01T00:00'))
    monkeypatch.setattr(support_credit, 'past_month_used', lambda uid, month: 60)
    assert sub.resolve_transcription_allowance('uid', usage={}).reason == 'plan_allowance_exhausted'


@pytest.mark.parametrize('raw', [None, {'bad': 'entry'}])
def test_default_exhausted_credit_error_keeps_main_parking_answer(monkeypatch, sub, raw):
    situate(monkeypatch, sub, used=BASIC)
    monkeypatch.delenv('CLOUD_ADMISSION_GATE_ENABLED', raising=False)
    read = MagicMock(return_value=raw, side_effect=RuntimeError('synthetic') if raw is None else None)
    monkeypatch.setattr(support_credit, 'read_credit', read)
    assert sub.resolve_transcription_allowance('uid').reason == 'plan_allowance_exhausted'
    read.assert_called_once_with('uid')


def test_default_monthly_plan_spends_before_support_credit(monkeypatch, sub):
    situate(monkeypatch, sub, used=BASIC - 1)
    monkeypatch.delenv('CLOUD_ADMISSION_GATE_ENABLED', raising=False)
    credit = {'a': entry('2026-11-27T12:00', seconds=60, baseline=0)}
    assert sub.resolve_transcription_allowance('uid', support_credit=credit).remaining_seconds == 1
    assert (
        sub.resolve_transcription_allowance(
            'uid', usage={'transcription_seconds': BASIC + 5}, support_credit=credit
        ).remaining_seconds
        == 55
    )
    monkeypatch.setattr(sub.time, 'time', lambda: at('2026-12-01T00:00'))
    monkeypatch.setattr(support_credit, 'past_month_used', lambda uid, month: BASIC + 5)
    assert (
        sub.resolve_transcription_allowance(
            'uid', usage={'transcription_seconds': BASIC}, support_credit=credit
        ).remaining_seconds
        == 55
    )


@pytest.mark.parametrize('gate,left', [('false', 60), ('true', 0)])
def test_past_grant_charges_against_the_selected_policy(monkeypatch, gate, left):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', gate)
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named

    enroll_everyone_named(monkeypatch)
    grants = parse_grants({'a': entry('2026-11-20T00:00', seconds=60, baseline=0)})
    remaining = remaining_by_grant(
        grants, uid='u', now=at('2026-12-02T00:00'), current_used=0, current_allowance=0, month_used=lambda m: 60
    )
    assert remaining == {'a': left}
