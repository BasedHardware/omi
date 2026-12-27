"""Atomic excluded-reservation refunds and real worker/store composition, no cloud IO."""

from copy import deepcopy
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi.responses import JSONResponse

import pytest

from config import go_batch
from config.batch_pipeline import python_intake_refused
from config.policy import BatchUnitPolicy
from database import processing_backlog as store
from database.batch_engine_pin import EnginePin
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.legal_holds import DestructiveOperationInProgress, LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION
from testing.pipeline_sim.store import CustomerData, SimStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils import processing_backlog_worker as worker
from utils.batch_pipeline import cap_hold_admission, intake
from utils.sync.upload_response_attribution import attribute

UID = 'synthetic-owner'
PERIOD = '2026-10'
NOW = datetime(2026, 10, 19, tzinfo=timezone.utc).timestamp()
SUMMARY = ('users', UID, 'processing_backlog', 'current')


def source_path(kind, identity='excluded', uid=UID):
    return ('users', uid, 'stt_cap_holds' if kind == 'audio' else store.COLLECTION, identity)


@pytest.fixture
def reservation(monkeypatch):
    monkeypatch.setattr(
        worker.backlog_release, 'decide', lambda uid, job, units, **kw: worker.backlog_release.Decision(True, 'granted')
    )
    monkeypatch.setattr(store.time, 'time', lambda: NOW)
    monkeypatch.setattr(store, '_request_memo', lambda: SimpleNamespace(forget_request_reads=lambda uid: None))

    def build(kind='audio', remaining=7):
        reserved = {'kind': kind, 'id': 'excluded', 'units': 3, 'at': 20}
        choice = {
            'state': 'processing',
            'period': PERIOD,
            'token': 'choice',
            'lease': 'owner',
            'lease_until': NOW + 1800,
            'remaining': remaining,
            'reserved': reserved,
            'cutoff': NOW,
        }
        source = (
            worker.cap_hold.hold_manifest({'metadata': 'encrypted-sync', 'name': 'excluded'}, 3, NOW - 10, 20)
            if kind == 'audio'
            else {'units': 3, 'started_at': 20, 'queued_at': NOW - 10}
        )
        client = StrictFirestore({SUMMARY: choice, source_path(kind): source})
        monkeypatch.setattr(store, 'get_firestore_client', lambda: client)

        def release(**kwargs):
            return store.release_undispatched_reservation(
                UID,
                'choice',
                'owner',
                PERIOD,
                reserved,
                audio_manifest=deepcopy(source) if kind == 'audio' else None,
                **kwargs,
            )

        return SimpleNamespace(
            client=client,
            choice=client.rows[SUMMARY],
            source=client.rows[source_path(kind)],
            proof=deepcopy(source),
            reserved=reserved,
            release=release,
        )

    return build


@pytest.mark.parametrize('kind', ['audio', 'text'])
@pytest.mark.parametrize('remaining', [7, None])
def test_transaction_refunds_only_chosen_estimate_once(reservation, kind, remaining):
    h = reservation(kind, remaining)
    before = deepcopy(h.source)
    expected = {'reserved': {}, 'remaining': None if remaining is None else 10, 'scope_skipped': True}
    assert h.release() == expected
    assert h.release() is None  # Same debit cannot be refunded twice, including after restart.
    assert h.choice['remaining'] == expected['remaining'] and h.source == before
    assert len(h.client.transactions[0].updates) == 1
    assert h.client.transactions[0].updates[0][0] == SUMMARY
    assert not any('usage' in '/'.join(path) for path in h.client.rows)


def test_refunded_exclusion_cannot_finish_choice_on_stale_local_failure(reservation):
    h = reservation()
    assert h.release() is not None
    assert not store.finish(UID, 'choice', 'owner', PERIOD)
    assert h.choice['state'] == 'processing' and h.choice['scope_skipped'] is False
    assert h.choice['cursor_audio'] is None and h.choice['cursor_text'] is None


@pytest.mark.parametrize(
    'field,value',
    [
        ('state', 'waiting_choice'),
        ('token', 'new-choice'),
        ('lease', 'other-worker'),
        ('lease', None),
        ('lease_until', NOW),
        ('period', '2026-09'),
        ('reserved', {'id': 'different'}),
        ('remaining', -1),
        ('remaining', float('nan')),
    ],
)
def test_wrong_choice_ownership_period_or_debit_retains_reservation(reservation, field, value):
    h = reservation()
    h.choice[field] = value
    before = deepcopy(h.choice)
    assert h.release() is None
    assert h.choice['reserved'] == before['reserved']
    assert not any(tx.updates for tx in h.client.transactions)


@pytest.mark.parametrize('kind', ['audio', 'text'])
def test_missing_source_or_owner_never_refunds(reservation, kind):
    h = reservation(kind)
    h.client.rows.pop(source_path(kind))
    assert h.release() is None
    assert store.release_undispatched_reservation('other-owner', 'choice', 'owner', PERIOD, h.reserved) is None
    assert h.choice['remaining'] == 7 and h.choice['reserved'] == h.reserved


