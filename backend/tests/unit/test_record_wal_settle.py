"""Phase 2 WAL handoff settlement: decoder-independent coverage, custody and capacity contracts."""

import io
import json
import math
import struct
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from config import batch_pipeline_record_wal_handoff as config
from database import recording_sessions
from database import record_wal_capacity as capacity
from database import record_wal_handoff as database
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from models.sync_job_status import SyncJobStatusResponse
from utils.batch_pipeline import capture_decode, live_upload, record_lease_append, record_wal_duplicate as duplicate
from utils.batch_pipeline import record_wal_handoff as handoff
from utils.batch_pipeline import record_wal_settle as settle
from utils.batch_pipeline.intake import durable_status
from utils.other import storage
from utils.sync import capture_manifest, capture_receipt_telemetry, files
from utils.sync.content_id import compute_sync_content_id

# The phase 1 synthetic world: exact originals, strict Firestore, local bucket.
from tests.unit.test_record_wal_handoff import NS, ROW_PATH, UID, world  # noqa: F401

RATE = 16000
PUBLIC = Path(__file__).resolve().parents[2] / 'testing/pipeline_lab/speakers/fixtures/public-libri'


def wav(samples):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes(np.asarray(samples, dtype='<i2').tobytes())
    return buffer.getvalue()


def tone(seconds, amplitude=8000.0, freq=220.0, phase=0.0):
    t = np.arange(int(seconds * RATE)) / RATE
    return amplitude * np.sin(2 * math.pi * freq * t + phase)


def silence(seconds):
    return np.zeros(int(seconds * RATE))


def voice(seconds, seed, amplitude=8000.0):
    """Speech-like test audio: 150-3500 Hz noise under a syllable-rate envelope; seeds differ like talkers."""
    rng = np.random.default_rng(seed)
    count = int(seconds * RATE)
    spectrum = np.fft.rfft(rng.standard_normal(count))
    freqs = np.fft.rfftfreq(count, 1 / RATE)
    spectrum[(freqs < 150) | (freqs > 3500)] = 0
    carrier = np.fft.irfft(spectrum, count)
    t = np.arange(count) / RATE
    envelope = sum(np.sin(2 * math.pi * rng.uniform(2.5, 6.0) * t + rng.uniform(0, 6.28)) for _ in range(4))
    envelope = np.maximum(envelope, 0)
    return amplitude * carrier / np.abs(carrier).max() * envelope / (envelope.max() + 1e-9)


def level_matched(audio, reference):
    return audio * np.sqrt(np.mean(reference**2) / max(1e-6, np.mean(audio**2)))


def public_clip(name, seconds):
    path = PUBLIC / name
    with wave.open(str(path), 'rb') as stream:
        samples = np.frombuffer(stream.readframes(stream.getnframes()), dtype='<i2').astype(np.float64)
    return samples[: int(seconds * RATE)]


class Artifacts:
    def __init__(self, audio):
        self.audio, self.fetches, self.budgets = audio, [], []

    def fetch_audio(self, item, read_budget=None):
        self.fetches.append(item.segment_id)
        self.budgets.append(read_budget)
        return self.audio[item.segment_id]


def job(segment, capture_at, seconds):
    return {
        'segment_id': segment,
        'owner_id': UID,
        'capture_at': capture_at,
        'audio_uri': f'synthetic://{segment}',
        'duration_seconds': seconds,
        'priority': 1,
    }


def unit(samples, capture_at):
    return SimpleNamespace(wav=wav(samples), capture_at=capture_at, duration_seconds=len(samples) / RATE)


def check(phone, record, record_at=1000.0):
    artifacts = Artifacts({'r1': wav(record)})
    return settle.envelope_coverage([unit(phone, 1000.0)], [job('r1', record_at, len(record) / RATE)], artifacts)


def test_same_speech_decoded_differently_and_slightly_offset_is_covered():
    # The record heard the same speech at another gain, coarser quantization and
    # 120 ms late: a byte comparison fails, the v2 proof does not.
    speech = voice(3.0, seed=1)
    record = np.concatenate([silence(0.12), np.round(0.6 * speech / 64) * 64])
    verdict = check(speech, record)
    assert verdict.outcome == verdict.level_outcome == settle.COVERED
    assert 0.5 < verdict.speech_seconds <= 3.0


def test_speech_where_the_record_has_no_unit_stays_held():
    phone = np.concatenate([voice(1.0, seed=1), silence(1.0), voice(1.0, seed=2)])
    assert check(phone, voice(1.0, seed=1)).outcome == settle.OUTSIDE


def test_speech_the_record_only_heard_as_silence_stays_held():
    speech = voice(2.0, seed=1)
    record = np.concatenate([speech[:RATE], silence(1.0)])
    assert check(speech, record).outcome == settle.QUIET


def test_isolated_record_clicks_near_each_speech_window_do_not_cover_it():
    # Review F2: the record missed the speech but has a 10 ms click every 100 ms.
    phone = tone(2.0)
    record = silence(2.0)
    for start in range(0, len(record), 1600):
        record[start : start + 160] = 20000.0
    assert check(phone, record).outcome == settle.QUIET


def test_quiet_phone_audio_needs_no_record_audio():
    artifacts = Artifacts({})
    verdict = settle.envelope_coverage([unit(silence(3.0) + 3.0, 1000.0)], [job('r1', 0.0, 1.0)], artifacts)
    assert (verdict.outcome, verdict.speech_seconds) == (settle.COVERED, 0.0)
    assert artifacts.fetches == []  # nothing loud to check, nothing fetched


def test_no_record_units_never_settle_speech():
    verdict = settle.envelope_coverage([unit(tone(1.0), 1000.0)], [], Artifacts({}))
    assert verdict.outcome == settle.NO_RECORD


