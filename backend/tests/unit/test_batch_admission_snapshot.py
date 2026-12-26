"""Admission through the real Firestore SDK with a synthetic, socket-free transport."""

import asyncio
import threading
from datetime import datetime, timezone
from threading import Barrier, Event, get_ident
from types import SimpleNamespace
import time
from unittest.mock import AsyncMock, Mock

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers
from google.cloud.firestore_v1.types import BatchGetDocumentsResponse, Document
import pytest

from config.deleted_time import DeletedSpan
from database import batch_pipeline_privacy as privacy, batch_pipeline_store as stores
from tests.unit.test_batch_pipeline_admission import setup, tokens
from utils.batch_pipeline import admission
from utils.stt.allowance_session import Operation


@pytest.fixture
def snapshot(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    client = firestore.Client(project='synthetic', credentials=AnonymousCredentials())
    rows, calls = {}, []
    store = stores.FirestoreStore('batch_pipeline_dev', firestore_client=client)

    def begin(**kwargs):
        assert kwargs['request']['options'] == {'read_only': {}}
        assert kwargs['retry'] is None and 0 < kwargs['timeout'] <= 4
        calls.append('begin')
        return SimpleNamespace(transaction=b'snapshot')

    def get(**kwargs):
        request = kwargs['request']
        assert request['transaction'] == b'snapshot'
        assert kwargs['retry'] is None and 0 < kwargs['timeout'] <= 4
        calls.append(tuple(name.split('/documents/')[1] for name in request['documents']))
        for name in reversed(request['documents']):
            data = rows.get(name.split('/documents/')[1])
            result = (
                {'missing': name} if data is None else {'found': Document(name=name, fields=_helpers.encode_dict(data))}
            )
            yield BatchGetDocumentsResponse(result, read_time=datetime.now(timezone.utc))

    transport = SimpleNamespace(
        begin_transaction=begin, batch_get_documents=get, rollback=lambda **kw: calls.append('rollback')
    )
    monkeypatch.setattr(client, '_firestore_api_internal', transport)
    check = Mock(wraps=stores.assert_batch_write_allowed)
    monkeypatch.setattr(stores, 'assert_batch_write_allowed', check)
    monkeypatch.setattr(stores, 'check_cached_write', Mock(side_effect=AssertionError('write authority')))
    mint, observe = Mock(), AsyncMock()
    monkeypatch.setattr(privacy, 'schedule_token_mint', mint)
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *_: True)
    monkeypatch.setattr(admission, 'batch_admission', Mock(return_value=(True, 'entitled')))
    monkeypatch.setattr(admission, 'get_hard_restriction_status', lambda *_: (False, None))
    monkeypatch.setattr(admission, 'is_daily_audio_ceiling_exceeded', lambda *_: False)
    monkeypatch.setattr(Operation, 'reserve_async', observe)

    def lease(segment, owner='owner', intake='shared'):
        rows[f'users/{owner}'] = {}
        rows[f'batch_pipeline_dev_jobs/{segment}'] = dict(
            segment_id=segment,
            owner_id=owner,
            conversation_id='target',
            capture_source_conversation_id='source',
            token='lease',
            state='leased',
            lease_until=100,
            priority=0,
            privacy_generation=0,
            projection_binding={'job_id': intake},
            duration_seconds=10,
            compute_admission_token='lease',
            compute_decision={'outcome': 'allowed', 'reason': 'entitled', 'at': 0},
        )
        return {'segment_id': segment, 'token': 'lease'}

    rows['batch_pipeline_dev_intakes/shared'] = {'lane': 'fresh'}
    return SimpleNamespace(store=store, lease=lease, rows=rows, calls=calls, check=check, mint=mint, observe=observe)


@pytest.mark.parametrize('batched', [True, False])
async def test_batched_read_deduplicates_intake_and_privacy_and_never_commits(snapshot, monkeypatch, batched):
    monkeypatch.setenv('BATCH_ADMISSION_BATCHED_RECHECK_ENABLED', 'true' if batched else 'false')
    leases = [snapshot.lease('a'), snapshot.lease('b')]
    assert await admission.authorize(snapshot.store, leases, now=1) == {
        'allowed': ['a', 'b'],
        'retry_after': {},
        'held_reason': {},
    }
    assert snapshot.calls[1] == ('batch_pipeline_dev_jobs/a', 'batch_pipeline_dev_jobs/b')
    assert snapshot.calls.count(('batch_pipeline_dev_intakes/shared',)) == 1
    # One initial authority walk for identical sources, then a fresh fence after policy:
    # one shared snapshot for the owner (SCA-5987 PR A), or one per lease with the switch off.
    fences = 2 if batched else 3
    assert snapshot.calls.count('begin') == snapshot.calls.count('rollback') == snapshot.check.call_count == fences
    for call in snapshot.check.call_args_list:
        assert call.args[1]._read_only and call.args[1]._max_attempts == 1
        assert call.kwargs['allow_token_mint'] is False and call.kwargs['cert_site'] is None
        assert call.kwargs['conversation_ids'] == ('target', 'source')
    snapshot.mint.assert_not_called()
    assert snapshot.observe.await_count == 2


