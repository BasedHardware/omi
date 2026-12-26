"""Experiment declared_unsupported_language_route on a real Firestore (the emulator), off against on.

Two accounts in one database upload the same audio through the real ``accept_upload``. Both are
multilingual-profile users (recent live speech in Japanese) who declare Japanese and have no legacy sync.
One is admitted to the experiment, the other is not.

Real: intake, the admission transaction, the scheduler's queues, the provider-STT outbox row, the vendor stage's
custody protocol, the ordered merge, the projection into a conversation, encrypted staging, the language
resolver. Synthetic: the two vendor HTTP calls (language detection and transcription), the object store, the
wake transport, the funding answers for a probe and the experiment's rule (answered per account, as the flag
store would). Identities and audio are synthetic; Firestore is loopback only.
"""

import json
import os
import struct
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

pytestmark = pytest.mark.integration

FLAG = 'declared_unsupported_language_route'
JAPANESE_PROFILE = [{'en': 4, 'ja': 21}, {'ja': 33}, {'en': 17, 'ja': 30}]


@pytest.fixture(autouse=True)
def ordinary_intake_for_synthetic_audio(monkeypatch):
    # These fixtures use silent audio to exercise ordinary STT admission.
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')
    # The language probe takes the speech in a unit, so the speech check has to hear these clips as spoken.
    from utils.stt import local_vad

    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', lambda pcm: [{'start': 0, 'end': len(pcm) / 32000}])


