"""Deterministic decode failures: one terminal refusal, no second decode or staging.

A proven-undecodable upload answers 400 ``audio_decode_failed`` on the first
decode and on every memo hit, so the phone parks that one recording (keeping its
audio) and drains the rest. ``SYNC_DECODE_FAILURE_TERMINAL_REFUSAL`` off restores
the retryable 503. Every other intake failure keeps the 503.
"""

from types import SimpleNamespace

import json
import logging
import struct

import pytest
from prometheus_client import REGISTRY

from config import go_batch
from config.policy import BatchUnitPolicy
from database import sync_record_wait_cache as cache
from database.batch_engine_pin import EnginePin
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import intake_support
from utils.batch_pipeline import capture_decode, go_session_intake, intake
from utils.sync import files as sync_files
from utils.sync.legacy_dark import LegacySyncMode

TERMINAL_BODY = {'code': 'audio_decode_failed', 'detail': 'Audio decode failed'}
RETRYABLE_BODY = {
    'code': 'sync_batch_unavailable',
    'detail': 'Sync is temporarily unavailable; retain local audio',
}


def _assert_terminal(response):
    # The phone maps any 400 to a definitive refusal of that one recording: it
    # isolates the file, keeps its audio (uploadRejected) and drains the rest.
    assert response.status_code == 400
    assert json.loads(response.body) == TERMINAL_BODY
    assert 'retry-after' not in response.headers


def _assert_retryable(response):
    assert response.status_code == 503
    assert response.headers['retry-after'] == '30'
    assert json.loads(response.body) == RETRYABLE_BODY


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
        assert nx and ex == 300
        if key in self.rows and self.now < self.rows[key][1]:
            return False
        self.rows[key] = (value, self.now + ex)
        self.expiries.append(ex)
        self.writes += 1
        return True


@pytest.fixture
def world(monkeypatch, tmp_path):
    return _memo_world(
        monkeypatch,
        tmp_path,
        user_row={'language': 'en', 'transcription_preferences': {'single_language_mode': True}},
        mode=LegacySyncMode.DARK,
    )


@pytest.fixture
def sampled_world(monkeypatch, tmp_path):
    # An unknown-multilingual upload whose owner still has legacy sync is decided
    # on its audio: intake decodes a private sample under phase `sample_decode`
    # before anything is staged. The admission gates default on; clear them off
    # the ambient environment so the sampled path is actually taken.
    for name in (
        'BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED',
        'BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED',
        'BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED',
        'STT_PRERECORDED_LANGUAGE_GUARD_ENABLED',
    ):
        monkeypatch.delenv(name, raising=False)
    return _memo_world(
        monkeypatch,
        tmp_path,
        user_row={'language': 'multi', 'transcription_preferences': {'single_language_mode': False}},
        mode=LegacySyncMode.ON,
    )


@pytest.fixture
def go_world(monkeypatch, tmp_path):
    # An owner already on Go Batch: the same decoder runs inside Go admission, under phase `go_session_admit`.
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake, 'requires_python_byok', lambda user: False)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda uid, **_: True)
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_receipt_lookup_enabled', lambda: False)
    monkeypatch.setattr(
        go_session_intake.go_session, '_call', lambda *a, **k: pytest.fail('undecodable audio reached the Go wire')
    )
    return _memo_world(
        monkeypatch,
        tmp_path,
        user_row={'language': 'en', 'transcription_preferences': {'single_language_mode': True}},
        mode=LegacySyncMode.DARK,
        routing_pin=EnginePin('go', 1),
    )


