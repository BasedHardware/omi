"""The pair is deliberately unavailable outside these offline tests."""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import DeadlineExceeded
from google.cloud.firestore_v1.types import CommitResponse, WriteResult

from database import firestore_document_probe as reads
from database import firestore_read_pair as pair
from database import firestore_tier_context as tier
from database import firestore_write_probe as writes
from tests.support.firestore_read_pair import paired
from utils.sync import legacy_dark


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.delenv('FIRESTORE_READ_LEVERS', raising=False)


def test_no_live_assignment_or_series_even_with_env(monkeypatch):
    monkeypatch.setenv('CONTROL_PERCENT', '50')
    assert pair.CONTROL_PERCENT == 0
    assert pair.begin() is None
    assert pair.assignment('u') == 'excluded'
    assert not pair.control(pair.UPLOAD)
    before = list(pair.UPLOADS.collect()[0].samples)
    pair.receipt('go', 'batch')
    pair.finish(None)
    assert pair.UPLOADS.collect()[0].samples == before


@pytest.mark.parametrize('lever', [*pair.LEVERS.values(), 'privacy_checks_shadow'])
def test_any_kill_or_independent_ramp_excludes_both_arms(monkeypatch, lever):
    for percent in (50, 100 if lever == 'privacy_checks_shadow' else 0):
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({lever: percent}))
        for uid in ('u', 'owner-a'):
            with paired(monkeypatch, uid) as state:
                assert state.arm == 'excluded'
                assert not pair.control(pair.UPLOAD)


def test_missing_conflicting_and_foreign_owners_never_control(monkeypatch):
    for owner in (None, '', ' ', 123):
        with paired(monkeypatch, owner) as state:
            assert state.arm == 'excluded'
            assert not pair.control(pair.UPLOAD)
    with paired(monkeypatch, 'u', pair.LIST) as state:
        assert not pair.control(pair.LIST, 'different')
        assert not pair.control(pair.RECONCILE, 'u')
        pair.bind('different')
        assert state.arm == 'excluded'
    with paired(monkeypatch, 'u', 'http:/v1/unrelated') as state:
        assert state.arm == 'excluded'


async def test_two_simultaneous_owners_across_four_origins_retries_and_executor_hops(monkeypatch):
    monkeypatch.setattr(pair, 'CONTROL_PERCENT', 50)

    async def request(uid, arm, origin):
        async def app(scope, receive, send):
            if origin == pair.RECONCILE:
                pair.bind(uid)
            else:
                await asyncio.to_thread(tier.bind_request_owner, uid)
            await asyncio.sleep(0)
            assert pair.current().arm == arm
            assert pair.control(origin) == (arm == 'control')
            await asyncio.to_thread(reads._record, ['users', uid], True, 3)
            await send({'type': 'http.response.start', 'status': 202})
            await send({'type': 'http.response.body'})
            assert pair.current() is None

        scope = {'type': 'http', 'route': SimpleNamespace(path=origin[5:])}
        await tier.FirestoreTierMiddleware(app)(scope, None, lambda _: asyncio.sleep(0))
        assert pair.current() is None

    owners = [('u', 'control'), ('owner-a', 'treatment')]
    for origin in pair.LEVERS:
        counts = [pair.READS.labels(arm, origin)._value for _, arm in owners]
        before = [count.get() for count in counts]
        for _ in range(2):
            await asyncio.gather(*(request(uid, arm, origin) for uid, arm in owners))
        assert [count.get() - old for count, old in zip(counts, before)] == [6, 6]


def test_disjoint_receipts_and_conflicting_evidence(monkeypatch):
    for route, first in [('python', 'wal'), ('go', 'batch'), ('python', 'batch'), ('python', 'legacy')]:
        value = pair.UPLOADS.labels('control', 'fresh', route, first)._value
        before = value.get()
        with paired(monkeypatch, 'u'):
            pair.lane('fresh')
            if first == 'legacy':
                legacy_dark.record_legacy_admission(next(iter(legacy_dark.LegacyAdmissionReason)))
            else:
                pair.receipt(route, first)
        with paired(monkeypatch, 'u'):
            pair.lane('fresh')
            pair.receipt(route, 'retry')
        assert value.get() == before + 1
    with paired(monkeypatch, 'u') as state:
        pair.receipt('python', 'wal')
        pair.receipt('python', 'batch')
        assert state.outcome == 'conflict'


