"""Bounded manifests, exclusions and partial readback with loopback transactions."""

import json
from collections import Counter
from datetime import timedelta
from threading import Event

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.cloud.firestore_v1.services.firestore.client import FirestoreClient

from database import legal_holds, recording_purge_control as control
from database.recording_purge_proof import Refused
from tests.integration import test_recording_purge_control_emulator as fixtures
from utils.conversations.v3 import purge_plan, purge_reconcile
from utils.other.local_storage import LocalBlob, LocalBucket

pytestmark = pytest.mark.integration
plane, bucket, release = fixtures.plane, fixtures.bucket, fixtures.release
arm, run = fixtures.arm, fixtures.run


def refused(w, reason):
    with pytest.raises(Refused) as result:
        purge_plan.plan(w.client, **w.options)
    counts = result.value.counts or {}
    assert counts['excluded_' + reason] == 1 and w.audio.exists()
    return counts


@pytest.mark.parametrize('size', [64, 128])
def test_bounded_lists_independent_of_manifest_size(release, monkeypatch, size):
    w = release
    monkeypatch.setenv('BUCKET_AUDIO_DERIVED', 'derived')
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'regional')
    for i in range(size - 1):
        w.bucket.blob(f'chunks/{w.uid}/root/{i}').upload_from_string(b'chunk')
    arm(w)
    original = LocalBucket.list_blobs
    prefixes = []

    def listing(bucket, **kw):
        prefixes.append((bucket.name, kw['prefix']))
        return original(bucket, **kw)

    monkeypatch.setattr(LocalBucket, 'list_blobs', listing)
    assert run(w) == 0
    row = control.state(w.client)
    assert row['reason'] == 'complete' and row['totals']['generations'] == size
    assert len(set(prefixes)) == 19 and len(prefixes) <= 19 * 5
    assert w.other.exists()


def test_refuse_oversize_and_daily_attempts(release):
    w = release
    assert control.MAX_DAILY == 100
    w.options.update(mode='daily', daily=101)
    with pytest.raises(Refused):
        arm(w)
    w.options.update(daily=100)
    for i in range(128):
        w.bucket.blob(f'chunks/{w.uid}/root/{i}').upload_from_string(b'chunk')
    refused(w, 'coverage')


def test_expiry_before_full_lease_does_not_spend_attempt(release, monkeypatch):
    w = release
    row = arm(w)
    at = row['expires'] - control.LEASE - timedelta(seconds=1)
    monkeypatch.setattr(control, 'now', lambda: at)
    assert run(w) == 0
    current = control.state(w.client)
    assert not current['pilot'] and not current['lease'] and w.audio.exists()
    assert not w.root.get().to_dict().get('deleted')


@pytest.mark.parametrize('change', ['hold', 'listing', 'intake', 'history'])
def test_reservation_rechecks_proof_between_ticks(release, monkeypatch, change):
    w = release
    row = arm(w)
    assert fixtures.runner.prove_batch(w.client, row, Event())
    later = control.now() + timedelta(minutes=30)
    monkeypatch.setattr(control, 'now', lambda: later)
    if change == 'hold':
        ref = w.client.document(f'legal_holds/{w.uid}')
        ref.set(dict(schema_version='legal_hold.v1', active=True, issuer='admin'))
    elif change == 'listing':
        ref = fixtures.row_for(w, 'live')
        ref.set({'v3_recording_ids': ['root']})
    elif change == 'intake':
        ref = w.client.document('batch_pipeline_prod_intakes/queued')
        ref.set({'conversation_id': 'root', 'state': 'queued'})
    else:
        ref = w.card
        ref.update({'created_at': later - timedelta(days=2)})

    with pytest.raises(RuntimeError, match='controlled recording purge stopped'):
        run(w)
    stopped = control.state(w.client)
    assert stopped['stopped'] and not stopped['lease'] and not stopped['pilot']
    assert control.receipt(w.client, row['slots'][0]).get().get('attempts') == 0
    assert w.audio.exists() and not w.root.get().to_dict().get('deleted')
    assert purge_reconcile.reconcile(w.client)['abandoned'] == 1

    if change != 'history':
        ref.delete()
    plan = purge_plan.plan(w.client, **w.options)
    control.arm(w.client, plan, control.approval_digest(plan))
    fresh = control.state(w.client)
    assert not fresh['stopped'] and fresh['epoch'] > stopped['epoch']


