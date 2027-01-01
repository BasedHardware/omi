"""Operator repair on real, synthetic custody bytes and ordering-strict transactions."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.cloud import firestore

from database.raw_live_routes import route_ref
from scripts import regional_route_media as media, repair_regional_routes as repair
from tests.unit.fixtures.listen_merge_routes import CID, UID, world as world
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
from tests.unit.test_audio_custody_frames import frame
from tests.unit.test_audio_durable_outbox import remote as remote
from utils.other import audio_outbox
from utils.other.raw_audio import CapturePack

VERSION = '2026-12-18T09:30:00.123456789Z'


@pytest.fixture
def pack(world, monkeypatch, tmp_path):
    db = world.db
    db._database_string = 'projects/based-hardware/databases/omi-uc1'
    owner = db.collection('users').document(UID)
    owner.create(dict(private_cloud_sync_enabled=True, data_protection_level='standard'))
    conv = owner.collection('conversations').document(CID)
    conv.create(dict(id=CID, private_cloud_sync_enabled=True, status='completed'))
    # Model a native timestamp and Firestore's top-level pending_for deletion.
    get = StrictFirestoreDocument.get

    def fetch(self, **kwargs):
        snapshot = get(self, **kwargs)
        snapshot.update_time = DatetimeWithNanoseconds.from_rfc3339(VERSION)
        if (
            self.path[-2] == 'raw_live_routes'
            and db.rows.get(self.path, {}).get('pending_for') is firestore.DELETE_FIELD
        ):
            db.rows[self.path].pop('pending_for')
            snapshot = get(self, **kwargs)
            snapshot.update_time = DatetimeWithNanoseconds.from_rfc3339(VERSION)
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', fetch)
    pcm = b'\x01\x00' * 320

    def setup(action='publish', *, enhanced=False, legacy=False):
        protection = 'enhanced' if enhanced else 'standard'
        db.rows[owner.path]['data_protection_level'] = protection
        capture = CapturePack('pcm16', 16000)
        capture.append(pcm, CID, 1000.0, 320)
        raw, meta = capture.encoded(preserve_pcm=True)
        meta.update(
            capture_session_id='session',
            channel_index=0,
            clock_source='server_projected',
            gap_domain='server_projected_sample_clock',
            capture_sha256=media.digest(raw),
            frame_schema=media.FRAME_SCHEMA,
            consent_state='private_cloud_sync_enabled',
        )
        receipt = audio_outbox.commit_capture(
            UID, raw, f'{CID}/0/0/session/7', meta, [frame(pcm, 1000.0, 7)], data_protection_level=protection
        )
        route = route_ref(db, UID, receipt.path)
        before = dict(bucket=world.regional.name, conversation_id=CID, path=receipt.path)
        if not legacy:
            before['pending_for'] = CID
        db.rows[route.path] = deepcopy(before)
        blob = world.regional.blob(receipt.path)
        manifest = world.regional.blob(receipt.manifest_path)
        item = dict(uid=UID, conversation_id=CID, path=receipt.path, action=action)
        if action == 'clear':
            blob.data = None
            item.update(
                proof=dict(
                    route_version=VERSION,
                    process='process',
                    binding_ref='bind',
                    state='exited',
                    exit_ref='exit',
                    drain_ref='drain',
                    exited_at='2026-12-18T10:00:00Z',
                    drained_at='2026-12-18T12:00:00Z',
                )
            )
        else:
            item.update(media_generation=receipt.generation)
        if action == 'publish':
            item.update(manifest_generation=receipt.manifest_generation)
        else:
            manifest.data = None
        batch = dict(database=db._database_string, bucket=world.regional.name, entries=[item])
        journal = tmp_path / 'before'

        def run(apply=True):
            args = (db, world.private, world.regional, batch)
            if not apply:
                return repair.run(*args)
            with journal.open('a') as file:
                return repair.run(*args, journal=file)

        return SimpleNamespace(
            run=run,
            blob=blob,
            manifest=manifest,
            row=db.rows[route.path],
            receipt=receipt,
            original=before,
            item=item,
            conv=db.rows[conv.path],
            batch=batch,
            journal=journal,
            route=route,
            owner=owner,
            world=world,
            pcm=pcm,
        )

    return setup


def journal_entries(data):
    with data.journal.open() as stream:
        return [json.loads(line) for line in stream]


@pytest.mark.parametrize('action, outcome', [('publish', 'published'), ('rebuild', 'rebuilt'), ('clear', 'cleared')])
@pytest.mark.parametrize('enhanced', [True, False])
def test_dry_run_apply_and_repeat(pack, action, outcome, enhanced):
    data = pack(action, enhanced=enhanced, legacy=action == 'publish')
    prior = data.manifest.data
    assert data.run(False) == {'would_' + action: 1}
    assert not data.journal.exists() and data.row == data.original and data.manifest.data == prior
    assert data.run() == {outcome: 1}
    assert data.row['pending_for'] is firestore.DELETE_FIELD
    entries = journal_entries(data)
    assert entries[-1]['before'] == data.original
    if action == 'rebuild':
        assert entries[0]['manifest_before'] is None and entries[1]['generation'] == '17'
    else:
        assert data.manifest.data == prior
    if action != 'clear':
        receipt = audio_outbox.AudioReceipt(**data.row['receipt'])
        assert data.row['published_for'] == CID
        assert audio_outbox.read_pcm(UID, receipt) == data.pcm
    assert data.run() == {('already_clear' if action == 'clear' else 'already_published'): 1}
    assert journal_entries(data) == entries


@pytest.mark.parametrize(
    'field',
    [
        'media_generation',
        'manifest_generation',
        'media_hash',
        'manifest_hash',
        'binding',
        'frames',
        'owner',
        'route',
        'prior',
    ],
)
def test_publish_refuses(pack, field):
    data = pack()
    if field.endswith('_generation'):
        data.item[field] = '99'
    elif field.endswith('_hash'):
        (data.blob if field == 'media_hash' else data.manifest).data += b'x'
    elif field == 'owner':
        data.blob.metadata['conversation_id'] = 'different'
    elif field == 'route':
        data.row['bucket'] = 'foreign'
    elif field == 'prior':
        data.row['receipt'] = {'path': 'other'}
    else:
        body = json.loads(data.manifest.data)
        if field == 'binding':
            body['media']['generation'] = '99'
        else:
            body['frames'][0]['samples'] = -1
        data.manifest.data = json.dumps(body).encode()
        data.manifest.metadata['sha256'] = media.digest(data.manifest.data)
    before = deepcopy(data.row)
    assert set(data.run()) <= {'generation_changed', 'bad_hash', 'wrong_binding', 'invalid_pack', 'route_changed'}
    assert data.row == before and not journal_entries(data)


@pytest.mark.parametrize(
    'change',
    [
        {'gap_count': '1'},
        {'clock_source': 'arrival_estimate'},
        {'sequence_count': '2'},
        {'capture_sha256': 'other'},
        {'capture_end': '2000'},
        {'receipt_first': '5'},
        {'codec': 'unknown'},
        {'gap_domain': 'unknown'},
    ],
)
def test_unproven_frames_never_create(pack, change):
    data = pack('rebuild')
    data.blob.metadata.update(change)
    assert data.run() == {'unproven_frames': 1}
    assert not data.manifest.data and data.row == data.original


@pytest.mark.parametrize(
    'change',
    [
        {'state': 'running'},
        {'state': 'unknown'},
        {'exit_ref': ''},
        {'binding_ref': ''},
        {'drain_ref': ''},
        {'route_version': 'wrong'},
        {'process': ''},
        {'exited_at': '2026-12-18T09:00:00Z'},
        {'drained_at': '2026-12-18T09:31:00Z'},
        {'drained_at': '2099-01-01T00:00:00Z'},
    ],
)
def test_exit_must_be_proven_against_reservation(pack, change):
    data = pack('clear')
    data.item['proof'].update(change)
    assert data.run() == {('still_running' if change.get('state') == 'running' else 'unproven_exit'): 1}
    assert data.row == data.original


def test_recheck_running_process_with_fresh_list(pack):
    data = pack('clear')
    old = deepcopy(data.item)
    data.item['proof']['state'] = 'running'
    assert data.run() == {'still_running': 1}
    data.batch['entries'] = [old]
    data.conv['listen_audio_writers'] = {'active': 'process'}
    assert data.run() == {'writer_present': 1}
    data.conv['listen_audio_writers'] = {}
    assert data.run() == {'cleared': 1}


@pytest.mark.parametrize('private, manifest', [(False, False), (True, True), (True, False), (False, True)])
def test_empty_requires_both_namespaces_and_buckets(pack, private, manifest):
    data = pack('clear')
    bucket = data.world.private if private else data.world.regional
    path = data.manifest.name if manifest else data.blob.name
    bucket.blob(path.rsplit('/', 1)[0] + '/different.bin.enc').data = b'x'
    assert data.run() == {'objects_present': 1}
    assert data.row == data.original


@pytest.mark.parametrize(
    'fault',
    [
        'missing',
        'tombstone',
        'deleted',
        'merge_job_id',
        'record_audio_removal_pending',
        'merging',
        'transcript_corrections_moved_to',
        'deletion',
        'opt_out',
        'v3_audio_purge_pending',
    ],
)
def test_refuse_before_upload(pack, fault):
    data = pack('rebuild')
    if fault == 'missing':
        data.conv.clear()
    elif fault == 'tombstone':
        data.owner.collection('deleted_conversations').document(CID).create({})
    elif fault == 'deletion':
        data.world.db.collection('account_deletions').document(UID).create({'wipe_status': 'pending'})
    elif fault == 'opt_out':
        data.world.db.rows[data.owner.path]['private_cloud_sync_enabled'] = False
    elif fault == 'merging':
        data.conv['status'] = fault
    else:
        data.conv[fault] = True
    assert set(data.run()) <= {'missing_row', 'privacy', 'claimed'}
    assert data.row == data.original and data.manifest.data is None


@pytest.mark.parametrize('action', ['clear', 'rebuild', 'publish'])
def test_claim_between_plan_and_write(pack, action, monkeypatch):
    data = pack(action)
    name = 'empty' if action == 'clear' else 'prepare'
    original = getattr(media, name)

    def race(*args):
        plan = original(*args)
        data.conv['merge_job_id'] = 'job'
        return plan

    monkeypatch.setattr(media, name, race)
    assert data.run() == {'claimed': 1}
    assert data.row == data.original
    if action == 'rebuild':
        assert data.manifest.data is None


def test_late_delete_keeps_new_manifest_unpublished(pack, monkeypatch):
    data = pack('rebuild')
    create = media.create_manifest

    def race(*args):
        generation = create(*args)
        data.owner.collection('deleted_conversations').document(CID).create({})
        return generation

    monkeypatch.setattr(media, 'create_manifest', race)
    assert data.run() == {'privacy': 1}
    assert data.row == data.original and data.manifest.data
    assert len(journal_entries(data)) == 2


def test_no_overwrite_even_after_interrupted_rebuild(pack):
    data = pack('rebuild')
    data.manifest.data = b'prior'
    assert data.run() == {'manifest_exists': 1}
    assert data.row == data.original and data.manifest.data == b'prior'


def test_private_list_must_be_bound_and_unique(pack):
    data = pack()
    data.batch['entries'] *= 2
    with pytest.raises(media.Refusal):
        data.run()
    data.batch['entries'].pop()
    data.item['uid'] = 'other'
    with pytest.raises(media.Refusal):
        data.run()
    assert data.row == data.original


def test_two_opus_packets_and_unproven_interior_time():
    packet = b'\xf8\xff\xfe'
    raw = (len(packet).to_bytes(4, 'little') + packet) * 2
    meta = dict(
        clock_source='server_projected',
        gap_domain='server_projected_sample_clock',
        gap_count='0',
        channels='1',
        sample_rate='16000',
        codec='opus',
        format=media.WAL_FORMAT,
        sequence_count='2',
        capture_sha256=media.digest(raw),
        capture_start='1000',
        capture_end='1000.04',
    )
    frames = media.reconstruct(raw, meta, 12)
    assert [f['samples'] for f in frames] == [320, 320]
    assert frames[-1]['sequence'] == 13 and frames[-1]['byte_offset'] == 7
    assert frames[-1]['start'] == pytest.approx(1000.02)
    with pytest.raises(media.Refusal):
        media.reconstruct(raw, meta | {'sequence_count': '3'}, 12)


@pytest.mark.parametrize('action', ['publish', 'rebuild'])
def test_migrated_owner_cannot_publish_old_plaintext(pack, action):
    data = pack(action)
    data.world.db.rows[data.owner.path]['data_protection_level'] = 'enhanced'
    assert data.run() == {'protection_changed': 1}
    assert data.row == data.original and not journal_entries(data)


def test_protection_change_after_plan_blocks_publication(pack, monkeypatch):
    data = pack()
    prepare = media.prepare

    def migrate(*args):
        plan = prepare(*args)
        data.world.db.rows[data.owner.path]['data_protection_level'] = 'enhanced'
        return plan

    monkeypatch.setattr(media, 'prepare', migrate)
    assert data.run() == {'protection_changed': 1}
    assert data.row == data.original and not journal_entries(data)


def test_recheck_generation_before_publication(pack, monkeypatch):
    data = pack()
    prepare = media.prepare

    def replace(*args):
        plan = prepare(*args)
        data.blob.generation = 18
        return plan

    monkeypatch.setattr(media, 'prepare', replace)
    assert data.run() == {'generation_changed': 1}
    assert data.row == data.original


def test_recheck_empty_inside_marker_transaction(pack, monkeypatch):
    data = pack('clear')
    empty = media.empty

    def arrive(*args):
        result = empty(*args)
        data.blob.data = data.pcm
        return result

    monkeypatch.setattr(media, 'empty', arrive)
    assert data.run() == {'objects_present': 1}
    assert data.row == data.original


def test_journal_failure_prevents_upload(pack, monkeypatch):
    data = pack('rebuild')

    def full(*args, **kwargs):
        raise OSError

    monkeypatch.setattr(repair, 'record', full)
    with pytest.raises(OSError):
        data.run()
    assert data.row == data.original and data.manifest.data is None


def test_cli_requires_private_input_and_fresh_journal(pack, tmp_path, monkeypatch):
    data = pack()
    path = tmp_path / 'list'
    path.write_text(json.dumps(data.batch))
    path.chmod(0o644)
    monkeypatch.setattr(repair, 'runtime_clients', lambda: (data.world.db, data.world.private, data.world.regional))
    argv = ['repair', '--input', str(path)]
    monkeypatch.setattr(repair.sys, 'argv', argv)
    with pytest.raises(media.Refusal):
        repair.main()
    path.chmod(0o600)
    assert repair.main() == {'would_publish': 1}
    argv.append('--apply')
    with pytest.raises(media.Refusal):
        repair.main()
    argv.extend(['--journal', str(data.journal)])
    assert repair.main() == {'published': 1}
    with pytest.raises(FileExistsError):
        repair.main()


def test_runtime_refuses_local_or_wrong_identity(monkeypatch):
    monkeypatch.setattr(repair.google.auth, 'default', lambda **kw: (object(), 'test'))
    with pytest.raises(media.Refusal):
        repair.runtime_clients()

    class Wrong:
        service_account_email = 'other'

        def refresh(self, request):
            pass

    monkeypatch.setattr(repair.compute_engine, 'Credentials', Wrong)
    monkeypatch.setattr(repair.google.auth, 'default', lambda **kw: (Wrong(), 'test'))
    with pytest.raises(media.Refusal):
        repair.runtime_clients()