@pytest.mark.parametrize(
    'updates',
    [
        {'piece_receipts': {'p': {'state': 'dispatched'}}},
        {'piece_receipts': {'p': {'state': 'dispatched', 'provider_result': 'encrypted'}}},
        {'piece_receipts': {'p': {'state': 'failed_reconciliation'}}},
        {'piece_ingests': {'p': {'state': 'transcribed'}}},
        {'processed_paths': ['p']},
        {'finalized_paths': ['p']},
        {'finalized': True},
        {'settled': True},
        {'failed_reconciliation': True},
        {'retain_audio': True},
        {'lease_until': NOW + 1, 'lease_token': 'active'},
        {'lease_until': 0, 'lease_token': 'expired-unknown'},
        {'lease_token': ''},
        {'lease_token': None},
        {'lease_token': '', 'piece_plan': {}},
        {'piece_plan': {}},
        {'piece_plan': None},
        {'piece_plan': {'piece': {'seconds': 3}}},
        {'next_attempt_at': NOW},
        {'next_attempt_at': None},
        {'state': 'completed'},
        {'state': 'staging'},
        {'state': 'sealing'},
    ],
)
def test_audio_intents_receipts_or_claim_history_retain_even_with_matching_proof(reservation, updates):
    h = reservation()
    h.source.update(updates)
    result = store.release_undispatched_reservation(
        UID, 'choice', 'owner', PERIOD, h.reserved, audio_manifest=deepcopy(h.source)
    )
    assert result is None and h.choice['remaining'] == 7 and h.choice['reserved'] == h.reserved


@pytest.mark.parametrize('field', ['lease_until', 'next_attempt_at'])
def test_legacy_audio_without_lease_proof_retains(reservation, field):
    h = reservation()
    h.source.pop(field)
    assert (
        store.release_undispatched_reservation(
            UID, 'choice', 'owner', PERIOD, h.reserved, audio_manifest=deepcopy(h.source)
        )
        is None
    )


@pytest.mark.parametrize('claim', [{'run_lease': 'expired', 'run_lease_until': 0}, {'run_lease_until': NOW + 1}])
def test_any_text_claim_history_retains(reservation, claim):
    h = reservation('text')
    h.source.update(claim)
    assert h.release() is None and h.choice['remaining'] == 7


@pytest.mark.parametrize('field', ['started_at', 'queued_at', 'units'])
def test_legacy_incomplete_text_shape_retains(reservation, field):
    h = reservation('text')
    h.source.pop(field)
    assert h.release() is None and h.choice['remaining'] == 7


@pytest.mark.parametrize('units', [None, '3', True, -1, float('nan'), float('inf')])
def test_malformed_debit_never_refunds_or_clears_reservation(reservation, units):
    h = reservation()
    h.reserved['units'] = units
    h.choice['reserved']['units'] = units
    assert h.release() is None and h.choice['remaining'] == 7 and h.choice['reserved']
    assert not any(tx.updates for tx in h.client.transactions)


def test_missing_chosen_remaining_does_not_assume_unlimited(reservation):
    h = reservation()
    h.choice.pop('remaining')
    assert h.release() is None and h.choice['reserved'] == h.reserved


def test_manifest_changed_since_decrypt_invalidates_refund(reservation):
    h = reservation()
    h.source['metadata'] = 'different-origin'
    assert h.release() is None
    h.source['metadata'] = h.proof['metadata']
    h.source['piece_receipts'] = {'p': {'state': 'dispatched'}}
    assert h.release() is None


def test_transaction_rechecks_calendar_month_not_only_callers_period(reservation, monkeypatch):
    h = reservation()
    later = datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp()
    h.choice['lease_until'] = later + 1800
    monkeypatch.setattr(store.time, 'time', lambda: later)
    assert h.release() is None and h.choice['remaining'] == 7


@pytest.mark.parametrize(
    'authority,payload',
    [
        (('account_deletions', UID), {'wipe_status': 'pending'}),
        (
            ('legal_hold_deletion_gates', UID),
            {
                'schema_version': LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
                'uid': UID,
                'state': 'running',
                'kind': 'account_deletion',
                'token': 'wipe',
                'started_at': datetime.now(timezone.utc),
            },
        ),
    ],
)
def test_refund_reads_actual_privacy_fence_in_same_transaction(reservation, authority, payload):
    h = reservation()
    h.client.rows[authority] = payload
    with pytest.raises(DestructiveOperationInProgress):
        h.release()
    assert h.choice['reserved'] == h.reserved and h.choice['remaining'] == 7
    assert not any(tx.updates for tx in h.client.transactions)


