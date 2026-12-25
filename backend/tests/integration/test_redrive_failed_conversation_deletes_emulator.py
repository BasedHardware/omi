"""A delete that the test stopped after its marker is finished by the tool and the regular runner, and nothing else is.

Real route, account gate, transactions, legal hold and runner on the Firestore emulator. Run as
``test_conversation_batch_purge_emulator.py`` says.
"""

from datetime import datetime, timedelta, timezone
import json

from fastapi.testclient import TestClient
import pytest

from config.record_wal_duplicate import RETAINED_DONORS_FIELD
from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones, conversations_v3, memories, processing_attention
from database.legal_holds import place_legal_hold
from models.memory_evidence import MemoryEvidence
from models.product_memory import MemoryItem
from scripts import redrive_failed_conversation_deletes as tool
from tests.integration.test_conversation_batch_purge_emulator import (  # noqa: F401  (pytest fixtures)
    _conversation,
    _drain_erasures,
    _quick,
    _reconcile,
    plane,
    route,
)
from utils.conversations.v3 import service
from utils.memory.canonical_memory_adapter import _ensure_control_state, update_canonical_memory_content
from utils.memory.memory_service import MemoryService
from utils.other import storage
from utils.other.local_storage import LocalStorageClient

pytestmark = pytest.mark.integration
NEIGHBOUR = 'synthetic-other-owner-0001'


@pytest.fixture
def bucket(monkeypatch, tmp_path):
    local = LocalStorageClient(tmp_path / 'audio')
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: local)
    return local.bucket('private')


@pytest.fixture
def check(plane, bucket, tmp_path, capsys, monkeypatch):  # noqa: F811
    monkeypatch.setenv('OMI_FIRESTORE_DATA_PLANE_PROJECT', plane.client.project)

    def write(name, text):
        path = tmp_path / name
        path.write_text(text)
        path.chmod(0o600)
        return str(path)

    reviewed = {}

    def run(cids, *extra, cleared=(), account=plane.uid, excluded=NEIGHBOUR):
        reviewed_at = reviewed.setdefault(tuple(cids), datetime.now(timezone.utc).isoformat())
        user = plane.client.collection('users').document(plane.uid)
        targets = [
            {
                'uid': plane.uid,
                'conversation_id': cid,
                'marked_at': user.collection('deleted_conversations').document(cid).get().get('deleted_at').isoformat(),
                'reviewed_at': reviewed_at,
                'mode': 'cascade',
                'cleared': list(cleared),
            }
            for cid in cids
        ]
        place = ['--originals-bucket', 'private', '--writes-known-since', '2026-01-01T00:00:00+00:00']
        lists = ['--exclusions', write('exclusions', excluded), '--protected', write('protected', NEIGHBOUR)]
        lists += ['--exclusion-ids', '1', '--protected-ids', '1']
        lists += ['--cleared-accounts', write('cleared', f'{account}\n'), '--cleared-account-ids', '1']
        code = tool.main(['--targets', write('targets', json.dumps(targets)), *place, *lists, *extra])
        out = capsys.readouterr()
        assert plane.uid not in out.out + out.err and not any(cid in out.out + out.err for cid in cids)
        states, signs = (json.loads(out.out.split(f'{name}=')[1].splitlines()[0]) for name in ('states', 'signs'))
        run.originals = out.out.split('originals_without_conversation_id=')[1].splitlines()[0]
        return code, states | signs, out.out.split('digest=')[1].split()[0]

    return run


def _purge_batch_rows(monkeypatch):
    """The purge right after the erasure, and the last one, which waits for up to a day."""
    ran = 0
    for _ in range(2):
        later = jobs._now() + timedelta(days=2)
        monkeypatch.setattr(jobs, '_now', lambda now=later: now)
        for job, generation in _reconcile(monkeypatch):
            assert _quick(job, generation) == 'purged'
            ran += 1
    return ran


def _fail_deletes(monkeypatch, route, plane, cids, **fields):  # noqa: F811
    """A fault injected by the test stops the delete route after its marker."""

    def lost(*args, **kwargs):
        raise RuntimeError('synthetic retraction failure')

    rows = plane.client.collection('users').document(plane.uid).collection('conversations')
    for cid in cids:
        _conversation(plane, cid)
        now = datetime.now(timezone.utc)
        rows.document(cid).update({'created_at': now, 'finished_at': now, **fields})
    with monkeypatch.context() as patch:
        patch.setattr(MemoryService, 'retract_conversation_memories', lost)
        patch.setattr(route.routes, 'retraction_can_be_skipped', lambda *args, **kwargs: False)
        with TestClient(route.app, raise_server_exceptions=False) as client:
            for cid in cids:
                assert client.delete(f'/v1/conversations/{cid}?cascade=true').status_code == 500