async def test_blocked_stale_and_missing_intake_are_isolated(snapshot):
    leases = [
        snapshot.lease('a'),
        snapshot.lease('b'),
        snapshot.lease('c', 'other'),
        snapshot.lease('d', intake='gone'),
    ]
    snapshot.rows['batch_pipeline_dev_jobs/b']['capture_source_conversation_id'] = 'deleted'
    snapshot.rows['users/owner/deleted_conversations/deleted'] = {}
    snapshot.rows['batch_pipeline_dev_jobs/c']['token'] = 'replaced'
    snapshot.rows['batch_pipeline_dev_jobs/d']['duration_seconds'] = 0
    assert await admission.authorize(snapshot.store, leases, now=1) == {
        'allowed': ['a'],
        'retry_after': {'b': 30, 'c': 30, 'd': 86400},
        'held_reason': {'b': 'privacy_blocked', 'd': 'intake_missing'},
    }
    assert ('users/other',) not in snapshot.calls
    assert ('batch_pipeline_dev_intakes/shared', 'batch_pipeline_dev_intakes/gone') in snapshot.calls


@pytest.mark.parametrize('change', ['deletion', 'generation', 'source', 'token', 'expiry', 'hold', 'journal'])
async def test_policy_wait_cannot_hide_revocation_or_lease_loss(snapshot, monkeypatch, change):
    lease = snapshot.lease('a')

    def funding(*args, **kwargs):
        job = snapshot.rows['batch_pipeline_dev_jobs/a']
        if change == 'deletion':
            snapshot.rows['account_deletions/owner'] = {'wipe_status': 'pending'}
        elif change == 'generation':
            snapshot.rows[f'{privacy.PRIVACY_COLLECTION}/{privacy.privacy_owner_key("owner")}'] = {'generation': 1}
        elif change == 'source':
            snapshot.rows['users/owner/deleted_conversations/source'] = {}
        else:
            job.update(
                {
                    'expiry': {'lease_until': 1},
                    'token': {'token': 'lost'},
                    'hold': {'last_policy_hold': {}},
                    'journal': {'journal_generation': 1},
                }[change]
            )
        return True, 'entitled'

    monkeypatch.setattr(admission, 'batch_admission', funding)
    receipt = await admission.authorize(snapshot.store, [lease], now=1)
    blocked = change in {'deletion', 'generation', 'source'}
    assert receipt == {
        'allowed': [],
        'retry_after': {'a': 30},
        'held_reason': {'a': 'privacy_blocked'} if blocked else {},
    }
    assert snapshot.calls.count('begin') == 2


async def test_independent_owners_overlap_but_siblings_wait_for_prior_fence(snapshot, monkeypatch):
    # The per-lease control: each sibling's fence precedes the next sibling's policy.
    monkeypatch.setenv('BATCH_ADMISSION_BATCHED_RECHECK_ENABLED', 'false')
    leases = [snapshot.lease('a'), snapshot.lease('b'), snapshot.lease('c', 'other')]
    rendezvous, observed, loop_thread = Barrier(2), [], get_ident()
    scope_threads = []

    def funding(job, *args, **kwargs):
        observed.append(job['segment_id'])
        if job['segment_id'] == 'b':
            assert snapshot.calls.count(('batch_pipeline_dev_jobs/a',)) == 1
        else:
            rendezvous.wait(timeout=2)
        return True, 'entitled'

    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *_: scope_threads.append(get_ident()) or True)
    monkeypatch.setattr(admission, 'batch_admission', funding)
    observations = asyncio.Barrier(3)

    async def reserve(self, provider, *, timeout):
        assert provider == 'parakeet' and 0 < timeout <= 0.1
        await asyncio.wait_for(observations.wait(), 1)

    monkeypatch.setattr(Operation, 'reserve_async', reserve)
    assert (await admission.authorize(snapshot.store, leases, now=1))['allowed'] == ['a', 'b', 'c']
    assert observed[-1] == 'b' and scope_threads == [loop_thread] * 3


