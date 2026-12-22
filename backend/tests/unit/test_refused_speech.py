"""SCA-9435: the refused-upload speech count, through the upload route. It may only count."""

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import struct
from time import time

import numpy as np
import pytest

from config import batch_pipeline_refused_speech as config
from tests.unit.test_record_wal_handoff import ROW_PATH, UID, world  # noqa: F401
from tests.unit.test_record_wal_rollover import (
    CID,
    INTAKE,
    LATEST,
    ORIGIN,
    UNIT,
    client,  # noqa: F401
    rollover,  # noqa: F401
)
from tests.unit.test_record_wal_settle import RATE, voice
from utils.batch_pipeline import refused_speech as measure
from utils.sync.capture_manifest import issue_capture_manifest


def packed(samples):
    pcm = np.asarray(samples, dtype='<i2').tobytes()
    return b''.join(struct.pack('<I', 320) + pcm[i : i + 320] for i in range(0, len(pcm), 320))


def totals():
    return {
        tuple(sample.labels.values()): sample.value
        for metric in (measure.seconds, measure.files)
        for sample in next(iter(metric.collect())).samples
        if sample.name.endswith('_total') and sample.value
    }


def added(before):
    return {key: round(value - before.get(key, 0), 2) for key, value in totals().items() if value != before.get(key)}


@pytest.fixture
def refused(rollover, client, monkeypatch):  # noqa: F811
    rollover.start = int(time()) - 7200
    rollover.rows[UNIT].update(capture_at=float(rollover.start), duration_seconds=4.0)
    rollover.seen, rollover.dirs, rollover.markers = [], [], set()
    rollover.generations = lambda: [dict(rollover.rows[ROW_PATH], id=CID)]
    monkeypatch.setattr(config, 'SAMPLE_PERCENT', 100)
    monkeypatch.setattr(measure, 'get_recording_generations', lambda *a, **kw: rollover.generations())
    monkeypatch.setattr(measure, '_plan_class', lambda uid, now: 'paid')

    def claim(content_id):
        new = content_id not in rollover.markers
        rollover.markers.add(content_id)
        return new

    def detector(pcm):
        rollover.seen.append(len(pcm) / 2 / RATE)
        return [{'start': 0.0, 'end': 1.5, 'duration': 1.5}]

    def inline(executor, fn, tmpdir, *args):
        rollover.dirs.append(Path(tmpdir.name))
        fn(tmpdir, *args)

    monkeypatch.setattr(measure, 'claim_refused_speech_marker', claim)
    monkeypatch.setattr(measure, 'offline_pcm_speech_segments', detector)
    monkeypatch.setattr(measure, 'submit_with_context', inline)

    def post(seconds=10.0, sid=ORIGIN):
        name, body = f'audio_omi_pcm16_16000_1_fs160_{rollover.start}.bin', packed(voice(seconds, seed=3))
        claims = [dict(name=name, sha256=hashlib.sha256(body).hexdigest())]
        before = deepcopy(rollover.rows)
        response = client.post(
            '/v2/sync-local-files',
            params=dict(conversation_id=CID, recording_session_id=sid),
            headers={
                'X-App-Platform': 'android',
                'X-Device-Id-Hash': '12345678',
                'X-Omi-Sync-Capture-Manifest': issue_capture_manifest(UID, 'android_12345678', CID, claims),
            },
            files=[('files', (name, body, 'application/octet-stream'))],
        )
        assert response.status_code == 409
        # A deleted or opted-out target is refused by the privacy check, before the measurement is reached.
        assert response.json()['code'] in ('record_capture_conflict', 'record_capture_privacy_blocked')
        assert rollover.rows == before
        assert not any(path.exists() for path in rollover.dirs) and measure._slot.acquire(blocking=False)
        measure._slot.release()
        return response

    rollover.send = post
    return rollover


def test_counts_uncovered_speech_once_and_removes_its_copy(refused):
    before = totals()
    refused.send()
    assert refused.seen == [6.0]  # only the part no finished unit covers reaches the detector
    assert added(before) == {
        ('paid', 'new', 'covered'): 4.0,
        ('paid', 'new', 'speech'): 1.5,
        ('paid', 'new', 'non_speech'): 4.5,
        ('measured',): 1.0,
    }
    before = totals()
    refused.send()
    assert added(before) == {('repeat',): 1.0} and len(refused.dirs) == 2


