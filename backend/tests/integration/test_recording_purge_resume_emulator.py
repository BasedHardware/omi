"""Loopback evidence for controlled recording release and operator recovery."""

import json
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import PreconditionFailed

from database import batch_go_privacy, go_conversation_purge as go, legal_holds as holds
from database import recording_purge_control as control
from database.recording_purge_proof import Refused
from tests.integration import test_recording_purge_control_emulator as fixtures
from utils.conversations.v3 import purge_plan, purge_reconcile
from utils.other.local_storage import LocalBlob, LocalBucket

pytestmark = pytest.mark.integration
plane, bucket, release = fixtures.plane, fixtures.bucket, fixtures.release
arm, run = fixtures.arm, fixtures.run


def test_excluded_card_protects_recording(release):
    w = release
    w.options['filename'].write_text(json.dumps([fixtures.row_for(w, 'card').path, fixtures.row_for(w, 'typo').path]))
    with pytest.raises(Refused) as result:
        purge_plan.plan(w.client, **w.options)
    counts = getattr(result.value, 'counts', {})
    assert counts['private_matched'] == counts['private_unmatched'] == 1
    assert w.audio.exists() and not w.client.document(control.CONTROL).get().exists


@pytest.mark.parametrize('closed', [True, False])
def test_go_close_is_fenced_and_notice_follows_erasure(release, monkeypatch, closed):
    w = release
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://worker.invalid')
    notice = go.notice(w.client, w.uid, 'root')[0]
    calls = []

    def close(uid, rid):
        assert control.state(w.client)['lease'] and w.audio.exists() and not notice.get().exists
        calls.append((uid, rid))
        return closed

    monkeypatch.setattr(batch_go_privacy, 'close_conversation', close)
    arm(w)
    assert not calls
    assert run(w) == 0 and calls == [(w.uid, 'root')]
    row = control.state(w.client)
    assert not row['lease'] and row['stopped'] == closed
    assert notice.get().exists == closed and w.audio.exists() != closed
    if closed:
        assert purge_reconcile.reconcile(w.client)['settled'] == 1
    else:
        assert not w.root.get().to_dict().get('deleted') and not row['window']


@pytest.mark.parametrize('field', [go.GO_SESSION_BINDING, 'sync_merged_from'])
def test_go_fanout_refused(release, monkeypatch, field):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://worker.invalid')
    release.root.update({field: ['source']})
    with pytest.raises(Refused):
        arm(release)


def test_finished_intake_playback_and_revision(release):
    w = release
    w.root.update({'audio_files': [{'id': 'clip'}], 'record_upload_revision': 1})
    ref = w.client.document('batch_pipeline_prod_intakes/job')
    ref.set({'state': 'processing', 'conversation_id': 'root'})
    with pytest.raises(Refused):
        arm(w)
    ref.update({'state': 'completed'})
    arm(w)
    fixtures.store_chunk(w, w.bucket, 'today')
    assert run(w) == 0 and not w.audio.exists()
    fixtures.store_chunk(w, w.bucket, 'tomorrow')
    assert purge_reconcile.reconcile(w.client)['settled'] == 1 and w.other.exists()


def test_unrelated_backlog_does_not_change_approval(release):
    w = release
    first = purge_plan.plan(w.client, **w.options)
    fixtures.row_for(w, 'more').set(dict(v3_audio_purge_pending=True, finished_at=control.now() + timedelta(minutes=1)))
    second = purge_plan.plan(w.client, **w.options)
    assert first['counts'] != second['counts']
    control.arm(w.client, second, control.approval_digest(first))
    control.stop(w.client)
    w.audio.upload_from_string(b'changed')
    assert purge_reconcile.reconcile(w.client)['abandoned'] == 1
    assert control.state(w.client)['reconciled'] == control.approval_digest(first)


def test_missing_receipt_requires_matching_completed_wipe(release):
    w = release
    row = arm(w)
    run(w)
    control.receipt(w.client, row['slots'][0]).delete()
    w.client.document(f'users/{w.uid}').delete()
    marker = w.client.document(f'account_deletions/{w.uid}')
    marker.set({'wipe_status': 'running'})
    with pytest.raises(Refused):
        purge_reconcile.reconcile(w.client, wiped_owners=[w.uid])
    marker.update({'wipe_status': 'completed'})
    assert purge_reconcile.reconcile(w.client, wiped_owners=[w.uid])['wiped'] == 1