def _memo_world(monkeypatch, tmp_path, *, user_row, mode, routing_pin=None):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.delenv('SYNC_RECORD_DECODE_FAILURE_MEMO', raising=False)
    monkeypatch.delenv('SYNC_DECODE_FAILURE_TERMINAL_REFUSAL', raising=False)
    redis = ExpiringRedis()
    monkeypatch.setattr(cache, '_marker_redis', redis)
    store = MemoryStore()
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid=None: mode)

    def authorize(_store, _seed, snapshots):
        from utils.batch_pipeline.artifacts import ProtectionContext

        snapshots['user'] = dict(user_row)
        return ProtectionContext('standard', 0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    monkeypatch.setattr(intake, 'artifacts_for', lambda _store: SimpleNamespace(stage_audio=lambda *a, **kw: 'x'))
    counts = {'decode': 0, 'stage': 0, 'sample': 0}
    failure = {'error': ValueError('truncated sync audio frame')}

    def decode(*_args, **_kwargs):
        # A generator like the real decoder: the fault surfaces on iteration,
        # inside a decode phase, never at call time.
        counts['decode'] += 1
        raise failure['error']
        yield  # pragma: no cover

    monkeypatch.setattr(intake_support, 'decode_units', decode)

    real_sample_paths = intake._private_sample_paths

    def sample_paths(paths):
        counts['sample'] += 1
        return real_sample_paths(paths)

    monkeypatch.setattr(intake, '_private_sample_paths', sample_paths)
    path = tmp_path / '100.0_pcm16_16000_1.bin'
    path.write_bytes(b'\x00\x01' * 16000)

    async def upload(paths=None):
        return await intake.accept_upload(
            uid='synthetic-owner',
            job_id='new',
            content_id='synthetic-content',
            paths=paths or [str(path)],
            lane='fresh',
            recording_age_seconds=0,
            source='omi',
            should_lock=False,
            conversation_id=None,
            client_device_id='synthetic-device',
            client_platform='ios',
            policy=BatchUnitPolicy(batch_enabled=True, live_record_enabled=False),
            routing_pin=routing_pin,
        )

    return SimpleNamespace(redis=redis, store=store, counts=counts, failure=failure, upload=upload, tmp_path=tmp_path)


DETERMINISTIC = [
    ValueError('truncated sync audio frame'),
    ValueError('invalid sync audio frame'),
    ValueError('empty sync audio'),
    ValueError('unsupported sync PCM format'),
    ValueError('empty decoded sync audio'),
    ValueError('sync decode did not preserve every uploaded frame'),
    ValueError('capture bundle exceeds bounded conversation-unit limit'),
]


class Synthetic400(Exception):
    status_code = 400
    detail = 'Audio decode failed'


@pytest.mark.parametrize('error', DETERMINISTIC + [Synthetic400('Audio decode failed')])
async def test_deterministic_failure_refuses_terminally_and_stops_re_decoding(world, error):
    world.failure['error'] = error
    memo_labels = {'memo': 'decode_failure'}
    memo_hits_before = REGISTRY.get_sample_value('omi_pipeline_record_wait_memo_hits_total', memo_labels) or 0
    first = await world.upload()
    _assert_terminal(first)
    assert world.counts['decode'] == 1
    assert world.redis.writes == 1
    assert world.redis.expiries == [300]

    repeat = await world.upload()
    # A memo hit answers the same terminal refusal, byte for byte, with no decode.
    _assert_terminal(repeat)
    assert repeat.body == first.body
    assert dict(repeat.headers) == dict(first.headers)
    assert world.counts['decode'] == 1
    assert world.redis.reads == 2
    assert (
        REGISTRY.get_sample_value('omi_pipeline_record_wait_memo_hits_total', memo_labels) or 0
    ) == memo_hits_before + 1


@pytest.mark.parametrize('value', ['false', '0', 'off', ' OFF '])
async def test_terminal_refusal_kill_switch_off_restores_the_exact_503(world, monkeypatch, value):
    monkeypatch.setenv('SYNC_DECODE_FAILURE_TERMINAL_REFUSAL', value)
    first = await world.upload()
    _assert_retryable(first)
    repeat = await world.upload()
    _assert_retryable(repeat)
    assert repeat.body == first.body and dict(repeat.headers) == dict(first.headers)
    # The memo still spares the second decode; only the answer reverts.
    assert world.counts['decode'] == 1
    assert world.redis.writes == 1


async def test_kill_switch_flip_applies_to_an_existing_memo(world, monkeypatch):
    # The memo stores the proven failure, never a response: the answer follows
    # the switch at read time in both directions.
    _assert_terminal(await world.upload())
    monkeypatch.setenv('SYNC_DECODE_FAILURE_TERMINAL_REFUSAL', 'false')
    _assert_retryable(await world.upload())
    monkeypatch.delenv('SYNC_DECODE_FAILURE_TERMINAL_REFUSAL')
    _assert_terminal(await world.upload())
    assert world.counts['decode'] == 1


async def test_the_memo_expires_and_the_check_runs_again(world):
    _assert_terminal(await world.upload())
    world.redis.now = 299.999
    _assert_terminal(await world.upload())
    assert world.counts['decode'] == 1
    world.redis.now = 300
    _assert_terminal(await world.upload())
    assert world.counts['decode'] == 2


@pytest.mark.parametrize(
    'error',
    [
        ValueError('serving intake requires a dedicated batch GPU pool'),
        ValueError('synthetic unexpected parse failure'),
        RuntimeError('synthetic Firestore contention'),
        TimeoutError('synthetic lost reply'),
    ],
)
async def test_non_decoder_failures_are_never_memoized(world, error):
    world.failure['error'] = error
    # Config, Firestore and lost-reply faults are not the uploaded bytes: they
    # keep the retryable 503 and are never refused terminally.
    _assert_retryable(await world.upload())
    _assert_retryable(await world.upload())
    assert world.counts['decode'] == 2
    assert world.redis.writes == 0


@pytest.mark.parametrize('value', ['false', '0', 'off', ' OFF '])
async def test_kill_switch_off_restores_the_repeat_decode(world, monkeypatch, value):
    monkeypatch.setenv('SYNC_RECORD_DECODE_FAILURE_MEMO', value)
    # Without the memo each retry decodes again and reaches the same refusal.
    _assert_terminal(await world.upload())
    _assert_terminal(await world.upload())
    assert world.counts['decode'] == 2
    assert world.redis.reads == world.redis.writes == 0


async def test_redis_outage_falls_through_to_the_full_decode(world, monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError('synthetic Redis outage')

    monkeypatch.setattr(world.redis, 'get', fail)
    monkeypatch.setattr(world.redis, 'set', fail)
    for _ in range(2):
        _assert_terminal(await world.upload())
    assert world.counts['decode'] == 2


def test_key_is_the_upload_identity_only(world, monkeypatch, tmp_path):
    key = intake._decode_failure_key
    path = tmp_path / 'a.bin'
    path.write_bytes(b'\x00' * 10)
    baseline = key('owner', 'content', [str(path)])
    assert baseline == key('owner', 'content', [str(path)])
    assert baseline != key('other-owner', 'content', [str(path)])
    assert baseline != key('owner', 'other-content', [str(path)])
    assert key('owner', 'content', [str(tmp_path / 'gone.bin')]) is None
    assert len(baseline) == 64 and '/' not in baseline
    assert 'a.bin' not in baseline and 'owner' not in baseline


def test_classifier_rejects_anything_outside_the_closed_vocabulary():
    from utils.batch_pipeline.capture_decode import is_deterministic_decode_failure

    assert is_deterministic_decode_failure(ValueError('empty sync audio'))
    assert is_deterministic_decode_failure(Synthetic400('Audio decode failed'))
    assert not is_deterministic_decode_failure(ValueError('serving intake requires a dedicated batch GPU pool'))
    assert not is_deterministic_decode_failure(RuntimeError('truncated sync audio frame'))
    assert not is_deterministic_decode_failure(ValueError('some other message'))


async def test_a_content_receipt_answers_before_the_decode_memo(world):
    # A durable receipt means this upload was already admitted; it must be
    # acknowledged on its own branch, never shadowed by a cached decode failure.
    world.store.rows['content', 'synthetic-owner/synthetic-content'] = {
        'dispatch_protocol': 'batch_v1',
        'job_id': 'bp_prior',
        'status': 'processing',
    }
    response = await world.upload()
    assert world.counts['decode'] == 0
    assert world.redis.reads == 0
    assert response is not None and response.status_code not in (400, 503)


async def test_sampled_upload_memoizes_a_deterministic_decode_failure(sampled_world):
    # The decoder fault surfaces while the private sample is decoded, before any
    # staging: the same closed vocabulary over the same bytes, so the same memo
    # must apply as on the main decode path.
    first = await sampled_world.upload()
    _assert_terminal(first)
    assert sampled_world.counts['sample'] == 1  # the sampled path itself ran
    assert sampled_world.counts['decode'] == 1
    assert sampled_world.redis.writes == 1
    assert sampled_world.redis.expiries == [300]

    repeat = await sampled_world.upload()
    _assert_terminal(repeat)
    assert repeat.body == first.body and dict(repeat.headers) == dict(first.headers)
    # The proven failure answers the same terminal refusal with no decode at all:
    # no sample directory is even linked for the retry.
    assert sampled_world.counts['sample'] == 1
    assert sampled_world.counts['decode'] == 1
    assert sampled_world.redis.reads == 2


@pytest.mark.parametrize('error', DETERMINISTIC + [Synthetic400('Audio decode failed')])
async def test_go_owner_gets_the_same_terminal_refusal_and_no_second_decode(go_world, error):
    go_world.failure['error'] = error
    first = await go_world.upload()
    _assert_terminal(first)
    assert (go_world.counts['decode'], go_world.redis.writes) == (1, 1)

    repeat = await go_world.upload()
    _assert_terminal(repeat)
    assert repeat.body == first.body and dict(repeat.headers) == dict(first.headers)
    assert go_world.counts['decode'] == 1


@pytest.mark.parametrize('error', [ValueError('missing workerd identity token'), RuntimeError('synthetic outage')])
async def test_go_admission_failures_that_are_not_the_audio_stay_retryable(go_world, error):
    go_world.failure['error'] = error
    _assert_retryable(await go_world.upload())
    _assert_retryable(await go_world.upload())
    assert (go_world.counts['decode'], go_world.redis.writes) == (2, 0)


async def test_go_owner_terminal_refusal_follows_the_kill_switch(go_world, monkeypatch):
    monkeypatch.setenv('SYNC_DECODE_FAILURE_TERMINAL_REFUSAL', 'false')
    _assert_retryable(await go_world.upload())


async def test_sampled_upload_kill_switch_off_still_repeats_the_sample_decode(sampled_world, monkeypatch):
    monkeypatch.setenv('SYNC_RECORD_DECODE_FAILURE_MEMO', 'false')
    _assert_terminal(await sampled_world.upload())
    _assert_terminal(await sampled_world.upload())
    assert sampled_world.counts['sample'] == sampled_world.counts['decode'] == 2
    assert sampled_world.redis.reads == sampled_world.redis.writes == 0


class _FailingOpusDecoder:
    """Decodes ``good`` frames, then fails every frame like libopus on corrupt packets."""

    good = 0

    def __init__(self, *_args):
        self.decoded = 0

    def decode(self, _data, frame_size):
        if self.decoded >= self.good:
            raise RuntimeError('synthetic OpusError: corrupted stream')
        self.decoded += 1
        return b'\x00\x01' * frame_size


def _opus_upload(tmp_path, frames: int) -> str:
    path = tmp_path / 'audio_omi_opus_fs160_1700000000.bin'
    path.write_bytes(b''.join(struct.pack('<I', 3) + b'\xfc\xff\xfe' for _ in range(frames)))
    return str(path)


@pytest.mark.parametrize('good_frames', [0, 3], ids=['no_decodable_frame', 'decodable_prefix'])
async def test_real_wal_decoder_failure_answers_the_terminal_refusal(world, monkeypatch, good_frames):
    # Through the real WAL decoder: zero decodable frames raise the legacy 400
    # ``Audio decode failed``; a decodable prefix trips the batch path's
    # every-frame custody check. Neither salvages a prefix (a 202 would let the
    # phone drop the undecodable tail), and both now refuse the one recording
    # terminally instead of holding the phone's queue on a retryable 503.
    monkeypatch.setattr(intake_support, 'decode_units', capture_decode.decode_units)
    monkeypatch.setattr(_FailingOpusDecoder, 'good', good_frames)
    monkeypatch.setattr(sync_files, '_get_opus_decoder_class', lambda: _FailingOpusDecoder)
    path = _opus_upload(world.tmp_path, frames=10)
    first = await world.upload([path])
    _assert_terminal(first)
    assert world.redis.writes == 1

    # The decoder removes the staged copy; the retry re-sends identical bytes.
    path = _opus_upload(world.tmp_path, frames=10)
    calls = {'count': 0}

    def counted(*_args, **_kwargs):
        calls['count'] += 1
        return _FailingOpusDecoder

    monkeypatch.setattr(sync_files, '_get_opus_decoder_class', counted)
    repeat = await world.upload([path])
    _assert_terminal(repeat)
    assert repeat.body == first.body
    assert calls['count'] == 0  # the memo answered; the bytes were not decoded again


def _intake_records(caplog):
    return [
        (record.levelno, record.getMessage().rsplit(' elapsed_ms=', 1)[0])
        for record in caplog.records
        if record.name == intake.__name__ and record.getMessage().startswith('event=batch_intake ')
    ]


async def test_refusal_and_its_kill_switch_log_the_readback_line(world, monkeypatch, caplog):
    # The production readback greps these exact lines: a refusal is a WARNING
    # `outcome=refused`, and the kill switch restores the ERROR `outcome=retry`.
    with caplog.at_level(logging.INFO, logger=intake.__name__):
        _assert_terminal(await world.upload())
    assert _intake_records(caplog) == [
        (
            logging.WARNING,
            'event=batch_intake outcome=refused exception_type=ValueError phase=decode deterministic=yes',
        )
    ]
    caplog.clear()
    world.redis.now = 300  # memo expired: decode again with the switch off
    monkeypatch.setenv('SYNC_DECODE_FAILURE_TERMINAL_REFUSAL', 'false')
    with caplog.at_level(logging.INFO, logger=intake.__name__):
        _assert_retryable(await world.upload())
    assert _intake_records(caplog) == [
        (logging.ERROR, 'event=batch_intake outcome=retry exception_type=ValueError phase=decode deterministic=yes')
    ]
