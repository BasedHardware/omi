"""The router must exclude unsafe new uploads before reserving batch ownership."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.policy import BatchUnitPolicy
from services import summary_debt_repair  # noqa: F401 - initialize the router harness dependency at collection
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
)
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import intake, live_upload
from utils.batch_pipeline.live_upload import RecordUploadRoute
from utils.sync import final_pass_rehome
from utils.sync.final_pass_rehome import RehomeOutcome
from utils.sync.legacy_dark import LegacySyncMode

UID, CID = 'test-uid', 'synthetic-conversation'
USER = ('users', UID)
CONVERSATION = (*USER, 'conversations', CID)


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.delenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', raising=False)
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_ELIGIBILITY_ENABLED', 'false')
    monkeypatch.setattr(
        StrictFirestoreSnapshot,
        'update_time',
        property(lambda self: (self._data or {}).get('_test_revision')),
        raising=False,
    )


def setup(monkeypatch, language, *, owner=None, single=False, user_language='en', profile=None):
    row = {'status': 'completed', 'language': language, '_test_revision': 1}
    if owner:
        row['record_lane_owner'] = owner
    user = {'language': user_language, 'transcription_preferences': {'single_language_mode': single}}
    if profile is not None:
        user['live_stt_language_sessions_v2'] = profile
    client = StrictFirestore({USER: user, CONVERSATION: row})
    store = MemoryStore()
    store.client, store.namespace = client, 'batch_pipeline_dev'
    claims = []

    def claim(uid, cid, selected, expected, *, firestore_client):
        assert (uid, cid, expected) == (UID, CID, 1) and firestore_client is client
        claims.append(selected)
        client.rows[CONVERSATION]['record_lane_owner'] = selected
        return 2

    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(live_upload, 'claim_record_lane_owner', claim)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *_: store)
    policy = BatchUnitPolicy(batch_enabled=True, live_admission_enabled=True, live_record_enabled=False)
    return SimpleNamespace(client=client, store=store, claims=claims, policy=policy)


async def route(world, mode):
    return await live_upload.registered_record_response(
        uid=UID,
        conversation_id=CID,
        content_id='new',
        paths=[],
        source='omi',
        client_device_id=None,
        policy=world.policy,
        legacy_mode=mode,
    )


@pytest.mark.parametrize('mode', list(LegacySyncMode))
@pytest.mark.parametrize('language,single', [('en', False), ('auto', True)])
async def test_supported_context_or_single_preference_can_still_claim_batch(monkeypatch, mode, language, single):
    world = setup(monkeypatch, language, single=single)
    assert await route(world, mode) is RecordUploadRoute.BATCH
    assert world.claims == ['batch_sync_v1']


# A multi-language owner whose live speech is mostly Mandarin (live STT labels it 'ja').
MANDARIN_PROFILE = [{'en': 4, 'ja': 21}, {'ja': 33}, {'en': 17, 'ja': 30}]


@pytest.mark.parametrize(
    'mode, switch, expected',
    [
        # Legacy on: the record lane has no sampler, so a profiled 'en' pin goes to legacy multilingual STT.
        (LegacySyncMode.ON, None, 'legacy_final_pass_v1'),
        (LegacySyncMode.ON, 'false', 'batch_sync_v1'),  # kill switch: the pin is trusted again
        # Draining/dark never read the preference: the new owner is batch, as for any exclusion.
        (LegacySyncMode.DRAINING, None, 'batch_sync_v1'),
        (LegacySyncMode.DARK, None, 'batch_sync_v1'),
    ],
)
async def test_multilingual_profile_new_owner(monkeypatch, mode, switch, expected):
    if switch is not None:
        monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', switch)
    else:
        monkeypatch.delenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', raising=False)
    world = setup(monkeypatch, 'en', profile=MANDARIN_PROFILE)
    routed = await route(world, mode)
    assert world.claims == [expected]
    assert routed is (RecordUploadRoute.LEGACY if expected == 'legacy_final_pass_v1' else RecordUploadRoute.BATCH)


@pytest.mark.parametrize('mode', list(LegacySyncMode))
async def test_prior_batch_receipt_precedes_a_new_owner_exclusion_without_writes(monkeypatch, mode):
    world = setup(monkeypatch, 'auto')
    world.store.rows['content', f'{UID}/new'] = {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_prior'}
    before = deepcopy(world.store.rows), deepcopy(world.client.rows)
    assert await route(world, mode) is RecordUploadRoute.BATCH
    assert not world.claims
    assert (world.store.rows, world.client.rows) == before


@pytest.mark.parametrize('mode', [LegacySyncMode.DRAINING, LegacySyncMode.DARK])
@pytest.mark.parametrize('language', ['auto', 'ja'])
async def test_unsupported_legacy_owner_rehomes_when_legacy_is_unavailable(monkeypatch, mode, language):
    world = setup(monkeypatch, language, owner='legacy_final_pass_v1')
    rehome = Mock(return_value=RehomeOutcome.REHOMED)
    monkeypatch.setattr(final_pass_rehome, 'upload_rehome', rehome)
    assert await route(world, mode) is RecordUploadRoute.BATCH
    rehome.assert_called_once()


@pytest.mark.parametrize('mode', [LegacySyncMode.DRAINING, LegacySyncMode.DARK])
@pytest.mark.parametrize('language', ['auto', 'ja', 'multi', 'und'])
async def test_new_unsupported_owner_has_batch_path_in_retirement(monkeypatch, mode, language):
    world = setup(monkeypatch, language)
    assert await route(world, mode) is RecordUploadRoute.BATCH
    assert world.claims == ['batch_sync_v1']


async def test_supported_legacy_owner_still_rehomes_in_dark(monkeypatch):
    world = setup(monkeypatch, 'en', owner='legacy_final_pass_v1')
    rehome = Mock(return_value=RehomeOutcome.REHOMED)
    monkeypatch.setattr(final_pass_rehome, 'upload_rehome', rehome)
    assert await route(world, LegacySyncMode.DARK) is RecordUploadRoute.BATCH
    rehome.assert_called_once()


@pytest.mark.parametrize('disabled', [False, True])
@pytest.mark.parametrize('mode', list(LegacySyncMode))
async def test_existing_batch_owner_and_kill_switch_never_read_new_preferences(monkeypatch, disabled, mode):
    if disabled:
        monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'false')
    world = setup(monkeypatch, 'auto', owner=None if disabled else 'batch_sync_v1')
    original = StrictFirestoreDocument.get

    def get(ref, *args, **kwargs):
        assert ref.path != f'users/{UID}', 'rollback/existing owner performed new preference IO'
        return original(ref, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    assert await route(world, mode) is RecordUploadRoute.BATCH
    assert world.claims == (['batch_sync_v1'] if disabled else [])