def test_each_record_unit_is_fetched_once_across_windows_and_units():
    first, second = voice(2.0, seed=1), voice(2.0, seed=2)
    artifacts = Artifacts({'r1': wav(first), 'r2': wav(second)})
    units = [unit(first, 1000.0), unit(second, 1002.0)]
    verdict = settle.envelope_coverage(units, [job('r1', 1000.0, 2.0), job('r2', 1002.0, 2.0)], artifacts)
    assert verdict.outcome == settle.COVERED
    assert sorted(artifacts.fetches) == ['r1', 'r2']


# --- held-out cases for the v2 shape rule (SCA-3748 custody review, SCA-5807 design review) ---


def test_sustained_unrelated_audio_at_the_same_moment_does_not_cover_speech():
    # Custody review: loud audio that is not the copy passes the level rule (v1)
    # in every window; the shape rule refuses it.
    speech = voice(3.0, seed=1)
    noise = level_matched(np.random.default_rng(5).standard_normal(len(speech)), speech)
    verdict = check(speech, noise)
    assert verdict.outcome == settle.DIFFERS
    assert verdict.level_outcome == settle.COVERED  # what v1 would have settled


def test_sustained_overlapping_speech_never_covers_by_level_alone():
    speech = voice(3.0, seed=1)
    for record in (speech + voice(3.0, seed=2), level_matched(voice(3.0, seed=3) + voice(3.0, seed=4), speech)):
        assert check(speech, record).outcome != settle.COVERED


def test_a_similar_speaker_on_the_record_clock_does_not_cover_the_copy():
    # Public LibriSpeech fixture with a same-gender stranger: another talker's
    # speech at the same moment, level-matched.
    conversation = public_clip('conversations/owner_and_stranger_same_gender/audio.wav', 30.0)
    phone = conversation[: 6 * RATE]
    other = level_matched(conversation[12 * RATE : 18 * RATE], phone)
    assert check(phone, other).outcome != settle.COVERED
    assert check(phone, 0.7 * phone).outcome == settle.COVERED


def test_a_replaced_stretch_of_the_record_does_not_cover_the_copy():
    speech = voice(4.0, seed=1)
    record = speech.copy()
    record[RATE : 2 * RATE] = level_matched(voice(1.0, seed=7), speech[RATE : 2 * RATE])
    assert check(speech, record).outcome != settle.COVERED


def test_a_loud_tail_shorter_than_one_window_is_checked():
    # Custody review: the final partial 100 ms window used to be dropped.
    body = voice(2.0, seed=1)
    phone = np.concatenate([body, voice(0.06, seed=2, amplitude=20000.0)])
    assert check(phone, body).outcome == settle.OUTSIDE  # the record ends before the tail
    assert check(phone, phone).outcome == settle.COVERED


def test_a_unit_that_is_only_a_short_loud_tail_is_held():
    burst = tone(0.08, amplitude=20000.0)
    verdict = check(burst, np.concatenate([silence(0.5), burst, silence(0.5)]), record_at=999.5)
    assert verdict.outcome == settle.TOO_SHORT
    assert settle.TOO_SHORT in settle.UNCOVERED


def test_record_reads_share_one_budget_and_running_out_fails_the_check():
    from utils.batch_pipeline.artifact_reads import ArtifactReadLimit

    speech = voice(2.0, seed=1)
    budget = settle.read_budget()
    artifacts = Artifacts({'r1': wav(speech)})
    settle.envelope_coverage([unit(speech, 1000.0)], [job('r1', 1000.0, 2.0)], artifacts, budget)
    assert artifacts.budgets == [budget]

    class Exhausted(Artifacts):
        def fetch_audio(self, item, read_budget=None):
            raise ArtifactReadLimit('artifact byte limit')

    with pytest.raises(ArtifactReadLimit):
        settle.envelope_coverage([unit(speech, 1000.0)], [job('r1', 1000.0, 2.0)], Exhausted({}), budget)


def test_settlement_is_on_by_default_and_has_a_kill_switch(monkeypatch):
    monkeypatch.delenv('RECORD_WAL_HANDOFF_ENABLED', raising=False)
    monkeypatch.delenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', raising=False)
    assert config.handoff_enabled() is True and config.settle_enabled() is True
    for off in ('false', '0', 'off', 'no', ' OFF '):
        monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', off)
        monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', off)
        assert config.handoff_enabled() is False and config.settle_enabled() is False
    # ops_kill: an unrecognised value keeps the default (on).
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'garbled')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'garbled')
    assert config.handoff_enabled() is True and config.settle_enabled() is True


# --- integration with phase 1 custody -------------------------------------------------------


def _with_record_units(world):
    from config.record_audio import record_identity

    intake = 'bp_' + record_identity(UID, ROW_PATH[-1])[0]
    world.client.rows[(f'{NS}_intakes', intake)] = {'segment_ids': ['segment']}
    world.client.rows[(f'{NS}_jobs', 'segment')] = {**job('segment', 1700000000.0, 60.0), 'state': 'committed'}