async def test_slow_owner_preserves_completed_receipt(snapshot, monkeypatch):
    leases = [snapshot.lease('a'), snapshot.lease('b', 'other'), snapshot.lease('c')]
    release = Event()

    def funding(job, *args, **kwargs):
        if job['segment_id'] == 'a':
            release.wait(3)
        return True, 'entitled'

    monkeypatch.setattr(admission, 'batch_admission', funding)
    monkeypatch.setattr(admission, 'AUTHORIZE_SECONDS', 1)
    try:
        assert await admission.authorize(snapshot.store, leases, now=1) == {
            'allowed': ['b'],
            'retry_after': {'a': 30, 'c': 30},
            'held_reason': {},
        }
    finally:
        release.set()


@pytest.mark.parametrize(
    'change',
    [
        {},
        {'compute_admission_token': 'old'},
        {'compute_decision': None},
        {'last_policy_hold': None},
        {'journal_generation': 1},
        {'privacy_generation': None},
        {'compute_decision': {'outcome': 'allowed', 'reason': 'old'}},
        {'compute_decision': {'outcome': 'held', 'reason': 'scope_disabled'}},
        {'enqueued_at': 1796000000},
    ],
)
async def test_reseal_only_when_required(monkeypatch, change):
    store, _, lease, reserve = setup(monkeypatch)
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *_: False)
    monkeypatch.setattr(Operation, 'reserve_async', AsyncMock())
    run = Mock(wraps=store.run)
    monkeypatch.setattr(store, 'run', run)
    for now in (1, 2):
        if now == 2:
            store.rows['jobs', 'segment'].update(change)
        assert (await admission.authorize(store, tokens(lease), now=now))['allowed'] == ['segment']
    job = store.rows['jobs', 'segment']
    assert reserve.call_count == 2
    assert job['compute_decision']['at'] == (2 if change else 1)
    assert job['compute_admission_token'] == lease.token and 'last_policy_hold' not in job
    assert sum(call.args[0].__name__ == 'seal' for call in run.call_args_list) == (2 if change else 1)
    if 'enqueued_at' in change:
        assert job['legacy_usage_period'] == '2026-11'


@pytest.mark.parametrize('late', ['scope', 'recheck'])
async def test_boundary_never_allows_sealed_job(snapshot, monkeypatch, late):
    clock = SimpleNamespace(value=time.monotonic())
    monkeypatch.setattr(admission, 'time', SimpleNamespace(monotonic=lambda: clock.value))
    original = snapshot.store.run_read_only

    def scope(*args):
        if late == 'scope':
            clock.value += 4
        return True

    def read_only(body, *, deadline):
        result = original(body, deadline=deadline)
        if body.__name__ in {'recheck', 'recheck_batch'}:
            clock.value = deadline
        return result

    monkeypatch.setattr(admission, 'cap_dispatch_enabled', scope)
    monkeypatch.setattr(snapshot.store, 'run_read_only', read_only)
    assert await admission.authorize(snapshot.store, [snapshot.lease('a')], now=1) == {
        'allowed': [],
        'retry_after': {'a': 30},
        'held_reason': {},
    }
    assert snapshot.calls.count('begin') == (1 if late == 'scope' else 2)
    snapshot.observe.assert_not_awaited()


async def test_batched_owner_keeps_serial_policy_order_and_one_fence(snapshot, monkeypatch):
    leases = [snapshot.lease('a'), snapshot.lease('b'), snapshot.lease('c', 'other')]
    order = []

    def funding(job, *args, **kwargs):
        order.append(job['segment_id'])
        return True, 'entitled'

    monkeypatch.setattr(admission, 'batch_admission', funding)
    assert (await admission.authorize(snapshot.store, leases, now=1))['allowed'] == ['a', 'b', 'c']
    assert order.index('a') < order.index('b')
    # One initial snapshot, then one shared fence per owner.
    assert snapshot.calls.count('begin') == 3