def test_mixed_owner_commit_reconcile_subset_delete_noop_and_ambiguity(monkeypatch):
    committed = datetime(2026, 1, 1, tzinfo=timezone.utc)
    prefix = 'projects/p/databases/(default)/documents/users/'
    update = {'update': {'name': prefix + 'u/conversations/c'}}
    other = {'update': {'name': prefix + 'owner-a/conversations/d'}}
    delete = {'delete': prefix + 'u/conversations/deleted'}
    revision = WriteResult(update_time=committed)
    response = CommitResponse(
        commit_time=committed,
        write_results=[
            revision,
            revision,
            revision,
            WriteResult(update_time=committed.replace(year=2025)),
            WriteResult(),
        ],
    )
    changed = pair.ROWS.labels('control', 'v3', 'reconcile', 'changed')._value
    deleted = pair.ROWS.labels('control', 'v3', 'reconcile', 'delete')._value
    ambiguous = pair.ROWS.labels('control', 'v3', 'reconcile', 'ambiguous')._value
    foreign = pair.ROWS.labels('treatment', 'v3', 'reconcile', 'changed')._value
    counters = (changed, deleted, ambiguous, foreign)
    before = [v.get() for v in counters]
    monkeypatch.setattr(writes, 'write_caller', lambda: 'database.conversations_v3:commit')
    with paired(monkeypatch, 'u', pair.RECONCILE):
        writes._after(
            [update, update, other, {'update': {'name': prefix + 'u/conversations/noop'}}, delete], response, False
        )
        writes._record_ambiguous([update, update], DeadlineExceeded('lost reply'))
    assert [v.get() - old for v, old in zip(counters, before)] == [1, 1, 1, 1]


@pytest.mark.parametrize('owner,arm', [('u', 'control'), ('owner-a', 'treatment')])
def test_first_terminal_only_and_recovery_coverage(monkeypatch, owner, arm):
    with paired(monkeypatch, owner):
        valid = pair.TERMINALS.labels(arm, 'partial', 'valid')._value
        upgraded = pair.TERMINALS.labels(arm, 'complete', 'valid')._value
        missing = pair.TERMINALS.labels(arm, 'complete', 'missing')._value
        recovery = pair.RECOVERY.labels(arm, 'recovered', 'match')._value
        counts = (valid, upgraded, missing, recovery)
        before = [v.get() for v in counts]
        pair.recovery('recovered', '1')
        pair.terminal(owner, {'created_at': 1}, 'partial', 5)
        pair.terminal(owner, {'created_at': 1, 'status': 'partial'}, 'complete', 9)
        pair.terminal(owner, {'created_at': 1, 'status': 'completed'}, 'complete', 10)
        pair.terminal(owner, {'created_at': 15}, 'complete', 10)
        assert [v.get() - old for v, old in zip(counts, before)] == [1, 0, 1, 1]


def test_coverage_fails_closed_in_each_arm():
    from scripts.check_read_pair import CHECKS, ORIGINS, check

    complete = dict(
        first=10,
        changed=20,
        reconcile_changed=5,
        fresh_attempts=10,
        fresh_accepted=8,
        recovered=2,
        terminal_p95=60,
        eligible=12,
        opt_ins=8,
        gaps=0,
        **{key + '_reads': 100 for key in ORIGINS},
        **{key + suffix: 2 for key in CHECKS for suffix in ('_expected', '_verified')},
    )
    report = {'control': dict(complete, opt_in_cursors=0), 'treatment': dict(complete, opt_in_cursors=4)}
    assert check(report)['control'] == dict(upload=10, status=10, list=5, reconcile=20)
    for arm in report:
        for field in report[arm]:
            broken = {**report, arm: dict(report[arm])}
            del broken[arm][field]
            with pytest.raises(KeyError):
                check(broken)
        for changes in (
            {'gaps': 1},
            {'recovery_verified': 1},
            {'terminal_p95': float('nan')},
            {'first': 0},
            {'reconcile_changed': 21},
            {'opt_in_cursors': int(arm == 'control')},
        ):
            with pytest.raises(ValueError):
                check({**report, arm: {**report[arm], **changes}})


def test_scrape_profiles_keep_every_pair_series():
    from pathlib import Path
    from scripts.check_prometheus_gmp_keep import kept, profile_rules

    for profile in ('backend_integration', 'backend_sync', 'sync', 'sidecar'):
        rules = profile_rules((Path('deploy') / f'cloud_run_gmp_{profile}.yaml').read_text())
        for counter in (
            pair.READS,
            pair.REQUESTS,
            pair.UPLOADS,
            pair.RESPONSES,
            pair.RECOVERY,
            pair.ROWS,
            pair.PAGES,
            pair.TERMINALS,
        ):
            assert kept(rules, counter._name + '_total')
        for suffix in ('_bucket', '_sum', '_count'):
            assert kept(rules, pair.LATENCY._name + suffix)


def test_follow_on_is_excluded_and_telemetry_failure_cannot_change_admission(monkeypatch):
    with paired(monkeypatch, 'u') as state:
        pair.receipt('python', 'follow_on')
        pair.receipt('python', 'batch')
        assert state.outcome == 'follow_on'

        def broken(*args):
            raise RuntimeError('offline')

        monkeypatch.setattr(pair.READS, 'labels', broken)
        pair.read(pair.UPLOAD, 5)
        assert state.outcome == 'follow_on'