@pytest.fixture
def worker_reservation(reservation, monkeypatch):
    def build(kind='audio', remaining=7):
        h = reservation(kind, remaining)
        h.choice['lease_until'] = 0
        live = worker.cap_hold.hold_manifest({'metadata': 'encrypted-live', 'name': 'live'}, 2, NOW - 10, 10)
        h.client.rows[source_path('audio', 'live')] = live
        # Execution admission comes from the STT cap switch, as on the prod live hosts
        # (the ladder-only admission path was retired with LADDER_V1_BUDGET_ENFORCEMENT_ENABLED).
        monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
        monkeypatch.setenv('STT_CAP_DISPATCH_COHORT', 'uid:' + UID)
        monkeypatch.setenv('STT_CAP_DISPATCH_LANES', 'live')
        monkeypatch.setattr(worker.funded_processing, 'period_id', lambda: PERIOD)
        monkeypatch.setattr(worker.funded_processing, 'paid_owner', lambda uid: True)
        monkeypatch.setattr(worker.funded_processing, 'allowance', lambda uid: SimpleNamespace(managed=True))
        monkeypatch.setattr(worker.funded_processing, 'capacity', lambda _: (100, 100))
        monkeypatch.setattr(worker.cap_hold, 'recovery_cooldown', lambda uid: True)
        monkeypatch.setattr(store, 'read', lambda uid: deepcopy(h.client.rows[SUMMARY]))
        monkeypatch.setattr(
            worker.cap_hold, 'holds', lambda uid: h.client.collection('users').document(uid).collection('stt_cap_holds')
        )
        monkeypatch.setattr(
            worker.cap_hold,
            'metadata',
            lambda uid, row: {'origin': 'live' if row['metadata'] == 'encrypted-live' else 'sync'},
        )
        monkeypatch.setattr(worker, 'recording_units_per_hour', lambda _: 3600)
        # Integration lane 6: no open cap-hold batch reservations in these scenarios.
        monkeypatch.setattr(worker.cap_hold_reservations, 'open_units', lambda *args, **kwargs: 0.0)

        async def blocking(executor, function, *args, **kwargs):
            return function(*args, **kwargs)

        monkeypatch.setattr(worker, 'run_blocking', blocking)

        def page(uid, queue, cursor):
            h.pages.append(queue)
            result = []
            for path, row in h.client.rows.items():
                if path[:-1] != source_path(queue)[:-1] or row.get('state') == 'purged':
                    continue
                field = 'listed_at' if queue == 'audio' else 'started_at'
                if cursor and row[field] >= cursor['at']:
                    continue
                result.append((queue, SimpleNamespace(id=path[-1], to_dict=lambda row=row: deepcopy(row))))
            return result

        h.pages = []
        monkeypatch.setattr(worker, '_page', page)

        async def recover(uid, snap):
            row = snap.to_dict()
            assert row['metadata'] == 'encrypted-live', 'excluded reservation dispatched'
            h.client.rows[source_path('audio', row['name'])]['state'] = 'purged'
            return True

        h.provider = AsyncMock(side_effect=recover)
        monkeypatch.setattr(worker.cap_hold_recovery, 'recover_selected', h.provider)
        return h

    return build


MINUTE, HOUR = 60, 3600
SWEEP = 5 * MINUTE
GO_HANDLE = 'bp_go_' + 'a' * 64