@pytest.fixture
def world(tmp_path, monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('owned loopback emulator required; no cloud fallback')
    import fakeredis
    from config import reliability_experiments
    from database import _client, conversations, llm_usage
    from database.batch_pipeline_store import FirestoreStore
    from database.outbox_provider_stt import FirestoreProviderSttOutbox
    from tests.unit.test_batch_pipeline_artifacts import ObjectClient
    from utils import fair_use, funded_processing, stt_cap_dispatch
    from utils.batch_pipeline import intake
    from utils.batch_pipeline.artifact_policy import create_artifact_store

    # Imported before the vendor HTTP client is replaced below: these modules read httpx types at import.
    from utils.batch_pipeline import merge, projection, provider_stt  # noqa: F401
    from utils.stt import batch_language
    from utils.sync import reprocess
    from utils.sync.legacy_dark import LegacySyncMode

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-never-sent')
    for name in (
        reliability_experiments.ENV,
        'BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED',
        'BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED',
        'BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED',
        'STT_PRERECORDED_LANGUAGE_GUARD_ENABLED',
    ):
        monkeypatch.delenv(name, raising=False)
    client = firestore.Client(project=f'demo-declared-route-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    store = FirestoreStore(f'batch_pipeline_test_{uuid4().hex}', firestore_client=client)
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *a, **kw: 'pro')
    monkeypatch.setattr(fair_use, 'redis_client', fakeredis.FakeRedis())
    monkeypatch.setattr(fair_use, 'FAIR_USE_ENABLED', True)
    for name in (
        'invalidate_people_stats_cache',
        '_sync_conversation_search_index',
        '_delete_conversation_search_index',
    ):
        monkeypatch.setattr(conversations, name, lambda *a, **kw: None)
    monkeypatch.setattr(
        conversations,
        'get_conversation',
        lambda owner, cid: client.collection('users')
        .document(owner)
        .collection('conversations')
        .document(cid)
        .get()
        .to_dict(),
    )
    monkeypatch.setattr(reprocess, '_enqueue', lambda row: None)
    artifacts = create_artifact_store(
        store, ObjectClient(), 'synthetic-batch-bucket', b'synthetic-master-key-0123456789012345'
    )
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *a, **kw: store)
    monkeypatch.setattr(intake, 'artifacts_for', lambda _: artifacts)
    # Neither owner has legacy sync any more (draining or dark is where the vendor route exists).
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid=None: LegacySyncMode.DARK)

    # The provider-STT outbox on the same database; only the wake transport is recorded instead of sent.
    wakes: list = []
    outbox = FirestoreProviderSttOutbox(
        client,
        create_wake=lambda row_id, token, at: wakes.append((row_id, token)),
        collection=f'{store.namespace}_provider_stt_outbox',
    )
    monkeypatch.setattr(intake, 'outbox_for', lambda kind: outbox)

    # The language probe: the self gate is out of the cohort, the vendor answers Japanese. Funding says yes.
    monkeypatch.setattr(batch_language, 'language_gate_shadow_enabled', lambda: False)
    self_gate = Mock(return_value=None)
    monkeypatch.setattr(batch_language.language_gate, 'self_detect', self_gate)
    monkeypatch.setattr(batch_language, 'breaker_allows', lambda *_: True)
    monkeypatch.setattr(batch_language, 'record_breaker_success', lambda *_: None)
    monkeypatch.setattr(batch_language, 'record_vendor_burn', lambda *_: None)
    monkeypatch.setattr(funded_processing, 'consent_allows', lambda *a, **kw: True)
    monkeypatch.setattr(stt_cap_dispatch, 'sync_allowed', lambda *a, **kw: True)
    answer = Mock()
    answer.json.return_value = {'predicted_language_code': 'ja', 'confidence': 0.99}
    http = MagicMock()
    http.__enter__.return_value = http
    http.post.return_value = answer
    monkeypatch.setattr(batch_language.httpx, 'Client', Mock(return_value=http))

    # The experiment's rule, per account, with the reads recorded.
    admitted_accounts: set = set()
    reads: list = []

    def resolver(key, uid):
        if key != FLAG:
            return False  # other experiments read their own rules on this path; all off here
        reads.append((key, uid))
        return uid in admitted_accounts

    async def warmer(uid):
        return None

    monkeypatch.setattr(reliability_experiments, '_resolver', resolver)
    monkeypatch.setattr(reliability_experiments, '_warmer', warmer)

    def account(*, admitted: bool, language='ja', conversation_language=None, profile=JAPANESE_PROFILE):
        uid = f'synthetic-declared-{"on" if admitted else "off"}-{uuid4().hex}'
        user = client.collection('users').document(uid)
        user.set(
            {
                'data_protection_level': 'standard',
                'private_cloud_sync_enabled': False,
                'language': language,
                'transcription_preferences': {'single_language_mode': False},
                'live_stt_language_sessions_v2': profile,
            }
        )
        conversation_id = None
        if conversation_language is not None:
            conversation_id = uuid4().hex
            user.collection('conversations').document(conversation_id).set(
                {'id': conversation_id, 'language': conversation_language, 'created_at': time.time()}
            )
        if admitted:
            admitted_accounts.add(uid)
        return uid, conversation_id

    async def upload(uid, conversation_id=None):
        # Captured ten seconds ago: fresh audio, so nothing but the ordinary order rule stands before its text.
        path = tmp_path / f'{uuid4().hex}' / f'audio_omi_pcm16_16000_{int(time.time()) - 10}.bin'
        path.parent.mkdir()
        frame = b'\x01\x00' * 16000
        path.write_bytes((struct.pack('<I', len(frame)) + frame) * 4)
        probes_before = http.post.call_count
        response = await intake.accept_upload(
            uid=uid,
            job_id=uuid4().hex,
            content_id=uuid4().hex,
            paths=[str(path)],
            lane='fresh',
            recording_age_seconds=10,
            source='omi',
            should_lock=False,
            conversation_id=conversation_id,
            client_device_id=None,
            client_platform='ios',
            intake_context={'geolocation': None},
        )
        assert response is not None and response.status_code == 202, getattr(response, 'body', response)
        job_id = json.loads(response.body)['job_id']
        segments = store.run(lambda tx: tx.get('intakes', job_id))['segment_ids']
        jobs = [store.run(lambda tx, s=s: tx.get('jobs', s)) for s in segments]
        return SimpleNamespace(
            uid=uid, job_id=job_id, segments=segments, jobs=jobs, probes=http.post.call_count - probes_before
        )

    state = SimpleNamespace(
        client=client,
        store=store,
        artifacts=artifacts,
        outbox=outbox,
        wakes=wakes,
        reads=reads,
        self_gate=self_gate,
        account=account,
        upload=upload,
        intake=intake,
    )
    yield state
    client.close()


