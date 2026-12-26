"""Exercise the account iterator, JSON writers and private job with synthetic transports."""

from copy import deepcopy
import io
import json
from unittest.mock import MagicMock
import zipfile

import pytest

from database import conversations
from services.users import data_export
from services.users.export_audio import ExportAudio
from tests.unit.test_pre_pairing_quarantine_export import _doc, _Snap, export_env
from tests.unit.test_support_dsar_job import NOW, setup
from utils.support import dsar_export as ds

_ITERATE = conversations.iter_all_conversations


@pytest.fixture
def sample(setup, monkeypatch):
    approval, client, db, _ = setup
    uid = approval.uid
    control = dict(_doc('control', started_at=NOW, quarantined=False), owner_uid=uid)
    item = dict(control, id='sample')
    # Keep production selection. Replace only paged reads, tombstones and storage.
    monkeypatch.setattr(conversations, 'iter_all_conversations', _ITERATE)
    query = MagicMock()
    for method in ('collection', 'document', 'order_by', 'limit'):
        getattr(query, method).return_value = query
    query.stream.side_effect = lambda: [_Snap(r['id'], deepcopy(r)) for r in (control, item)]
    monkeypatch.setattr(conversations, 'db', query)
    markers = set()
    monkeypatch.setattr(conversations, 'export_deleted_ids', lambda _, ids: markers.intersection(ids))
    client.objects = {f'playback/{uid}/{cid}/clip.mp3': cid.encode() for cid in ('control', 'sample')}
    return approval, client, db, item, markers


FORBIDDEN = [
    ({'deleted': True}, 'excluded_deleted'),
    ({'marker': True}, 'excluded_deleted'),
    ({'v3_audio_purge_pending': True}, 'excluded_deleted'),
    ({'v3_audio_erased': True}, 'excluded_deleted'),
    ({'v3_pending': True}, 'owner_unverified'),
    ({'pre_pairing_quarantined': True}, 'excluded_hidden'),
    ({'home_hidden_reason': 'pre_account_untrusted_capture'}, 'excluded_hidden'),
    ({'owner_uid': 'other'}, 'owner_mismatch'),
    ({'uid': 'other'}, 'owner_mismatch'),
    ({'claims': [{'conversation_id': 'card', 'owner_uid': 'other'}]}, 'owner_mismatch'),
    ({'owner_uid': None, 'v3_recording_ids': ['users/other/conversations/r']}, 'owner_unverified'),
    ({'owner_uid': None, 'sync_merged_into': 'users/other/conversations/r'}, 'owner_unverified'),
    ({'owner_uid': None, 'owner_check': 'pending'}, 'owner_unverified'),
    ({'owner_uid': '', 'sync_bridge_pending': True}, 'owner_unverified'),
    ({'owner_uid': None, 'sync_processing_hold': True}, 'owner_unverified'),
    ({'owner_uid': None, 'sync_processing_hold': {'held': True}}, 'owner_unverified'),
    ({'owner_uid': None, 'sync_processing_hold': {}}, 'owner_unverified'),
    ({'owner_uid': None, 'sync_bridge_pending': {'expires_at': 4102444800}}, 'owner_unverified'),
    ({'owner_uid': None, 'pairing_pending': True}, 'owner_unverified'),
]


@pytest.mark.parametrize('patch,reason', FORBIDDEN)
@pytest.mark.parametrize('surface', ['json', 'stream', 'audio'])
def test_selection(sample, patch, reason, surface):
    """All three checks exercise the private preparation scope, including both JSON writers."""
    approval, client, _, item, markers = sample
    if 'marker' in patch:
        markers.add('sample')
    else:
        item.update(patch)
    scope = ExportAudio()
    read = data_export.iter_user_data_export if surface == 'json' else data_export.iter_user_data_export_streaming
    payload = json.loads(''.join(read(approval.uid, audio=scope)))
    if surface == 'audio':
        blobs, custody = ds._eligible_blobs(client, approval.uid, scope)
        assert [b.source for b in blobs + custody] == [b'control']
        assert scope.omitted == 1
        assert scope.audit()[reason] == 1
    else:
        assert [c['id'] for c in payload['conversations']] == ['control']
    if reason.startswith('owner_'):
        assert payload['export_complete'] is False


