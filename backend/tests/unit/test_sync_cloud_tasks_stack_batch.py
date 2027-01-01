"""Regression coverage for the batch gauntlet's scoped admission retry."""

from types import SimpleNamespace
from unittest.mock import Mock

import httpx

from testing.sync_cloud_tasks_stack import batch


def test_serving_kill_scenario_admission_retries_same_capture(monkeypatch, tmp_path):
    monkeypatch.setenv('OMI_SYNC_STACK_STATE_DIR', str(tmp_path))
    stack = Mock(spec=batch.BatchStack)
    stack.admission_url = 'http://127.0.0.1:8000'
    stack.control_dir = tmp_path
    stack.control_headers = {'X-Sync-Stack-Control': 'synthetic'}
    stack.firestore = Mock()
    (tmp_path / 'policy.json').write_text('{}')
    stack.owner_variants = 0
    stack.scenario_uid.return_value = 'synthetic-owner'
    stack.http = Mock()
    stack.http.post.side_effect = [
        httpx.Response(204),
        httpx.Response(200, json={'manifest': 'signed-manifest'}),
        httpx.Response(
            503,
            json={
                'code': 'sync_batch_unavailable',
                'detail': 'Sync is temporarily unavailable; retain local audio',
            },
        ),
        httpx.Response(202, json={'job_id': 'bp_capture', 'lane': 'fresh'}),
    ]
    stack.doc.side_effect = [
        {'owner_id': 'synthetic-owner', 'segment_ids': ['segment'], 'content_id': 'content'},
        {'policy': {}, 'requires_compute_admission': True, 'audio_uri': 'gs://synthetic/audio'},
    ]
    sleep = Mock()
    monkeypatch.setattr(batch, 'time', SimpleNamespace(sleep=sleep))

    upload = batch._upload(stack, 'batch-serving-killed', words='empty', admission_retry_delays=(1, 2, 4, 8, 15))

    assert upload.job_id == 'bp_capture'
    assert upload.segment_ids == ['segment']
    provenance, manifest, first_upload, retry = stack.http.post.call_args_list
    assert '/capture-provenance/' in provenance.args[0]
    assert manifest.args[0].endswith('/v2/sync-capture-manifest')
    assert first_upload == retry
    sleep.assert_called_once_with(1)


def test_shared_receipt_recording_stays_inside_one_clock_hour():
    """Capture packs split when the clock hour changes (`boundary` in utils/other/raw_audio.py)."""
    from testing.sync_cloud_tasks_stack.shared_receipt_case import _name_inside_one_hour

    hour = 1796936400  # 2026-12-10T21:00:00Z
    assert hour % 3600 == 0
    for second in range(3600):
        start = hour + second
        name, timestamp = _name_inside_one_hour(f'audio_omi_pcm16_16000_1_fs160_{start}.bin')
        last_frame = timestamp + 59.9  # 600 frames of 0.1 s
        assert timestamp // 3600 == last_frame // 3600, second
        assert name == f'audio_omi_pcm16_16000_1_fs160_{timestamp}.bin'
        assert start - timestamp in (0, 60)  # never later than asked: a future capture time is rejected

    # The red run: a start at 21:59:57Z split the first pack three seconds in.
    assert _name_inside_one_hour('audio_omi_pcm16_16000_1_fs160_1796939997.bin')[1] == 1796939937
    assert _name_inside_one_hour('audio_omi_pcm16_16000_1_fs160_1796939940.bin')[1] == 1796939940


def test_phone_stack_opts_in_only_for_local_go_admission(monkeypatch, tmp_path):
    from testing.phone_upload_stack.run import PhoneStack

    monkeypatch.setattr(batch.BatchStack, '_environment', lambda self: {'ADMIN_KEY': 'local-test-key'})
    stack = PhoneStack.__new__(PhoneStack)
    stack.clock = {}
    stack.go_dir = tmp_path
    stack.go = False
    assert 'ADMIN_KEY_AUTH_ENABLED' not in stack._environment()
    stack.go = True
    assert stack._environment()['ADMIN_KEY_AUTH_ENABLED'] == 'true'