def staged_language(world, job):
    """The language proof frozen with the unit's encrypted staged audio (what a GPU worker would read)."""
    from utils.batch_pipeline.audio import read_context
    from utils.batch_pipeline.contracts import WorkItem

    context = read_context(world.artifacts.fetch_audio(WorkItem.from_dict(job)))
    return context['stt_language'], context['stt_language_evidence']


def gpu_leases(world, now):
    """Everything a GPU pull would lease right now, as segment ids."""
    from utils.batch_pipeline.scheduler import Scheduler

    scheduler, leased = Scheduler(world.store), []
    while True:
        pulled = scheduler.pull(now)
        if not pulled:
            return leased
        leased += [getattr(lease, 'segment_id', None) or lease.item.segment_id for lease in pulled]


@pytest.mark.asyncio
async def test_declared_japanese_goes_to_the_vendor_at_admission_when_on_and_to_the_gpu_as_multi_when_off(world):
    from utils.batch_pipeline.merge import OrderedMerge
    from utils.batch_pipeline.projection import Projector
    from utils.batch_pipeline.provider_stt import ProviderSttStage

    on_uid, _ = world.account(admitted=True)
    off_uid, _ = world.account(admitted=False)
    on = await world.upload(on_uid)
    off = await world.upload(off_uid)

    # --- Off (main): the declaration is dropped. 'multi' on the GPU route, and the unit is probed. ---
    assert len(off.jobs) == 1
    job = off.jobs[0]
    assert job['policy']['stt_route'] == 'parakeet' and job['policy']['provider_reason'] == 'none'
    assert job['policy']['provider_service'] == 'none'
    assert job['requires_compute_admission'] is True and 'stt_route' not in job
    assert job['state'] == 'ready'  # waiting in the GPU ring
    assert off.probes == 1  # one vendor language-detection call for its one unit
    # The probe heard Japanese and froze it with the unit: this is the unit a GPU worker refuses.
    assert staged_language(world, job) == ('ja', 'audio_lid')

    # --- On: the declaration is kept. Vendor route from admission, no probe, nothing for a GPU worker. ---
    assert len(on.jobs) == 1
    job = on.jobs[0]
    assert job['policy']['stt_route'] == 'provider'
    assert job['policy']['provider_reason'] == 'unsupported_language'
    assert job['policy']['provider_service'] == 'modulate'
    assert job['requires_compute_admission'] is False
    assert job['stt_route']['stt_route'] == 'provider' and job['stt_route']['language'] == 'ja'
    assert job['projection_binding']['language'] == 'ja'
    assert on.probes == 0 and not world.self_gate.called
    assert staged_language(world, job) == ('ja', 'declared')
    # Its outbox row was written in the admission transaction and its wake was handed over once.
    assert [row_id for row_id, _ in world.wakes] == on.segments
    outbox_rows = list(world.client.collection(f'{world.store.namespace}_provider_stt_outbox').stream())
    assert [row.id for row in outbox_rows] == on.segments and outbox_rows[0].to_dict()['owner_id'] == on_uid

    # The rule was read once per upload, for each account, and nothing else read it.
    assert world.reads == [(FLAG, on_uid), (FLAG, off_uid)]

    # --- The GPU ring holds the off account's unit only. ---
    now = time.time()
    assert gpu_leases(world, now) == off.segments

    # --- On, the rest of the chain: the vendor stage transcribes it, the merge commits it, text is written. ---
    vendor_calls = []

    def stt(item, language, inspected, *, service):
        vendor_calls.append((item.segment_id, language, service))
        return {
            'audio_seconds': 4.0,
            'speech_seconds': 2.5,
            'speech_spans': [{'start': 0.5, 'end': 3.0}],
            'words': [
                {'word': word, 'timestamp': [0.5 + index * 0.4, 0.8 + index * 0.4], 'speaker': 'SPEAKER_00'}
                for index, word in enumerate(['kyou', 'wa', 'kaigi', 'desu'])
            ],
            'diarization': {'turns': [{'start': 0.5, 'end': 3.0, 'speaker': 'SPEAKER_00'}]},
            'words_provider': service,
            'language': language,
            'recovery_version': 1,
        }

    stage = ProviderSttStage(
        world.store,
        world.artifacts,
        stt=stt,
        allowed=lambda *_: True,
        # 2.5 s of speech: above the short-speech skip threshold, so the vendor is called.
        inspect=lambda *_: (b'\0\0' * 64000, 4.0, [{'start': 0.5, 'end': 3.0}]),
    )
    segment = on.segments[0]
    assert stage.run(segment).outcome == 'done'
    assert stage.run(segment).outcome == 'done'  # a redelivery never calls the vendor again
    assert vendor_calls == [(segment, 'ja', 'modulate')]
    merge = OrderedMerge(world.store)
    assert merge.commit_next(on_uid, time.time())['segment_id'] == segment
    job = world.store.run(lambda tx: tx.get('jobs', segment))
    assert job['state'] == 'committed'
    # Never refused, never held: no worker failure, no quarantine, no recovery state.
    assert not job.get('worker_failure') and not job.get('recovery_state') and job['state'] != 'quarantined'
    projector = Projector(
        world.store, world.artifacts.load_result, fetch_audio=world.artifacts.fetch_audio, publish=lambda *a: None
    )
    result = projector.project(segment)
    assert result['failed_segments'] == 0 and len(result['new_memories']) == 1
    assert world.intake.durable_status(world.store, on_uid, on.job_id)['status'] == 'completed'
    written = [
        doc.to_dict() for doc in world.client.collection('users').document(on_uid).collection('conversations').stream()
    ]
    assert len(written) == 1
    assert written[0]['language'] == 'ja' and written[0]['status'] == 'completed' and not written[0]['discarded']
    assert written[0]['transcript_segments']  # the vendor's words, stored compressed
    # The off account's upload is still waiting for a GPU worker; nothing was written for it.
    assert world.intake.durable_status(world.store, off_uid, off.job_id)['status'] in ('queued', 'processing')
    assert not list(world.client.collection('users').document(off_uid).collection('conversations').stream())


