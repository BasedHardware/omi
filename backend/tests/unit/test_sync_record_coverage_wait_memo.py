"""WAL-scoped negative coverage memo: real response and byte comparison path."""

import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import wave

import pytest
from utils.batch_pipeline.intake_support import start_response


from config.policy import BatchUnitPolicy
from database import sync_record_wait_cache as cache
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import live_upload
from utils.sync.content_id import compute_sync_content_id


@pytest.fixture(autouse=True)
def strict_coverage_rollback(monkeypatch):
    """These regressions exercise the strict path retained by the kill switch."""
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')


class ExpiringRedis:
    def __init__(self):
        self.now = 0
        self.rows = {}
        self.reads = 0
        self.writes = 0
        self.expiries = []

    def get(self, key):
        self.reads += 1
        value, deadline = self.rows.get(key, (None, 0))
        return value if self.now < deadline else None

    def set(self, key, value, *, ex, nx):
        assert nx and ex > 0
        if key in self.rows and self.now < self.rows[key][1]:
            return False
        self.rows[key] = (value, self.now + ex)
        self.expiries.append(ex)
        self.writes += 1
        return True


def wav(pcm):
    result = io.BytesIO()
    with wave.open(result, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(pcm)
    return result.getvalue()


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.delenv('SYNC_RECORD_COVERAGE_WAIT_MEMO', raising=False)
    monkeypatch.delenv('SYNC_RECORD_COVERAGE_WAIT_TTL_SECONDS', raising=False)
    monkeypatch.delenv('SYNC_RECORD_COVERAGE_WAIT_RETRY_AFTER_SECONDS', raising=False)
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-test-content-secret')
    redis = ExpiringRedis()
    monkeypatch.setattr(cache, '_marker_redis', redis)
    store = MemoryStore()
    uid, cid = 'synthetic-owner', 'synthetic-conversation'
    content, _ = live_upload.record_identity(uid, cid)
    job = dict(
        segment_id='segment-1',
        owner_id=uid,
        capture_at=100.0,
        audio_uri='gs://synthetic/record-1#1',
        duration_seconds=1.0,
        priority=0,
    )
    store.rows['intakes', 'bp_' + content] = {'segment_ids': ['segment-1']}
    store.rows['jobs', 'segment-1'] = job
    store.rows['content', f'{uid}/{content}'] = dict(dispatch_protocol='batch_v1', job_id='bp_' + content)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    counts = {'decode': 0, 'fetch': 0, 'artifacts': 0}
    record_pcm = b'\x01\x00' * 16000

    def decode(paths):
        counts['decode'] += 1
        for path in paths:
            yield SimpleNamespace(wav=wav(path.read_bytes()), capture_at=100.0, duration_seconds=1.0)

    def fetch(item):
        counts['fetch'] += 1
        return wav(record_pcm)

    def artifacts(*_):
        counts['artifacts'] += 1
        return SimpleNamespace(fetch_audio=fetch)

    monkeypatch.setattr(live_upload, 'decode_units', decode)
    monkeypatch.setattr(live_upload, 'artifacts_for', artifacts)
    monkeypatch.setattr(live_upload, 'durable_status', lambda *_: {'status': 'processing'})
    monkeypatch.setattr(live_upload, 'start_response', lambda *_: live_upload.covered_response())
    bad = tmp_path / '100.0_pcm16_16000_1.bin'
    bad.write_bytes(b'\x02\x00' * 16000)
    good = tmp_path / 'good' / bad.name
    good.parent.mkdir()
    good.write_bytes(record_pcm)

    async def upload(path=bad, **kwargs):
        return await live_upload.registered_record_response(
            **kwargs,
            uid=uid,
            conversation_id=cid,
            content_id=compute_sync_content_id(uid, [path]),
            paths=[path],
            source='omi',
            client_device_id='synthetic-device',
            loaded_conversation=dict(
                record_lane_owner=live_upload.OWNER, source='omi', client_device_id='synthetic-device'
            ),
            policy=BatchUnitPolicy(batch_enabled=True, live_admission_enabled=True, live_record_enabled=True),
        )

    return SimpleNamespace(redis=redis, store=store, job=job, counts=counts, bad=bad, good=good, upload=upload)


async def test_same_wal_repeats_503_with_longer_body_hint_before_decode_or_artifact_lookup(world):
    first = await world.upload()
    repeat = await world.upload()
    assert first.status_code == repeat.status_code == 503
    first_body = json.loads(first.body)
    assert first_body['code'] == 'record_capture_pending'
    assert first_body['retry_after_seconds'] == 30
    assert json.loads(repeat.body) == {**first_body, 'retry_after_seconds': 1800}
    assert first.headers['retry-after'].endswith(' GMT') and repeat.headers['retry-after'].endswith(' GMT')
    assert world.counts == {'decode': 1, 'fetch': 1, 'artifacts': 1}
    assert world.redis.reads == 2 and world.redis.writes == 1


async def test_expired_record_only_returns_202_for_a_proven_durable_alias(world, monkeypatch):
    monkeypatch.setattr(live_upload, 'start_response', start_response)
    monkeypatch.setattr(
        live_upload,
        'durable_status',
        lambda store, owner, job: {
            'job_id': job,
            'status': 'processing',
            'total_files': 1,
            'total_segments': 1,
            'poll_after_ms': 5000,
            'lane': 'fresh',
        },
    )
    assert (await world.upload(audio_end_seconds=1700000000)).status_code == 409
    response = await world.upload(world.good, audio_end_seconds=1700000000)
    assert response.status_code == 202
    assert json.loads(response.body)['job_id'].startswith('bp_')


@pytest.mark.parametrize('state', sorted(live_upload.record_wal_packet_diff.RETRYABLE))
async def test_expired_transient_packet_proof_can_retry_identical_audio(world, monkeypatch, state):
    monkeypatch.setattr(live_upload, 'packet_diff_mode', lambda _: 'enforce')
    packets = live_upload.record_wal_packet_diff.PacketDiff
    proof = AsyncMock(side_effect=[packets(state), packets('matched')])
    monkeypatch.setattr(live_upload.record_wal_packet_diff, 'evaluate', proof)
    audio = world.bad.read_bytes()
    alias = ('content', 'synthetic-owner/' + compute_sync_content_id('synthetic-owner', [world.bad]))

    response = await world.upload(audio_end_seconds=1700000000)
    assert response.status_code == 503 and response.headers['retry-after'].endswith(' GMT')
    assert response.wait_reason == 'coverage_check_failed'
    assert response.retry_coverage is None and world.redis.writes == 0
    assert alias not in world.store.rows and world.bad.read_bytes() == audio
    assert (await world.upload(audio_end_seconds=1700000000)).status_code == 200
    assert proof.await_count == 2 and world.counts['decode'] == 1
    assert world.store.rows[alias]['record_content_id']


async def test_frame_overlap_uses_pcm_then_bounded_recovery(world, monkeypatch):
    monkeypatch.setattr(live_upload, 'packet_diff_mode', lambda _: 'enforce')
    proof = AsyncMock(return_value=live_upload.record_wal_packet_diff.PacketDiff('frame_overlap'))
    monkeypatch.setattr(live_upload.record_wal_packet_diff, 'evaluate', proof)
    monkeypatch.setattr(live_upload, 'time', lambda: 10000)
    original = world.bad.read_bytes()
    pending = await world.upload(audio_end_seconds=6401)
    assert pending.status_code == 503 and pending.wait_reason == 'audio_coverage_unproven'
    assert pending.retry_coverage and world.redis.writes == 1
    expired = await world.upload(audio_end_seconds=6400)
    assert expired.status_code == 409 and not json.loads(expired.body)['retryable']
    assert world.bad.read_bytes() == original and proof.await_count == world.counts['decode'] == 1
    assert (await world.upload(world.good, audio_end_seconds=6400)).status_code == 200
    assert world.counts['decode'] == 2


async def test_different_wal_same_filename_and_conversation_can_prove_coverage(world):
    assert (await world.upload()).status_code == 503
    assert (await world.upload(world.good)).status_code == 200
    assert world.counts['decode'] == 2
    assert world.redis.writes == 1  # Positive coverage is never memoized.


@pytest.mark.parametrize('change', ['unit_added', 'artifact_generation_changed', 'duration_changed'])
async def test_record_job_change_invalidates(world, change):
    assert (await world.upload()).status_code == 503
    if change == 'unit_added':
        intake = next(row for (kind, _), row in world.store.rows.items() if kind == 'intakes')
        intake['segment_ids'].append('segment-2')
        world.store.rows['jobs', 'segment-2'] = dict(world.job, segment_id='segment-2', capture_at=101.0)
    elif change == 'artifact_generation_changed':
        world.store.rows['jobs', 'segment-1']['audio_uri'] = 'gs://synthetic/record-1#2'
    else:
        world.store.rows['jobs', 'segment-1']['duration_seconds'] = 2.0
    assert (await world.upload()).status_code == 503
    assert world.counts['decode'] == 2
    assert world.redis.writes == 2


async def test_repaired_generation_can_prove_coverage_before_old_memo_expires(world, monkeypatch):
    def fetch(item):
        pcm = world.bad if item.audio_uri.endswith('#2') else world.good
        return wav(pcm.read_bytes())

    monkeypatch.setattr(live_upload, 'artifacts_for', lambda *_: SimpleNamespace(fetch_audio=fetch))
    assert (await world.upload()).status_code == 503
    assert json.loads((await world.upload()).body)['retry_after_seconds'] == 1800
    world.store.rows['jobs', 'segment-1']['audio_uri'] = 'gs://synthetic/record-1#2'
    assert (await world.upload()).status_code == 200
    assert world.redis.writes == 1


@pytest.mark.parametrize('value', ['false', '0', 'off', ' OFF '])
async def test_kill_switch_off_runs_original_path_without_memo_io(world, monkeypatch, value):
    assert (await world.upload()).status_code == 503  # Existing entries are bypassed too.
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_WAIT_MEMO', value)
    for _ in range(2):
        response = await world.upload()
        assert response.status_code == 503
        assert json.loads(response.body)['retry_after_seconds'] == 30
    assert world.counts['decode'] == 3
    assert world.redis.reads == world.redis.writes == 1


@pytest.mark.parametrize('where', ['artifacts_for', 'decode_units', 'fetch_audio'])
async def test_errors_are_never_memoized(world, monkeypatch, where):
    def fail(*_):
        raise RuntimeError('synthetic failure')

    with monkeypatch.context() as patch:
        if where == 'fetch_audio':
            patch.setattr(live_upload, 'artifacts_for', lambda *_: SimpleNamespace(fetch_audio=fail))
        else:
            patch.setattr(live_upload, where, fail)
        for _ in range(2):
            assert (await world.upload()).status_code == 503
    assert world.redis.writes == 0
    assert (await world.upload()).status_code == 503
    assert world.counts['decode'] == (3 if where == 'fetch_audio' else 1)
    assert world.redis.writes == 1


async def test_ttl_boundary_and_hits_never_extend_expiry(world):
    assert (await world.upload()).status_code == 503
    world.redis.now = 21599.999
    assert (await world.upload()).status_code == 503
    assert world.counts['decode'] == 1
    assert world.redis.writes == 1
    world.redis.now = 21600
    assert (await world.upload()).status_code == 503
    assert world.counts['decode'] == 2
    assert world.redis.writes == 2
    assert world.redis.expiries == [21600, 21600]


def test_concurrent_negative_writes_keep_first_expiry(world):
    cache.remember_coverage_wait('synthetic-key')
    world.redis.now = 5
    cache.remember_coverage_wait('synthetic-key')
    assert world.redis.writes == 1
    world.redis.now = 21600
    assert not cache.cached_coverage_wait('synthetic-key')


@pytest.mark.parametrize(
    ('value', 'ttl', 'hint'),
    [('120', 120, 120), ('0', 30, 30), ('99999', 21600, 1800), ('invalid', 21600, 1800)],
)
async def test_coverage_overrides_are_bounded_and_hint_only_applies_on_a_hit(world, monkeypatch, value, ttl, hint):
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_WAIT_TTL_SECONDS', value)
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_WAIT_RETRY_AFTER_SECONDS', value)
    first = await world.upload()
    repeat = await world.upload()
    assert first.status_code == repeat.status_code == 503
    assert json.loads(first.body)['retry_after_seconds'] == 30
    assert json.loads(repeat.body)['retry_after_seconds'] == hint
    assert world.redis.expiries == [ttl]


async def test_cache_outage_falls_through_to_original_response(world, monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError('synthetic Redis outage')

    monkeypatch.setattr(world.redis, 'get', fail)
    monkeypatch.setattr(world.redis, 'set', fail)
    for _ in range(2):
        assert (await world.upload()).status_code == 503
    assert world.counts['decode'] == 2


def test_key_isolates_owner_conversation_upload_and_wal_and_tracks_jobs():
    key = live_upload._coverage_wait_key
    identity = (1, 32000)
    baseline = key('u', 'c', 'wal', [{'segment_id': 's'}], identity)
    assert (
        len(
            {
                baseline,
                key('v', 'c', 'wal', [{'segment_id': 's'}], identity),
                key('u', 'd', 'wal', [{'segment_id': 's'}], identity),
                key('u', 'c', 'other', [{'segment_id': 's'}], identity),
                key('u', 'c', 'wal', [{'segment_id': 't'}], identity),
                # A different upload for the same record and jobs must not share a miss.
                key('u', 'c', 'wal', [{'segment_id': 's'}], (1, 32001)),
                key('u', 'c', 'wal', [{'segment_id': 's'}], (2, 32000)),
            }
        )
        == 7
    )


def spy_lease(monkeypatch):
    """Count retained copies and partial wakes without touching storage."""
    from utils.batch_pipeline import record_lease_append

    calls = {'retain': 0, 'rearm': 0}

    async def retain(uid, cid, row, paths, store):
        calls['retain'] += 1

    async def rearm(uid, cid, row, store):
        calls['rearm'] += 1

    monkeypatch.setattr(record_lease_append, 'retain_upload', retain)
    monkeypatch.setattr(record_lease_append, 'rearm_partial', rearm)
    return calls


async def test_memo_hit_answers_before_the_retained_copy_and_keeps_the_partial_wake(world, monkeypatch):
    calls = spy_lease(monkeypatch)
    assert (await world.upload()).status_code == 503
    assert calls == {'retain': 1, 'rearm': 0}

    repeat = await world.upload()
    assert repeat.status_code == 503
    # The copy that the memo stands in for is skipped; the wake that moves the
    # record forward still runs.
    assert calls == {'retain': 1, 'rearm': 1}
    assert world.counts == {'decode': 1, 'fetch': 1, 'artifacts': 1}
    assert world.redis.writes == 1


async def test_a_different_wal_for_the_same_record_is_still_retained(world, monkeypatch):
    calls = spy_lease(monkeypatch)
    other = world.bad.parent / '101.0_pcm16_16000_1.bin'
    other.write_bytes(b'\x03\x00' * 16000)
    assert (await world.upload()).status_code == 503
    assert (await world.upload(other)).status_code == 503
    # Same record, same jobs, same owner: the upload identity is what keeps the
    # second file from inheriting the first one's negative result.
    assert calls['retain'] == 2
    assert world.counts['decode'] == 2
    assert world.redis.writes == 2


async def test_memo_first_kill_switch_keeps_the_memo_after_the_copy(world, monkeypatch):
    calls = spy_lease(monkeypatch)
    assert (await world.upload()).status_code == 503
    monkeypatch.setenv('SYNC_RECORD_WAIT_MEMO_FIRST', 'off')
    repeat = await world.upload()
    assert repeat.status_code == 503
    assert json.loads(repeat.body)['retry_after_seconds'] == 1800
    # Off restores the pre-change order: the copy runs, then the memo answers.
    assert calls['retain'] == 2
    assert calls['rearm'] == 0
    assert world.counts['decode'] == 1
    assert world.redis.writes == 1


def test_upload_identity_is_the_count_and_total_bytes(world):
    assert live_upload._upload_identity([world.bad]) == (1, 32000)
    assert live_upload._upload_identity([world.bad, world.good]) == (2, 64000)


def test_missing_upload_file_has_no_identity(world, tmp_path):
    # An unreadable upload cannot carry a memo key: the caller checks in full
    # instead of trusting another upload's result.
    assert live_upload._upload_identity([tmp_path / 'gone.bin']) is None


async def test_a_content_receipt_is_answered_before_the_memo(world):
    assert (await world.upload()).status_code == 503  # Writes the negative memo.
    content_id = compute_sync_content_id('synthetic-owner', [world.bad])
    content, _ = live_upload.record_identity('synthetic-owner', 'synthetic-conversation')
    world.store.rows['content', f'synthetic-owner/{content_id}'] = {
        'dispatch_protocol': 'batch_v1',
        'job_id': 'bp_' + content,
    }
    response = await world.upload()
    # A receipt for this exact upload owns the answer; a cached negative for the
    # same record must never turn an admitted upload back into a wait.
    assert response.status_code == 200
    assert world.counts['decode'] == 1


async def test_shadow_probes_fresh_checks_only_and_writes_no_alias(world, monkeypatch):
    monkeypatch.setattr(live_upload, 'packet_diff_mode', lambda _: 'shadow')
    calls = []

    async def prepare_shadow(_paths):
        calls.append('prepare')
        return live_upload.record_wal_packet_diff.ShadowHandle(files=[('w.bin', 1, [])], _released=True)

    def launch_shadow(handle, **_kwargs):
        calls.append('launch')
        handle.release()

    monkeypatch.setattr(live_upload.record_wal_packet_diff, 'prepare_shadow', prepare_shadow)
    monkeypatch.setattr(live_upload.record_wal_packet_diff, 'launch_shadow', launch_shadow)
    original_rows = world.store.rows.copy()
    assert (await world.upload()).status_code == 503
    assert (await world.upload()).status_code == 503
    assert calls == ['prepare', 'launch']
    assert world.store.rows == original_rows
    assert world.counts == {'decode': 1, 'fetch': 1, 'artifacts': 1}


async def test_enforce_bypasses_shadow_negative_and_uses_existing_alias(world, monkeypatch):
    async def evaluate(**_kwargs):
        return live_upload.record_wal_packet_diff.PacketDiff('matched')

    monkeypatch.setattr(live_upload.record_wal_packet_diff, 'evaluate', evaluate)

    async def _noop_shadow(_paths):
        return None

    monkeypatch.setattr(live_upload.record_wal_packet_diff, 'prepare_shadow', _noop_shadow)

    monkeypatch.setattr(live_upload, 'packet_diff_mode', lambda _: 'shadow')
    assert (await world.upload()).status_code == 503
    monkeypatch.setattr(live_upload, 'packet_diff_mode', lambda _: 'enforce')
    assert (await world.upload()).status_code == 200
    # The match answered without a second decode or record fetch.
    assert world.counts == {'decode': 1, 'fetch': 1, 'artifacts': 1}
    assert (await world.upload()).status_code == 200
    assert world.counts == {'decode': 1, 'fetch': 1, 'artifacts': 1}