def test_a_failed_delete_is_accepted_then_erased_by_the_runner(plane, route, monkeypatch, check):  # noqa: F811
    cids = ['failed-1', 'failed-2']
    _fail_deletes(monkeypatch, route, plane, cids)
    _conversation(plane, 'kept')
    rows = plane.client.collection('users').document(plane.uid).collection('conversations')
    assert not any('deleted' in rows.document(cid).get().to_dict() for cid in cids)
    assert not any(jobs.erasure_job_ref(plane.client, plane.uid, cid).get().exists for cid in cids)

    code, found, digest = check(cids)
    assert (code, found) == (0, {'ready': 2})
    assert not any('deleted' in rows.document(cid).get().to_dict() for cid in cids)

    assert check(cids, '--execute', '--confirm', digest)[0] == 0  # one conversation by default
    found, second = check(cids)[1:]
    assert found == {'accepted': 1, 'ready': 1}
    assert check(cids, '--execute', '--confirm', digest, '--limit', '5')[0] == 2  # the first check is used up
    assert check(cids, '--execute', '--confirm', second, '--limit', '5')[0] == 0
    assert check(cids)[1] == {'accepted': 2}

    assert _drain_erasures(monkeypatch, route) == ['erased', 'erased']
    assert check(cids)[1] == {'accepted_not_finished': 2}
    assert _purge_batch_rows(monkeypatch)
    assert check(cids)[1] == {'erased': 2}
    assert [row.id for row in rows.stream()] == ['kept']


def test_an_account_that_is_excluded_or_that_nobody_cleared_is_skipped(plane, route, monkeypatch, check):  # noqa: F811
    _fail_deletes(monkeypatch, route, plane, ['syn-waiting'])
    row = plane.client.collection('users').document(plane.uid).collection('conversations').document('syn-waiting')
    before = row.get()
    for stop, lists in (('account_not_cleared', {'account': NEIGHBOUR}), ('excluded', {'excluded': plane.uid})):
        lists['cleared'] = sorted(tool.CLEARABLE)
        found, digest = check(['syn-waiting'], **lists)[1:]
        assert found == {stop: 1}
        assert check(['syn-waiting'], '--execute', '--confirm', digest, **lists)[0] == 1
        assert row.get().update_time == before.update_time
    assert _drain_erasures(monkeypatch, route) == []
    found, digest = check(['syn-waiting'])[1:]
    assert found == {'ready': 1}
    assert check(['syn-waiting'], '--execute', '--confirm', digest)[0] == 0
    assert _drain_erasures(monkeypatch, route) == ['erased']


def test_use_after_the_request_and_a_later_hold_both_stop_the_erasure(plane, route, monkeypatch, check):  # noqa: F811
    cids = ['syn-edited', 'syn-task', 'syn-held']
    _fail_deletes(monkeypatch, route, plane, cids)
    user = plane.client.collection('users').document(plane.uid)
    rows = user.collection('conversations')
    rows.document('syn-edited').update({'structured': {'title': 'renamed by the person'}})
    user.collection('action_items').document('new').set({'conversation_id': 'syn-task', 'description': 'added later'})

    found, digest = check(cids)[1:]
    assert found == {'used_after_request': 2, 'ready': 1, 'row_written': 1, 'task_changed': 1}
    assert check(cids, '--execute', '--confirm', digest, '--limit', '5')[0] == 0

    # A hold that lands after the acceptance is checked again by the runner, before anything is erased.
    place_legal_hold(plane.uid, issuer='admin', firestore_client=plane.client)
    assert _drain_erasures(monkeypatch, route, passes=1) == ['held']
    assert all(rows.document(cid).get().exists for cid in cids)