@pytest.fixture
def covered(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    _with_record_units(world)
    outcome = {'value': (settle.COVERED, 4.0)}
    check = AsyncMock(side_effect=lambda *args: outcome['value'])
    monkeypatch.setattr(handoff, 'coverage', check)
    world.outcome, world.check = outcome, check
    return world


async def test_covered_upload_settles_releases_capacity_and_polls_completed(covered):
    response = await covered.upload()
    assert response.status_code == 200
    assert json.loads(response.body)['outcome'] == 'success'
    bundle = next(iter(covered.rows('wal_handoffs').values()))
    assert bundle['state'] == 'accepted' and bundle['settlement'] == handoff.SETTLEMENT_METHOD
    # The exact originals stay retained; only their pending accounting ends.
    assert len(covered.bucket.rows) == len(covered.rows('wal_files')) == 2
    for row in covered.rows('wal_files').values():
        assert row['obligation']['state'] == 'settled'
        assert 'wal_pending_since' not in row and 'outbox' not in row and 'quota_bytes' not in row
    assert capacity.sample(covered.client) == {'bytes': 0, 'files': 0}
    status = durable_status(covered.store, UID, bundle['job_id'])
    SyncJobStatusResponse(**status)
    assert status['status'] == 'completed' and status['reason_code'] == database.SETTLED_REASON
    # A lost response replays as the same release, with no second check.
    covered.check.reset_mock()
    assert (await covered.upload()).status_code == 200


@pytest.mark.parametrize('outcome, expected', [(settle.COVERED, 200), (settle.OUTSIDE, 409)])
async def test_expired_record_only_releases_proven_settlement(covered, outcome, expected):
    covered.outcome['value'] = (outcome, 4.0)
    response = await covered.upload(audio_end_seconds=1700000060)
    assert response.status_code == expected
    covered.check.assert_awaited_once()
    if expected == 409:
        assert 'job_id' not in json.loads(response.body)
        assert len(covered.rows('wal_obligations')) == 2


@pytest.mark.parametrize('settled', [False, True])
@pytest.mark.parametrize('admission', ['true', 'false'])
async def test_expired_lost_ack_replays_only_the_exact_receipt_with_settlement_off(
    covered, monkeypatch, settled, admission
):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', str(settled).lower())
    original = await covered.upload()
    assert original.status_code == (200 if settled else 202)
    attempts = covered.bucket.attempts
    reserved = capacity.sample(covered.client)
    revision = covered.client.rows[ROW_PATH]['record_upload_revision']
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', admission)
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'false')
    covered.check.reset_mock()
    replay = await covered.upload(audio_end_seconds=1700000060)
    assert (replay.status_code, replay.body) == (original.status_code, original.body)
    # The same caller-supplied content ID cannot authorize a different bundle.
    other = await covered.upload(covered.paths[:1], audio_end_seconds=1700000060)
    assert other.status_code == 409
    assert len(covered.rows('wal_handoffs')) == 1
    assert covered.client.rows[ROW_PATH]['record_upload_revision'] == revision
    assert covered.bucket.attempts == attempts
    assert capacity.sample(covered.client) == reserved
    covered.check.assert_not_awaited()


@pytest.mark.parametrize('case', ['covered', 'uncovered', 'wrong_id', 'uncommitted', 'position_required'])
async def test_expired_distinct_wal_requires_independent_coverage_after_rollback(covered, monkeypatch, case):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'false')
    first, other = covered.paths
    original_id = compute_sync_content_id(UID, [first])
    assert (await covered.upload([first], content_id=original_id)).status_code == 202
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    cid = ROW_PATH[-1]
    record, _ = live_upload.record_identity(UID, cid)
    job_id = 'bp_' + record
    covered.client.rows[f'{NS}_intakes', job_id].update(owner_id=UID, content_id=record, lane='fresh', total_files=1)
    ledger = {'dispatch_protocol': 'batch_v1', 'job_id': job_id}
    covered.store.run(lambda tx: tx.put('content', f'{UID}/{record}', ledger))
    if case == 'uncommitted':
        covered.client.rows[f'{NS}_jobs', 'segment']['state'] = 'pending'
    if case == 'position_required':
        monkeypatch.setattr(live_upload, '_envelope_settlement_allowed', lambda *_: False)
    monkeypatch.setattr(live_upload, 'decode_units', capture_decode.decode_units)
    samples = np.full(2 * RATE, 3 if case == 'uncovered' else 2)
    artifacts = Artifacts({'segment': wav(samples)})
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: artifacts)
    retain = AsyncMock()
    monkeypatch.setattr(record_lease_append, 'retain_upload', retain)
    content_id = compute_sync_content_id(UID, [other])
    assert content_id != original_id
    recovery = None
    if case == 'uncovered':
        (claim,) = handoff.inspect_files([other])
        recovery = capture_manifest.issue_coverage_recovery_handle(UID, 'synthetic-device', cid, claim)
    attempts, reserved = covered.bucket.attempts, capacity.sample(covered.client)
    response = await covered.upload(
        [str(other)],
        content_id=original_id if case == 'wrong_id' else content_id,
        audio_end_seconds=1700000060,
        coverage_recovery_handle=recovery,
        before_coverage=retain,
    )
    assert response.status_code == (202 if case == 'covered' else 409)
    assert artifacts.fetches == (['segment'] if case in ('covered', 'uncovered') else [])
    alias = covered.store.run(lambda tx: tx.get('content', f'{UID}/{content_id}'))
    if case == 'covered':
        assert alias['job_id'] == json.loads(response.body)['job_id'] == job_id
    else:
        assert not alias
    retain.assert_not_awaited()
    assert len(covered.rows('wal_handoffs')) == len(covered.rows('jobs')) == 1
    assert covered.bucket.attempts == attempts and capacity.sample(covered.client) == reserved


def packet_miss(monkeypatch, *, long):
    """The packet check did not find the file, in its first time or only in the longer one."""
    miss = AsyncMock(return_value=live_upload.record_wal_packet_diff.PacketDiff('partial', long=long))
    monkeypatch.setattr(live_upload, 'packet_diff_mode', lambda _uid: 'enforce')
    monkeypatch.setattr(live_upload.record_wal_packet_diff, 'evaluate', miss)
    return miss


