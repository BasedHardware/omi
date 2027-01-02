"""Tests for Opus WAL file decoding in sync.py.

Covers the decode_opus_file_to_wav and decode_files_to_wav functions,
focusing on failure modes that cause WALs to become permanently stuck:

  - Corrupt frames (opuslib raises) → reject the whole file, never partial-success
  - Corrupt length prefix → reject the whole file without reading garbage data
  - Empty / missing files → must return False without leaving stale WAV behind
  - All-corrupt payload → must return False (no partial WAV created)
  - Short decoded audio (< 1 s) → decode_files_to_wav preserves it for VAD

Each scenario corresponds to a real-world sticky-pending failure mode.
"""

from utils.other import owned_paths  # noqa: F401 - retain real scratch guard across legacy package stubs

import enum
import importlib.util
import io
import os
import struct
import sys
import tempfile
import wave
from types import ModuleType
from typing import cast
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

# ---------------------------------------------------------------------------
# Stubs — isolate from heavy deps before importing sync
# ---------------------------------------------------------------------------
# Keep the real utils.other namespace so pure transitive helpers remain importable;
# only its heavyweight storage/endpoints leaves need stubs.

_stub_modules = [
    'database._client',
    'database.redis_db',
    'database.fair_use',
    'database.users',
    'database.user_usage',
    'database.conversations',
    'database.cache',
    'database.sync_jobs',
    'firebase_admin',
    'firebase_admin.messaging',
    'opuslib',
    'models.conversation',
    'models.conversation_enums',
    'models.transcript_segment',
    'utils.conversations.process_conversation',
    'utils.sync.bridge',
    'utils.conversations.factory',
    'utils.other.endpoints',
    'utils.other.storage',
    'utils.other.local_storage',
    'utils.encryption',
    'utils.analytics',
    'utils.byok',
    'utils.cloud_tasks',
    'utils.http_client',
    'utils.stt.pre_recorded',
    'utils.stt.vad',
    'utils.speaker_assignment',
    'utils.speaker_identification',
    'utils.stt.speaker_embedding',
    'utils.fair_use',
    'utils.subscription',
    'utils.log_sanitizer',
    'utils.executors',
    'pydub',
    'numpy',
    'httpx',
]
for _mod in _stub_modules:
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()


def _ensure_attrs(module_name, attrs):
    module = sys.modules.setdefault(module_name, MagicMock())
    for attr in attrs:
        if not hasattr(module, attr):
            setattr(module, attr, MagicMock())
    return module


class _ConversationSource:
    omi = 'omi'
    limitless = 'limitless'
    unknown = 'unknown'


def _ensure_conversation_source_stub():
    source = getattr(sys.modules.setdefault('models.conversation_enums', MagicMock()), 'ConversationSource', None)
    if source is None or not all(hasattr(source, attr) for attr in ('omi', 'limitless')):
        sys.modules['models.conversation_enums'].ConversationSource = _ConversationSource

    conversation_mod = sys.modules.setdefault('models.conversation', MagicMock())
    if not hasattr(getattr(conversation_mod, 'ConversationSource', None), 'omi'):
        conversation_mod.ConversationSource = sys.modules['models.conversation_enums'].ConversationSource


def _install_python_multipart_stub():
    if 'python_multipart' in sys.modules:
        return False
    if importlib.util.find_spec('python_multipart') is not None:
        return False

    mod = ModuleType('python_multipart')
    mod.__version__ = '0.0.20'
    sys.modules['python_multipart'] = mod
    return True


