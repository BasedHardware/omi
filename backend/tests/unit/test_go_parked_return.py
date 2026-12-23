"""A parked owner returns to Go with its receipts while the old Go epoch is still working."""

import asyncio
import json
from unittest.mock import MagicMock

from google.cloud import firestore
import pytest

from database import batch_engine_pin as fence
from database.batch_engine_pin import EnginePin
from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key
from database.batch_pipeline_store import FirestoreStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_go_intake_pause import OPEN, clock, serving  # noqa: F401  (pytest fixture)
from utils.batch_pipeline import go_session, go_session_intake
from utils.batch_pipeline.go_transport import AdmissionFailure

UID = 'parked-owner'
EPOCH = 4
PARKED = EnginePin('to_python', EPOCH)
OWNER = ('batch_pipeline_prod_owners', privacy_owner_key(UID))
USER = ('users', UID)
PRIVACY = (PRIVACY_COLLECTION, privacy_owner_key(UID))
PARKED_ROW = {'batch_engine': 'to_python', 'batch_engine_epoch': EPOCH, 'go_batch_external': True}
OLD_FORM = {'epoch': EPOCH, 'after': ''}
EARLY_FORM = {**OLD_FORM, 'early': True}


def receipt(number, cancelled=False):
    return {'content_id': f'{number:064x}', 'handle': f'bp_go_{number:064x}', 'cancelled': cancelled}


def ledger(number):
    return ('users', UID, 'sync_content_ledger', f'{number:064x}')


class Workerd:
    """The seal endpoint. ``drained`` is what the old form waits for; ``early=False`` is a build without the early form."""

    def __init__(self, receipts=(), *, drained=False, early=True):
        self.receipts, self.drained, self.early = list(receipts), drained, early
        self.requests = []

    def __call__(self, method, path, uid, payload):
        assert (method, path, uid) == ('POST', '/internal/batch/session-seal', UID)
        request = json.loads(payload)
        self.requests.append(request)
        if 'early' in request and not self.early:
            raise go_session.GoAdmissionRefused('unknown field', reason=AdmissionFailure.INVALID)
        ready = self.drained or request.get('early') is True
        page = [row for row in self.receipts if row['content_id'] > request['after']][:100]
        return {'version': 1, 'epoch': request['epoch'], 'drained': ready, 'receipts': page if ready else []}


@pytest.fixture
def plane(monkeypatch, clock):  # noqa: F811  (pytest fixture)
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', 'protected')
    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'x' * 32)
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'fixture')
    monkeypatch.setattr(fence, 'legacy_sync_mode', lambda uid: 'dark')
    monkeypatch.setattr(fence, 'account_authority_writer_enabled', lambda: True)
    serving(monkeypatch, clock, percent=100.0, intake=OPEN)
    db = StrictFirestore(
        {
            USER: {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True},
            OWNER: dict(PARKED_ROW),
            PRIVACY: {'go_batch_custody': True},
        }
    )
    return FirestoreStore('batch_pipeline_prod', firestore_client=db), db.rows


def retry(store):
    return asyncio.run(go_session_intake.resume_external_handback(UID, store, PARKED))


def owner_row(rows):
    # The fake keeps a deleted field as its sentinel. The emulator tests prove the stored document.
    return {key: value for key, value in rows[OWNER].items() if value is not firestore.DELETE_FIELD}


def outcomes():
    return {name: go_session_intake.GO_HANDBACK.labels(name)._value.get() for name in ('complete', 'returned_to_go')}


def test_undrained_owner_returns_to_go_with_every_receipt(plane, monkeypatch):
    store, rows = plane
    workerd = Workerd([receipt(n, cancelled=n == 2) for n in range(1, 102)])
    monkeypatch.setattr(go_session, '_call', workerd)
    before = outcomes()
    with pytest.raises(go_session_intake.GoReceiptPagePending):
        retry(store)
    assert fence.read_pin(rows[OWNER]) == PARKED
    assert retry(store) == EnginePin('to_go', EPOCH + 1)
    assert workerd.requests == [{**EARLY_FORM, 'after': after and f'{after:064x}'} for after in ('', 100, 101)]
    moved = owner_row(rows)
    assert fence.read_pin(moved) == EnginePin('to_go', EPOCH + 1)
    assert moved['go_batch_external'] is True and 'go_batch_handback_cursor' not in moved
    for number in range(1, 102):
        row = rows[ledger(number)]
        assert (row['engine'], row['engine_epoch'], row['job_id']) == ('go', EPOCH, f'bp_go_{number:064x}')
        assert row['status'] == ('owner_cancelled' if number == 2 else 'go_session_receipt')
    assert outcomes() == {**before, 'returned_to_go': before['returned_to_go'] + 1}
    # A retry that still holds the parked pin asks workerd for nothing.
    assert retry(store) == EnginePin('to_go', EPOCH + 1)
    assert len(workerd.requests) == 3