# A file whose check took longer than its first time heard 'later' for days because of us. It gets no final refusal.
@pytest.mark.parametrize('long', [False, True])
@pytest.mark.parametrize('state', ['open', 'uncommitted', 'ready'])
async def test_expired_signed_recovery_cannot_reserve_an_unready_record(covered, monkeypatch, state, long):
    miss = packet_miss(monkeypatch, long=long)
    covered.client.rows[ROW_PATH] = {**covered.client.rows[ROW_PATH], 'record_audio_closed': state != 'open'}
    if state == 'uncommitted':
        covered.client.rows[f'{NS}_jobs', 'segment']['state'] = 'queued'
    if state == 'ready':
        # The scoped recovery grant still works when ordinary admission is off.
        monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(live_upload, '_covered', lambda *_: False)
    paths = covered.paths[:1]
    (claim,) = handoff.inspect_files(paths)
    grant = capture_manifest.issue_coverage_recovery_handle(UID, 'synthetic-device', ROW_PATH[-1], claim)
    response = await covered.upload(
        paths,
        content_id=compute_sync_content_id(UID, paths),
        audio_end_seconds=1700000060,
        coverage_recovery_handle=grant,
    )
    miss.assert_awaited_once()
    assert response.status_code == (200 if state == 'ready' else 503 if long else 409)
    assert len(covered.rows('wal_handoffs')) == int(state == 'ready')
    # Ready recovery settles immediately and releases its pending capacity reservation (SCA-9435).
    assert capacity.sample(covered.client)['files'] == 0
    assert bool(covered.bucket.rows) == (state == 'ready')


@pytest.mark.parametrize('long', [False, True])
@pytest.mark.parametrize('days', [3, 40])
async def test_a_paced_recovery_past_its_last_day_takes_no_file(covered, monkeypatch, days, long):
    row = covered.client.rows[ROW_PATH]
    covered.client.rows[ROW_PATH] = {**row, 'record_audio_closed': True, 'private_cloud_sync_enabled': True}
    record, _ = live_upload.record_identity(UID, ROW_PATH[-1])
    covered.client.rows[f'{NS}_intakes', 'bp_' + record].update(total_files=1, lane='fresh')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setattr(live_upload, 'coverage_recovery_canary', lambda _owner: True)
    monkeypatch.setattr(live_upload.duplicate_ledger, 'completed_alias_status', lambda *_: {'status': 'completed'})
    monkeypatch.setattr(live_upload, 'verify_coverage_recovery_handle', lambda *_: True)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(live_upload, '_covered', lambda *_: False)
    monkeypatch.setattr(live_upload, 'time', lambda: 1700000000 + days * 86400)
    packet_miss(monkeypatch, long=long)
    paths = covered.paths[:1]
    response = await covered.upload(
        paths,
        content_id=compute_sync_content_id(UID, paths),
        audio_end_seconds=1700000060,
        coverage_recovery_handle='synthetic',
        recovery_file_ids=['synthetic'],
    )
    in_time = days == 3
    assert response.status_code == (200 if in_time else 503 if long else 409)
    assert len(covered.rows('wal_handoffs')) == int(in_time) and bool(covered.bucket.rows) == in_time


async def test_expired_receipt_follows_the_bound_session_after_resume(world, monkeypatch):
    bind = recording_sessions.create_or_get_recording_session
    bind(UID, 'original', ROW_PATH[-1], firestore_client=world.client)
    original = await world.upload(recording_session_id='original')
    assert original.status_code == 202
    attempts = world.bucket.attempts
    revision = world.client.rows[ROW_PATH]['record_upload_revision']
    reserved = capacity.sample(world.client)
    bind(UID, 'resumed', ROW_PATH[-1], firestore_client=world.client)
    bind(UID, 'elsewhere', 'another-record', firestore_client=world.client)
    assert world.client.rows[ROW_PATH]['external_data']['recording_session_id'] == 'resumed'

    async def retry(session):
        return await world.upload(recording_session_id=session, audio_end_seconds=1700000060)

    replay = await retry('original')
    assert (replay.status_code, replay.body) == (202, original.body)
    assert (await retry('elsewhere')).status_code == 409
    # Even a stale marker claiming that session cannot override its binding.
    world.client.rows[ROW_PATH]['external_data']['recording_session_id'] = 'elsewhere'
    assert (await retry('elsewhere')).status_code == 409

    def unavailable(*args, **kwargs):
        raise OSError('temporary session lookup failure')

    monkeypatch.setattr(recording_sessions, 'get_recording_session', unavailable)
    failed = await retry('original')
    assert failed.status_code == 503 and failed.headers['retry-after'].endswith(' GMT')
    assert failed.wait_reason == 'receipt_status_read_failed'
    assert world.bucket.attempts == attempts
    assert world.client.rows[ROW_PATH]['record_upload_revision'] == revision
    assert capacity.sample(world.client) == reserved
    assert len(world.rows('wal_handoffs')) == 1


@pytest.mark.parametrize('change', ['owner', 'device', 'privacy', 'lookup_failure'])
async def test_expired_replay_requires_current_authority_and_readable_receipt(world, monkeypatch, change):
    assert (await world.upload()).status_code == 202
    attempts = world.bucket.attempts
    if change == 'owner':
        (receipt,) = world.rows('wal_handoffs').values()
        receipt['owner_id'] = 'other'
    elif change == 'device':
        world.client.rows[ROW_PATH]['client_device_id'] = 'other'
    elif change == 'privacy':
        world.client.rows['users', UID]['private_cloud_sync_enabled'] = False
    else:

        def fail(*args):
            raise OSError('temporary receipt read error')

        monkeypatch.setattr(database, 'read_status', fail)
    response = await world.upload(audio_end_seconds=1700000060)
    assert 'job_id' not in json.loads(response.body)
    if change == 'lookup_failure':
        assert response.status_code == 503 and response.headers['retry-after'].endswith(' GMT')
        assert response.wait_reason == 'receipt_status_read_failed'
    else:
        assert response.status_code == 409
    assert world.bucket.attempts == attempts


