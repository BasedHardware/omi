"""Original same-owner deletion authority survives receipt-clock isolation."""

from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable
from prometheus_client import REGISTRY

from database import _client
from utils.sync.recovery_source import recovery_source_conversation
from database.batch_pipeline_privacy import assert_batch_write_allowed, BatchPrivacyBlocked
from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction
from utils.sync.content_id import compute_sync_content_id
from utils.batch_pipeline.retention import batch_artifact_authorize
from database.batch_pipeline_projection_session import ProjectionSession
from types import SimpleNamespace
from routers import sync as router
from database.batch_pipeline_privacy import privacy_owner_key
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
from tests.unit.test_sync_future_recovery_admission import admission, client, anchors, _default_skew, FUTURE
from tests.unit.test_batch_pipeline_audio import pcm
from tests.unit.test_sync_receipt_clock_anchor import RECEIVED
from utils.sync.deleted_conversation import deleted_conversation_result


@pytest.fixture(autouse=True)
def ordinary_intake_for_synthetic_audio(monkeypatch):
    # These fixtures use silent audio to exercise ordinary STT admission.
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')


@pytest.fixture
def source_privacy(admission, monkeypatch):
    http, jobs, database, staged = admission
    database.rows['users', 'synthetic-uid'] = {'data_protection_level': 'standard'}
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: database)
    monkeypatch.setattr(router, 'recovery_source_conversation', recovery_source_conversation)
    reads = []
    original = StrictFirestoreDocument.get

    def owned_read(ref, *args, **kwargs):
        reads.append(ref.path)
        if ref.path[0] == 'users':
            assert ref.path[1] == 'synthetic-uid', 'cross-account source lookup'
        return original(ref, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', owned_read)
    return http, jobs, database, staged, reads


def send(http, tmp_path, target, *, stamp=int(FUTURE)):
    path = Path(pcm(tmp_path, stamp, 16000))
    return http.post(
        '/v2/sync-local-files',
        params={'conversation_id': target} if target is not None else {},
        files=[('files', (path.name, path.read_bytes(), 'application/octet-stream'))],
    )


SOURCE_DELETED = {
    'code': 'capture_source_deleted',
    'detail': 'The conversation named for this audio was deleted; local audio was not consumed',
}


def refused(reason):
    labels = {'route': '/v2/sync-local-files', 'status': '400', 'reason': reason, 'branch': 'body_code', 'memo': '-'}
    return REGISTRY.get_sample_value('omi_sync_upload_responses_total', labels) or 0.0


@pytest.mark.parametrize('deletion', ['soft', 'tombstone'])
def test_recovery_that_names_a_deleted_conversation_leaves_the_file_on_the_phone(source_privacy, tmp_path, deletion):
    """Nothing is stored, so no 200: the phone may drop a file it counts as received."""
    http, jobs, database, staged, reads = source_privacy
    if deletion == 'soft':
        database.rows['users', 'synthetic-uid', 'conversations', 'source'] = {'id': 'source', 'deleted': True}
    else:
        database.rows['users', 'synthetic-uid', 'deleted_conversations', 'source'] = {}
    before, counted = deepcopy(database.rows), refused('capture_source_deleted')
    response = send(http, tmp_path, 'source')
    assert (response.status_code, response.json()) == (400, SOURCE_DELETED), response.text
    assert refused('capture_source_deleted') == counted + 1
    assert not jobs.rows and not staged
    assert database.rows == before
    assert ('users', 'synthetic-uid', 'deleted_conversations', 'source') in reads


def test_retained_file_that_names_a_deleted_conversation_leaves_the_file_on_the_phone(
    source_privacy, tmp_path, monkeypatch
):
    """The second check, after staging: the server knows the file from before, its own time looks ordinary."""
    http, jobs, database, staged, reads = source_privacy
    database.rows['users', 'synthetic-uid', 'deleted_conversations', 'source'] = {}
    monkeypatch.setattr(router, 'retained_source_offsets', lambda paths, **k: {path: 0.0 for path in paths})
    response = send(http, tmp_path, 'source', stamp=int(RECEIVED) - 60)
    assert (response.status_code, response.json()) == (400, SOURCE_DELETED), response.text
    assert not jobs.rows and not staged


@pytest.mark.parametrize('stamp', [int(FUTURE), int(RECEIVED) - 60], ids=['clock_recovery', 'ordinary'])
def test_file_is_received_only_with_a_stored_job(source_privacy, tmp_path, stamp):
    http, jobs, database, staged, reads = source_privacy
    response = send(http, tmp_path, None, stamp=stamp)
    assert response.status_code == 202, response.text
    assert len(staged) == 1 and response.json()['job_id']
    assert [table for table, _ in jobs.rows].count('jobs') == 1


def test_ordinary_file_that_names_a_deleted_conversation_never_asks_the_recovery_check(
    source_privacy, tmp_path, monkeypatch
):
    http, jobs, database, staged, reads = source_privacy
    database.rows['users', 'synthetic-uid', 'deleted_conversations', 'source'] = {}
    asked = []
    monkeypatch.setattr(router, 'recovery_source_conversation', lambda *a: asked.append(a))
    response = send(http, tmp_path, 'source', stamp=int(RECEIVED) - 60)
    assert not asked and response.status_code != 200, response.text


@pytest.mark.parametrize('fails', ['deletion_read', 'audio_store'])
def test_recovery_is_never_received_while_the_store_fails(source_privacy, tmp_path, monkeypatch, fails):
    from utils.batch_pipeline import intake

    http, jobs, database, staged, reads = source_privacy
    down = Mock(side_effect=ServiceUnavailable('synthetic'))
    if fails == 'deletion_read':
        monkeypatch.setattr(router, 'recovery_source_conversation', down)
    else:
        monkeypatch.setattr(intake, 'artifacts_for', lambda *a: SimpleNamespace(stage_audio=down))
    try:
        assert send(http, tmp_path, None).status_code >= 500
    except ServiceUnavailable:
        pass  # The test client passes on what the server answers with a 500.
    assert down.called and not any(table in {'jobs', 'intakes', 'content'} for table, _ in jobs.rows)


@pytest.mark.parametrize(
    'blocked, status, code',
    # A deletion also sets ``blocked`` and is final. A protection change only purges, then reopens.
    [(True, 409, 'sync_batch_privacy_blocked'), (False, 503, 'sync_batch_unavailable')],
)
def test_recovery_during_a_purge_is_refused_only_when_the_account_is_blocked(
    source_privacy, tmp_path, blocked, status, code
):
    http, jobs, database, staged, reads = source_privacy
    database.rows['users', 'synthetic-uid', 'conversations', 'source'] = {'id': 'source'}
    database.rows['batch_pipeline_privacy', privacy_owner_key('synthetic-uid')] = {
        'purging': True,
        'blocked': blocked,
    }
    labels = {
        'route': '/v2/sync-local-files',
        'status': str(status),
        'reason': code,
        'branch': 'privacy_generation_changed',
        'memo': '-',
    }
    before = REGISTRY.get_sample_value('omi_sync_upload_responses_total', labels) or 0.0
    response = send(http, tmp_path, 'source')
    assert response.status_code == status and response.json()['code'] == code
    assert ('retry-after' in response.headers) is not blocked
    assert REGISTRY.get_sample_value('omi_sync_upload_responses_total', labels) == before + 1
    assert not jobs.rows and not staged


@pytest.mark.parametrize('target', ['live', 'unknown', 'foreign'])
def test_recovery_live_unknown_and_foreign_targets_stay_isolated_and_owner_scoped(source_privacy, tmp_path, target):
    http, jobs, database, staged, reads = source_privacy
    database.rows['users', 'synthetic-uid', 'conversations', 'live'] = {'id': 'live', 'title': 'Keep me'}
    database.rows['users', 'another-account', 'conversations', 'foreign'] = {'id': 'foreign', 'deleted': True}
    original = deepcopy(database.rows)
    response = send(http, tmp_path, target)
    assert response.status_code == 202, response.text
    assert staged[0][0].conversation_id.startswith('receipt-')
    assert staged[0][0].capture_source_conversation_id == ('live' if target == 'live' else None)
    for key, row in original.items():
        assert database.rows[key] == row
    assert ('users', 'synthetic-uid', 'deleted_conversations', target) in reads
    assert ('users', 'synthetic-uid', 'conversations', target) in reads


def test_no_target_exact_content_receipt_for_deleted_audio_returns_terminal_ack(source_privacy, tmp_path, monkeypatch):
    http, jobs, database, staged, reads = source_privacy
    path = Path(pcm(tmp_path, int(FUTURE), 16000))
    content = compute_sync_content_id('synthetic-uid', [str(path)])
    database.rows['users', 'synthetic-uid', 'deleted_conversations', 'original'] = {}
    result = {
        'new_memories': ['original'],
        'updated_memories': [],
        'failed_segments': 0,
        'total_segments': 1,
        'errors': [],
    }
    jobs.rows['content', f'synthetic-uid/{content}'] = {'status': 'completed', 'job_id': 'prior', 'result': result}

    def check(tx, uid, conversation_ids=(), expected_generation=None):
        return assert_batch_write_allowed(database, database.transaction(), uid, conversation_ids=conversation_ids)

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', check)
    response = send(http, tmp_path, None)
    assert response.status_code == 200, response.text
    assert response.json() == deleted_conversation_result(1)
    assert not staged
    assert set(table for table, key in jobs.rows) == {'content'}
    assert ('users', 'synthetic-uid', 'deleted_conversations', 'original') in reads


def test_live_source_deleted_after_admission_remains_an_artifact_and_projection_fence(source_privacy, tmp_path):
    http, jobs, database, staged, reads = source_privacy
    database.rows['users', 'synthetic-uid', 'conversations', 'live'] = {'id': 'live'}
    assert send(http, tmp_path, 'live').status_code == 202
    item = staged[0][0]
    database.rows['users', 'synthetic-uid', 'deleted_conversations', 'live'] = {}
    with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
        batch_artifact_authorize(SimpleNamespace(client=database), item)
    session = object.__new__(ProjectionSession)
    session.client = database
    session.binding = SimpleNamespace(owner_id='synthetic-uid', privacy_generation=0)
    session.job = {'capture_source_conversation_id': 'live'}
    session._privacy_fence_ids = None
    with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
        session.guard(database.transaction(), ['isolated-part'])


def test_source_deleted_during_staging_cannot_commit_recovery_jobs(source_privacy, tmp_path, monkeypatch):
    from utils.batch_pipeline import intake

    http, jobs, database, staged, reads = source_privacy
    database.rows['users', 'synthetic-uid', 'conversations', 'live'] = {'id': 'live'}
    original = intake.artifacts_for(jobs).stage_audio

    def stage(item, wav, *, record_origin):
        uri = original(item, wav, record_origin=record_origin)
        database.rows['users', 'synthetic-uid', 'deleted_conversations', 'live'] = {}
        return uri

    monkeypatch.setattr(intake, 'artifacts_for', lambda *a: SimpleNamespace(stage_audio=stage))

    def check(tx, uid, conversation_ids=(), expected_generation=None):
        return assert_batch_write_allowed(database, database.transaction(), uid, conversation_ids=conversation_ids)

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', check)
    response = send(http, tmp_path, 'live')
    assert response.status_code == 409, response.text
    assert not any(table in {'jobs', 'intakes', 'content'} for table, key in jobs.rows)


def test_unchanged_gpu_lease_checks_retained_source_on_cpu_compute_admission(monkeypatch):
    from tests.unit.test_batch_pipeline_admission import setup, tokens, authorize

    jobs, queue, lease, reserve = setup(monkeypatch)
    jobs.rows['jobs', 'segment']['capture_source_conversation_id'] = 'deleted-original'
    observed = []

    def check(tx, uid, conversation_ids=(), expected_generation=None):
        observed.extend(conversation_ids)
        if 'deleted-original' in conversation_ids:
            raise BatchPrivacyBlocked('conversation_deleted')
        return 0

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', check)
    answer = authorize(jobs, tokens(lease), now=1)
    assert 'deleted-original' in observed
    assert answer['allowed'] == []
    assert answer['held_reason']['segment'] == 'privacy_blocked'
    reserve.assert_not_called()


def test_privacy_source_round_trips_without_changing_ordinary_worker_envelopes():
    from dataclasses import replace
    from utils.batch_pipeline.contracts import WorkItem, Priority

    ordinary = WorkItem('segment', 'owner', 1, 'gs://test/audio', 1, Priority(0))
    assert 'capture_source_conversation_id' not in ordinary.to_dict(include_nulls=True)
    isolated = replace(ordinary, capture_source_conversation_id='original')
    assert WorkItem(**isolated.to_dict()).capture_source_conversation_id == 'original'
    assert isolated.conversation_id is None