@pytest.mark.parametrize('lost', [True, False])
def test_partial_or_definite_error_releases_owner_and_preserves_debt(release, monkeypatch, lost):
    w = release
    before = w.root.get().to_dict()
    second = w.bucket.blob(f'chunks/{w.uid}/root/second')
    second.upload_from_string(b'other')
    row = arm(w)
    original = LocalBlob.delete
    calls = []

    def fail(blob, **kw):
        calls.append(1)
        if lost:
            original(blob, **kw)
            raise TimeoutError
        raise ServiceUnavailable('answered')

    monkeypatch.setattr(LocalBlob, 'delete', fail)
    with pytest.raises(RuntimeError):
        run(w)
    assert control.state(w.client)['stopped']
    at = control.now() + timedelta(minutes=3)
    monkeypatch.setattr(control, 'now', lambda: at)
    if lost:
        assert purge_reconcile.settle(w.client)['quarantined'] == 1
    with legal_holds.destructive_operation_gate(w.uid, kind='account_deletion', firestore_client=w.client):
        pass
    if not lost:
        assert purge_reconcile.settle(w.client)['quarantined'] == 1
    result = purge_reconcile.reconcile(w.client)
    assert result['quarantined'] == result['incomplete'] == 1 and result['settled'] == 0
    final = control.state(w.client)
    assert not final['lease'] and final['reconciled'] == row['approval'] and final['stopped']
    assert final['quarantined'] == 1 and w.root.get().get('v3_audio_purge_pending')
    assert w.audio.exists() + second.exists() == 2 - int(lost) and calls == [1]

    assert_other_owner_can_arm(w, before)
    assert control.state(w.client)['totals']['quarantined'] == 1 and calls == [1]


def assert_other_owner_can_arm(w, before):
    # A new epoch can admit another owner without resuming the quarantined claim.
    other = w.client.collection('users').document(w.uid + 'next')
    other.set({'id': other.id})
    other.collection('conversations').document('root').set(before)
    other.collection('deleted_conversations').document('card').set(w.card.get().to_dict())
    w.bucket.blob(f'chunks/{other.id}/root/clip').upload_from_string(b'new')
    w.options.update(half_hour=2)
    plan = purge_plan.plan(w.client, **w.options)
    assert plan['entries'][0]['uid'] == other.id
    control.arm(w.client, plan, control.approval_digest(plan))


@pytest.mark.parametrize(
    'source,field',
    [
        ('conversations', 'sync_merged_into'),
        ('deleted_conversations', 'sync_merged_into'),
        ('deleted_conversations', 'erased_with'),
    ],
)
@pytest.mark.parametrize('target', ['card', 'root'])
def test_incoming_excluded_redirect(release, source, field, target):
    w = release
    excluded = fixtures.row_for(w, 'excluded')
    w.options['filename'].write_text(json.dumps([excluded.path]))
    w.client.document(f'users/{w.uid}/{source}/excluded').set({field: target})
    counts = refused(w, 'private')
    assert counts['private_matched'] == 1 and not counts['private_unmatched']


def test_incoming_chain_and_cycle(release):
    w = release
    x = fixtures.row_for(w, 'excluded')
    x.set({'sync_merged_into': 'mid'})
    w.options['filename'].write_text(json.dumps([x.path]))
    w.client.document(f'users/{w.uid}/deleted_conversations/mid').set(
        {'sync_merged_into': 'excluded', 'erased_with': 'card'}
    )
    assert refused(w, 'private')['private_matched'] == 1


@pytest.mark.parametrize('field', ['deleted_spans', 'claims'])
def test_malformed_interval_counted(release, field):
    release.root.update({field: ['bad']})
    refused(release, 'interval')


def test_intake_limit_separate_from_nonterminal(release):
    for i in range(6):
        release.client.document(f'batch_pipeline_prod_intakes/{i}').set(
            {'state': 'completed', 'conversation_id': 'root'}
        )
    refused(release, 'intake_limit')


@pytest.mark.parametrize('when', ['before', 'mid'])
def test_readable_unrelated_upload_does_not_expand_or_wedge(release, monkeypatch, when):
    w = release
    w.bucket.blob(f'chunks/{w.uid}/root/second').upload_from_string(b'second')
    arm(w)
    blob = w.bucket.blob(f'raw-sync/{w.uid}/new')

    def upload():
        blob.metadata = {'conversation_id': 'multiple', 'conversation_ids': json.dumps(['one', 'two'])}
        blob.upload_from_string(b'kept')

    original = LocalBlob.delete

    def change(self, **kw):
        original(self, **kw)
        if not blob.exists():
            upload()

    if when == 'before':
        upload()
    else:
        monkeypatch.setattr(LocalBlob, 'delete', change)
    assert run(w) == 0 and blob.exists()
    assert purge_reconcile.reconcile(w.client)['settled'] == 1