@pytest.mark.parametrize('failure, reason', [('read', 'coverage_check_failed'), ('write', 'alias_write_failed')])
async def test_expired_settlement_failure_retries_without_rewriting_originals(covered, monkeypatch, failure, reason):
    def fail(*args, **kwargs):
        raise OSError('transient settlement failure')

    with monkeypatch.context() as patch:
        if failure == 'read':
            patch.setattr(covered.check, 'side_effect', fail)
        else:
            patch.setattr(database, 'settle', fail)
        response = await covered.upload(audio_end_seconds=1700000060)
    assert response.status_code == 503 and response.headers['retry-after'].endswith(' GMT')
    assert response.wait_reason == reason and response.handoff_held
    assert response.retry_coverage is None
    assert all(row['state'] == 'pending' for row in covered.rows('wal_obligations').values())
    assert capacity.sample(covered.client)['files'] == 2
    attempts = covered.bucket.attempts
    assert (await covered.upload(audio_end_seconds=1700000060)).status_code == 200
    assert covered.bucket.attempts == attempts
    assert capacity.sample(covered.client) == {'bytes': 0, 'files': 0}


async def test_uncovered_closed_record_retries_without_releasing_or_rewriting_originals(covered, monkeypatch):
    memo = set()
    monkeypatch.setattr(live_upload, 'coverage_wait_memo_enabled', lambda: True)
    monkeypatch.setattr(live_upload, 'cached_coverage_wait', memo.__contains__)
    monkeypatch.setattr(live_upload, 'remember_coverage_wait', memo.add)
    monkeypatch.setattr(live_upload, 'verify_coverage_recovery_handle', lambda *args: True)
    covered.outcome['value'] = (settle.OUTSIDE, 0.0)
    response = await covered.upload()
    assert response.status_code == 503
    assert json.loads(response.body)['code'] == 'record_capture_pending'
    assert response.headers['retry-after'].endswith(' GMT')
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR) == ('audio_coverage_unproven', 'coverage', 'miss')
    (bundle,) = covered.rows('wal_handoffs').values()
    assert durable_status(covered.store, UID, bundle['job_id'])['status'] == 'processing'
    assert all(row['state'] == 'pending' for row in covered.rows('wal_obligations').values())
    original_objects = covered.bucket.rows.copy()
    attempts = covered.bucket.attempts
    reserved = capacity.sample(covered.client)
    assert reserved['files'] == len(original_objects) == 2

    # A signed recovery request must not replace the 503 with the held receipt.
    response = await covered.upload(coverage_recovery_handle='synthetic')
    assert response.status_code == 503
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR) == ('audio_coverage_unproven', 'coverage', 'hit')
    covered.check.assert_awaited_once()
    assert covered.bucket.rows == original_objects
    assert covered.bucket.attempts == attempts
    assert capacity.sample(covered.client) == reserved

    # A changed committed unit invalidates the old negative proof.
    covered.client.rows[(f'{NS}_jobs', 'segment')]['duration_seconds'] = 61.0
    covered.outcome['value'] = (settle.COVERED, 4.0)
    assert (await covered.upload()).status_code == 200
    assert covered.check.await_count == 2
    assert covered.bucket.rows == original_objects
    assert covered.bucket.attempts == attempts
    assert capacity.sample(covered.client) == {'bytes': 0, 'files': 0}
    assert durable_status(covered.store, UID, bundle['job_id'])['status'] == 'completed'


async def test_position_cohort_off_does_not_inventory_manifests_before_envelope_settlement(covered, monkeypatch):
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_SOURCE_FENCE_VERIFIED', 'true')
    monkeypatch.setenv('RECORD_WAL_SOURCE_POSITIONS_ENABLED', 'true')
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_PERCENT', '0')
    monkeypatch.delenv('RECORD_WAL_DUPLICATE_SHADOW_EPOCH', raising=False)
    evaluate = AsyncMock(side_effect=AssertionError('duplicate proof started outside cohort'))
    monkeypatch.setattr(duplicate, 'evaluate', evaluate)
    response = await covered.upload(capture_claims={covered.paths[0].name: {'position': {}}})
    assert response.status_code == 200
    evaluate.assert_not_awaited()
    covered.check.assert_awaited_once()


@pytest.mark.parametrize(
    'name, samples',
    [
        ('audio_omibatchphone_opus_fs320_16000_1_fs320_1700000000.bin', 320),
        ('audio_omi_pcm16_16000_1_fs160_clkerun1_1700000000.bin', 160),
    ],
)
async def test_other_wal_filenames_reach_strict_coverage(covered, monkeypatch, tmp_path, name, samples):
    # The routing and strict WAL decoder handle the real filenames. Stub
    # only the optional native Opus binding for this synthetic packet.
    pcm = b'\x02\x00' * samples
    if '_opus_' in name:

        class Decoder:
            def __init__(self, rate, channels):
                assert (rate, channels) == (16000, 1)

            def decode(self, packet, frame_size):
                assert packet == b'packet' and frame_size == samples
                return pcm

        monkeypatch.setattr(files, '_get_opus_decoder_class', lambda: Decoder)
        packet = b'packet'
    else:
        packet = pcm
    path = tmp_path / name
    path.write_bytes(struct.pack('<I', len(packet)) + packet)
    artifacts = Artifacts({'segment': wav(silence(1.0))})
    monkeypatch.setattr(live_upload, 'decode_units', capture_decode.decode_units)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: artifacts)

    response = await covered.upload([str(path)])

    assert response.status_code == 503
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[:2] == ('audio_coverage_unproven', 'coverage')
    assert artifacts.fetches == ['segment']
    assert not covered.rows('wal_handoffs') and not covered.bucket.rows
    covered.check.assert_not_awaited()