def _scenario(snapshot, name):
    leases = [snapshot.lease('a'), snapshot.lease('b'), snapshot.lease('c', 'other'), snapshot.lease('d', 'other')]
    rows = snapshot.rows
    if name == 'blocked_identity':
        rows['batch_pipeline_dev_jobs/b']['capture_source_conversation_id'] = 'deleted'
        rows['users/owner/deleted_conversations/deleted'] = {}
    elif name == 'lost_lease':
        rows['batch_pipeline_dev_jobs/c']['token'] = 'replaced'
    elif name == 'expired_lease':
        rows['batch_pipeline_dev_jobs/a']['lease_until'] = 0.5
    elif name == 'journal':
        rows['batch_pipeline_dev_jobs/d']['journal_generation'] = 1
    elif name == 'missing_intake':
        rows['batch_pipeline_dev_jobs/b']['projection_binding'] = {'job_id': 'gone'}
        rows['batch_pipeline_dev_jobs/b']['duration_seconds'] = 0
    elif name == 'hold':
        rows['batch_pipeline_dev_jobs/c']['last_policy_hold'] = {}
    return leases


@pytest.mark.parametrize(
    'name', ['clean', 'blocked_identity', 'lost_lease', 'expired_lease', 'journal', 'missing_intake', 'hold']
)
async def test_batched_and_per_lease_paths_decide_identically(snapshot, monkeypatch, name):
    """Stable, successful reads inside the deadline: identical receipts and per-lease observations."""
    results = {}
    for batched in (False, True):
        for key in [k for k in snapshot.rows if k.startswith('batch_pipeline_dev_jobs/') or k.startswith('users/')]:
            del snapshot.rows[key]
        snapshot.rows.pop('users/owner/deleted_conversations/deleted', None)
        monkeypatch.setenv('BATCH_ADMISSION_BATCHED_RECHECK_ENABLED', 'true' if batched else 'false')
        seen = []

        async def reserve(self, provider, *, timeout):
            seen.append((self.uid, self.operation))

        monkeypatch.setattr(Operation, 'reserve_async', reserve)
        receipt = await admission.authorize(snapshot.store, _scenario(snapshot, name), now=1)
        results[batched] = (receipt, sorted(seen))
    assert results[True] == results[False]


async def test_batched_privacy_change_before_shared_fence_holds_earlier_sibling(snapshot, monkeypatch):
    """The documented divergence: a revocation that lands after a's policy but before the shared
    fence holds a as well (the per-lease path would already have fenced a). Never an extra allow."""
    leases = [snapshot.lease('a'), snapshot.lease('b')]

    def funding(job, *args, **kwargs):
        if job['segment_id'] == 'b':
            snapshot.rows['users/owner/deleted_conversations/source'] = {}
        return True, 'entitled'

    monkeypatch.setattr(admission, 'batch_admission', funding)
    assert await admission.authorize(snapshot.store, leases, now=1) == {
        'allowed': [],
        'retry_after': {'a': 30, 'b': 30},
        'held_reason': {'a': 'privacy_blocked', 'b': 'privacy_blocked'},
    }
    snapshot.observe.assert_not_awaited()


async def test_batched_shared_read_failure_withholds_every_pending_allow(snapshot, monkeypatch):
    leases = [snapshot.lease('a'), snapshot.lease('b'), snapshot.lease('c', 'other')]
    original = snapshot.store.run_read_only

    failed = []

    def read_only(body, *, deadline):
        if body.__name__ == 'recheck_batch' and not failed:
            failed.append(True)
            raise RuntimeError('synthetic read failure')
        return original(body, deadline=deadline)

    monkeypatch.setattr(snapshot.store, 'run_read_only', read_only)
    receipt = await admission.authorize(snapshot.store, leases, now=1)
    # One owner's shared fence failed: all its leases retry unevaluated, none durably held;
    # the other owner's fence is independent and still allows.
    withheld = set(receipt['retry_after'])
    assert withheld in ({'a', 'b'}, {'c'})
    assert set(receipt['allowed']) == {'a', 'b', 'c'} - withheld
    assert set(receipt['retry_after'].values()) == {30} and receipt['held_reason'] == {}
    assert snapshot.observe.await_count == 3 - len(withheld)