@pytest.fixture
def intake_wait_release(worker_reservation, monkeypatch, tmp_path):
    """An automatic release over two held files, newest first: ``newest`` (3 units) then ``live`` (2)."""
    recover = worker.cap_hold_recovery.recover_selected
    h = worker_reservation('audio', 20.0)
    recovery, hold = worker.cap_hold_recovery, worker.cap_hold
    clock = {'now': NOW}
    monkeypatch.setattr(store.time, 'time', lambda: clock['now'])
    newest = h.client.rows[source_path('audio', 'newest')] = h.client.rows.pop(source_path('audio'))
    newest.update(metadata='encrypted-live', name='newest')
    older = h.client.rows[source_path('audio', 'live')]
    for row in (newest, older):
        row['audio_path'] = 'synthetic-held.wav'
    h.choice.update(
        reserved={}, automatic=True, release_day=day(NOW), release_day_units=1.0, release_priority_units=2.5
    )
    monkeypatch.setattr(recovery, 'recover_selected', recover)
    monkeypatch.setattr(worker, 'release_enabled', lambda: True)
    fleet, paced, pins, asked, handed = [], [], {'engine': 'python'}, [], []
    live_owned = set()

    def decide(uid, job, units, **kwargs):
        fleet.append(units)
        spent = job['release_day_units'] if job.get('release_day') == day(clock['now']) else 0.0
        left = job['release_priority_units']
        updates = {'release_day': day(clock['now']), 'release_day_units': spent + units}
        if left > 0:
            updates['release_priority_units'] = max(0.0, left - units)
        return worker.backlog_release.Decision(True, 'granted', left > 0, updates)

    async def pace(uid, snapshot, row):
        paced.append(snapshot.id)
        return True

    def page(uid, kind, cursor):
        # The production order: listed_at, then name, both descending; start after the cursor.
        after = (cursor['at'], cursor['id']) if cursor else None
        field = 'listed_at' if kind == 'audio' else 'started_at'
        rows = [
            ((row[field], path[-1]), row)
            for path, row in h.client.rows.items()
            if path[:-1] == source_path(kind)[:-1]
            and (kind != 'audio' or row.get('state') in ('held', 'staging', 'sealing'))
        ]
        return [
            (kind, SimpleNamespace(id=key[1], to_dict=lambda row=row: deepcopy(row)))
            for key, row in sorted(rows, key=lambda pair: pair[0], reverse=True)
            if after is None or key < after
        ][: worker.PAGE]

    get_document = StrictFirestoreDocument.get

    def get_with_reference(ref, *args, **kwargs):
        snapshot = get_document(ref, *args, **kwargs)
        snapshot.reference = ref
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get_with_reference)
    monkeypatch.setattr(worker.backlog_release, 'decide', decide)
    monkeypatch.setattr(worker, '_page', page)
    monkeypatch.setattr(recovery, '_handoff_paced', pace)
    monkeypatch.setattr(recovery, '_new_dispatch_allowed', lambda uid, lane: True)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'reserve', Mock())
    erase = Mock(side_effect=AssertionError('held audio erased'))
    monkeypatch.setattr(recovery, '_erase', erase)
    monkeypatch.setattr(hold, 'get_firestore_client', lambda: h.client)
    h.client.rows[hold.summary_ref(UID).path] = {'version': 2, 'count': 2, 'seconds': 5.0}
    monkeypatch.setattr(
        hold, 'external_write_fence', lambda uid: store.external_write_fence(uid, firestore_client=h.client)
    )
    monkeypatch.setattr(hold, 'forget_request_reads', lambda uid: None)
    monkeypatch.setattr(hold, 'recovery_directory', lambda uid: TemporaryDirectory(dir=tmp_path))
    monkeypatch.setattr(hold, 'read_audio', Mock())
    monkeypatch.setattr(
        hold,
        'metadata',
        lambda uid, row: dict(origin='live', source='omi', timestamp=NOW, target_conversation_id=row['name']),
    )

    monkeypatch.setenv('BATCH_PIPELINE_PYTHON_INTAKE_REFUSE', 'true')
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    simulator = SimStore(CustomerData())
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(intake, 'FirestoreStore', lambda namespace: simulator)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda backend: backend)
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake, 'requires_python_byok', lambda user: False)

    def authorize(backend, seed, *, snapshots):
        target = {'id': seed.conversation_id}
        if seed.conversation_id in live_owned:
            target['record_lane_owner'] = 'batch_live_v1'
        snapshots.update(user={'private_cloud_sync_enabled': True}, conversations={seed.conversation_id: target})
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)

    admit_session_upload = intake.admit_session_upload

    async def admit(uid, *args, **kwargs):
        if kwargs['record_owned']:
            return await admit_session_upload(uid, *args, **kwargs)
        handed.append(asked[-1])
        return JSONResponse(status_code=202, content={'status': 'queued', 'job_id': GO_HANDLE})

    monkeypatch.setattr(intake, 'admit_session_upload', AsyncMock(side_effect=admit))
    accept_upload = intake.accept_upload

    async def accept(**kwargs):
        asked.append(kwargs['conversation_id'])
        if pins['engine'] == 'python' and not python_intake_refused():
            handed.append(asked[-1])  # Python's own admission is covered by its intake tests.
            return JSONResponse(status_code=202, content={'job_id': intake.JOB_PREFIX + kwargs['job_id']})
        return await accept_upload(
            **kwargs, routing_pin=EnginePin(pins['engine'], 1), policy=BatchUnitPolicy(batch_enabled=True)
        )

    monkeypatch.setattr(intake, 'accept_upload', accept)

    checked, unsure = [], {'on': False}
    intake_closed = cap_hold_admission.intake_closed

    async def closed(uid):
        checked.append(clock['now'])
        return False if unsure['on'] else await intake_closed(uid)

    monkeypatch.setattr(cap_hold_admission, 'intake_closed', closed)
    monkeypatch.setattr(go_batch, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake.go_backfill.Backfill, 'enabled', lambda self, uid: pins.get('route', False))
    monkeypatch.setattr(
        intake.go_session_intake, 'admission_pin', AsyncMock(side_effect=lambda uid: EnginePin(pins['engine'], 1))
    )

    async def sweep(seconds=0):
        """One scheduler visit now, then one every five minutes for ``seconds``."""
        end = clock['now'] + seconds
        while True:
            result = await worker.run(UID, continuation=True)
            if clock['now'] >= end:
                return result
            clock['now'] += SWEEP

    def untouched():
        assert h.choice['reserved'] == {} and h.choice['remaining'] == 20.0
        assert h.choice['release_priority_units'] == 2.5
        assert h.choice['release_day_units'] == (1.0 if h.choice['release_day'] == day(NOW) else 0.0)
        assert {row['state'] for row in (newest, older)} == {'held'}
        assert newest['lease_until'] == 0

    return SimpleNamespace(
        h=h,
        choice=h.choice,
        newest=newest,
        older=older,
        clock=clock,
        fleet=fleet,
        paced=paced,
        pins=pins,
        live_owned=live_owned,
        asked=asked,
        checked=checked,
        unsure=unsure,
        handed=handed,
        sweep=sweep,
        untouched=untouched,
    )