def test_paused_intake_keeps_the_drained_handback(plane, monkeypatch, clock):  # noqa: F811
    store, rows = plane
    serving(monkeypatch, clock, percent=100.0, intake={**OPEN, 'open': False})
    workerd = Workerd([receipt(1)])
    monkeypatch.setattr(go_session, '_call', workerd)
    with pytest.raises(go_session.GoEpochDraining):
        retry(store)
    assert workerd.requests == [OLD_FORM] and rows[OWNER] == PARKED_ROW and ledger(1) not in rows
    workerd.drained = True
    assert retry(store) == EnginePin('python', EPOCH + 1)
    assert owner_row(rows) == {'batch_engine': 'python', 'batch_engine_epoch': EPOCH + 1}


@pytest.mark.parametrize('drained', [False, True])
def test_a_workerd_without_the_early_form_is_asked_the_old_way(plane, monkeypatch, drained):
    store, rows = plane
    workerd = Workerd([receipt(1)], drained=drained, early=False)
    monkeypatch.setattr(go_session, '_call', workerd)
    if drained:
        assert retry(store) == EnginePin('to_go', EPOCH + 1)
        assert rows[ledger(1)]['job_id'] == receipt(1)['handle']
    else:
        with pytest.raises(go_session.GoEpochDraining):
            retry(store)
        assert rows[OWNER] == PARKED_ROW and ledger(1) not in rows
    assert workerd.requests[:2] == [EARLY_FORM, OLD_FORM]


@pytest.mark.parametrize('reason', [AdmissionFailure.UNAUTHORIZED, AdmissionFailure.FORBIDDEN])
def test_only_an_unknown_field_falls_back(monkeypatch, reason):
    call = MagicMock(side_effect=go_session.GoAdmissionRefused('refused', reason=reason))
    monkeypatch.setattr(go_session, '_call', call)
    with pytest.raises(go_session.GoAdmissionRefused):
        go_session.sealed_receipts(UID, EPOCH, '', early=True)
    call.assert_called_once()


@pytest.mark.parametrize(
    'path,change',
    [
        (USER, {'byok': {'active': True}}),
        (USER, {'data_protection_level': 'e2ee'}),
        (USER, {'migration_status': 'running'}),
        (PRIVACY, {'purging': True}),
        (PRIVACY, {'blocked': True}),
        (('account_deletions', UID), {'wipe_status': 'pending'}),
        (('account_deletions', UID), {'wipe_status': 'completed'}),
        (
            ('batch_pipeline_prod_coalesce_quota', 'global'),
            {'owners': {privacy_owner_key(UID): 1}},
        ),
    ],
)
@pytest.mark.parametrize('sync', [True, False])
def test_other_refusals_keep_the_drained_handback(plane, monkeypatch, path, change, sync):
    store, rows = plane
    if not sync and path == USER and 'byok' in change or not sync and 'owners' in change:
        pytest.skip('cloud sync off releases these to Python')
    rows[USER] = {**rows[USER], 'private_cloud_sync_enabled': sync}
    rows[path] = {**rows.get(path, {}), **change}
    before = {key: dict(value) for key, value in rows.items()}
    workerd = Workerd([receipt(1)])
    monkeypatch.setattr(go_session, '_call', workerd)
    with pytest.raises(go_session.GoEpochDraining):
        retry(store)
    assert workerd.requests == [OLD_FORM]
    assert rows == before


def test_an_owner_outside_the_percent_keeps_the_drained_handback(plane, monkeypatch, clock):  # noqa: F811
    """An operator may hand an owner back while intake is open, once the percent excludes the owner."""
    store, rows = plane
    serving(monkeypatch, clock, percent=0.0, intake=OPEN)
    workerd = Workerd(drained=True)
    monkeypatch.setattr(go_session, '_call', workerd)
    assert retry(store) == EnginePin('python', EPOCH + 1)
    assert workerd.requests == [OLD_FORM]


