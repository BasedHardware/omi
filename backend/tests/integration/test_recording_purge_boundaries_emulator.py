"""Bounded manifests, exclusions and partial readback with loopback transactions."""

import json
from datetime import timedelta

import pytest
from google.api_core.exceptions import ServiceUnavailable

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
    assert control.state(w.client)['totals']['quarantined'] == 1 and calls == [1]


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