def day(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%d')


@pytest.mark.parametrize('kind', ['audio', 'text'])
@pytest.mark.parametrize('remaining', [7, None])
async def test_reserved_excluded_item_refunds_then_processes_live_and_survives_restart(
    worker_reservation, kind, remaining
):
    h = worker_reservation(kind, remaining)
    await worker.run(UID, continuation=True)
    expected = None if remaining is None else 8  # 7 + refunded 3 - selected live 2.
    assert h.choice['remaining'] == expected and h.choice['reserved'] == {}
    assert h.choice['state'] == 'processing' and h.choice['cursor_audio'] is None
    assert source_path(kind) in h.client.rows and h.provider.await_count == 1
    await worker.run(UID, continuation=True)
    assert h.choice['remaining'] == expected and h.provider.await_count == 1
    assert h.choice['state'] == 'processing'  # Excluded source remains eligible for later widening.


async def test_lost_refund_response_restarts_without_double_refund_or_finishing(worker_reservation, monkeypatch):
    h = worker_reservation()
    release = store.release_undispatched_reservation

    def lost(*args, **kwargs):
        assert release(*args, **kwargs) is not None
        raise OSError('synthetic lost commit response')

    monkeypatch.setattr(store, 'release_undispatched_reservation', lost)
    await worker.run(UID, continuation=True)
    assert h.choice['remaining'] == 10 and h.choice['reserved'] == {} and h.choice['scope_skipped']
    assert not h.pages and h.choice['state'] == 'processing'
    monkeypatch.setattr(store, 'release_undispatched_reservation', release)
    await worker.run(UID, continuation=True)
    assert h.choice['remaining'] == 8 and h.provider.await_count == 1


@pytest.mark.parametrize(
    'kind,updates',
    [
        ('audio', {'piece_receipts': {'p': {'state': 'dispatched'}}}),
        ('audio', {'lease_until': NOW + 1800, 'lease_token': 'another-worker'}),
        ('audio', {'metadata': 'unknown'}),
        ('text', {'run_lease': 'expired', 'run_lease_until': 0}),
    ],
)
async def test_ambiguous_or_claimed_excluded_reservation_blocks_without_provider_or_refund(
    worker_reservation, monkeypatch, kind, updates
):
    h = worker_reservation(kind)
    h.source.update(updates)
    if updates.get('metadata') == 'unknown':
        # Unreadable provenance is covered separately; this is an explicit unknown lane.
        monkeypatch.setattr(worker.cap_hold, 'metadata', Mock(return_value={'origin': 'unknown'}))
    await worker.run(UID, continuation=True)
    assert h.choice['remaining'] == 7 and h.choice['reserved'] == h.reserved
    assert not h.pages and h.provider.await_count == 0 and h.choice['state'] == 'processing'


@pytest.mark.parametrize('failure', ['manifest', 'metadata', 'transaction'])
async def test_read_failures_preserve_reservation_and_choice(worker_reservation, monkeypatch, failure):
    h = worker_reservation()
    if failure == 'metadata':
        monkeypatch.setattr(worker.cap_hold, 'metadata', Mock(side_effect=OSError('synthetic storage error')))
    else:
        real_get = StrictFirestoreDocument.get
        calls = []

        def get(ref, transaction=None, **kwargs):
            if ref.path == source_path('audio'):
                calls.append(transaction)
                if failure == 'manifest' or transaction is not None:
                    raise OSError('synthetic hold read error')
            return real_get(ref, transaction=transaction, **kwargs)

        monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    await worker.run(UID, continuation=True)
    assert h.choice['remaining'] == 7 and h.choice['reserved'] == h.reserved
    assert not h.pages and h.provider.await_count == 0 and h.choice['state'] == 'processing'


def accepted_upgrade(h, *, remaining=50, cutoff=NOW + 20):
    return store.start(
        UID, period=PERIOD, remaining=remaining, cutoff=cutoff, request_key='synthetic-payment-upgrade', automatic=True
    )


@pytest.mark.parametrize('kind', ['audio', 'text'])
@pytest.mark.parametrize('remaining', [50, None])
def test_actual_accepted_upgrade_wins_over_scope_skip_only_after_reservation_clears(reservation, kind, remaining):
    h = reservation(kind)
    h.choice.update(scope_skipped=True, cursor_audio={'at': 20, 'id': 'excluded'}, rolled_into=PERIOD)
    intent = accepted_upgrade(h, remaining=remaining)
    assert intent['token'] == 'choice' and intent['pending_upgrade']['remaining'] == remaining
    assert not store.finish(UID, 'choice', 'owner', PERIOD)  # An actual reservation still owns the debit.
    assert h.choice['reserved'] == h.reserved and h.choice['pending_upgrade']
    assert h.release() is not None
    assert store.finish(UID, 'choice', 'owner', PERIOD)
    token = h.choice['token']
    assert token != 'choice' and h.choice['state'] == 'processing'
    assert h.choice['remaining'] == remaining and h.choice['cutoff'] == NOW + 20
    assert h.choice['reserved'] == {} and h.choice['scope_skipped'] is False
    assert h.choice['cursor_audio'] is None and h.choice['cursor_text'] is None
    assert h.choice['pending_upgrade'] == {} and h.choice['lease_until'] == 0
    assert h.choice['rolled_into'] is None  # this month's own upgrade consent, not a carried one
    assert not store.checkpoint(UID, 'choice', 'owner', {'remaining': 0})
    # Replaying payment intent cannot extend this new token a second time.
    accepted_upgrade(h, remaining=1)
    assert h.choice['token'] == token and h.choice['remaining'] == remaining and not h.choice['pending_upgrade']


@pytest.mark.parametrize(
    'pending_period,calendar', [('2026-09', NOW), (PERIOD, datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())]
)
def test_scope_skip_cannot_consume_wrong_month_upgrade(reservation, monkeypatch, pending_period, calendar):
    h = reservation()
    accepted_upgrade(h)
    assert h.release() is not None
    h.choice['pending_upgrade']['period'] = pending_period
    h.choice['lease_until'] = calendar + 1800
    monkeypatch.setattr(store.time, 'time', lambda: calendar)
    assert not store.finish(UID, 'choice', 'owner', PERIOD)
    assert h.choice['token'] == 'choice' and h.choice['remaining'] == 10
    assert h.choice['state'] == 'processing' and h.choice['cursor_audio'] is None
    assert h.choice['scope_skipped'] is False and h.choice['pending_upgrade']['period'] == pending_period


def add_new_live_hold(h):
    h.client.rows[source_path('audio', 'new-live')] = worker.cap_hold.hold_manifest(
        {'metadata': 'encrypted-live', 'name': 'new-live'}, 2, NOW + 10, 30
    )


def refund_count(h):
    return sum(
        patch.get('scope_skipped') is True and patch.get('reserved') == {} and patch.get('remaining') == 10
        for tx in h.client.transactions
        for path, patch in tx.updates
        if path == SUMMARY
    )


@pytest.mark.parametrize('kind', ['audio', 'text'])
@pytest.mark.parametrize('remaining', [50, None])
async def test_worker_refunds_exclusion_consumes_actual_upgrade_and_processes_new_live(
    worker_reservation, monkeypatch, kind, remaining
):
    h = worker_reservation(kind)
    excluded = deepcopy(h.source)
    add_new_live_hold(h)
    monkeypatch.setattr(store.time, 'time', lambda: NOW + 20)
    accepted_upgrade(h, remaining=remaining)
    await worker.run(UID, continuation=True)
    token = h.choice['token']
    assert token != 'choice' and h.choice['remaining'] == remaining and h.choice['cutoff'] == NOW + 20
    assert not h.choice['pending_upgrade'] and h.choice['scope_skipped'] is False
    assert h.choice['cursor_audio'] is None and h.choice['cursor_text'] is None
    assert h.provider.await_count == 1 and refund_count(h) == 1
    assert h.client.rows[source_path('audio', 'new-live')]['state'] == 'held'  # Old cutoff excluded it.
    await worker.run(UID, continuation=True)
    expected = None if remaining is None else remaining - 2
    assert h.choice['token'] == token and h.choice['remaining'] == expected and h.choice['state'] == 'processing'
    assert h.provider.await_count == 2 and h.source == excluded
    await worker.run(UID, continuation=True)
    assert h.choice['remaining'] == expected and h.provider.await_count == 2 and refund_count(h) == 1


async def test_lost_refund_response_preserves_pending_upgrade_and_new_live_progress(worker_reservation, monkeypatch):
    h = worker_reservation()
    add_new_live_hold(h)
    monkeypatch.setattr(store.time, 'time', lambda: NOW + 20)
    accepted_upgrade(h)
    release = store.release_undispatched_reservation

    def lost(*args, **kwargs):
        assert release(*args, **kwargs) is not None
        raise OSError('synthetic lost refund response')

    monkeypatch.setattr(store, 'release_undispatched_reservation', lost)
    await worker.run(UID, continuation=True)
    assert h.choice['token'] == 'choice' and h.choice['remaining'] == 10 and h.choice['scope_skipped']
    assert h.choice['pending_upgrade']['remaining'] == 50 and not h.pages
    monkeypatch.setattr(store, 'release_undispatched_reservation', release)
    await worker.run(UID, continuation=True)
    token = h.choice['token']
    assert token != 'choice' and h.choice['remaining'] == 50 and h.provider.await_count == 1
    await worker.run(UID, continuation=True)
    assert h.choice['token'] == token and h.choice['remaining'] == 48
    assert h.provider.await_count == 2 and refund_count(h) == 1


@pytest.mark.parametrize(
    'kind,updates',
    [
        ('audio', {'piece_receipts': {'p': {'state': 'dispatched'}}}),
        ('text', {'run_lease': 'other-worker', 'run_lease_until': NOW + 1800}),
    ],
)
async def test_actual_paid_or_claimed_reservation_blocks_pending_upgrade(worker_reservation, kind, updates):
    h = worker_reservation(kind)
    accepted_upgrade(h)
    h.source.update(updates)
    await worker.run(UID, continuation=True)
    assert h.choice['token'] == 'choice' and h.choice['remaining'] == 7 and h.choice['reserved'] == h.reserved
    assert h.choice['pending_upgrade']['remaining'] == 50 and not h.pages and h.provider.await_count == 0


@pytest.mark.parametrize('planned', [False, True])
def test_real_claim_checkpoint_release_history_never_refunds(reservation, monkeypatch, planned):
    h = reservation()
    hold = worker.cap_hold
    monkeypatch.setattr(hold, 'get_firestore_client', lambda: h.client)
    monkeypatch.setattr(
        hold, 'external_write_fence', lambda uid: store.external_write_fence(uid, firestore_client=h.client)
    )
    monkeypatch.setattr(hold, 'ensure_summary', lambda uid: {})
    monkeypatch.setattr(hold, 'forget_request_reads', lambda uid: None)
    ref = h.client.collection('users').document(UID).collection('stt_cap_holds').document('excluded')
    claimed = hold.claim(UID, ref, NOW)
    assert claimed is not None
    if planned:
        assert hold.checkpoint(UID, ref, claimed['lease_token'], {'piece_plan': {}})
    hold.release(UID, ref, claimed['lease_token'])
    released = deepcopy(h.source)
    assert released['lease_token'] == '' and released['lease_until'] == 0 and released['next_attempt_at'] == NOW
    assert ('piece_plan' in released) is planned
    assert (
        store.release_undispatched_reservation(UID, 'choice', 'owner', PERIOD, h.reserved, audio_manifest=released)
        is None
    )
    assert h.choice['remaining'] == 7 and h.choice['reserved'] == h.reserved
    assert h.source == released and not h.client.transactions[-1].updates
    assert not any('usage' in '/'.join(path) for path in h.client.rows)


@pytest.mark.parametrize(
    'engine, privacy, target',
    [
        pytest.param('python', 'conversation_deleted', None, id='python-item-privacy'),
        pytest.param('go', None, {}, id='go-missing-target'),
        pytest.param('go', None, {'deleted': True, 'sync_merged_into': 'survivor'}, id='go-merged-target'),
        pytest.param('python', 'account_deleted', None, id='python-owner-privacy'),
        pytest.param('go', 'account_deleted', None, id='go-owner-privacy'),
    ],
)
@pytest.mark.parametrize('remaining', [7.0, None])
async def test_pl1185_held_refusal_only_blocks_its_own_scope(
    worker_reservation, monkeypatch, tmp_path, engine, privacy, target, remaining
):
    recover = worker.cap_hold_recovery.recover_selected
    h = worker_reservation('audio', remaining)
    recovery = worker.cap_hold_recovery
    hold = worker.cap_hold
    monkeypatch.setattr(recovery, 'recover_selected', recover)
    h.source.update(metadata='encrypted-live', audio_path='synthetic-held.wav')
    get_document = StrictFirestoreDocument.get

    def get_with_reference(ref, *args, **kwargs):
        snapshot = get_document(ref, *args, **kwargs)
        snapshot.reference = ref
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get_with_reference)
    today = datetime.fromtimestamp(NOW, timezone.utc).strftime('%Y-%m-%d')
    h.choice.update(
        {
            'automatic': True,
            'cursor_audio': {'at': 20, 'id': 'excluded'},
            'release_day': today,
            'release_day_units': 5.0,
        }
    )
    monkeypatch.setattr(worker.time, 'time', lambda: NOW)
    monkeypatch.setattr(worker, 'release_enabled', lambda: True)
    monkeypatch.setattr(
        worker.backlog_release,
        'decide',
        lambda uid, job, units, **kw: worker.backlog_release.Decision(
            True,
            'granted',
            False,
            {'release_day': today, 'release_day_units': float(job.get('release_day_units') or 0) + units},
        ),
    )
    monkeypatch.setattr(recovery, '_new_dispatch_allowed', lambda uid, lane: True)
    monkeypatch.setattr(recovery, '_handoff_paced', AsyncMock(return_value=True))
    monkeypatch.setattr(recovery.cap_hold_reservations, 'reserve', Mock())
    erase = Mock()
    monkeypatch.setattr(recovery, '_erase', erase)
    monkeypatch.setattr(hold, 'get_firestore_client', lambda: h.client)
    h.client.rows[hold.summary_ref(UID).path] = {'version': 2, 'count': 2, 'seconds': 5.0}
    monkeypatch.setattr(
        hold, 'external_write_fence', lambda uid: store.external_write_fence(uid, firestore_client=h.client)
    )
    monkeypatch.setattr(hold, 'forget_request_reads', lambda uid: None)
    monkeypatch.setattr(hold, 'recovery_directory', lambda uid: TemporaryDirectory(dir=tmp_path))
    monkeypatch.setattr(hold, 'read_audio', Mock())
    monkeypatch.setattr(
        hold,
        'metadata',
        lambda uid, row: dict(origin='live', source='omi', timestamp=NOW, target_conversation_id=row['name']),
    )
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    simulator = SimStore(CustomerData())
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(intake, 'FirestoreStore', lambda namespace: simulator)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda backend: backend)
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake, 'requires_python_byok', lambda user: False)
    go_admit = AsyncMock(side_effect=AssertionError('refused hold reached Go admission'))
    monkeypatch.setattr(intake, 'admit_session_upload', go_admit)

    def authorize(backend, seed, *, snapshots):
        if privacy:
            raise BatchPrivacyBlocked(privacy)
        snapshots.update(user={'private_cloud_sync_enabled': True}, conversations={'excluded': target})
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    accept_upload = intake.accept_upload
    seen = []
    refused = []

    async def accept(**kwargs):
        name = kwargs['conversation_id']
        seen.append(name)
        if name == 'live':
            return JSONResponse(status_code=202, content={'status': 'queued'})
        response = await accept_upload(
            **kwargs, routing_pin=EnginePin(engine, 1), policy=BatchUnitPolicy(batch_enabled=True)
        )
        refused.append(attribute(response)[1:3])
        return response

    monkeypatch.setattr(intake, 'accept_upload', accept)
    finish_choice = store.finish
    interrupted_finish = Mock(side_effect=OSError('synthetic interruption before choice settlement'))
    monkeypatch.setattr(store, 'finish', interrupted_finish)
    await worker.run(UID, continuation=True)
    expected = ('sync_batch_privacy_blocked', privacy) if privacy else ('sync_batch_unavailable', 'go_missing_target')
    assert refused == [expected]
    assert h.source['state'] == 'held' and h.source['audio_path'] == 'synthetic-held.wav'
    assert h.source['lease_token'] == '' and h.source['lease_until'] == 0
    erase.assert_not_called()
    go_admit.assert_not_awaited()
    if privacy == 'account_deleted':
        assert seen == ['excluded'] and h.choice['reserved'] == h.reserved
        assert h.choice['remaining'] == remaining and h.choice['release_day_units'] == 5.0
        assert h.client.rows[source_path('audio', 'live')]['state'] == 'held'
        interrupted_finish.assert_not_called()
        return

    # Refund the refused 3-unit hold, then debit the two-unit sibling in the same turn.
    assert seen == ['excluded', 'live']
    sibling = h.client.rows[source_path('audio', 'live')]
    assert sibling['state'] == 'batch_admitted'
    assert sibling['batch_job_id'] == intake.JOB_PREFIX + cap_hold_admission.held_content_id(UID, 'live')[:32]
    assert h.choice['reserved'] == {}
    assert h.choice['remaining'] == (None if remaining is None else 8.0)
    assert h.choice['release_day_units'] == pytest.approx(4.0)
    # Resume the active choice after losing the finish call, with the decision and cursor already persisted.
    interrupted_finish.assert_called_once()
    assert h.choice['state'] == 'processing'
    monkeypatch.setattr(store, 'finish', finish_choice)
    pages_before_resume = len(h.pages)
    await worker.run(UID, continuation=True)
    assert h.pages[pages_before_resume:] == ['audio', 'text']
    assert h.choice['state'] == 'waiting_choice' and h.choice['reserved'] == {}
    assert seen == ['excluded', 'live']
    assert h.choice['remaining'] == (None if remaining is None else 8.0)
    assert h.choice['release_day_units'] == pytest.approx(4.0)