def test_cloud_sync_off_is_released_to_python_with_receipts(plane, monkeypatch):
    store, rows = plane
    rows[USER]['private_cloud_sync_enabled'] = False
    monkeypatch.setattr(go_session, '_call', Workerd([receipt(1), receipt(2, cancelled=True)]))
    before = outcomes()
    assert retry(store) == EnginePin('python', EPOCH + 1)
    assert owner_row(rows) == {'batch_engine': 'python', 'batch_engine_epoch': EPOCH + 1}
    assert [rows[ledger(n)]['status'] for n in (1, 2)] == ['go_session_receipt', 'owner_cancelled']
    assert outcomes() == {**before, 'complete': before['complete'] + 1}


@pytest.mark.parametrize(
    'change,expected',
    [
        ({'private_cloud_sync_enabled': False}, 'python'),
        ({'byok': {'active': True}}, None),
        ({'data_protection_level': 'e2ee'}, None),
    ],
)
def test_the_move_rereads_the_account(plane, monkeypatch, change, expected):
    store, rows = plane

    def changed_during_the_call(*args):
        rows[USER].update(change)
        return Workerd()(*args)

    monkeypatch.setattr(go_session, '_call', changed_during_the_call)
    if expected:
        assert retry(store) == EnginePin(expected, EPOCH + 1)
    else:
        with pytest.raises(go_session.GoAdmissionUnavailable):
            retry(store)
        assert rows[OWNER] == PARKED_ROW


def test_a_crash_resumes_at_the_saved_page(plane, monkeypatch):
    store, rows = plane
    workerd = Workerd([receipt(n) for n in range(1, 151)])
    monkeypatch.setattr(go_session, '_call', workerd)
    # Between pages.
    assert fence.settle_parked_go_owner(store, UID, EPOCH) == PARKED
    assert rows[OWNER]['go_batch_handback_cursor'] == f'{100:064x}' and ledger(101) not in rows
    assert fence.settle_parked_go_owner(store, UID, EPOCH) == PARKED
    # After the last page, before the pin moves.
    with monkeypatch.context() as crash:
        crash.setattr(fence, '_settle_early', MagicMock(side_effect=ConnectionError))
        with pytest.raises(ConnectionError):
            fence.settle_parked_go_owner(store, UID, EPOCH)
    assert fence.read_pin(rows[OWNER]) == PARKED
    first = dict(rows[ledger(1)])
    assert fence.settle_parked_go_owner(store, UID, EPOCH) == EnginePin('to_go', EPOCH + 1)
    assert rows[ledger(1)] == first
    assert [r['after'] for r in workerd.requests] == ['', *(f'{n:064x}' for n in (100, 150, 150))]


def test_a_pause_or_an_older_workerd_between_pages_keeps_the_owner_parked(plane, monkeypatch, clock):  # noqa: F811
    store, rows = plane
    workerd = Workerd([receipt(n) for n in range(1, 151)])
    monkeypatch.setattr(go_session, '_call', workerd)
    assert fence.settle_parked_go_owner(store, UID, EPOCH) == PARKED
    halfway = dict(rows[OWNER])
    workerd.early = False
    with pytest.raises(go_session.GoEpochDraining):
        retry(store)
    workerd.early = True
    serving(monkeypatch, clock, percent=100.0, intake={**OPEN, 'open': False})
    with pytest.raises(go_session.GoEpochDraining):
        retry(store)
    assert rows[OWNER] == halfway and ledger(101) not in rows
    serving(monkeypatch, clock, percent=100.0, intake=OPEN)
    assert retry(store) == EnginePin('to_go', EPOCH + 1)
    assert all(rows[ledger(n)]['job_id'] == receipt(n)['handle'] for n in range(1, 151))


@pytest.mark.parametrize('page', [1, 2])
def test_a_pause_during_one_retry_leaves_the_owner_parked(plane, monkeypatch, clock, page):  # noqa: F811
    """The move checks the pause again in its transaction, so a pause during either call stops it."""
    store, rows = plane
    workerd = Workerd([receipt(1)])

    def paused_during_the_call(*args):
        reply = workerd(*args)
        if len(workerd.requests) == page:
            serving(monkeypatch, clock, percent=100.0, intake={**OPEN, 'open': False})
        return reply

    monkeypatch.setattr(go_session, '_call', paused_during_the_call)
    with pytest.raises(go_session_intake.GoAdmissionUnavailable):
        retry(store)
    assert fence.read_pin(rows[OWNER]) == PARKED
    assert rows[ledger(1)]['job_id'] == receipt(1)['handle']