async def test_uncovered_upload_for_an_open_record_keeps_phone_custody_without_holding(covered, monkeypatch):
    from utils.batch_pipeline import live_upload

    covered.client.rows[ROW_PATH] = {**covered.client.rows[ROW_PATH], 'record_audio_closed': False}
    covered.outcome['value'] = (settle.QUIET, 0.0)
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held an open record')))
    monkeypatch.setattr(live_upload, '_covered', lambda *args: False)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    from utils.batch_pipeline import record_lease_append

    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    response = await covered.upload()
    assert response.status_code == 503
    assert not covered.rows('wal_handoffs') and not covered.bucket.rows


async def test_covered_upload_for_an_open_record_never_settles(covered, monkeypatch):
    # Review F1: an open record's units can trail or still fail, so even a
    # covered answer keeps phone custody until the record closes.
    from utils.batch_pipeline import live_upload, record_lease_append

    covered.client.rows[ROW_PATH] = {**covered.client.rows[ROW_PATH], 'record_audio_closed': False}
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held an open record')))
    monkeypatch.setattr(live_upload, '_covered', lambda *args: False)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    response = await covered.upload()
    assert response.status_code == 503
    covered.check.assert_not_awaited()
    assert not covered.rows('wal_handoffs') and not covered.bucket.rows


async def test_closed_record_with_an_uncommitted_unit_keeps_phone_custody_then_settles(covered, monkeypatch):
    # Review F1/F5: a closed record's unit can still fail until it commits, and a
    # held receipt is only polled. Keep the retry answer; the retry settles.
    from utils.batch_pipeline import live_upload, record_lease_append

    covered.client.rows[(f'{NS}_jobs', 'segment')]['state'] = 'queued'
    real_handoff = handoff.handoff
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held before commit')))
    monkeypatch.setattr(live_upload, '_covered', lambda *args: False)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    assert (await covered.upload()).status_code == 503
    covered.check.assert_not_awaited()
    assert not covered.rows('wal_handoffs') and not covered.bucket.rows
    covered.client.rows[(f'{NS}_jobs', 'segment')]['state'] = 'committed'
    monkeypatch.setattr(handoff, 'handoff', real_handoff)
    assert (await covered.upload()).status_code == 200
    assert capacity.sample(covered.client) == {'bytes': 0, 'files': 0}


async def test_record_with_a_prior_handoff_and_an_uncommitted_unit_answers_retry_then_settles(covered, monkeypatch):
    # Review F5 re-check: with a prior handoff the legacy path must not run, and a
    # new hold would only be polled; answer the retry wait so a later upload settles.
    covered.client.rows[ROW_PATH] = {**covered.client.rows[ROW_PATH], 'record_wal_handoff_present': True}
    covered.client.rows[(f'{NS}_jobs', 'segment')]['state'] = 'leased'
    real_handoff = handoff.handoff
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held before commit')))
    response = await covered.upload()
    assert response.status_code == 503
    assert json.loads(response.body)['code'] == 'record_capture_pending'
    covered.check.assert_not_awaited()
    covered.client.rows[(f'{NS}_jobs', 'segment')]['state'] = 'committed'
    monkeypatch.setattr(handoff, 'handoff', real_handoff)
    assert (await covered.upload()).status_code == 200


def test_a_partially_covered_bundle_is_not_covered():
    # Design review: one heard unit cannot release a bundle whose other unit the record missed.
    first = voice(2.0, seed=1)
    artifacts = Artifacts({'r1': wav(first)})
    units = [unit(first, 1000.0), unit(voice(2.0, seed=2), 1010.0)]
    assert settle.envelope_coverage(units, [job('r1', 1000.0, 2.0)], artifacts).outcome == settle.OUTSIDE


def test_envelope_never_stands_in_for_a_source_position_proof():
    from utils.batch_pipeline.live_upload import _envelope_settlement_allowed

    class Measured(dict):
        measured: dict = {}

    unpositioned = Measured()
    assert _envelope_settlement_allowed(False, 'settle', unpositioned)
    # An active position cohort: only the position proof may release the copy.
    assert not _envelope_settlement_allowed(True, 'settle', unpositioned)
    measured = Measured()
    measured.measured = {('drain', 'matched'): 3.0, ('drain', 'unknown'): 1.0}
    assert _envelope_settlement_allowed(True, 'measure', measured)
    measured.measured = {('drain', 'matched'): 3.0, ('drain', 'conflict'): 0.02}
    assert not _envelope_settlement_allowed(True, 'measure', measured)


async def test_failed_position_proof_keeps_phone_custody_without_an_envelope_check(covered, monkeypatch):
    from utils.batch_pipeline import live_upload, record_lease_append

    monkeypatch.setattr(live_upload, '_envelope_settlement_allowed', lambda *args: False)
    monkeypatch.setattr(handoff, 'handoff', AsyncMock(side_effect=AssertionError('held a failed proof')))
    monkeypatch.setattr(live_upload, '_covered', lambda *args: False)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    response = await covered.upload()
    assert response.status_code == 503
    covered.check.assert_not_awaited()
    assert not covered.rows('wal_handoffs') and not covered.bucket.rows


async def test_settlement_kill_switch_restores_phase_1(covered, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'false')
    response = await covered.upload()
    assert response.status_code == 202
    covered.check.assert_not_awaited()
    assert capacity.sample(covered.client)['files'] == 2