@pytest.mark.parametrize('batched', [True, False])
@pytest.mark.parametrize('timing', ['queued', 'during_policy', 'retry', 'unmarked'])
@pytest.mark.parametrize('native', [True, False])
async def test_retained_record_gpu_lease_rechecks_even_sealed_grants(snapshot, monkeypatch, batched, timing, native):
    monkeypatch.setattr(admission, 'batched_recheck_enabled', lambda: batched)
    lease = snapshot.lease('native')
    job = snapshot.rows['batch_pipeline_dev_jobs/native']
    job['projection_binding'].update(native_record=native, record_origin=not native, target_conversation_id='target')
    row = snapshot.rows['users/owner/conversations/target'] = {'record_audio_closed': True}
    if timing == 'retry':
        assert (await admission.authorize(snapshot.store, [lease], now=1))['allowed'] == ['native']
        snapshot.observe.reset_mock()
    if timing in ('queued', 'retry'):
        row['retained_without_transcription_at'] = None
    if timing == 'during_policy':

        def funding(*args, **kwargs):
            row['retained_without_transcription_at'] = False
            return True, 'entitled'

        monkeypatch.setattr(admission, 'batch_admission', funding)
    result = await admission.authorize(snapshot.store, [lease], now=2)
    if timing == 'unmarked':
        assert result['allowed'] == ['native']
    else:
        assert result['allowed'] == [] and result['retry_after']['native'] > 0
        snapshot.observe.assert_not_called()
        if timing == 'queued':
            admission.batch_admission.assert_not_called()


@pytest.mark.parametrize('mode,held', [('on', True), ('count', False), ('off', False)])
async def test_sound_from_the_time_its_owner_deleted_is_held_before_any_spend(snapshot, monkeypatch, mode, held):
    monkeypatch.setenv('DELETED_TIME_MODE', mode)
    leases = [snapshot.lease(name) for name in ('old', 'new', 'no-clock')] + [snapshot.lease('other', owner='second')]
    for name, start in (('old', 1000.0), ('new', 5000.0), ('no-clock', 6000.0), ('other', 1000.0)):
        snapshot.rows[f'batch_pipeline_dev_jobs/{name}']['capture_at'] = start
    snapshot.rows['batch_pipeline_dev_jobs/no-clock']['capture_time_trust'] = 'untrusted'
    spans = {'owner': (DeletedSpan(None, 4000.0, 4000.0),), 'second': ()}
    read = Mock(side_effect=lambda uid, firestore_client: spans[uid])
    monkeypatch.setattr(admission, 'read_spans', read)
    for name in ('old', 'new', 'no-clock', 'other'):
        snapshot.rows[f'batch_pipeline_dev_jobs/{name}']['lease_until'] = 9000
    receipt = await admission.authorize(snapshot.store, leases, now=7000)
    waiting = ['old', 'no-clock'] if held else []
    assert receipt['allowed'] == [name for name in ('old', 'new', 'no-clock', 'other') if name not in waiting]
    assert receipt['retry_after'] == dict.fromkeys(waiting, admission.DELETED_TIME_HOLD_SECONDS)
    assert receipt['held_reason'] == dict.fromkeys(waiting, 'privacy_blocked')
    assert read.call_count == (2 if mode == 'on' else 0)


@pytest.mark.parametrize('mode,allowed', [('on', []), ('count', ['a'])])
async def test_an_unread_deleted_time_keeps_the_unit_for_a_short_retry(snapshot, monkeypatch, mode, allowed):
    monkeypatch.setenv('DELETED_TIME_MODE', mode)
    monkeypatch.setattr(admission, 'read_spans', Mock(side_effect=RuntimeError('unavailable')))
    receipt = await admission.authorize(snapshot.store, [snapshot.lease('a')], now=1)
    assert receipt['allowed'] == allowed and receipt['held_reason'] == {}
    assert receipt['retry_after'] == ({} if allowed else {'a': 30})


async def test_an_owner_whose_deleted_time_answers_slowly_costs_the_others_nothing(snapshot, monkeypatch):
    monkeypatch.setenv('DELETED_TIME_MODE', 'on')
    monkeypatch.setattr(admission, 'DELETED_TIME_READ_SECONDS', 0.05)
    release = threading.Event()

    def read(uid, firestore_client):
        if uid == 'owner':
            release.wait(5)
        return ()

    monkeypatch.setattr(admission, 'read_spans', read)
    try:
        leases = [snapshot.lease('a'), snapshot.lease('other', owner='second')]
        receipt = await admission.authorize(snapshot.store, leases, now=1)
    finally:
        release.set()
    assert receipt['allowed'] == ['other'] and receipt['retry_after'] == {'a': 30}


async def test_counting_reads_apart_from_the_admission(snapshot, monkeypatch):
    monkeypatch.setenv('DELETED_TIME_MODE', 'count')
    later = Mock()
    monkeypatch.setattr(admission.deleted_time_counts, 'later', later)
    monkeypatch.setattr(admission, 'read_spans', Mock(side_effect=AssertionError('read')))
    receipt = await admission.authorize(snapshot.store, [snapshot.lease('a')], now=1)
    assert receipt['allowed'] == ['a'] and later.call_count == 1
