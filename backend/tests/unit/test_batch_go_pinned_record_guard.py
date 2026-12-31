"""A Go-pinned owner's native record or WAL handoff upload never becomes ordinary Go chunks.

batch-go-wire.md: a native record or WAL handoff stays on Python, and the Go
edge answers an unsupported class under a Go pin with the existing retryable
refusal. The base wire has no record or WAL boundary, so admitting such an
upload as ordinary Go chunks would transcribe audio the record lane already
owns a second time. The device keeps its WAL until durable custody is proven.
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.responses import JSONResponse

import pytest

from config.policy import BatchUnitPolicy
from database.batch_engine_pin import EnginePin
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from utils.batch_pipeline import go_session_intake, intake, vendor_route_contracts as contracts
from utils.sync.upload_response_attribution import attribute

OWNER = 'synthetic'
POLICY = BatchUnitPolicy(batch_enabled=True)
RECORD_OWNERS = ('batch_live_v1', 'batch_sync_v1', 'legacy_final_pass_v1')


def _pinned_intake(
    monkeypatch,
    target,
    admitted,
    reads,
    *,
    conversation_id='conversation',
    intake_context=None,
    replay=None,
    previous=None,
    user=None,
):
    store = MemoryStore()
    if previous:
        store.rows['content', f'{OWNER}/content'] = previous
        store.rows['conversations', f'{OWNER}/{conversation_id}'] = target
    monkeypatch.setattr(intake, 'current_stage', lambda: 'test')
    monkeypatch.setattr(intake, 'FirestoreStore', lambda namespace: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    monkeypatch.setattr(intake, 'requires_python_byok', lambda user: False)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda uid, **_: True)
    monkeypatch.setattr(
        go_session_intake.go_session, '_call', lambda *a, **k: pytest.fail('record upload reached the Go wire')
    )
    original_get = MemoryTransaction.get

    def get(tx, table, key):
        reads.append((table, key))
        return original_get(tx, table, key)

    monkeypatch.setattr(MemoryTransaction, 'get', get)

    def authorize(store, seed, *, snapshots):
        # The privacy walk loads the target row; the guard reads nothing more.
        snapshots['user'] = {'private_cloud_sync_enabled': True, **(user or {})}
        snapshots['conversations'] = {seed.conversation_id: target} if seed.conversation_id else {}
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    real_admit = go_session_intake.admit_session_upload

    async def admit(*args, unsupported, **kwargs):
        admitted.append(kwargs['record_owned'])
        if unsupported or kwargs['record_owned']:
            return await real_admit(*args, unsupported=unsupported, **kwargs)
        return JSONResponse(
            status_code=202, content={'job_id': 'bp_go_handle', 'status': 'queued', 'language': args[7]}
        )

    monkeypatch.setattr(intake, 'admit_session_upload', admit)

    async def record_router(**kwargs):
        pytest.fail('a Go-pinned owner reached the Python record router')

    return asyncio.run(
        intake.accept_upload(
            uid=OWNER,
            job_id='original',
            content_id='content',
            paths=['synthetic.bin'],
            lane='fresh',
            recording_age_seconds=None,
            source='omi',
            should_lock=False,
            conversation_id=conversation_id,
            client_device_id='device',
            client_platform='ios',
            intake_context=intake_context,
            routing_pin=EnginePin('go', 1),
            record_router=replay or record_router,
            decode=None if replay else lambda _: pytest.fail('record upload reached decoding'),
            policy=POLICY,
        )
    )


@pytest.mark.parametrize('owner', RECORD_OWNERS)
def test_go_pinned_upload_to_a_record_owned_conversation_is_refused_retryably(monkeypatch, owner):
    admitted, reads = [], []
    response = _pinned_intake(monkeypatch, {'record_lane_owner': owner, 'language': 'en'}, admitted, reads)
    assert response is not None
    assert response.status_code == 503
    assert json.loads(bytes(response.body))['code'] == 'sync_batch_unavailable'
    assert attribute(response) == ('503', 'sync_batch_unavailable', 'go_record_target', '-')
    assert response.headers['Retry-After'] == '30'
    assert admitted == [True]


def test_go_pinned_ordinary_upload_still_admits_to_go_with_no_extra_reads(monkeypatch):
    admitted, reads = [], []
    response = _pinned_intake(monkeypatch, {'language': 'en'}, admitted, reads)
    assert response is not None
    assert response.status_code == 202
    assert admitted == [False]
    # The guard uses the target row privacy authorization already loaded.
    assert reads == [('content', f'{OWNER}/content')]


@pytest.mark.parametrize(
    'target',
    [
        {},
        {'deleted': True, 'sync_merged_into': 'survivor'},
    ],
    ids=['missing-target', 'merged-donor-target'],
)
def test_go_pinned_cap_hold_with_missing_or_merged_target_is_deferred_before_go(monkeypatch, target):
    admitted, reads = [], []
    response = _pinned_intake(monkeypatch, target, admitted, reads, intake_context={'origin': 'cap_hold'})
    assert response is not None
    assert response.status_code == 503
    assert attribute(response) == ('503', 'sync_batch_unavailable', 'go_missing_target', '-')
    assert admitted == []
    assert reads == [('content', f'{OWNER}/content')]


@pytest.mark.parametrize(
    'conversation_id,target',
    [
        (None, {}),
        ('conversation', {'language': 'en'}),
    ],
    ids=['targetless-sync-hold', 'live-existing-target'],
)
def test_go_pinned_cap_hold_without_missing_target_still_admits_to_go(monkeypatch, conversation_id, target):
    admitted, reads = [], []
    response = _pinned_intake(
        monkeypatch,
        target,
        admitted,
        reads,
        conversation_id=conversation_id,
        intake_context={'origin': 'cap_hold'},
    )
    assert response is not None
    assert response.status_code == 202
    assert admitted == [False]


@pytest.mark.parametrize('raw', [None, 'false', 'off', 'invalid', 'true', '1', 'on'])
def test_external_replay_requires_explicit_opt_in_even_in_serve_mode(monkeypatch, raw):
    key = 'GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED'
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda uid: False)
    monkeypatch.setattr(go_session_intake, 'external_session_cohort_contains', lambda uid, **_: True)
    if raw is None:
        monkeypatch.delenv(key, raising=False)
    else:
        monkeypatch.setenv(key, raw)
    assert go_session_intake.external_record_enabled(OWNER, POLICY) is (raw in ('true', '1', 'on'))


def _enable_external(monkeypatch):
    monkeypatch.setenv('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', 'true')
    monkeypatch.setattr(go_session_intake, 'external_session_cohort_contains', lambda uid, **_: True)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda uid: False)


@pytest.mark.parametrize('previous', [None, {'record_content_id': 'record', 'dispatch_protocol': 'batch_v1'}])
def test_external_target_uses_record_handler_before_generic_ack_or_go(monkeypatch, previous):
    _enable_external(monkeypatch)
    target = {'record_lane_owner': 'batch_live_v1'}
    admitted = []
    expected = JSONResponse(status_code=202, content={'job_id': 'original'})
    route = AsyncMock(return_value=expected)
    assert _pinned_intake(monkeypatch, target, admitted, [], replay=route, previous=previous) is expected
    assert admitted == []
    assert route.await_args is not None
    assert route.await_args.kwargs['loaded_conversation'] == target
    assert route.await_args.kwargs['replay_pin'] == EnginePin('go', 1)


# Two recent live sessions mostly in Japanese: evidence that a supported pin is only the app language.
SPEAKS_JAPANESE = {'live_stt_language_sessions_v2': [{'en': 4, 'ja': 21}, {'ja': 33}]}


@pytest.mark.parametrize(
    'target, user, expected',
    [
        # A bilingual user with English set: Go's GPU worker must not transcribe the audio as English.
        ({}, {'language': 'en', **SPEAKS_JAPANESE}, 'multi'),
        ({'language': 'en'}, {'language': 'en', **SPEAKS_JAPANESE}, 'multi'),
        ({'language': 'de'}, {'language': 'ja', **SPEAKS_JAPANESE}, 'multi'),
        # Single-language mode is an explicit choice, and a profile without such speech is no evidence.
        (
            {},
            {'language': 'en', 'transcription_preferences': {'single_language_mode': True}, **SPEAKS_JAPANESE},
            'en',
        ),
        ({}, {'language': 'en', 'live_stt_language_sessions_v2': [{'en': 90, 'de': 30}] * 3}, 'en'),
        ({}, {'language': 'en-US'}, 'en-US'),
        # A declared language Parakeet cannot serve keeps its vendor route, profile or not.
        *(
            case
            for code in ('ja', 'hi', 'ar', 'he', 'zh-TW')
            for case in (({}, {'language': code}, code), ({}, {'language': code, **SPEAKS_JAPANESE}, code))
        ),
        ({'language': 'ja'}, {'language': 'en', **SPEAKS_JAPANESE}, 'ja'),
        # Nothing declared.
        ({}, {}, 'multi'),
        ({}, SPEAKS_JAPANESE, 'multi'),
    ],
)
def test_the_language_an_upload_carries_into_go(monkeypatch, target, user, expected):
    admitted, reads = [], []
    baseline, baseline_reads = [], []
    _pinned_intake(monkeypatch, target, baseline, baseline_reads)
    baseline_reads = list(baseline_reads)  # the second call reads through the first one's recorder
    response = _pinned_intake(monkeypatch, target, admitted, reads, user=user)
    assert response is not None and response.status_code == 202
    assert json.loads(bytes(response.body))['language'] == expected
    assert reads == baseline_reads  # decided from the documents authorization already loaded


@pytest.mark.parametrize(
    'switch', ['BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', 'BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED']
)
def test_the_profile_kill_switches_restore_the_declared_language_for_go(monkeypatch, switch):
    monkeypatch.setenv(switch, 'false')
    response = _pinned_intake(monkeypatch, {}, [], [], user={'language': 'en', **SPEAKS_JAPANESE})
    assert response is not None
    assert json.loads(bytes(response.body))['language'] == 'en'


def test_an_undeclared_go_upload_starts_on_the_gpu_so_a_failed_one_is_handed_over():
    # Only a chunk that starts on the GPU gets the worker's refusal and then both vendors
    # (backend-go sessionstore/handover.go). A vendor-routed 'multi' would have no second transcriber.
    path = Path(__file__).parents[2] / 'deploy/batch-pipeline/vendor_route_table.prod.json'
    table = contracts.RouteTable.from_dict(json.loads(path.read_text()))
    assert [option.route for option in contracts.capable_options(table, 'multi')] == ['gpu']