@pytest.mark.parametrize('change', ['edit', 'marker'])
def test_a_change_between_the_last_check_and_the_commit_is_refused(
    plane, route, monkeypatch, check, change  # noqa: F811
):
    _fail_deletes(monkeypatch, route, plane, ['raced'])
    user = plane.client.collection('users').document(plane.uid)
    row, marker = (user.collection(name).document('raced') for name in ('conversations', 'deleted_conversations'))
    digest = check(['raced'])[2]
    accept = conversation_tombstones.accept_deletion

    def late(*args, **kwargs):
        row.update({'starred': True}) if change == 'edit' else marker.delete()
        accept(*args, **kwargs)

    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', late)
    code, found, _ = check(['raced'], '--execute', '--confirm', digest)
    assert (code, found) == (2, {'ready': 1})
    assert 'deleted' not in row.get().to_dict()
    assert marker.get().exists is (change == 'edit')
    assert not jobs.erasure_job_ref(plane.client, plane.uid, 'raced').get().exists


def _memory(plane, memory_id, *conversations):  # noqa: F811
    now = datetime.now(timezone.utc)
    generation = _ensure_control_state(plane.uid, db_client=plane.client).account_generation
    user = plane.client.collection('users').document(plane.uid)
    evidence = [
        MemoryEvidence(
            evidence_id=f'{memory_id}-{index}',
            source_type='conversation',
            source_id=cid,
            source_version='v1',
            conversation_id=cid,
            artifact_preservation='preserved',
        )
        for index, cid in enumerate(conversations)
    ]
    item = MemoryItem(
        memory_id=memory_id,
        uid=plane.uid,
        version=1,
        ledger_commit_id='synthetic-prior',
        ledger_sequence=1,
        account_generation=generation,
        tier='long_term',
        status='active',
        processing_state='processed',
        content='Lives in the invented Toytown.',
        evidence=evidence,
        source_state='active',
        sensitivity_labels=[],
        visibility='private',
        user_asserted=False,
        captured_at=now,
        updated_at=now,
    ).model_dump(mode='python')
    user.collection('memory_items').document(memory_id).set(item)
    for source in item['evidence']:
        row = {**source, 'uid': plane.uid, 'account_generation': generation}
        user.collection('memory_evidence').document(source['evidence_id']).set(row)


def _old_memory(plane, memory_id, conversation, *sources):  # noqa: F811
    now = datetime.now(timezone.utc)
    evidence = [
        {'evidence_id': cid, 'source_type': 'conversation', 'source_id': cid, 'independence_group': cid}
        for cid in sources
    ]
    row = {'id': memory_id, 'uid': plane.uid, 'content': 'Likes invented tea.', 'category': 'interesting'}
    row |= {'created_at': now, 'updated_at': now, 'conversation_id': conversation, 'evidence': evidence}
    plane.client.collection('users').document(plane.uid).collection('memories').document(memory_id).set(row)


def _ask_again(plane, *cids):  # noqa: F811
    """Move the request to now, so what the test wrote until here is older than it."""
    markers = plane.client.collection('users').document(plane.uid).collection('deleted_conversations')
    for cid in cids:
        markers.document(cid).update({'deleted_at': datetime.now(timezone.utc)})


def test_a_memory_or_task_that_another_conversation_supports_is_kept(plane, route, monkeypatch, check):  # noqa: F811
    cids = ['syn-one', 'syn-two', 'syn-three', 'syn-four']
    _fail_deletes(monkeypatch, route, plane, cids)
    _memory(plane, 'm-alone', 'syn-one')
    _memory(plane, 'm-shared', 'syn-two', 'syn-kept')
    _old_memory(plane, 'm-old', 'syn-three', 'syn-kept')
    sources = [{'kind': 'conversation', 'id': cid} for cid in ('syn-four', 'syn-kept')]
    tasks = plane.client.collection('users').document(plane.uid).collection('action_items')
    tasks.document('both').set({'conversation_id': 'syn-four', 'provenance': sources})
    _ask_again(plane, *cids)

    found, digest = check(cids)[1:]
    assert found == {'ready': 1, 'shared_memories': 2, 'shared_tasks': 1}
    assert check(cids, '--execute', '--confirm', digest, '--limit', '5')[0] == 0
    assert check(cids)[1] == {'accepted': 1, 'shared_memories': 2, 'shared_tasks': 1}
    rows = plane.client.collection('users').document(plane.uid).collection('conversations')
    assert not any('deleted' in rows.document(cid).get().to_dict() for cid in cids[1:])