@pytest.mark.parametrize('audio', [False, True])
def test_conflicts_stop_before_hydration_or_first_bucket_write(sample, monkeypatch, audio):
    approval, client, db, item, _ = sample
    item.update(owner_uid='other')
    prepare = conversations.prepare_conversation_for_read
    hydrated = []

    def hydrate(row, *args, **kwargs):
        hydrated.append(row['id'])
        return prepare(row, *args, **kwargs)

    monkeypatch.setattr(conversations, 'prepare_conversation_for_read', hydrate)
    with pytest.raises(ds.dsar_parts.PartError):
        ds.prepare_parts(approval.model_copy(update={'audio': audio}))
    assert not client.store and hydrated == ['control']
    audit = db.collection.return_value.document.return_value
    failure = audit.set.call_args.args[0]
    assert failure['outcome'] == 'failed' and failure['summary']['owner_mismatch'] == 1
    assert 'other' not in failure['summary'].values()


@pytest.mark.parametrize('owner', ['absent', None, ''])
def test_private_path_counts_only_included_rows_and_audio(sample, owner):
    approval, client, _, item, _ = sample
    item.pop('uid')
    item.update(sync_processing_hold={'held': False}, sync_bridge_pending={'expires_at': 1})
    if owner == 'absent':
        item.pop('owner_uid')
    else:
        item['owner_uid'] = owner
    result = ds.prepare_parts(approval)
    assert result['owner_from_path'] == result['audio_owner_from_path'] == 1
    assert result['owner_mismatch'] == 0 and result['audio_objects'] == 2
    (receipt,) = client.completed()
    with zipfile.ZipFile(io.BytesIO(client.store[receipt['parts'][0]['name']])) as archive:
        payload = json.loads(archive.read('export.json'))
        assert [c['id'] for c in payload['conversations']] == ['control', 'sample']
        assert payload['export_complete'] is True


@pytest.mark.parametrize(
    'path',
    [
        'playback/other/sample/clip.mp3',
        'playback/owner-synth/sample/../clip.mp3',
        'playback/owner-synth/unlinked/clip.mp3',
    ],
)
def test_unverified_sound_is_counted_and_never_written(sample, monkeypatch, path):
    approval, client, db, item, _ = sample
    item.pop('owner_uid')
    blobs = ds._audio_blobs(client, approval.uid)
    blobs[1].name = path
    monkeypatch.setattr(ds, '_audio_blobs', lambda *_: blobs)
    with pytest.raises(ds.dsar_parts.PartError, match='Review required'):
        ds.prepare_parts(approval)
    assert not client.completed()
    audit = db.collection.return_value.document.return_value.set.call_args.args[0]
    assert audit['summary']['audio_omitted_unrecognized'] == 1
    (failure,) = [json.loads(v) for k, v in client.store.items() if k.endswith('/failed.json')]
    assert failure['status'] == 'failed' and failure['export_complete'] is False
    assert failure['inventory_complete'] is True
    assert failure['audio_unverified'] == 1
    assert {(o['name'], o['generation']) for o in failure['objects']} == {
        (k, '123') for k in client.store if not k.endswith('/failed.json')
    }
    for k, value in client.store.items():
        if k.endswith('.zip'):
            with zipfile.ZipFile(io.BytesIO(value)) as archive:
                assert [archive.read(n) for n in archive.namelist() if n.endswith('.mp3')] == [b'control']


def test_owner_change_after_preflight_never_reaches_member(sample, monkeypatch):
    approval, client, db, item, _ = sample
    write_once = ds._write_once

    def changed(bucket, name, payload):
        write_once(bucket, name, payload)
        if name.endswith('/claim.json'):
            item.update(owner_uid='other', structured={'title': 'NEVER-IN-PART'})

    monkeypatch.setattr(ds, '_write_once', changed)
    with pytest.raises(ds.DsarExportError):
        ds.prepare_parts(approval)
    assert not client.completed()
    assert any(k.endswith('/failed.json') for k in client.store)
    assert db.collection.return_value.document.return_value.set.call_args.args[0]['summary']['owner_mismatch'] == 1
    assert all(b'NEVER-IN-PART' not in v for k, v in client.store.items() if k.endswith('.zip'))