sys.modules['database.redis_db'].r = MagicMock()
sys.modules['database._client'].db = MagicMock()
_ensure_attrs('opuslib', ['Decoder'])
_ensure_attrs('database.conversations', ['get_closest_conversation_to_timestamps', 'update_conversation_segments'])
_ensure_attrs(
    'database.sync_jobs',
    [
        'TERMINAL_STATUSES',
        'create_sync_job',
        'get_sync_job',
        'update_sync_job',
        'mark_job_processing',
        'finalize_sync_job',
        'mark_job_completed',
        'mark_job_failed',
        'mark_job_queued_for_retry',
        'try_acquire_job_run_lock',
        'release_job_run_lock',
        'add_processed_segment',
        'get_processed_segments',
        'try_mark_once',
    ],
)
_ensure_attrs('models.conversation', ['Conversation', 'CreateConversation'])
_ensure_conversation_source_stub()
_ensure_attrs('models.transcript_segment', ['TranscriptSegment'])
_ensure_attrs('utils.conversations.factory', ['deserialize_conversation'])
_ensure_attrs('utils.conversations.process_conversation', ['process_conversation'])
_ensure_attrs('utils.analytics', ['record_usage'])
_ensure_attrs('utils.other.endpoints', ['get_current_user_uid'])
_ensure_attrs(
    'utils.other.storage',
    [
        'get_syncing_file_temporal_signed_url',
        'delete_syncing_temporal_file',
        'schedule_syncing_temporal_file_deletion',
        'upload_syncing_temporal_file',
        'download_syncing_temporal_file',
        'download_audio_chunks_and_merge',
        'get_or_create_merged_audio',
        'get_merged_audio_signed_url',
        'download_legacy_merged_wav',
        'get_playback_artifact_signed_url',
        'download_playback_artifact',
        'upload_playback_artifact',
        'mark_playback_unavailable',
        'is_playback_unavailable',
        'enqueue_conversation_audio_merge',
        '_PRECACHE_FILE_SEM',
    ],
)
_ensure_attrs('utils.byok', ['get_byok_keys', 'set_byok_keys', 'has_byok_keys'])
_ensure_attrs(
    'utils.cloud_tasks',
    [
        'enqueue_sync_job',
        'get_sync_tasks_max_attempts',
        'is_audio_merge_dispatch_enabled',
        'is_cloud_tasks_dispatch_enabled',
        'verify_audio_merge_cloud_tasks_oidc',
        'verify_cloud_tasks_oidc',
    ],
)
_ensure_attrs('utils.http_client', ['_get_semaphore'])
_ensure_attrs(
    'utils.executors',
    [
        'critical_executor',
        'db_executor',
        'postprocess_executor',
        'storage_executor',
        'sync_executor',
        'run_blocking',
        'start_background_task',
        'submit_with_context',
    ],
)
_ensure_attrs('utils.stt.pre_recorded', ['postprocess_words', 'prerecorded'])
_ensure_attrs('utils.stt.vad', ['vad_is_empty'])
_ensure_attrs(
    'utils.fair_use',
    [
        'record_speech_ms',
        'get_rolling_speech_ms',
        'check_soft_caps',
        'is_hard_restricted',
        'trigger_classifier_if_needed',
        'is_dg_budget_exhausted',
        'get_enforcement_stage',
        'record_dg_usage_ms',
        'FAIR_USE_ENABLED',
        'FAIR_USE_RESTRICT_DAILY_DG_MS',
    ],
)
_ensure_attrs('utils.speaker_assignment', ['process_speaker_assigned_segments'])
_ensure_attrs('utils.speaker_identification', ['detect_speaker_from_text'])
_ensure_attrs(
    'utils.stt.speaker_embedding',
    ['extract_embedding_from_bytes', 'compare_embeddings', 'speaker_embedding_configured', 'SPEAKER_MATCH_THRESHOLD'],
)
_ensure_attrs('utils.subscription', ['has_transcription_credits'])
_ensure_attrs('pydub', ['AudioSegment'])
_ensure_attrs('models.conversation_enums', ['CategoryEnum'])


def _ensure_real_category_enum():
    """client_processing builds a pydantic model from this enum at import time."""
    enums_mod = sys.modules['models.conversation_enums']
    category = getattr(enums_mod, 'CategoryEnum', None)
    if not (isinstance(category, type) and issubclass(category, enum.Enum)):

        class CategoryEnum(str, enum.Enum):
            other = 'other'

        enums_mod.CategoryEnum = CategoryEnum


_ensure_real_category_enum()
if 'google.cloud.tasks_v2' not in sys.modules:
    sys.modules['google.cloud.tasks_v2'] = MagicMock()
if 'google.cloud.firestore_v1' not in sys.modules:
    # The lifecycle import now reaches FieldFilter at module scope; give the
    # google.cloud MagicMock a submodule instead of a bare attribute.
    sys.modules['google.cloud.firestore_v1'] = MagicMock()
if 'google.cloud.storage' not in sys.modules:
    sys.modules['google.cloud.storage'] = MagicMock()
if 'google.cloud.storage.retry' not in sys.modules:
    sys.modules['google.cloud.storage.retry'] = MagicMock()
if 'google.cloud.exceptions' not in sys.modules:
    _gcp_exc = ModuleType('google.cloud.exceptions')
    _gcp_exc.NotFound = type('NotFound', (Exception,), {})
    sys.modules['google.cloud.exceptions'] = _gcp_exc
if not hasattr(sys.modules.setdefault('google.cloud', MagicMock()), 'tasks_v2'):
    sys.modules['google.cloud'].tasks_v2 = sys.modules['google.cloud.tasks_v2']