async def test_privacy_change_before_settlement_keeps_files_held(covered, monkeypatch):
    real = database.settle

    def blocked(*args, **kwargs):
        raise BatchPrivacyBlocked('synthetic generation change')

    monkeypatch.setattr(database, 'settle', blocked)
    response = await covered.upload()
    assert response.status_code == 503
    assert json.loads(response.body)['code'] == 'record_capture_pending'
    assert all(row['state'] == 'pending' for row in covered.rows('wal_obligations').values())
    monkeypatch.setattr(database, 'settle', real)


async def test_settle_is_idempotent_and_later_erasure_releases_nothing_twice(covered):
    assert (await covered.upload()).status_code == 200
    bundle = next(iter(covered.rows('wal_handoffs').values()))
    again = database.settle(covered.client, NS, UID, bundle['job_id'], 'other')
    assert again['settlement'] == handoff.SETTLEMENT_METHOD
    file_id = next(iter(covered.rows('wal_files')))
    reference = covered.client.collection(NS + '_intakes').document(file_id)
    storage.delete_record_wal_original(UID, covered.rows('wal_files')[file_id]['receipt'])
    capacity.erase_file(covered.client, reference, UID)
    assert capacity.sample(covered.client) == {'bytes': 0, 'files': 0}
    assert len(covered.rows('wal_files')) == 1


async def test_settle_refuses_another_owner_and_unaccepted_bundles(covered):
    covered.outcome['value'] = (settle.OUTSIDE, 0.0)
    assert (await covered.upload()).status_code == 503
    bundle = next(iter(covered.rows('wal_handoffs').values()))
    with pytest.raises(database.HandoffConflict):
        database.settle(covered.client, NS, 'someone-else', bundle['job_id'], 'x')
    with pytest.raises(database.HandoffConflict):
        database.settle(covered.client, NS, UID, database.JOB_PREFIX + 'missing', 'x')


# --- contract B29: commit the exact originals before any decode --------------------------


async def test_originals_are_committed_before_the_settle_proof_decodes(covered):
    seen = {}

    def observe(*args):
        seen['originals'] = len(covered.bucket.rows)
        seen['pending'] = sorted(row['state'] for row in covered.rows('wal_obligations').values())
        return (settle.COVERED, 4.0)

    covered.check.side_effect = observe
    assert (await covered.upload()).status_code == 200
    assert seen == {'originals': 2, 'pending': ['pending', 'pending']}


async def test_a_decode_failure_after_commit_keeps_the_original_and_obligation_then_a_retry_settles(covered):
    covered.check.side_effect = RuntimeError('synthetic decode failure')
    response = await covered.upload()
    assert response.status_code == 503 and json.loads(response.body)['code'] == 'record_capture_pending'
    assert getattr(response, 'handoff_held', False) is True
    assert len(covered.bucket.rows) == 2
    assert all(row['state'] == 'pending' for row in covered.rows('wal_obligations').values())
    assert capacity.sample(covered.client)['files'] == 2
    covered.check.side_effect = lambda *args: (settle.COVERED, 4.0)
    assert (await covered.upload()).status_code == 200
    assert len(covered.bucket.rows) == 2  # retained; nothing written twice
    assert capacity.sample(covered.client) == {'bytes': 0, 'files': 0}


async def test_uncovered_handoff_503_carries_retry_coverage_for_precheck(covered, monkeypatch):
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_WAIT_MEMO', 'true')
    covered.outcome['value'] = (settle.OUTSIDE, 1.5)
    response = await covered.upload()
    assert response.status_code == 503
    assert getattr(response, 'handoff_held', False) is True
    assert response.retry_coverage is not None
    owner, key, total_bytes = response.retry_coverage
    assert owner and key.startswith('envelope_v2:') and total_bytes > 0


# --- read-only shadow (RECORD_WAL_SETTLE_SHADOW_PERCENT) --------------------------------


def _shadow_row():
    return {'record_audio_closed': True}


def _shadow_jobs():
    return [{**job('r1', 1000.0, 2.0), 'state': 'committed'}]


@pytest.fixture
def shadow(monkeypatch):
    from utils.batch_pipeline import record_wal_settle_shadow as module

    calls = []

    def check(paths, jobs, store, budget):
        calls.append(budget)
        return settle.Verdict(settle.DIFFERS, settle.COVERED, 0.0)

    monkeypatch.setattr(module, '_check', check)
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    module.calls = calls
    return module


def _shadow_count(v1, v2):
    from utils.batch_pipeline import record_wal_metrics

    return record_wal_metrics.settle_shadow.labels(v1, v2)._value.get()


async def test_shadow_percent_zero_never_fetches(shadow, monkeypatch):
    monkeypatch.delenv('RECORD_WAL_SETTLE_SHADOW_PERCENT', raising=False)
    assert await shadow.observe(uid=UID, row=_shadow_row(), paths=[], jobs=_shadow_jobs(), store=None) is None
    for value in ('0', '5', 'x', '-1'):
        monkeypatch.setenv('RECORD_WAL_SETTLE_SHADOW_PERCENT', value)
        assert await shadow.observe(uid=UID, row=_shadow_row(), paths=[], jobs=_shadow_jobs(), store=None) is None
    monkeypatch.setenv('RECORD_WAL_SETTLE_SHADOW_PERCENT', '100')
    monkeypatch.setenv('K_SERVICE', 'backend-sync-status')
    assert await shadow.observe(uid=UID, row=_shadow_row(), paths=[], jobs=_shadow_jobs(), store=None) is None
    assert shadow.calls == []


