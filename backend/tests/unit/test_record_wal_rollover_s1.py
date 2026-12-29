"""Full S1 evidence must agree with the exact committed packets on either upload route."""

import hashlib
import json

import pytest

from config.policy import BatchUnitPolicy
from database.batch_pipeline_privacy import privacy_owner_key
from routers import sync as router
from tests.unit.test_record_wal_handoff import CID, UID, world  # noqa: F401
from tests.unit.test_record_wal_rollover import (
    rollover,  # noqa: F401
)
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from utils.batch_pipeline import live_upload as live

ROOT = '00000000-0000-0000-0000-000000000001'
HEADER = 'X-Omi-Capture-Evidence'


def claim(name, **changes):
    return (
        dict(
            name=name,
            capture_root=ROOT,
            clock_epoch=0,
            source_frame_start=1,
            frame_count=10,
            rate_hz=16000,
            codec='opus',
            channel='mono',
        )
        | changes
    )


def evidence(*claims):
    return {HEADER: json.dumps(dict(version=1, files=claims))}


def manifest(case):
    return case.pack.bucket.blobs[f'audio-outbox/{UID}/{CID}/pack/manifest.json']


def store(case, data):
    blob = manifest(case)
    blob.data = json.dumps(data).encode()
    blob.metadata['sha256'] = hashlib.sha256(blob.data).hexdigest()
    blob.size = len(blob.data)


@pytest.fixture
def archived(rollover):
    data = json.loads(manifest(rollover).data)
    for i, row in enumerate(data['frames']):
        row['source'] = dict(capture_root=ROOT, clock_epoch=0, source_frame=i)
    store(rollover, data)
    rollover.pack.metadata['capture_session_id'] = 'captured'
    return rollover


S1_OWNER_KEY = 'RECORD_WAL_ROLLOVER_S1_OWNER_KEY'


@pytest.fixture
def selected_s1(archived, monkeypatch):
    # Let the unsigned control discover its owner without a manifest snapshot.
    monkeypatch.setattr(router, 'ramp_admission_policy', lambda *a, **kw: BatchUnitPolicy(live_admission_enabled=True))
    # The synthetic owner is outside this nonzero cohort.
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '1')
    monkeypatch.setenv(S1_OWNER_KEY, privacy_owner_key(UID))
    assert live.packet_diff_mode(UID) == 'off'
    return archived