sys.modules['utils.log_sanitizer'].sanitize = lambda x: x
sys.modules['utils.log_sanitizer'].sanitize_pii = lambda x: x

_remove_python_multipart_stub = _install_python_multipart_stub()
try:
    from utils.sync.segment_split import _merge_and_cap_vad_segments
    from utils.sync.vad_segments import MAX_VAD_SEGMENT_SECONDS  # noqa: E402
    from utils.sync.files import (  # noqa: E402
        MAX_SYNC_FRAME_BYTES,
        decode_files_to_wav,
        decode_opus_file_to_wav,
        get_wav_duration,
        retrieve_file_paths,
    )
finally:
    if _remove_python_multipart_stub:
        sys.modules.pop('python_multipart', None)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

#: One frame of fake Opus-encoded bytes (content doesn't matter — decoder is mocked).
FAKE_OPUS_FRAME = b'\xaa\xbb\xcc' * 34  # 102 bytes

#: PCM returned by the mocked decoder: 320 bytes = 160 mono samples at 16-bit.
#: 100 such frames = 16 000 samples = 1.0 s at 16 kHz.
FAKE_PCM_FRAME = b'\x00' * 320


def _write_opus_bin(path: str, frames: list[bytes]) -> None:
    """Write a length-prefixed Omi WAL file (the on-device Opus format)."""
    with open(path, 'wb') as f:
        for frame in frames:
            f.write(struct.pack('<I', len(frame)))
            f.write(frame)


def _good_decoder(pcm_per_call: bytes = FAKE_PCM_FRAME):
    """Return a mock Decoder class whose decode() always succeeds."""
    instance = MagicMock()
    instance.decode.return_value = pcm_per_call
    klass = MagicMock(return_value=instance)
    return klass, instance


def _failing_decoder(fail_on: set[int], pcm_per_call: bytes = FAKE_PCM_FRAME):
    """Return a mock Decoder that raises OpusError for specific frame indices."""
    call_count = {'n': 0}

    def _decode(opus_data, frame_size):
        idx = call_count['n']
        call_count['n'] += 1
        if idx in fail_on:
            raise Exception(f'OpusError: frame {idx} is corrupt')
        return pcm_per_call

    instance = MagicMock()
    instance.decode.side_effect = _decode
    klass = MagicMock(return_value=instance)
    return klass, instance


# ---------------------------------------------------------------------------
# decode_opus_file_to_wav
# ---------------------------------------------------------------------------