def test_a_memory_the_person_corrected_after_asking_is_a_sign_of_use(plane, route, monkeypatch, check):  # noqa: F811
    cids = ['syn-new', 'syn-old', 'syn-machine', 'syn-before']
    _fail_deletes(monkeypatch, route, plane, cids)
    _memory(plane, 'm-new', 'syn-new')
    _old_memory(plane, 'm-old', 'syn-old', 'syn-old')
    _old_memory(plane, 'm-before', 'syn-before', 'syn-before')
    memories.edit_memory(plane.uid, 'm-before', 'Likes invented coffee.')
    _ask_again(plane, *cids)
    assert check(cids)[1] == {'ready': 4}

    update_canonical_memory_content(plane.uid, 'm-new', 'Moved to another Toytown.', db_client=plane.client)
    memories.edit_memory(plane.uid, 'm-old', 'Likes invented milk.')
    _memory(plane, 'm-machine', 'syn-machine')
    # Reviewed before these changes, then after them.
    assert check(cids)[1] == {'ready': 1, 'changed_since_review': 3}
    found = check(cids[::-1])[1]
    assert found == {'ready': 1, 'used_after_request': 3, 'memory_by_person': 2, 'memory_changed': 1}


@pytest.mark.parametrize('read', ['batch_rows', 'original_uploads'])
def test_a_memory_corrected_during_the_last_reads_is_kept(plane, route, monkeypatch, check, read):  # noqa: F811
    _fail_deletes(monkeypatch, route, plane, ['syn-late'])
    _old_memory(plane, 'm-late', 'syn-late', 'syn-late')
    _ask_again(plane, 'syn-late')
    digest = check(['syn-late'])[2]
    real, reads = getattr(tool, read), []

    def slow(*args):
        reads.append(args)
        if len(reads) == 2:  # the check inside this run comes first
            memories.edit_memory(plane.uid, 'm-late', 'Likes invented milk.')
        return real(*args)

    monkeypatch.setattr(tool, read, slow)
    assert check(['syn-late'], '--execute', '--confirm', digest)[:2] == (2, {'ready': 1})
    assert _drain_erasures(monkeypatch, route) == []
    memory = plane.client.collection('users').document(plane.uid).collection('memories').document('m-late').get()
    assert memory.exists and memory.get('edited') is True


def test_a_conversation_that_took_over_other_recordings_is_left_alone(plane, route, monkeypatch, check):  # noqa: F811
    cids = ['syn-survivor', 'syn-target', 'syn-marked', 'syn-ready']
    _fail_deletes(monkeypatch, route, plane, cids)
    user = plane.client.collection('users').document(plane.uid)
    rows = user.collection('conversations')
    rows.document('syn-survivor').update({'sync_merged_from': ['syn-donor']})
    rows.document('syn-absorbed').set({'sync_merged_into': 'syn-target'})
    user.collection('deleted_conversations').document('syn-marked').update({'has_merged_sources': True})
    _old_memory(plane, 'm-donor', 'syn-kept', 'syn-donor', 'syn-kept')
    _ask_again(plane, *cids)
    found, digest = check(cids)[1:]
    assert found == {'has_merged_sources': 3, 'ready': 1}
    assert check(cids, '--execute', '--confirm', digest, '--limit', '5')[0] == 0
    assert _drain_erasures(monkeypatch, route) == ['erased']
    assert {row.id for row in rows.stream()} == {'syn-absorbed', *cids[:3]}
    assert user.collection('memories').document('m-donor').get().exists


def test_a_new_summary_after_the_request_is_a_sign_of_use(plane, route, monkeypatch, check):  # noqa: F811
    """The claim is the only trace here."""
    cids = ['syn-again', 'syn-before']
    _fail_deletes(monkeypatch, route, plane, cids)
    processing_attention.claim(plane.uid, 'syn-before', restart_succeeded=True)
    _ask_again(plane, *cids)
    assert check(cids)[1] == {'ready': 2}
    processing_attention.claim(plane.uid, 'syn-again', restart_succeeded=True)
    assert check(cids)[1] == {'changed_since_review': 1, 'ready': 1}
    assert check(cids[::-1])[1] == {'used_after_request': 1, 'reprocessed': 1, 'ready': 1}
    assert check(cids[::-1], cleared=['reprocessed'])[1] == {'ready': 2}


def _claims(start, *cids):
    """Each conversation claims two minutes of a recording, and shares one of them with the next."""
    minute = timedelta(minutes=1)
    return [
        {'conversation_id': cid, 'start': start + index * minute, 'end': start + (index + 2) * minute}
        for index, cid in enumerate(cids)
    ]