def test_skip_refund_leaves_prior_day_release_units_untouched():
    today = datetime.fromtimestamp(NOW, timezone.utc).strftime('%Y-%m-%d')
    updates = worker._skip_refund_updates(
        {'remaining': 10.0, 'automatic': True, 'release_day': '2026-10-18', 'release_day_units': 12.0},
        {'units': 3.0},
        now=NOW,
    )
    assert updates == {'reserved': {}, 'remaining': 13.0}
    same_day = worker._skip_refund_updates(
        {'remaining': 10.0, 'automatic': True, 'release_day': today, 'release_day_units': 12.0},
        {'units': 3.0},
        now=NOW,
    )
    assert same_day == {'reserved': {}, 'remaining': 13.0, 'release_day_units': 9.0}


async def test_reserved_release_continues_after_checkpoint_loss(worker_reservation, monkeypatch):
    recovery = worker.cap_hold_recovery
    recover = recovery.recover_selected
    h = worker_reservation()
    h.choice['cursor_audio'] = {'id': 'excluded', 'at': 20}
    h.source.update(
        state='retained',
        retain_audio=True,
        settled=True,
        cleanup_pending=False,
        retention_reason='retained_unknown',
        next_attempt_at=recovery.cap_hold.RETAINED_NEXT_ATTEMPT_AT,
    )
    monkeypatch.setenv('CAP_HOLD_SOURCE_RETENTION_ENABLED', 'false')

    async def resume(uid, snap):
        if snap.to_dict()['name'] == 'excluded':
            return await recover(uid, snap)
        return await h.provider(uid, snap)

    monkeypatch.setattr(recovery, 'recover_selected', resume)
    previous = h.choice['remaining']
    await worker.run(UID, continuation=True, max_items=1)
    assert not h.choice['reserved'] and h.choice['remaining'] == previous
    await worker.run(UID, continuation=True, max_items=1)
    assert h.provider.await_count == 1