@pytest.mark.parametrize('settled', [EnginePin('to_go', EPOCH + 1), EnginePin('python', EPOCH + 1)])
@pytest.mark.parametrize('page', [[], [receipt(1)]], ids=['empty', 'page'])
def test_a_slower_retry_accepts_the_winners_move(plane, monkeypatch, settled, page):
    store, rows = plane

    def other_retry_wins(*args):
        reply = Workerd(page)(*args)
        rows[OWNER] = {'batch_engine': settled.engine, 'batch_engine_epoch': settled.epoch}
        return reply

    monkeypatch.setattr(go_session, '_call', other_retry_wins)
    conflicts = go_session_intake.batch_rollout.custody_conflict._value.get()
    assert retry(store) == settled
    assert fence.read_pin(rows[OWNER]) == settled and ledger(1) not in rows
    assert go_session_intake.batch_rollout.custody_conflict._value.get() == conflicts


def test_a_retry_that_go_no_longer_takes_accepts_an_earlier_move(plane, monkeypatch):
    store, rows = plane
    rows[OWNER].update(batch_engine='to_go', batch_engine_epoch=EPOCH + 1)
    rows[USER]['byok'] = {'active': True}
    monkeypatch.setattr(go_session, '_call', MagicMock(side_effect=AssertionError('nothing to ask')))
    assert retry(store) == EnginePin('to_go', EPOCH + 1)


def test_a_file_retried_and_then_deleted_is_reported_as_cancelled(plane, monkeypatch):
    store, rows = plane
    handle = receipt(1)['handle']
    rows[ledger(1)] = {'engine': 'go', 'engine_epoch': EPOCH - 2, 'status': 'go_session_receipt', 'job_id': handle}
    monkeypatch.setattr(go_session, '_call', Workerd([receipt(1, cancelled=True)]))
    assert retry(store) == EnginePin('to_go', EPOCH + 1)
    assert (rows[ledger(1)]['status'], rows[ledger(1)]['job_id']) == ('owner_cancelled', handle)


def test_a_different_epoch_is_still_a_conflict(plane, monkeypatch):
    store, rows = plane
    rows[OWNER]['batch_engine_epoch'] = EPOCH + 2
    workerd = Workerd()
    monkeypatch.setattr(go_session, '_call', workerd)
    with pytest.raises(go_session.GoAdmissionUnavailable, match='custody conflict'):
        retry(store)
    assert not workerd.requests


def test_the_upload_that_moves_the_owner_continues_in_go(plane, monkeypatch):
    store, _ = plane
    monkeypatch.setattr(go_session, '_call', Workerd([receipt(1)]))
    assert asyncio.run(go_session_intake.admission_pin(UID, store)) == EnginePin('to_go', EPOCH + 1)


@pytest.mark.parametrize(
    'earlier,replaced',
    [
        ({'engine': 'go', 'engine_epoch': EPOCH - 2, 'status': 'go_session_receipt'}, True),
        ({'engine': 'go', 'engine_epoch': EPOCH, 'status': 'go_session_receipt'}, False),
        ({'engine': 'go', 'engine_epoch': EPOCH - 2, 'status': 'owner_cancelled'}, False),
        ({'engine': 'go', 'engine_epoch': EPOCH - 2, 'status': 'go_session_receipt', 'kind': 'native_record'}, False),
        ({'dispatch_protocol': 'batch_v1', 'status': 'completed'}, False),
    ],
)
def test_a_file_retried_in_a_later_epoch_keeps_its_latest_receipt(plane, monkeypatch, earlier, replaced):
    """A failed file is taken again at a later epoch. Another decode can give it another handle, which must
    not refuse every upload of the owner at the next handback."""
    store, rows = plane
    rows[ledger(1)] = {**earlier, 'job_id': f'bp_go_{99:064x}'}
    monkeypatch.setattr(go_session, '_call', Workerd([receipt(1)]))
    if not replaced:
        with pytest.raises(go_session_intake.GoAdmissionUnavailable, match='custody conflict'):
            retry(store)
        return
    assert retry(store) == EnginePin('to_go', EPOCH + 1)
    assert (rows[ledger(1)]['engine_epoch'], rows[ledger(1)]['job_id']) == (EPOCH, receipt(1)['handle'])