class TestDecodeOpusFileToWav:
    """Unit tests for decode_opus_file_to_wav."""

    # --- Happy path ---

    def test_valid_file_returns_true_and_creates_wav(self):
        """All frames decode → True, WAV file created."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'test.bin')
            wav_path = os.path.join(d, 'test.wav')
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * 5)

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is True
            assert os.path.exists(wav_path)

    def test_correct_frame_count_in_wav(self):
        """Five decoded frames of 160 samples each → 800 WAV frames."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'test.bin')
            wav_path = os.path.join(d, 'test.wav')
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * 5)
            decode_opus_file_to_wav(bin_path, wav_path)

            with wave.open(wav_path, 'rb') as wf:
                assert wf.getnframes() == 5 * 160  # 160 samples per frame, 16-bit mono
                assert wf.getframerate() == 16000
                assert wf.getnchannels() == 1

    # --- Corrupt stream boundaries ---

    def test_corrupt_frame_in_middle_keeps_decoded_prefix(self):
        """Decoding stops at the bad frame; the frames already written survive."""
        klass, _ = _failing_decoder(fail_on={2})
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'test.bin')
            wav_path = os.path.join(d, 'test.wav')
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * 5)

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is True
            assert get_wav_duration(wav_path) > 0

    def test_first_frame_corrupt_rejects_file(self):
        """A corrupt first frame has no recoverable decoded result."""
        klass, _ = _failing_decoder(fail_on={0})
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'test.bin')
            wav_path = os.path.join(d, 'test.wav')
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * 5)

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is False
            assert not os.path.exists(wav_path)

    def test_frame_failure_emits_bounded_diagnostic_line(self, caplog):
        """SCA-6694: one event line with frame and TOC fields, keeping the existing line."""
        klass, _ = _failing_decoder(fail_on={2})
        frames = [b'\xf8' + b'\x01' * 9, FAKE_OPUS_FRAME, b'\x79' + b'\x02' * 40]
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'audio_uid42device_opus_16000_1_fs160_1710000000.bin')
            wav_path = bin_path.replace('.bin', '.wav')
            _write_opus_bin(bin_path, frames)

            with caplog.at_level('WARNING', logger='utils.sync.files'):
                assert decode_opus_file_to_wav(bin_path, wav_path, frame_size=160) is True

        messages = [record.getMessage() for record in caplog.records if record.name == 'utils.sync.files']
        assert 'Opus decode: frame failed exception_type=Exception' in messages
        assert (
            'event=sync_opus_decode_failure error=other error_code=none exception_type=Exception '
            'frame_index=2 frame_len=41 toc_config=15 toc_code=1 frame0_toc_config=31 '
            'codec=opus fs=160 decoded_frames=2'
        ) in messages
        assert not any('uid42' in message or d in message for message in messages)

    def test_corrupt_tail_keeps_valid_prefix(self):
        """An app kill truncates the tail; the recording before it is not lost."""
        klass, _ = _failing_decoder(fail_on={4})
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'test.bin')
            wav_path = os.path.join(d, 'test.wav')
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * 5)

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is True
            assert get_wav_duration(wav_path) > 0

    def test_first_corrupt_frame_bounds_the_kept_prefix(self):
        """Decoding stops at the first bad frame, so later frames never land."""
        klass, instance = _failing_decoder(fail_on={1, 3})
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'test.bin')
            wav_path = os.path.join(d, 'test.wav')
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * 5)

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is True
            assert instance.decode.call_count == 2
            with wave.open(wav_path, 'rb') as wav_file:
                assert wav_file.getnframes() == len(FAKE_PCM_FRAME) // 2

    # --- All-corrupt payload ---

    def test_all_frames_corrupt_returns_false(self):
        """Every frame raises → frame_count stays 0 → False, no WAV created."""
        klass, _ = _failing_decoder(fail_on={0, 1, 2, 3, 4})
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'test.bin')
            wav_path = os.path.join(d, 'test.wav')
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * 5)

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is False
            assert not os.path.exists(wav_path), "Stale WAV must be cleaned up"

    def test_all_corrupt_single_frame_file_returns_false(self):
        """File with one frame that fails → False."""
        klass, _ = _failing_decoder(fail_on={0})
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'test.bin')
            wav_path = os.path.join(d, 'test.wav')
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME])

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is False
            assert not os.path.exists(wav_path)

    # --- File-level errors ---

    def test_empty_file_returns_false(self):
        """Zero-byte file → no frames → False."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'empty.bin')
            wav_path = os.path.join(d, 'empty.wav')
            open(bin_path, 'wb').close()  # touch

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is False

    def test_file_not_found_returns_false(self):
        """Non-existent input path → False without exception."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            result = decode_opus_file_to_wav(
                os.path.join(d, 'missing.bin'),
                os.path.join(d, 'missing.wav'),
            )
            assert result is False

    # --- Corrupt / malformed length prefix ---

    def test_truncated_frame_data_keeps_valid_prefix(self):
        """Length prefix says N bytes but file ends early: keep what decoded."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'truncated.bin')
            wav_path = os.path.join(d, 'truncated.wav')
            with open(bin_path, 'wb') as f:
                # Write one valid frame
                f.write(struct.pack('<I', len(FAKE_OPUS_FRAME)))
                f.write(FAKE_OPUS_FRAME)
                # Write a length prefix claiming 1000 bytes but only supply 10
                f.write(struct.pack('<I', 1000))
                f.write(b'\xaa' * 10)

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is True
            assert get_wav_duration(wav_path) > 0

    def test_truncated_frame_as_first_entry_returns_false(self):
        """Truncated data with no prior valid frames → False."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'trunc_first.bin')
            wav_path = os.path.join(d, 'trunc_first.wav')
            with open(bin_path, 'wb') as f:
                f.write(struct.pack('<I', 500))  # Says 500 bytes
                f.write(b'\xaa' * 10)  # Only 10 bytes follow

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is False
            assert not os.path.exists(wav_path)

    def test_incomplete_length_prefix_at_eof_keeps_valid_prefix(self):
        """Only 2 bytes remain for a length prefix: commit what already decoded."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'partial_prefix.bin')
            wav_path = os.path.join(d, 'partial_prefix.wav')
            with open(bin_path, 'wb') as f:
                f.write(struct.pack('<I', len(FAKE_OPUS_FRAME)))
                f.write(FAKE_OPUS_FRAME)
                f.write(b'\x00\x01')  # Incomplete length header at EOF

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is True
            assert get_wav_duration(wav_path) > 0

    def test_gigantic_length_prefix_stops_before_read(self):
        """0xFFFFFFFF frame length is refused without reading the claimed bytes."""
        klass, instance = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'giant_prefix.bin')
            wav_path = os.path.join(d, 'giant_prefix.wav')
            with open(bin_path, 'wb') as f:
                f.write(struct.pack('<I', len(FAKE_OPUS_FRAME)))
                f.write(FAKE_OPUS_FRAME)
                f.write(struct.pack('<I', 0xFFFFFFFF))  # 4 GB claimed
                f.write(b'\xaa' * 20)  # Must not be read as a frame

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is True
            assert instance.decode.call_count == 1
            assert get_wav_duration(wav_path) > 0

    def test_frame_length_above_cap_stops_before_read(self):
        """Malformed Opus frame lengths use the same cap as PCM decoding."""
        klass, instance = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = os.path.join(d, 'over_cap.bin')
            wav_path = os.path.join(d, 'over_cap.wav')
            with open(bin_path, 'wb') as f:
                f.write(struct.pack('<I', len(FAKE_OPUS_FRAME)))
                f.write(FAKE_OPUS_FRAME)
                f.write(struct.pack('<I', MAX_SYNC_FRAME_BYTES + 1))
                f.write(b'\xaa' * 20)

            result = decode_opus_file_to_wav(bin_path, wav_path)

            assert result is True
            assert instance.decode.call_count == 1
            assert get_wav_duration(wav_path) > 0


class TestOpusRawFrameWrites:
    """synceff: per-frame writeframesraw() must write exactly the bytes writeframes() wrote."""

    @staticmethod
    def _varying_decoder(fail_on: frozenset[int] = frozenset()):
        calls = {'n': 0}

        def _decode(opus_data, frame_size):
            idx = calls['n']
            calls['n'] += 1
            if idx in fail_on:
                raise Exception(f'OpusError: frame {idx} is corrupt')
            # Distinct PCM per frame so a dropped, reordered or repeated frame changes the bytes.
            return bytes((idx * 7 + j) % 256 for j in range(320))

        instance = MagicMock()
        instance.decode.side_effect = _decode
        return MagicMock(return_value=instance)

    def _decode_bytes(self, d, name, frames, mode, fail_on=frozenset(), tail=b''):
        bin_path = os.path.join(d, f'{name}_{mode}.bin')
        wav_path = os.path.join(d, f'{name}_{mode}.wav')
        _write_opus_bin(bin_path, frames)
        if tail:
            with open(bin_path, 'ab') as f:
                f.write(tail)
        with patch('utils.sync.files.Decoder', self._varying_decoder(fail_on)), patch.dict(
            os.environ, {'SYNC_OPUS_RAW_FRAME_WRITES': mode}
        ):
            samples: list[int] = []
            result = decode_opus_file_to_wav(bin_path, wav_path, decoded_frame_samples=samples)
        data = open(wav_path, 'rb').read() if os.path.exists(wav_path) else None
        return result, data, samples

    @pytest.mark.parametrize(
        'name,frames,fail_on,tail',
        [
            ('clean', [FAKE_OPUS_FRAME] * 250, frozenset(), b''),
            ('corrupt_middle', [FAKE_OPUS_FRAME] * 40, frozenset({17}), b''),
            ('truncated_prefix', [FAKE_OPUS_FRAME] * 12, frozenset(), b'\x01\x02'),
            ('truncated_frame', [FAKE_OPUS_FRAME] * 9, frozenset(), struct.pack('<I', 50) + b'\xaa' * 10),
            ('all_corrupt', [FAKE_OPUS_FRAME] * 3, frozenset({0}), b''),
        ],
    )
    def test_raw_frame_writes_match_legacy_bytes(self, name, frames, fail_on, tail):
        with tempfile.TemporaryDirectory() as d:
            raw = self._decode_bytes(d, name, frames, '1', fail_on, tail)
            legacy = self._decode_bytes(d, name, frames, '0', fail_on, tail)
        assert raw == legacy

    def test_raw_frame_writes_header_counts_every_frame(self):
        with tempfile.TemporaryDirectory() as d:
            result, data, samples = self._decode_bytes(d, 'header', [FAKE_OPUS_FRAME] * 37, '1')
            assert result is True and samples == [160] * 37
            with wave.open(io.BytesIO(data), 'rb') as wf:
                assert wf.getnframes() == 37 * 160
                assert len(wf.readframes(wf.getnframes())) == 37 * 320

    def test_kill_switch_restores_per_frame_writeframes(self):
        calls = {'writeframes': 0, 'writeframesraw': 0}
        real_write, real_raw = wave.Wave_write.writeframes, wave.Wave_write.writeframesraw

        def counting(method, key):
            def wrapper(self, data):
                calls[key] += 1
                return method(self, data)

            return wrapper

        with tempfile.TemporaryDirectory() as d, patch.object(
            wave.Wave_write, 'writeframes', counting(real_write, 'writeframes')
        ), patch.object(wave.Wave_write, 'writeframesraw', counting(real_raw, 'writeframesraw')):
            self._decode_bytes(d, 'switch_on', [FAKE_OPUS_FRAME] * 5, '1')
            assert calls == {'writeframes': 0, 'writeframesraw': 5}
            calls.update(writeframes=0, writeframesraw=0)
            self._decode_bytes(d, 'switch_off', [FAKE_OPUS_FRAME] * 5, '0')
            # writeframes() delegates to writeframesraw() and then patches the header.
            assert calls == {'writeframes': 5, 'writeframesraw': 5}


class TestRetrieveFilePaths:
    """Upload path validation for shared sync file helpers."""

    class _Upload:
        def __init__(self, filename: str):
            self.filename = filename
            self.file = io.BytesIO(b'payload')

    @pytest.mark.parametrize(
        "filename",
        [
            "../audio_omi_opus_16000_1_fs160_1710000000.bin",
            "nested/audio_omi_opus_16000_1_fs160_1710000000.bin",
            "nested\\audio_omi_opus_16000_1_fs160_1710000000.bin",
        ],
    )
    def test_rejects_path_separator_filenames(self, filename, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)

        with pytest.raises(Exception) as exc_info:
            retrieve_file_paths(cast(list, [self._Upload(filename)]), "u1")

        assert getattr(exc_info.value, "status_code", None) == 400
        assert not (tmp_path / "audio_omi_opus_16000_1_fs160_1710000000.bin").exists()

    @pytest.mark.parametrize("uid", ["", ".", "..", "nested/user", "nested\\user", "/absolute"])
    def test_invalid_user_directory_rejected_before_creation(self, uid, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        with pytest.raises(HTTPException) as error:
            retrieve_file_paths(cast(list, [self._Upload("audio_1710000000.bin")]), uid)
        assert error.value.status_code == 400
        assert not (tmp_path / "syncing").exists()

    @pytest.mark.parametrize("link_directory", [True, False])
    def test_upload_does_not_follow_links(self, link_directory, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        directory = tmp_path / "syncing" / "u1"
        other = tmp_path / "other"
        other.mkdir()
        name = "audio_1710000000.bin"
        (other / name).write_bytes(b"preserve")
        if link_directory:
            directory.parent.mkdir()
            directory.symlink_to(other, target_is_directory=True)
        else:
            directory.mkdir(parents=True)
            (directory / name).symlink_to(other / name)
        if link_directory:
            with pytest.raises(HTTPException) as error:
                retrieve_file_paths(cast(list, [self._Upload(name)]), "u1")
            assert error.value.status_code == 400
        else:
            [path] = retrieve_file_paths(cast(list, [self._Upload(name)]), "u1")
            assert not os.path.islink(path)  # Its own name, so the link is never opened.
        assert (other / name).read_bytes() == b"preserve"

    def test_valid_filename_stays_under_uid_directory(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)

        paths = retrieve_file_paths(cast(list, [self._Upload("audio_omi_opus_16000_1_fs160_1710000000.bin")]), "u1")

        [path] = paths
        assert os.path.dirname(path) == "syncing/u1"
        assert path.endswith("_audio_omi_opus_16000_1_fs160_1710000000.bin")
        assert (tmp_path / path).read_bytes() == b'payload'


# ---------------------------------------------------------------------------
# decode_files_to_wav (integration layer on top of decode_opus_file_to_wav)
# ---------------------------------------------------------------------------


class TestDecodeFilesToWavOpus:
    """Tests for decode_files_to_wav focusing on Opus routing and cleanup."""

    # At 16 kHz / frame_size=160, 100 frames = 1.0 s (meets the ≥1 s filter).
    ENOUGH_FRAMES = 101

    def _write_valid_opus_bin(self, path: str, n_frames: int = None) -> None:
        _write_opus_bin(path, [FAKE_OPUS_FRAME] * (n_frames or self.ENOUGH_FRAMES))

    def _opus_filename(self, tmpdir: str, ts: int = 1710000000) -> str:
        """Standard Omi Opus filename used by the device."""
        return os.path.join(tmpdir, f'audio_omi_opus_16000_1_fs160_{ts}.bin')

    # --- File routing ---

    @pytest.mark.parametrize('suffix', ['.bin', '.wav'])
    def test_decode_rejects_linked_files_before_io(self, tmp_path, suffix):
        other = tmp_path / 'other'
        other.write_bytes(b'preserve')
        source = tmp_path / 'recording.bin'
        if suffix == '.wav':
            self._write_valid_opus_bin(str(source))
        source.with_suffix(suffix).symlink_to(other)
        with pytest.raises(HTTPException) as error:
            decode_files_to_wav([str(source)])
        assert error.value.status_code == 400
        assert source.exists()
        assert other.read_bytes() == b'preserve'

    def test_decode_rejects_paths_outside_scratch(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(tempfile, 'gettempdir', lambda: str(tmp_path / 'temp'))
        source = tmp_path / 'recording.bin'
        self._write_valid_opus_bin(str(source))
        with pytest.raises(HTTPException) as error:
            decode_files_to_wav([str(source)])
        assert error.value.status_code == 400
        assert source.exists()
        assert not source.with_suffix('.wav').exists()

    @pytest.mark.parametrize('named,used', [(320, 320), (480, 1920), (999999999, 1920)])
    def test_a_file_decodes_whatever_frame_size_its_name_gives(self, named, used):
        klass, decoder = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            source = os.path.join(d, f'audio_omi_opus_16000_1_fs{named}_1710000000.bin')
            self._write_valid_opus_bin(source)
            assert decode_files_to_wav([source]) == [source.replace('.bin', '.wav')]
        assert {call.kwargs['frame_size'] for call in decoder.decode.call_args_list} == {used}

    def test_valid_opus_file_included_in_output(self):
        """Valid Opus file with > 1 s of audio → wav path included."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = self._opus_filename(d)
            self._write_valid_opus_bin(bin_path)

            wav_files = decode_files_to_wav([bin_path])

            assert len(wav_files) == 1
            assert wav_files[0].endswith('.wav')
            assert os.path.exists(wav_files[0])

    def test_frame_size_parsed_from_filename(self):
        """_fs320 in filename → frame_size=320 passed to decoder."""
        klass, instance = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            # fs320 filename
            bin_path = os.path.join(d, f'audio_omi_opus_16000_1_fs320_1710000000.bin')
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * self.ENOUGH_FRAMES)

            decode_files_to_wav([bin_path])

            # All decode() calls should use frame_size=320
            for call in instance.decode.call_args_list:
                assert call.kwargs.get('frame_size') == 320

    # --- Failure / cleanup ---

    def test_all_corrupt_frames_file_is_rejected(self):
        """Decode returns False → invalid input, never a silent success."""
        klass, _ = _failing_decoder(fail_on=set(range(self.ENOUGH_FRAMES)))
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = self._opus_filename(d)
            self._write_valid_opus_bin(bin_path)

            with pytest.raises(HTTPException) as exc_info:
                decode_files_to_wav([bin_path])

            assert exc_info.value.status_code == 400
            assert not os.path.exists(bin_path), ".bin must be cleaned up on failure"

    def test_bin_file_deleted_after_successful_decode(self):
        """Successful decode → .bin removed (not left as an orphan)."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = self._opus_filename(d)
            self._write_valid_opus_bin(bin_path)

            decode_files_to_wav([bin_path])

            assert not os.path.exists(bin_path)

    # --- Duration filter ---

    def test_too_short_audio_is_preserved_for_vad(self):
        """< 1 s of decoded audio is not proof of silence."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = self._opus_filename(d)
            # 5 frames × 160 samples = 800 samples = 0.05 s → below 1 s threshold
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * 5)

            wav_files = decode_files_to_wav([bin_path])

            assert wav_files == [bin_path.replace('.bin', '.wav')]
            wav_path = bin_path.replace('.bin', '.wav')
            assert os.path.exists(wav_path), "Short WAV must reach the VAD stage"

    def test_exactly_one_second_included(self):
        """Exactly 1.0 s decoded (100 frames × 160 samples at 16 kHz) → included."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = self._opus_filename(d)
            # 100 frames × 160 samples / 16000 Hz = 1.0 s
            _write_opus_bin(bin_path, [FAKE_OPUS_FRAME] * 100)

            wav_files = decode_files_to_wav([bin_path])

            # duration == 1.0 → NOT excluded (< 1 check, not <=)
            assert len(wav_files) == 1

    # --- Multiple files ---

    def test_unreadable_file_does_not_discard_its_batch(self):
        """A file that decodes nothing is dropped; its siblings still sync."""
        with tempfile.TemporaryDirectory() as d:
            valid_bin = self._opus_filename(d, ts=1710000001)
            corrupt_bin = self._opus_filename(d, ts=1710000002)

            call_count = {'n': 0}
            pcm = FAKE_PCM_FRAME

            def _make_instance(*args, **kwargs):
                call_count['n'] += 1
                inst = MagicMock()
                if call_count['n'] == 1:
                    inst.decode.return_value = pcm
                else:
                    inst.decode.side_effect = Exception("corrupt")
                return inst

            with patch('utils.sync.files.Decoder', side_effect=_make_instance):
                self._write_valid_opus_bin(valid_bin)
                _write_opus_bin(corrupt_bin, [FAKE_OPUS_FRAME] * 5)

                wav_files = decode_files_to_wav([valid_bin, corrupt_bin])

            assert wav_files == [valid_bin.replace('.bin', '.wav')]
            assert os.path.exists(valid_bin.replace('.bin', '.wav'))
            assert not os.path.exists(corrupt_bin.replace('.bin', '.wav'))
            assert not os.path.exists(valid_bin)
            assert not os.path.exists(corrupt_bin)

    def test_batch_fails_only_when_nothing_decodes(self):
        """Every file unreadable → 400, so the job is not marked complete."""
        klass, _ = _failing_decoder(fail_on=set(range(self.ENOUGH_FRAMES)))
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            first = self._opus_filename(d, ts=1710000001)
            second = self._opus_filename(d, ts=1710000002)
            self._write_valid_opus_bin(first)
            self._write_valid_opus_bin(second)

            with pytest.raises(HTTPException) as exc_info:
                decode_files_to_wav([first, second])

            assert exc_info.value.status_code == 400

    def test_truncated_tail_keeps_the_decodable_prefix(self):
        """An interrupted writer leaves a partial frame; earlier audio survives."""
        klass, _ = _good_decoder()
        with tempfile.TemporaryDirectory() as d, patch('utils.sync.files.Decoder', klass):
            bin_path = self._opus_filename(d)
            with open(bin_path, 'wb') as f:
                for _ in range(self.ENOUGH_FRAMES):
                    f.write(struct.pack('<I', len(FAKE_OPUS_FRAME)))
                    f.write(FAKE_OPUS_FRAME)
                f.write(struct.pack('<I', len(FAKE_OPUS_FRAME)))
                f.write(FAKE_OPUS_FRAME[:-1])

            wav_files = decode_files_to_wav([bin_path])

            assert wav_files == [bin_path.replace('.bin', '.wav')]
            assert get_wav_duration(wav_files[0]) > 0


class TestMergeAndCapVadSegments:
    """VAD merge + per-segment length cap that guards the STT worker from GPU OOM."""

    def _assert_within_cap(self, segments):
        for s in segments:
            assert s['end'] - s['start'] <= MAX_VAD_SEGMENT_SECONDS

    def test_close_spans_merge(self):
        out = _merge_and_cap_vad_segments([{'start': 0, 'end': 2}, {'start': 3, 'end': 5}])
        assert out == [{'start': 0, 'end': 5}]

    def test_far_apart_spans_not_merged(self):
        spans = [{'start': 0, 'end': 2}, {'start': 300, 'end': 320}]
        assert _merge_and_cap_vad_segments(spans) == [{'start': 0, 'end': 2}, {'start': 300, 'end': 320}]

    def test_continuous_audio_is_capped(self):
        # 50s spans 1s apart spanning ~900s would merge into one giant segment without the cap.
        spans = [{'start': i, 'end': i + 50} for i in range(0, 900, 51)]
        out = _merge_and_cap_vad_segments(spans)
        assert len(out) > 1
        self._assert_within_cap(out)
        for a, b in zip(out, out[1:]):
            assert b['start'] >= a['end']

    def test_single_long_span_is_split(self):
        out = _merge_and_cap_vad_segments([{'start': 0, 'end': 800}])
        self._assert_within_cap(out)
        assert out[0]['start'] == 0
        assert out[-1]['end'] == 800
        for a, b in zip(out, out[1:]):
            assert b['start'] == a['end']

    def test_exact_multiple_of_cap(self):
        cap = MAX_VAD_SEGMENT_SECONDS
        out = _merge_and_cap_vad_segments([{'start': 0, 'end': 2 * cap}])
        assert out == [{'start': 0, 'end': cap}, {'start': cap, 'end': 2 * cap}]

    def test_empty(self):
        assert _merge_and_cap_vad_segments([]) == []

    def test_input_not_mutated(self):
        spans = [{'start': 0, 'end': 2}, {'start': 3, 'end': 5}]
        _merge_and_cap_vad_segments(spans)
        assert spans == [{'start': 0, 'end': 2}, {'start': 3, 'end': 5}]