@pytest.mark.asyncio
async def test_the_experiment_changes_no_other_upload(world):
    # Admitted accounts whose uploads are outside the rule: a supported conversation pin over a Japanese
    # preference (PR 26431's case), a supported declaration, and a Japanese speaker with no profile hits.
    pinned_uid, pinned_conversation = world.account(admitted=True, conversation_language='en')
    english_uid, _ = world.account(admitted=True, language='en')
    no_profile_uid, _ = world.account(admitted=True, profile=[])
    pinned = await world.upload(pinned_uid, pinned_conversation)
    english = await world.upload(english_uid)
    no_profile = await world.upload(no_profile_uid)

    for classified_on_audio in (pinned, english):
        job = classified_on_audio.jobs[0]
        assert job['policy']['stt_route'] == 'parakeet' and job['requires_compute_admission'] is True
        assert classified_on_audio.probes == 1
        assert staged_language(world, job) == ('ja', 'audio_lid')
    # No profile hits: the declaration was never dropped, so this upload already took the vendor route on main.
    job = no_profile.jobs[0]
    assert job['policy']['stt_route'] == 'provider' and job['policy']['provider_reason'] == 'unsupported_language'
    assert no_profile.probes == 0 and staged_language(world, job) == ('ja', 'declared')
    # None of the three read the rule.
    assert world.reads == []


@pytest.mark.asyncio
async def test_a_kept_conversation_declaration_binds_the_upload_to_that_conversation(world):
    # The conversation says Japanese, the user's preference is English: conversation first.
    uid, conversation_id = world.account(admitted=True, language='en', conversation_language='ja')
    other_uid, other_conversation = world.account(admitted=False, language='en', conversation_language='ja')
    on = await world.upload(uid, conversation_id)
    off = await world.upload(other_uid, other_conversation)
    assert on.jobs[0]['policy']['stt_route'] == 'provider' and on.probes == 0
    assert on.jobs[0]['conversation_id'] == conversation_id
    assert on.jobs[0]['projection_binding']['language'] == 'ja'
    assert off.jobs[0]['policy']['stt_route'] == 'parakeet' and off.probes == 1
    assert off.jobs[0]['conversation_id'] == other_conversation