async def test_shadow_counts_v1_and_v2_with_one_bounded_budget(shadow, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_SETTLE_SHADOW_PERCENT', '100')
    before = _shadow_count(settle.COVERED, settle.DIFFERS)
    outcome = await shadow.observe(uid=UID, row=_shadow_row(), paths=[], jobs=_shadow_jobs(), store=None)
    assert outcome == settle.DIFFERS
    assert _shadow_count(settle.COVERED, settle.DIFFERS) == before + 1
    (budget,) = shadow.calls
    assert (budget.max_bytes, budget.max_objects) == (settle.READ_MAX_BYTES, settle.READ_MAX_OBJECTS)


async def test_shadow_skips_unready_records_a_busy_slot_and_counts_failures(shadow, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_SETTLE_SHADOW_PERCENT', '100')
    open_row = {'record_audio_closed': False}
    pending = [{**job('r1', 1000.0, 2.0), 'state': 'queued'}]
    assert await shadow.observe(uid=UID, row=open_row, paths=[], jobs=_shadow_jobs(), store=None) is None
    assert await shadow.observe(uid=UID, row=_shadow_row(), paths=[], jobs=pending, store=None) is None
    assert shadow.calls == []
    from utils.batch_pipeline import record_wal_metrics

    busy = record_wal_metrics.settle_shadow_skipped._value.get()
    assert shadow._slot.acquire(blocking=False)
    try:
        assert await shadow.observe(uid=UID, row=_shadow_row(), paths=[], jobs=_shadow_jobs(), store=None) is None
    finally:
        shadow._slot.release()
    assert record_wal_metrics.settle_shadow_skipped._value.get() == busy + 1

    def exhausted(*args):
        from utils.batch_pipeline.artifact_reads import ArtifactReadLimit

        raise ArtifactReadLimit('artifact byte limit')

    monkeypatch.setattr(shadow, '_check', exhausted)
    failed = _shadow_count('check_failed', 'check_failed')
    assert await shadow.observe(uid=UID, row=_shadow_row(), paths=[], jobs=_shadow_jobs(), store=None) == 'check_failed'
    assert _shadow_count('check_failed', 'check_failed') == failed + 1


async def test_shadow_runs_only_on_the_strict_503_path(covered, monkeypatch):
    from utils.batch_pipeline import live_upload, record_lease_append, record_wal_settle_shadow

    observe = AsyncMock(return_value=None)
    monkeypatch.setattr(record_wal_settle_shadow, 'observe', observe)
    covered.outcome['value'] = (settle.OUTSIDE, 0.0)
    assert (await covered.upload()).status_code == 503  # Phase 2 checked this hold already.
    observe.assert_not_awaited()
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    covered.client.rows[ROW_PATH] = {**covered.client.rows[ROW_PATH], 'record_wal_handoff_present': False}
    monkeypatch.setattr(live_upload, '_covered', lambda *args: False)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    from tests.unit.test_record_wal_handoff import make_wal

    fresh = [make_wal(covered.paths[0].parent, ordinal) for ordinal in (7, 8)]
    response = await covered.upload(fresh)
    assert response.status_code == 503
    observe.assert_awaited_once()


def test_speech_too_sparse_for_any_shape_block_is_held():
    # Review F2/F5: one loud hop per 500 ms passes the level rule against any
    # loud record audio, and gives the shape rule nothing to correlate.
    phone = silence(1.0)
    for start in range(0, len(phone), 8000):
        phone[start : start + 160] = 20000.0
    noise = 20000.0 * np.random.default_rng(3).standard_normal(len(phone)) / 3
    verdict = check(phone, noise)
    assert verdict.outcome == settle.TOO_SHORT and verdict.level_outcome == settle.COVERED


def test_one_record_gap_hop_does_not_fail_a_window_that_meets_the_heard_share():
    # Review F4: the documented rule is a share of loud hops, not every hop.
    speech = tone(2.0)
    record = speech.copy()
    gap_at = 1000.0 + 0.95
    first = Artifacts({'r1': wav(record[: int(0.95 * RATE)]), 'r2': wav(record[int(0.96 * RATE) :])})
    jobs = [job('r1', 1000.0, 0.95), job('r2', gap_at + 0.01, 1.04)]
    verdict = settle.envelope_coverage([unit(speech, 1000.0)], jobs, first)
    assert verdict.level_outcome == settle.COVERED


def test_the_read_budget_deadline_bounds_decode_and_feature_work():
    from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit

    expired = ArtifactReadBudget(0.0, settle.READ_MAX_BYTES, settle.READ_MAX_OBJECTS)
    with pytest.raises(ArtifactReadLimit):
        settle.envelope_coverage([unit(voice(1.0, seed=1), 1000.0)], [job('r1', 1000.0, 1.0)], Artifacts({}), expired)


async def test_handoff_drains_each_reserved_file_once_from_its_own_clock(covered, monkeypatch):
    from utils.observability import queue_flow_transaction

    covered.outcome['value'] = (settle.OUTSIDE, 0.0)
    assert (await covered.upload()).status_code == 503
    bundle = next(iter(covered.rows('wal_handoffs').values()))
    for index, file_id in enumerate(covered.rows('wal_files')):
        covered.client.rows[(NS + '_intakes', file_id)]['wal_pending_since'] = 100 + index
    ages = []
    monkeypatch.setattr(queue_flow_transaction, 'observe_drain_age', lambda *args: ages.append(args))
    with pytest.raises(database.HandoffConflict):
        database.settle(covered.client, NS, 'other-owner', bundle['job_id'], 'coverage')
    assert ages == []
    database.settle(covered.client, NS, UID, bundle['job_id'], 'coverage')
    database.settle(covered.client, NS, UID, bundle['job_id'], 'coverage')
    assert sorted(ages) == [('record_wal_handoff', 100, 'done'), ('record_wal_handoff', 101, 'done')]