def test_audio_held_by_a_neighbor_conversation_is_covered(refused):
    neighbor = 'neighbor'
    record, segment = measure.record_identity(UID, neighbor)
    namespace = UNIT[0].removesuffix('_jobs')
    refused.rows[namespace + '_intakes', 'bp_' + record] = dict(segment_ids=[segment])
    refused.rows[namespace + '_jobs', segment] = dict(
        state='committed', capture_at=refused.start + 4.0, duration_seconds=6.0
    )
    own = dict(refused.rows[ROW_PATH], id=CID)
    refused.generations = lambda: [own, dict(own, id=neighbor)]
    before = totals()
    refused.send()
    assert not refused.seen and added(before) == {('paid', 'new', 'covered'): 10.0, ('measured',): 1.0}


@pytest.mark.parametrize(
    'path, change',
    [
        (ROW_PATH, dict(deleted=True)),
        (ROW_PATH, dict(discarded=True)),
        (ROW_PATH, dict(is_locked=True)),
        (ROW_PATH, dict(sync_merged_into='elsewhere')),
        (ROW_PATH, dict(private_cloud_sync_enabled=False)),
        (ROW_PATH, dict(external_data=dict(recording_origin_id='other', recording_session_id=LATEST))),
        (ROW_PATH, dict(client_device_id='android_other')),
        (UNIT, dict(state='queued')),
        (INTAKE, dict(segment_ids=[])),
    ],
)
def test_restricted_or_unclear_record_reaches_no_detector(refused, path, change):
    refused.rows[path].update(change)
    before = totals()
    refused.send()
    assert not refused.seen and set(added(before)) <= {('unclear',), ('failed',)}


@pytest.mark.parametrize('case', ['switch', 'sample', 'busy', 'marker', 'detector', 'submit'])
def test_off_busy_or_failing_never_changes_the_answer(refused, monkeypatch, case):
    expected = refused.send().json()
    refused.markers.clear()
    refused.seen.clear()

    def broken(*args, **kwargs):
        raise RuntimeError('unavailable')

    if case == 'switch':
        monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    elif case == 'sample':
        monkeypatch.setattr(config, 'SAMPLE_PERCENT', 0)
    elif case == 'busy':
        monkeypatch.setattr(measure, '_slot', type(measure._slot)(1))
    else:
        name = dict(marker='claim_refused_speech_marker', detector='offline_pcm_speech_segments').get(case)
        monkeypatch.setattr(measure, name or 'submit_with_context', broken)
    before = totals()
    if case == 'busy':
        original = measure.launch

        async def while_busy(**kwargs):
            assert measure._slot.acquire(blocking=False)
            try:
                await original(**kwargs)
            finally:
                measure._slot.release()

        monkeypatch.setattr(measure, 'launch', while_busy)
    assert refused.send().json() == expected
    assert not refused.seen
    outcome = {'busy': ('busy',), 'switch': None, 'sample': None}.get(case, ('failed',))
    assert added(before) == ({outcome: 1.0} if outcome else {})


def test_one_percent_of_uploads_and_stable_across_retries():
    keys = [f'content-{n}' for n in range(20000)]
    chosen = [key for key in keys if config.refused_speech_selected(key)]
    assert 140 < len(chosen) < 260 and chosen == [key for key in keys if config.refused_speech_selected(key)]


@pytest.mark.parametrize(
    'spans, holes',
    [
        ([], [(0, 10)]),
        ([(0, 10)], []),
        ([(-5, 4), (3, 6)], [(6, 10)]),
        ([(1.5, 9)], []),  # clock drift: holes under two seconds are not missing audio
        ([(12, 20)], [(0, 10)]),
    ],
)
def test_uncovered(spans, holes):
    assert measure.uncovered(0, 10, spans) == holes


def test_plan_classes(monkeypatch):
    now = datetime.now(timezone.utc).timestamp()
    record = dict(plan='basic', trial_end=None)
    promo = {}

    class Users:
        get_user_subscription = staticmethod(lambda uid, read_only: measure_subscription(record))
        get_user_subscription_promo = staticmethod(lambda uid: promo or None)
        normalize_subscription_promo = staticmethod(lambda value: value)

    def measure_subscription(fields):
        from models.users import Subscription

        return Subscription(**fields)

    monkeypatch.setattr(measure, 'users_db', Users)
    assert measure._plan_class(UID, now) == 'free'
    record['plan'] = 'unlimited'
    assert measure._plan_class(UID, now) == 'paid'
    record['trial_end'] = int(now) + 60
    assert measure._plan_class(UID, now) == 'trial_promo'
    record.update(plan='basic', trial_end=None)
    promo['expires_at'] = int(now) + 60
    assert measure._plan_class(UID, now) == 'trial_promo'