def test_a_recording_that_a_kept_card_plays_is_left_alone(plane, route, monkeypatch, check):  # noqa: F811
    claims = _claims(datetime.now(timezone.utc), 'syn-card')
    _fail_deletes(monkeypatch, route, plane, ['syn-recording'], recording=True, claims=claims)
    _fail_deletes(monkeypatch, route, plane, ['syn-ready'])
    cids = ['syn-recording', 'syn-ready']
    found, digest = check(cids, cleared=sorted(tool.CLEARABLE))[1:]
    assert found == {'feeds_other_conversations': 1, 'ready': 1}
    execute = ('--execute', '--confirm', digest, '--limit', '5')
    assert check(cids, *execute, cleared=sorted(tool.CLEARABLE))[0] == 0
    assert _drain_erasures(monkeypatch, route) == ['erased']
    rows = plane.client.collection('users').document(plane.uid).collection('conversations')
    assert [row.id for row in rows.stream()] == ['syn-recording']
    assert rows.document('syn-recording').get().get('claims') == claims


@pytest.mark.parametrize('released', [True, False])
def test_a_v3_card_gives_up_only_its_own_part_of_a_shared_recording(
    plane, route, monkeypatch, check, released  # noqa: F811
):
    """The failed request releases the claims of the card first, or stops before that. The end is the same."""
    start = datetime.now(timezone.utc) - timedelta(minutes=9)
    rows = plane.client.collection('users').document(plane.uid).collection('conversations')
    claims = _claims(start, 'syn-card', 'syn-kept')
    recordings = {
        rid: {'recording': True, 'status': 'completed', 'claims': claims[:count]}
        for rid, count in (('syn-shared', 2), ('syn-alone', 1))
    }
    for rid, recording in recordings.items():
        rows.document(rid).set(recording)
    kept = {'v3_derived': True, 'v3_recording_ids': ['syn-shared'], 'finished_at': claims[1]['end']}
    rows.document('syn-kept').set(kept)
    times = {'started_at': claims[0]['start'], 'finished_at': claims[0]['end']}
    _fail_deletes(monkeypatch, route, plane, ['syn-card'], v3_derived=True, v3_recording_ids=list(recordings), **times)
    assert rows.document('syn-shared').get().get('claims') == claims[1:]
    if not released:
        for rid, recording in recordings.items():
            rows.document(rid).set(recording)

    found, digest = check(['syn-card'])[1:]
    assert found == {'ready': 1}
    assert check(['syn-card'], '--execute', '--confirm', digest)[0] == 0
    assert _drain_erasures(monkeypatch, route) == ['erased']
    shared, alone = (rows.document(rid).get().to_dict() for rid in recordings)
    assert shared['claims'] == claims[1:] and alone['claims'] == []
    own = {'conversation_id': 'syn-card', 'start': claims[0]['start'], 'end': claims[1]['start']}
    assert shared['deleted_spans'] == [own]
    assert rows.document('syn-kept').get(field_paths=list(kept)).to_dict() == kept
    assert not rows.document('syn-card').get().exists
    # Only the recording that no card uses any more loses its audio.
    assert conversations_v3.claim_audio_purge(plane.uid, 'syn-shared') is False
    _purge_batch_rows(monkeypatch)
    assert check(['syn-card'])[1] == {'accepted_not_finished': 1}
    service.purge_audio(plane.uid, 'syn-alone')
    _purge_batch_rows(monkeypatch)
    assert check(['syn-card'])[1] == {'erased': 1}


def _original(plane, bucket, path, **metadata):  # noqa: F811
    blob = bucket.blob(path.format(uid=plane.uid))
    blob.metadata = metadata
    blob.upload_from_string(b'synthetic original')
    return blob


def _batch_row(plane, table, name, **fields):  # noqa: F811
    row = {'owner_key': plane.key, 'owner_id': plane.uid, **fields}
    plane.client.collection(f'batch_pipeline_prod_{table}').document(name).set(row)