def test_rejected_delete_releases_owner_gate(release, monkeypatch):
    w = release
    arm(w)

    def refuse(*args, **kwargs):
        raise PreconditionFailed('changed')

    monkeypatch.setattr(LocalBlob, 'delete', refuse)
    with pytest.raises(RuntimeError):
        run(w)
    assert control.state(w.client)['stopped'] and w.audio.exists()
    for kind in ('account_deletion', holds.AUDIO_GATE_KIND):
        with holds.destructive_operation_gate(w.uid, kind=kind, firestore_client=w.client):
            pass


@pytest.mark.parametrize('gone', [True, False])
def test_settle_lost_reply_never_resends(release, monkeypatch, gone):
    w = release
    arm(w)
    delete = LocalBlob.delete
    calls = []

    def lost(blob, **kw):
        calls.append(1)
        if gone:
            delete(blob, **kw)
        raise TimeoutError

    monkeypatch.setattr(LocalBlob, 'delete', lost)
    with pytest.raises(RuntimeError):
        run(w)
    later = control.now() + timedelta(minutes=5)
    monkeypatch.setattr(control, 'now', lambda: later)
    result = purge_reconcile.settle(w.client)
    assert bool(result['quarantined']) != gone and calls == [1]
    assert bool(control.state(w.client)['lease']) != gone
    assert control.state(w.client)['stopped'] and w.other.exists()


def test_large_manifest_uses_recording_prefix(release):
    w = release
    for i in range(40):
        w.bucket.blob(f'chunks/{w.uid}/root/{i}').upload_from_string(b'a')
    batch = purge_plan.plan(w.client, **w.options)
    assert len(batch['entries'][0]['manifest']['objects']) == 41


def test_full_pilot_proves_before_admission_across_ticks(release, monkeypatch):
    w = release
    for i in range(1, control.PILOT):
        user = w.client.collection('users').document(f'{w.uid}x{i}')
        user.set({'id': user.id})
        user.collection('conversations').document('root').set(w.root.get().to_dict())
        user.collection('deleted_conversations').document('card').set(w.card.get().to_dict())
        fixtures.store_chunk(SimpleNamespace(uid=user.id), w.bucket, 'root')
    w.options.update(limit=50, scan_budget=100, proof_budget=100, daily=50, half_hour=50)
    monkeypatch.setenv('BUCKET_AUDIO_DERIVED', 'derived')
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'regional')
    start = arm(w)
    real = control.now
    offset = timedelta(minutes=1)
    monkeypatch.setattr(control, 'now', lambda: real() + offset)
    original = LocalBucket.list_blobs

    def slow(*a, **kw):
        time.sleep(0.025)
        return original(*a, **kw)

    monkeypatch.setattr(LocalBucket, 'list_blobs', slow)
    row = start
    for _ in range(2):
        assert run(w) == 0
        row = control.state(w.client)
        assert not row['lease'] and row['approval'] == start['approval']
        assert control.now() < start['expires']
        if row['stopped']:
            break
        offset += timedelta(minutes=30)
    assert row['reason'] == 'complete' and row['pilot'] == row['totals']['settled'] == 50


def test_unarmed_control_only_one_point_read(release, monkeypatch):
    w = release
    monkeypatch.delenv('CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME')
    calls = []
    read = control.state

    def count(*a, **kw):
        calls.append(1)
        return read(*a, **kw)

    monkeypatch.setattr(control, 'state', count)
    assert run(w) == 0 and calls == [1]
    assert not w.client.document(control.CONTROL).get().exists and w.audio.exists()
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME', 'false')
    assert run(w) == 0 and calls == [1]


def test_refused_cli_totals_only(release, monkeypatch, capsys):
    from scripts import recording_purge as cli

    w = release
    w.options['filename'].write_text(json.dumps([fixtures.row_for(w, 'card').path]))
    args = dict(w.options)
    args['exclusions'] = args.pop('filename')
    monkeypatch.setattr(cli, 'parse', lambda: SimpleNamespace(command='plan', approval_file=None, **args))
    monkeypatch.setattr(cli, 'get_firestore_client', lambda: w.client)
    monkeypatch.setattr(cli.logging, 'disable', lambda _: None)
    with pytest.raises(SystemExit):
        cli.main()
    output = capsys.readouterr().out
    assert w.uid not in output and json.loads(output)['private_matched'] == 1
