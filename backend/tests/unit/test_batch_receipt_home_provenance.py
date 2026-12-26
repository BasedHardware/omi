"""Admitted WAL provenance reaches Home without changing the receipt id used by sync assignment."""

from pathlib import Path

import pytest

from routers import sync as router
from utils.batch_pipeline import projection
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem
from utils.sync import live_overlap
from tests.unit.test_batch_pipeline_audio import pcm
from tests.unit.test_sync_future_recovery_admission import admission as admission, anchors as anchors, client as client
from tests.unit.test_sync_capture_time_skew import _default_skew as _default_skew  # pyright: ignore[reportPrivateUsage]


@pytest.fixture(autouse=True)
def ordinary_intake_for_synthetic_audio(monkeypatch):
    # These fixtures use silent audio to exercise ordinary STT admission.
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')


@pytest.mark.parametrize('runs', [('shared', 'shared'), ('left', 'right')])
def test_projected_parts_keep_only_their_proven_relative_clock(admission, tmp_path, monkeypatch, runs):
    from utils.batch_pipeline.projection_parts import split_result

    client, store, _, staged = admission
    monkeypatch.setenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', 'false')
    files = []
    for i, run in enumerate(runs):
        stamp = int(router.time.time()) - 90 + i
        name = f'audio_omi_pcm16_16000_clke{run}_{stamp}.bin'
        files.append(('files', (name, Path(pcm(tmp_path, stamp, 16000)).read_bytes(), 'application/octet-stream')))
    response = client.post(
        '/v2/sync-local-files', headers={'X-App-Platform': 'ios', 'X-Device-Id-Hash': 'abcd1234'}, files=files
    )
    assert response.status_code == 202
    assert len(staged) == 2
    rows = []
    for seed, _ in staged:
        item = WorkItem.from_dict(store.rows['jobs', seed.segment_id])
        binding = ProjectionBinding(item.owner_id, 'job', 'content', (item.segment_id,))
        payload = {
            'audio_seconds': 1,
            'speech_seconds': 1,
            'speech_spans': [{'start': 0, 'end': 1}],
            'words': [{'word': 'Synthetic speech.', 'timestamp': [0, 1]}],
            'diarization': {'turns': [{'start': 0, 'end': 1, 'speaker': 'SPEAKER_00'}]},
        }
        [(part, part_payload)] = split_result(item, payload)
        row = projection.build_incoming(part, binding, part_payload, receipt_source=item)
        rows.append(row)

    left, right = rows
    assert left['v3_receipt_file'] != right['v3_receipt_file']
    assert left['id'] != right['id'] and left['sync_clock_run'] != right['sync_clock_run']
    assert not live_overlap.compatible_capture(left, right)
    if runs[0] == runs[1]:
        assert left['v3_receipt_run'] == right['v3_receipt_run']
    else:
        assert all('v3_receipt_run' not in row for row in rows)


def test_relative_upload_anchor_requires_one_device_run_and_one_time_basis(monkeypatch):
    from utils.sync.clock_run import ESTIMATED_POLICY
    from utils.sync.receipt_provenance import upload_run
    from utils.sync.receipt_clock import POLICY

    paths = ['audio_clkerun1_1700000000.bin', 'audio_clkerun1_1700000002.bin']
    context = {'capture_clock_policy': ESTIMATED_POLICY}
    key = upload_run('file-set', 'device', paths, context)
    assert key and key == upload_run('file-set', 'device', paths[::-1], context)
    assert key != upload_run('other-set', 'device', paths, context)
    assert key != upload_run('file-set', 'other-device', paths, context)
    assert not upload_run('file-set', None, paths, context)
    assert not upload_run('file-set', 'device', paths + ['audio_1700000004.bin'], context)
    assert not upload_run('file-set', 'device', paths, {'capture_clock_policy': POLICY})
    assert not upload_run('file-set', 'device', paths, {**context, 'retained_capture_offsets_by_name': {paths[0]: 2}})
    monkeypatch.setenv('CONVERSATIONS_V3_ABSORB_LATE_SPEECH', 'off')
    assert not upload_run('file-set', 'device', paths, context)