@pytest.mark.parametrize(
    'meta',
    [
        {},
        {'conversation_id': 'multiple', 'conversation_ids': 'bad'},
        {'conversation_id': 'multiple', 'conversation_ids': '["one","card"]'},
        {'conversation_id': 'other', 'final_conversation_ids_uncertain': 'true'},
    ],
)
def test_ambiguous_or_intersecting_upload_blocks(release, meta):
    w = release
    b = w.bucket.blob(f'raw-mobile-batch/{w.uid}/file')
    b.metadata = meta
    b.upload_from_string(b'held')
    refused(w, 'shared')


@pytest.mark.parametrize('failure', ['stop', 'lost', 'fence'])
def test_interrupted_claim_without_gate_quarantines_and_rearms(release, monkeypatch, failure):
    w = release
    original = fixtures.runner.store.claim_audio_purge
    before = w.root.get().to_dict()
    row = arm(w)

    def fail(*args, **kwargs):
        result = original(*args, **kwargs)
        if failure == 'stop':
            control.stop(w.client)
        elif failure == 'lost':
            raise TimeoutError
        else:

            def fail_progress(*args, **kwargs):
                raise TimeoutError

            monkeypatch.setattr(control, 'progress', fail_progress)
        return result

    monkeypatch.setattr(fixtures.runner.store, 'claim_audio_purge', fail)
    with pytest.raises(RuntimeError):
        run(w)
    ref = control.receipt(w.client, row['slots'][0])
    assert not ref.get().to_dict().get('gate')
    assert w.root.get().get('deleted') and w.audio.exists()
    with pytest.raises(Refused):
        purge_reconcile.settle(w.client)
    at = control.now() + timedelta(minutes=3)
    monkeypatch.setattr(control, 'now', lambda: at)
    assert purge_reconcile.settle(w.client)['remaining'] == 1
    assert purge_reconcile.reconcile(w.client)['quarantined'] == 1
    assert ref.get().get('removed') == 0 and w.root.get().get('v3_audio_purge_pending')
    assert_other_owner_can_arm(w, before)
    assert w.audio.exists()


def test_only_gate_hold_and_control_reads_between_deletes(release, monkeypatch):
    w = release
    w.bucket.blob(f'chunks/{w.uid}/root/b').upload_from_string(b'second')
    arm(w)
    calls = Counter()
    samples = []
    original = LocalBlob.delete
    for method in ('begin_transaction', 'batch_get_documents', 'commit', 'run_query'):
        rpc = getattr(FirestoreClient, method)

        def count(*args, rpc=rpc, method=method, **kwargs):
            calls[method] += 1
            return rpc(*args, **kwargs)

        monkeypatch.setattr(FirestoreClient, method, count)

    def capture(blob, **kw):
        samples.append(calls.copy())
        original(blob, **kw)

    monkeypatch.setattr(LocalBlob, 'delete', capture)
    assert run(w) == 0
    first, second = samples
    assert second - first == Counter(begin_transaction=1, batch_get_documents=3, commit=2)


def test_stale_ack_cannot_clear_a_changed_gate(release, monkeypatch):
    w = release
    arm(w)
    gate = w.client.document(f'{legal_holds.LEGAL_HOLD_DELETION_GATES_COLLECTION}/{w.uid}')
    original = LocalBlob.delete

    def change(blob, **kw):
        original(blob, **kw)
        gate.update({'remote_recovery_claim': 'changed'})

    monkeypatch.setattr(LocalBlob, 'delete', change)
    with pytest.raises(RuntimeError):
        run(w)
    row = control.state(w.client)
    assert row['stopped'] and row['lease'] and not row['totals'].get('generations')
    assert gate.get().get('remote_inflight') and not w.audio.exists()
    assert control.receipt(w.client, row['slots'][0]).get().get('removed') == 0


def test_client_timeout_and_stale_gate_do_not_prove_remote_completion(release, monkeypatch):
    w = release
    arm(w)
    original = LocalBlob.delete
    attempts = []

    def unanswered(blob, **kw):
        attempts.append((blob, kw))
        raise TimeoutError

    monkeypatch.setattr(LocalBlob, 'delete', unanswered)
    with pytest.raises(RuntimeError):
        run(w)
    later = control.now() + timedelta(days=30)
    monkeypatch.setattr(control, 'now', lambda: later)
    assert purge_reconcile.settle(w.client)['unresolved']
    with pytest.raises(legal_holds.DestructiveOperationInProgress):
        legal_holds.acquire_destructive_operation(
            w.uid, kind='account_deletion', token='next', firestore_client=w.client, now=later
        )
    # Simulate completion of the original request after the client timed out.
    ((blob, conditions),) = attempts
    original(blob, **conditions)
    assert purge_reconcile.settle(w.client)['settled'] == 1
    assert len(attempts) == 1
    with legal_holds.destructive_operation_gate(w.uid, kind='account_deletion', firestore_client=w.client):
        pass