def test_rejected_preflight_consumes_approval_even_with_fresh_expiry(sample):
    approval, client, db, item, _ = sample
    audit = db.collection.return_value.document
    audit.return_value.create.side_effect = [None, FileExistsError()]
    item.update(owner_uid='other')
    with pytest.raises(ds.dsar_parts.PartError):
        ds.prepare_parts(approval)
    first = audit.call_args.args
    item.update(owner_uid=approval.uid)
    with pytest.raises(ds.support_actions.SupportActionError):
        ds.prepare_parts(approval.model_copy(update={'expires_at': approval.expires_at + 1}))
    assert first == audit.call_args.args and not client.store


@pytest.mark.parametrize('case', ['audit', 'lost_receipt', 'listing'])
def test_failure_inventory_after_checklist_never_confuses_other_approvals(sample, monkeypatch, case):
    approval, client, db, _, _ = sample
    prefix = f'{approval.ticket}/private/{approval.approval_id}/'
    client.store[prefix.rstrip('/') + '-other/claim.json'] = b'unrelated'
    original = ds._write_once

    def write(bucket, path, body):
        original(bucket, path, body)
        if path.endswith('/complete.json'):
            raise RuntimeError('lost response')

    if case == 'listing':
        list_blobs = client.list_blobs

        def unavailable(*args, **kwargs):
            if kwargs.get('versions'):
                raise RuntimeError('inventory unavailable')
            return list_blobs(*args, **kwargs)

        monkeypatch.setattr(client, 'list_blobs', unavailable)
    if case == 'lost_receipt':
        monkeypatch.setattr(ds, '_write_once', write)
    else:
        db.collection.return_value.document.return_value.set.side_effect = RuntimeError('audit')
    with pytest.raises(RuntimeError):
        ds.prepare_parts(approval)
    marker = json.loads(client.store[prefix + 'failed.json'])
    assert marker['status'] == 'failed' and not marker['export_complete']
    assert (prefix + 'complete.json' in client.store) == (case == 'lost_receipt')
    assert marker['inventory_complete'] == (case != 'listing')
    assert prefix + 'PARTS.sha256' in client.store
    if case != 'listing':
        assert sorted(o['name'] for o in marker['objects']) == sorted(
            n for n in client.store if n.startswith(prefix) and not n.endswith('failed.json')
        )
        assert all(o['generation'] == '123' for o in marker['objects'])


def test_lost_claim_response_records_only_our_generation(sample, monkeypatch):
    approval, client, _, _, _ = sample
    original = ds._write_once

    def lost(bucket, path, payload):
        original(bucket, path, payload)
        if path.endswith('/claim.json'):
            raise RuntimeError('lost response')

    monkeypatch.setattr(ds, '_write_once', lost)
    with pytest.raises(RuntimeError, match='lost response'):
        ds.prepare_parts(approval)
    (marker,) = [json.loads(v) for k, v in client.store.items() if k.endswith('/failed.json')]
    assert marker['inventory_complete']
    assert marker['objects'] == [{'name': client.claim.name, 'generation': '123'}]
    assert len(client.store) == 2


@pytest.mark.parametrize('change', ['foreign', 'removed', 'deleted', 'erased', 'unchanged'])
@pytest.mark.parametrize('refresh', [False, True])
def test_direct_iteration_rechecks_before_decryption(sample, monkeypatch, change, refresh):
    approval, _, _, _, _ = sample
    initial = _doc('sample', started_at=NOW, quarantined=False)
    latest = dict(initial)
    if change == 'foreign':
        latest['owner_uid'] = 'other'
    if change == 'deleted':
        latest['deleted'] = True
    if change == 'erased':
        latest['v3_audio_erased'] = True
    if change == 'removed':
        latest = None
    snap = _Snap('sample', latest)
    if refresh:
        initial['transcript_segments'] = {'format': conversations.transcript_multipart.FORMAT}
        expired = _Snap('sample', initial)
        expired.reference = MagicMock()
        expired.reference.get.return_value = snap
        conversations.db.stream.side_effect = lambda: [expired]
    else:
        conversations.db.stream.side_effect = lambda: [snap]
    hydrated = []

    def hydrate(row, _):
        if row == initial and refresh:
            raise conversations.transcript_pointer.MultipartPointerReadExpired('synthetic')
        hydrated.append(row)
        return row

    monkeypatch.setattr(conversations, 'prepare_conversation_for_read', hydrate)
    assert list(conversations.iter_all_conversations(approval.uid)) == ([latest] if change == 'unchanged' else [])
    assert hydrated == ([latest] if change == 'unchanged' else [])
