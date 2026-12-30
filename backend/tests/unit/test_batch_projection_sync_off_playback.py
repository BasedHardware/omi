"""SCA-9622: a unit admitted while cloud sync was on is transcribed after the owner turns sync off,
but never keeps playback audio.

David (2026-12-17): the toggle means "Store Audio on Cloud ... play them back later", not "stop
transcribing". The binding's ``private_cloud_sync_enabled`` is a snapshot from admission, so the
projection reads the owner's sync inside the assignment transaction before it asks for playback.
"""

from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.policy import ProjectionPolicy
from database.batch_pipeline_projection import ProjectionStore
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import owner_cloud_sync, projection
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.scheduler import owner_key

POLICY = ProjectionPolicy()
OWNER = 'synthetic-owner'
PLANNED = ({'id': 'synthetic-output', 'language': 'en'}, True, [{'id': 'survivor'}])


@pytest.fixture(autouse=True)
def _stage(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')


def _lane(user_sync: bool, *, binding_sync: bool = True):
    client = StrictFirestore()
    store = ProjectionStore(SimpleNamespace(client=client, namespace='sync_off_playback'))
    binding = ProjectionBinding(OWNER, 'job', 'content', ('head',), private_cloud_sync_enabled=binding_sync)
    work = WorkItem('head', OWNER, 1000, 'gs://synthetic/audio', 4, Priority.RECENT, privacy_generation=0)
    user = client.collection('users').document(OWNER)
    user.create({'data_protection_level': 'standard', 'private_cloud_sync_enabled': user_sync})
    result = {'outcome': 'success', 'result_uri': 'gs://synthetic/result'}
    store.ref('jobs', 'head').create(
        {
            **asdict(work),
            'projection_binding': asdict(binding),
            'result': result,
            'policy_parts': {'projection': POLICY.to_dict()},
        }
    )
    store.ref('results', 'head').create(
        {
            'protocol_version': 1,
            'segment_id': 'head',
            'owner_key': owner_key(OWNER),
            'capture_at': 1000,
            'committed_at': 1000,
            'previous_segment_id': None,
            'projection_state': 'pending',
            'result': result,
        }
    )
    store.ref('owners', owner_key(OWNER)).create({'projection_watermark': None})
    sync_content_ledger_ref(client, OWNER, binding.content_id).create(
        {
            'dispatch_protocol': 'batch_v1',
            'status': 'processing',
            'job_id': binding.job_id,
            'batch_pipeline': {'protocol_version': 1, 'namespace': store.store.namespace, 'segment_ids': ['head']},
        }
    )
    return SimpleNamespace(client=client, store=store, binding=binding, work=work)


def _assign(lane, content_assignment=True):
    session = lane.store.session('head', lane.binding, 2000, policy=POLICY)
    session.speech_seconds = 2.0
    session.content_assignment = content_assignment
    transaction = lane.client.transaction()
    session.prepare(transaction)
    return session.persist(transaction, PLANNED)


def _finish(lane, receipt, monkeypatch):
    from utils.sync import bridge

    monkeypatch.setattr(bridge, 'finish_sync_bridges', lambda uid, cid, **kwargs: cid)
    playback = Mock()
    projector = projection.Projector(lane.store.store, Mock(), projection_store=lane.store, playback=playback)
    monkeypatch.setattr(projector.store, 'settle_deleted_output', Mock())
    monkeypatch.setattr(projector.store, 'mark_enrichment', Mock())
    projector.finish_part(lane.work, lane.binding, receipt, None, policy=POLICY)
    return playback


def test_sync_off_owner_is_transcribed_without_playback_audio(monkeypatch):
    lane = _lane(user_sync=False)  # admitted while sync was on; the owner has since turned it off
    receipt = _assign(lane)
    # Transcribed: the content is assigned to its conversation and the receipt persists.
    assert receipt['state'] == 'persisted' and receipt['conversation_id'] == 'synthetic-output'
    assert receipt['audio_required'] is False
    _finish(lane, receipt, monkeypatch).assert_not_called()


def test_sync_on_owner_still_persists_playback(monkeypatch):
    lane = _lane(user_sync=True)
    receipt = _assign(lane)
    assert receipt['state'] == 'persisted' and receipt['audio_required'] is True
    _finish(lane, receipt, monkeypatch).assert_called_once_with(lane.work, 'synthetic-output')


def test_owner_without_the_field_keeps_the_sync_default():
    lane = _lane(user_sync=True)
    lane.client.rows[('users', OWNER)].pop('private_cloud_sync_enabled')
    assert _assign(lane)['audio_required'] is True


def test_sync_off_binding_never_reads_or_keeps_audio():
    lane = _lane(user_sync=True, binding_sync=False)
    assert _assign(lane)['audio_required'] is False


def test_assignment_without_the_live_read_fails_closed():
    # An assignment whose prepare did not read the owner's sync has no proof of it: no audio.
    lane = _lane(user_sync=True)
    assert _assign(lane, content_assignment=False)['audio_required'] is False


def test_the_live_read_belongs_to_its_own_transaction():
    lane = _lane(user_sync=True)
    session = lane.store.session('head', lane.binding, 2000, policy=POLICY)
    session.content_assignment = True
    first = lane.client.transaction()
    session.prepare(first)
    assert session.live_user_sync_enabled(first) is True
    assert session.live_user_sync_enabled(lane.client.transaction()) is False


@pytest.mark.parametrize(
    'user_sync, binding_sync, expected', [(True, True, True), (False, True, False), (True, False, False)]
)
def test_new_conversation_row_claims_sync_only_while_the_owner_has_it(user_sync, binding_sync, expected):
    lane = _lane(user_sync=user_sync, binding_sync=binding_sync)
    assert owner_cloud_sync.owner_cloud_sync(lane.client, lane.binding) is expected


def test_a_sync_off_binding_never_reads_the_owner():
    client = Mock()
    binding = ProjectionBinding(OWNER, 'job', 'content', ('head',), private_cloud_sync_enabled=False)
    assert owner_cloud_sync.owner_cloud_sync(client, binding) is False
    client.collection.assert_not_called()
