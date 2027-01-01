"""Real loopback transactions, with only local synthetic object versions."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from types import SimpleNamespace

import pytest

from database import conversation_tombstones as marks, recording_purge_control as control
from database import batch_pipeline_purge, user_data_deletion
from database._client import delete_collection_recursive
from database.recording_purge_proof import Refused
from tests.integration import test_session_audio_purge_emulator as fixtures
from utils.conversations.v3 import controlled_purge as runner, metrics, purge_plan, purge_reconcile
from utils.other.local_storage import LocalBlob

pytestmark = pytest.mark.integration
plane = fixtures.plane
bucket = fixtures.bucket


def _row(w, cid):
    return w.client.document(f'users/{w.uid}/conversations/{cid}')


def _store(w, bucket, cid):
    blob = bucket.blob(f'chunks/{w.uid}/{cid}/clip')
    blob.upload_from_string(b'synthetic')
    return blob


row_for = _row
store_chunk = _store


@pytest.fixture
def release(plane, bucket, monkeypatch, tmp_path):
    monkeypatch.setenv("OMI_ENV_STAGE", "local")
    for name in (
        'GO_BATCH_WORKERD_URL',
        'BUCKET_AUDIO_DERIVED',
        'BUCKET_AUDIO_CANONICAL_REGIONAL',
        'BUCKET_CANONICAL_AUDIO',
        'OMI_LOCAL_STORAGE_ROOT',
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME', 'true')
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    monkeypatch.setenv('K_REVISION', 'tested')
    cutoff = control.now()
    root = _row(plane, 'root')
    span = dict(conversation_id='card', start=cutoff - timedelta(days=1), end=cutoff - timedelta(hours=1))
    root.set(
        dict(
            id='root',
            recording=True,
            status='completed',
            claims=[],
            deleted_spans=[span],
            finished_at=span['end'],
            v3_audio_purge_pending=True,
        )
    )
    card = plane.client.document(f'users/{plane.uid}/deleted_conversations/card')
    card.set({'recording_claimants': [], marks.ERASES_VOICE_SAMPLES: True, 'created_at': span['start']})
    audio = _store(plane, bucket, 'root')
    other = _store(plane, bucket, 'other')
    denied = tmp_path / 'excluded.json'
    denied.write_text(json.dumps([_row(plane, 'other').path]))
    options = dict(
        filename=denied,
        cutoff=cutoff,
        mode='pilot',
        revision='tested',
        limit=1,
        scan_budget=10,
        proof_budget=2,
        daily=2,
        half_hour=1,
        seconds=3600,
    )
    return SimpleNamespace(
        **vars(plane), options=options, root=root, card=card, audio=audio, other=other, bucket=bucket
    )


def arm(w):
    plan = purge_plan.plan(w.client, **w.options)
    assert not w.client.document(control.CONTROL).get().exists
    control.arm(w.client, plan, control.approval_digest(plan))
    return control.state(w.client)


def run(w):
    return asyncio.run(runner.sweep(w.client))


def test_success_and_restart(release):
    w = release
    row = arm(w)
    assert run(w) == run(w) == 0
    final = control.state(w.client)
    assert final['stopped'] and final['epoch'] == row['epoch'] + 1
    assert final['totals']['settled'] == final['totals']['generations'] == final['pilot'] == 1
    assert w.other.exists() and not w.audio.exists()
    assert not w.root.get().get('v3_audio_purge_pending')


def test_competing_reservations_and_lost_ack(release):
    w = release
    row = arm(w)
    runner.prove_batch(w.client, row, Event())
    ref = control.receipt(w.client, row['slots'][0])
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(lambda _: control.reserve(w.client, row, ref, 'tested'), range(2)))
    assert sum(bool(result) for result in attempts) == 1
    assert run(w) == 0 and w.audio.exists()
    control.stop(w.client)
    assert control.state(w.client)['lease'] and control.state(w.client)['pilot'] == 1
    assert control.reserve(w.client, row, ref, 'tested') is None


@pytest.mark.parametrize('change', ['listing', 'claim', 'history', 'hold', 'generation', 'extra'])
def test_approval_drift_latches_before_claim(release, change):
    w = release
    row = arm(w)
    if change == 'listing':
        _row(w, 'live').set({'v3_recording_ids': ['root']})
    elif change == 'claim':
        w.root.update({'claims': [{'conversation_id': 'live'}]})
    elif change == 'history':
        w.card.delete()
    elif change == 'hold':
        w.client.document(f'legal_holds/{w.uid}').set(dict(schema_version='legal_hold.v1', active=True, issuer='admin'))
    elif change == 'generation':
        w.audio.upload_from_string(b'new')
    else:
        w.bucket.blob(f'audio/{w.uid}/root/new').upload_from_string(b'new')
    with pytest.raises(RuntimeError):
        runner.execute(w.client, row, Event())
    assert control.state(w.client)['stopped'] and w.audio.exists() and w.other.exists()
    assert not w.root.get().to_dict().get('deleted')


def test_receipts_follow_recursive_wipe(release, monkeypatch):
    w = release
    row = arm(w)
    ref = control.receipt(w.client, row['slots'][0])
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda _: None)
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_: None)
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: w.client)
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda *args, **kw: None)
    monkeypatch.setattr(user_data_deletion, 'generation_ref', lambda _: SimpleNamespace(delete=lambda: None))
    w.client.document(f'account_deletions/{w.uid}').set({'wipe_status': 'running'})
    user_data_deletion.purge_user_subtree(w.uid, w.client, delete_collection_recursive)
    assert not ref.get().exists
    assert w.uid not in str(control.state(w.client))


@pytest.mark.parametrize('object_path', [False, True])
def test_explicit_exclusions_never_arm(release, object_path, capsys):
    w = release
    target = f'gs://{w.bucket.name}/{w.audio.name}' if object_path else w.root.path
    w.options['filename'].write_text(json.dumps([target]))
    with pytest.raises(Refused, match='coverage'):
        purge_plan.plan(w.client, **w.options)
    assert w.uid not in str(capsys.readouterr()) and w.audio.exists()
    assert not w.client.document(control.CONTROL).get().exists


def test_stop_during_rpc_keeps_remaining_versions_and_obligation(release, monkeypatch):
    w = release
    second = w.bucket.blob(f'playback/{w.uid}/root/file')
    second.upload_from_string(b'synthetic')
    row = arm(w)
    calls = []
    delete = LocalBlob.delete

    def interrupt(blob, **kw):
        calls.append(kw)
        control.stop(w.client)
        delete(blob, **kw)

    monkeypatch.setattr(LocalBlob, 'delete', interrupt)
    with pytest.raises(RuntimeError):
        runner.execute(w.client, row, Event())
    assert len(calls) == 1 and w.audio.exists() != second.exists() and w.other.exists()
    assert w.root.get().get('v3_audio_purge_pending')
    assert control.state(w.client)['lease'] and run(w) == 0


def test_time_and_revision_are_mandatory(release, monkeypatch):
    w = release
    row = arm(w)
    assert not control.live(row, 'other', control.now())
    assert not control.live(row, 'tested', row['expires'])
    monkeypatch.setenv('K_REVISION', 'other')
    assert run(w) == 0 and w.audio.exists()
    assert control.state(w.client)['stopped']


def test_reconcile_unclaimed_reservation_cannot_reopen_epoch(release, monkeypatch):
    w = release
    row = arm(w)
    ref = control.receipt(w.client, row['slots'][0])
    runner.prove_batch(w.client, row, Event())
    assert control.reserve(w.client, row, ref, 'tested')
    control.stop(w.client)
    at = control.now() + timedelta(minutes=2)
    monkeypatch.setattr(control, 'now', lambda: at)
    assert purge_reconcile.reconcile(w.client)['incomplete'] == 1
    held = control.state(w.client)
    assert held['stopped'] and not held['lease'] and held['pilot'] == 1
    assert run(w) == 0 and w.audio.exists()


def test_daily_retry_uses_another_slot_and_persists_failure_window(release, monkeypatch):
    w = release
    w.options.update(mode='daily', half_hour=2)
    row = arm(w)
    ref = control.receipt(w.client, row['slots'][0])
    runner.prove_batch(w.client, row, Event())
    for _ in range(2):
        reserved = control.reserve(w.client, row, ref, 'tested')
        assert reserved
        token, _entry = reserved
        control.finish(w.client, ref, token, 'tested', None, retry=True)
        row = control.state(w.client)
    assert row['stopped'] and row['window'] == [1, 1] and row['remaining'] == 0
    assert row['totals']['retried'] == 1 and row['day_used'] == row['period_used'] == 2


def test_readback_never_replays_after_expiry(release, monkeypatch):
    w = release
    batch = arm(w)
    assert run(w) == 0
    receipt = control.receipt(w.client, batch['slots'][0]).get()
    deadline = receipt.get('settled_at') + timedelta(hours=24)
    monkeypatch.setattr(metrics, 'datetime', SimpleNamespace(now=lambda tz: control.now()))

    def observe():
        metrics.purge_status(control.state(w.client))
        (gauge,) = metrics.PURGE_CONTROL.collect()
        values = {sample.labels['measure']: sample.value for sample in gauge.samples}
        return values['readback_deadline'], values['readback_due']

    initial = observe()
    assert purge_reconcile.reconcile(w.client)['delayed'] == 1
    assert control.state(w.client).get('delayed_readback_due') == deadline
    assert initial == (batch['expires'].timestamp() + 300, 0)
    assert observe() == (deadline.timestamp(), 0)
    late = deadline + timedelta(seconds=1)
    monkeypatch.setattr(control, 'now', lambda: late)
    assert observe() == (deadline.timestamp(), 1)
    assert purge_reconcile.reconcile(w.client)['delayed'] == 0
    assert control.state(w.client)['delayed_readback_due'] is None
    assert observe() == (0, 0)
    assert w.other.exists()


@pytest.mark.parametrize('fields', [{'sync_merged_from': ['source']}, {'v3_recording_ids': ['root', 'unrelated']}])
def test_deleted_card_cannot_have_other_sources(release, fields):
    w = release
    card = row_for(w, 'card')
    card.set({'deleted': True, 'v3_recording_ids': ['root']})
    assert purge_plan.plan(w.client, **w.options)['counts']['approved'] == 1
    card.update(fields)
    with pytest.raises(Refused) as error:
        purge_plan.plan(w.client, **w.options)
    assert (error.value.counts or {})['excluded_history'] == 1 and w.audio.exists()


def test_late_claim_evidence_stops_before_first_object(release, monkeypatch):
    w = release
    row = arm(w)
    original = runner.store.claim_audio_purge

    def drift(*args, **kwargs):
        result = original(*args, **kwargs)
        w.client.document(f'users/{w.uid}/deleted_conversations/root').update({'kept_by_merge': True})
        return result

    monkeypatch.setattr(runner.store, 'claim_audio_purge', drift)
    with pytest.raises(RuntimeError):
        runner.execute(w.client, row, Event())
    held = control.state(w.client)
    assert held['stopped'] and held['lease'] and held['reason'] == 'mismatch'
    assert w.audio.exists() and w.other.exists() and w.root.get().get('v3_audio_purge_pending')


def test_last_pilot_slot_survives_midnight_and_restart(release, monkeypatch):
    w = release
    row = arm(w)
    ref = w.client.document(control.CONTROL)
    ref.update({'pilot': control.PILOT - 1})
    assert run(w) == 0
    final = control.state(w.client)
    assert final['pilot'] == control.PILOT and final['stopped']
    tomorrow = control.now() + timedelta(days=1)
    monkeypatch.setattr(control, 'now', lambda: tomorrow)
    assert run(w) == 0 and control.state(w.client) == final
    assert control.reserve(w.client, row, control.receipt(w.client, row['slots'][0]), 'tested') is None
    assert control.state(w.client)['pilot'] == control.PILOT and w.other.exists()


@pytest.mark.parametrize('drift', ['broken_redirect', 'new_upload'])
def test_contradiction_inside_claim_transaction(release, monkeypatch, drift):
    from database import archive_links

    w = release
    row = arm(w)
    original = runner.store.claim_audio_purge

    def change(*args, **kwargs):
        if drift == 'broken_redirect':
            _row(w, 'stale').set(dict(deleted=True, sync_merged_into='missing', v3_recording_ids=['root']))
        else:
            archive_links.pending(w.client, w.uid, 'pending').set(dict(owner=w.uid, state='waiting'))
        return original(*args, **kwargs)

    monkeypatch.setattr(runner.store, 'claim_audio_purge', change)
    with pytest.raises(RuntimeError):
        runner.execute(w.client, row, Event())
    assert control.state(w.client)['stopped'] and w.audio.exists()
    assert not w.root.get().to_dict().get('deleted')
