"""Legacy worker requests keep their private audience and off responses."""

from dataclasses import replace
import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from diarizer import batch_pipeline
from tests.unit.test_batch_pipeline_worker import setup_worker, item
from routers import batch_pipeline as router
from utils import cloud_tasks
from utils.batch_pipeline import compute_client


def test_shadow_client_uses_existing_recovery_role_and_oidc_audience(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_SHADOW_RECOVERY_API_URL', 'https://recovery.invalid')
    monkeypatch.setenv('BATCH_PIPELINE_API_URL', 'https://admission.invalid')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    token = Mock(return_value='synthetic-token')
    monkeypatch.setattr(compute_client, 'fetch_id_token', token)
    client = compute_client.shadow_from_env()
    client._send = Mock(return_value=io.BytesIO(b'{"status":"failed_held"}'))
    assert client.shadow_recover('sh_unit') == {'status': 'failed_held'}
    request = client._send.call_args.args[0]
    assert request.full_url == 'https://recovery.invalid/v2/batch-pipeline/shadow-recover'
    assert json.loads(request.data) == {'stage': 'dev', 'segment_id': 'sh_unit'}
    assert token.call_args.args[1] == 'https://recovery.invalid'


@pytest.mark.parametrize('path', ['shadow-recover', 'shadow-project'])
def test_shadow_endpoint_uses_recovery_audience_with_gpu_principal(monkeypatch, path):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', 'https://recovery.invalid')
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT', 'synthetic-worker@example.invalid')
    verify = Mock(return_value=1)
    monkeypatch.setattr(cloud_tasks, 'verify_configured_cloud_tasks_oidc', verify)
    assert router.verify_worker(SimpleNamespace(url=SimpleNamespace(path='/v2/batch-pipeline/' + path))) == 1
    assert verify.call_args.kwargs['audience'] == 'https://recovery.invalid'
    assert verify.call_args.kwargs['invoker_sa'] == 'synthetic-worker@example.invalid'


def test_retired_worker_requests_keep_off_outcomes(monkeypatch):
    monkeypatch.setattr(router, 'current_stage', lambda: 'dev')
    with pytest.raises(HTTPException) as mismatch:
        router.shadow_recover(router.RedriveRequest(stage='prod', segment_id='synthetic'))
    assert mismatch.value.status_code == 409
    args = dict(stage='dev', segment_id='synthetic')
    assert router.shadow_recover(router.RedriveRequest(**args)) == {'status': 'held'}
    assert router.shadow_project(router.ShadowProjectionRequest(**args, payload={})) == {'status': 'not_eligible'}


def test_shadow_empty_asr_cannot_increment_live_fallback_metrics(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED', 'true')
    fallback = Mock()
    monkeypatch.setattr(batch_pipeline, 'record_fallback', fallback)
    worker, _, _, _, _, _ = setup_worker(recover_words=lambda *args: [])
    worker.words.transcribe_batch = lambda samples: [[] for _ in samples]
    worker.process_batch([replace(item(), shadow=True)])
    fallback.assert_not_called()
