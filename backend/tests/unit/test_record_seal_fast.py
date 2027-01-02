"""Necessary-condition proof, metadata I/O and closed reason contracts."""

from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils.batch_pipeline import live
from utils.batch_pipeline.record_barrier import validate_record_tail
from utils.batch_pipeline.record_seal_reasons import (
    PROOF_REASONS,
    TAIL_GAP_BUCKETS,
    proof_reason,
    proof_diagnostics,
    tail_gap_bucket,
)


def audio_client(pcm, metadata=None):
    reload = Mock()
    download = Mock(side_effect=lambda **kw: pcm)
    blob = SimpleNamespace(size=len(pcm), metadata=metadata or {}, reload=reload, download_as_bytes=download)
    return SimpleNamespace(bucket=lambda _: SimpleNamespace(blob=lambda *a, **kw: blob)), reload, download


@pytest.mark.parametrize('span', [None, {'sample_rate': 16000}])
def test_record_reader_reloads_once_and_preserves_metadata_and_rate(monkeypatch, span):
    monkeypatch.setattr(live, 'private_cloud_sync_bucket', 'synthetic')
    client, reload, download = audio_client(b'\x01\x00' * 8000, {'record_sample_rate': '8000', 'marker': 'kept'})
    chunk = {'path': 'chunks/synthetic/capture/a.pcm', 'generation': 7, 'timestamp': 100, 'span': span}
    units = list(live.retained_record_units('synthetic', 'capture', [chunk], client, b'x' * 32))
    reload.assert_called_once_with(if_generation_match=7, timeout=30, retry=None)
    download.assert_called_once_with(if_generation_match=7, timeout=60, retry=None)
    ref = units[0][2][0]
    assert ref['metadata']['marker'] == 'kept'
    assert ref['sample_rate'] == (16000 if span else 8000)
    assert units[0][1] == pytest.approx(0.5 if span else 15999 / 16000)


def chunks_for(starts, samples):
    return [
        {'path': f'chunks/synthetic/capture/{i}.pcm', 'generation': 1, 'timestamp': start, 'samples': size}
        for i, (start, size) in enumerate(zip(starts, samples))
    ]


@pytest.mark.parametrize(
    'message,reason',
    [
        ('retained capture tail not durable yet', 'tail_lagging'),
        ('retained capture not durable yet', 'tail_lost_or_unproven'),
        ('conflicting retained audio overlap', 'overlap_conflict'),
        ('retained capture checksum mismatch', 'decode_or_checksum'),
        ('retained capture reference budget exceeded', 'budget_limit'),
        ('retained capture finish missing', 'finish_missing'),
        ('registration refused', 'registration_refused'),
    ],
)
def test_reason_mapping_is_exact_and_closed(message, reason):
    assert proof_reason(ValueError(message)) == reason
    for private in ('A' * 28, 'private@example.invalid', 'users/private/conversations/private'):
        assert proof_reason(ValueError(message + private)) == 'other'
        assert private not in json.dumps({'proof_reason': proof_reason(ValueError(private))})
    assert reason in PROOF_REASONS


@pytest.mark.parametrize(
    'gap,bucket',
    [
        (-1, 'negative_or_unknown'),
        (0, 'under_1s'),
        (0.999999, 'under_1s'),
        (1, '1_to_5s'),
        (4.999999, '1_to_5s'),
        (5, '5_to_30s'),
        (29.999999, '5_to_30s'),
        (30, '30_to_120s'),
        (120, '30_to_120s'),
        (120.000001, 'over_120s'),
    ],
)
def test_tail_gap_boundaries(gap, bucket):
    assert tail_gap_bucket(datetime.fromtimestamp(200 + gap, timezone.utc), 200) == bucket
    assert bucket in TAIL_GAP_BUCKETS


@pytest.mark.parametrize('end', [float('nan'), float('inf'), float('-inf'), None])
def test_unknown_gap_stays_closed(end):
    assert tail_gap_bucket(datetime.fromtimestamp(200, timezone.utc), end) == 'negative_or_unknown'
    assert tail_gap_bucket(None, 200) == 'negative_or_unknown'