def test_an_original_or_a_batch_row_that_another_conversation_needs_is_kept(
    plane, route, bucket, monkeypatch, check  # noqa: F811
):
    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)
    cids = ['syn-pair', 'syn-upload', 'syn-batch', 'syn-intake', 'syn-own']
    _fail_deletes(monkeypatch, route, plane, cids)
    pair = json.dumps(['syn-pair', 'syn-kept'])
    shared = _original(plane, bucket, 'raw-sync/{uid}/pair', conversation_id='multiple', conversation_ids=pair)
    single = _original(plane, bucket, 'raw-mobile-batch/{uid}/single', conversation_id='syn-upload')
    own = _original(plane, bucket, 'raw-mobile-batch/{uid}/own', conversation_id='syn-own')
    unnamed = [_original(plane, bucket, f'raw-sync/{{uid}}/{name}') for name in ('of-own', 'of-nobody')]
    _batch_row(plane, 'owners', plane.key, projection_watermark='none')
    parts = {'part-1': 'syn-upload', 'part-2': 'syn-kept', 'part-3': 'syn-own'}
    for name, cid in parts.items():
        _batch_row(plane, 'results', name, segment_id=name, conversation_id=cid)
    _batch_row(plane, 'intakes', 'up-1', segment_ids=['part-1', 'part-2'], raw_capture_paths=[single.name])
    _batch_row(plane, 'intakes', 'up-2', segment_ids=['part-3'], raw_capture_paths=[own.name, unnamed[0].name])
    _batch_row(plane, 'intakes', 'up-3', segment_ids=[], conversation_ids=['syn-intake', 'syn-kept'])
    row = plane.client.collection('users').document(plane.uid).collection('conversations').document('syn-batch').get()
    spoken = {'capture_at': row.get('created_at').timestamp(), 'merge_pending': False}
    _batch_row(plane, 'jobs', 'part-4', segment_id='part-4', **spoken)
    _batch_row(plane, 'artifacts', 'both', segment_id='part-4', conversation_ids=['syn-batch', 'syn-kept'])

    found, digest = check(cids)[1:]
    assert found == {'shares_original_upload': 2, 'shares_batch_rows': 2, 'ready': 1}
    assert check.originals == '2 of_ready=1'
    assert check(cids, '--execute', '--confirm', digest, '--limit', '5')[0] == 0
    assert _drain_erasures(monkeypatch, route) == ['erased']
    _purge_batch_rows(monkeypatch)
    assert check(cids[-1:])[1] == {'erased': 1}
    assert check.originals == '2 of_ready=0'
    assert not own.exists() and all(blob.exists() for blob in (shared, single, *unnamed))


def test_a_label_that_no_batch_row_confirms_is_for_a_person(plane, route, bucket, monkeypatch, check):  # noqa: F811
    cids = ['syn-label', 'syn-linked']
    _fail_deletes(monkeypatch, route, plane, cids)
    _original(plane, bucket, 'raw-sync/{uid}/label', conversation_id='syn-label')
    linked = _original(plane, bucket, 'raw-sync/{uid}/linked')
    storage.link_archive_captures(plane.uid, [linked.name], ['syn-linked'])
    assert check(cids)[1] == {'used_after_request': 2, 'original_unproven': 2}
    assert check(cids, cleared=['original_unproven'])[1] == {'ready': 2}


@pytest.mark.parametrize('listed', ['sync_merged_from', RETAINED_DONORS_FIELD])
def test_a_conversation_in_use_that_a_recording_still_lists_is_kept(
    plane, route, bucket, monkeypatch, check, listed  # noqa: F811
):
    rows = plane.client.collection('users').document(plane.uid).collection('conversations')
    _fail_deletes(monkeypatch, route, plane, ['syn-card'], v3_derived=True, v3_recording_ids=['syn-recording'])
    rows.document('syn-recording').set({'recording': True, 'status': 'completed', listed: ['syn-live']})
    _conversation(plane, 'syn-live')
    donor = listed == RETAINED_DONORS_FIELD
    assert check(['syn-card'])[1] == {'feeds_other_conversations' if donor else 'ready': 1}
    file = _original(plane, bucket, 'raw-sync/{uid}/live', conversation_id='syn-live')
    assert check(['syn-card'])[1] == {'feeds_other_conversations' if donor else 'shares_original_upload': 1}
    file.delete()
    _batch_row(plane, 'jobs', 'part-1', segment_id='part-1', conversation_id='syn-live')
    assert check(['syn-card'])[1] == {'feeds_other_conversations' if donor else 'shares_batch_rows': 1}
    # Merged into the recording, it goes with it.
    rows.document('syn-live').set({'deleted': True, 'sync_merged_into': 'syn-recording'})
    assert check(['syn-card'])[1] == {'ready': 1}
