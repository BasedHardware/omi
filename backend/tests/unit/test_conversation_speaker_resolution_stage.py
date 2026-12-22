import io
import math
import os
import struct
import subprocess
import time
import types
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import database.audio_timeline as db_audio_timeline
import utils.audio_timeline as audio_timeline_module
import utils.conversations.audio_placement as placement_module
from models.audio_file import AudioFile, ChunkSpan
from models.conversation import AudioTimelineProvenance, Conversation
from models.structured import Structured
from models.transcript_segment import SpeakerIdentityStatus, TranscriptSegment
from utils.conversations import speaker_resolution as stage
from utils.conversations import final_pass_batch  # noqa: F401 - initialize the final-pass SDK graph before call timing
from utils.conversations.audio_placement import prepare_audio_coverage
from utils.conversations.smart_merge_policy import rebase_donor_segments
from utils.metrics import OMI_AUDIO_PLACEMENT_TOTAL, OMI_CONVERSATION_SPEAKER_RESOLUTION_REASONS_TOTAL
from utils.other.audio_chunks import AudioChunkReadSession

SR = 16000
STARTED = datetime(2026, 9, 25, 12, 0, tzinfo=timezone.utc)
VOICES = np.eye(8, 64)


@pytest.fixture(autouse=True)
def empty_manual_receipt(monkeypatch):
    monkeypatch.setattr(stage.conversations_db, 'get_manual_speaker_receipt', lambda uid, cid: {})


def _conversation(plan, *, seconds=4.0, pcs=True, scopes=None):
    segments = [
        TranscriptSegment(
            id=f's{i}',
            text='hello',
            speaker=f'SPEAKER_{i}',
            speaker_id=i,
            speaker_id_scope=(scopes[i] if scopes else f'sync:{i // 3}'),
            is_user=False,
            start=i * seconds,
            end=i * seconds + seconds - 0.2,
        )
        for i in range(len(plan))
    ]
    return Conversation(
        id='c1',
        created_at=STARTED,
        started_at=STARTED,
        finished_at=STARTED,
        structured=Structured(),
        transcript_segments=segments,
        private_cloud_sync_enabled=pcs,
    )


class FakeAudio:
    """Stored chunks whose samples encode which voice is speaking."""

    def __init__(self, plan, seconds=4.0, chunk_seconds=20.0, offset=0.0):
        total = len(plan) * seconds
        samples = np.zeros(int(total * SR), dtype=np.int16)
        for i, voice in enumerate(plan):
            samples[int(i * seconds * SR) : int((i * seconds + seconds - 0.2) * SR)] = (voice + 1) * 1000
        self.chunks = [
            (
                STARTED.timestamp() + offset + start,
                samples[int(start * SR) : int((start + chunk_seconds) * SR)].tobytes(),
            )
            for start in np.arange(0, total, chunk_seconds)
        ]
        self.downloads = 0

    def __call__(self, uid, conversation_id, wanted, sample_rate=SR, **_kwargs):
        for index, (start, pcm) in enumerate(self.chunks):
            following = self.chunks[index + 1][0] if index + 1 < len(self.chunks) else None
            if wanted(start, following):
                self.downloads += 1
                yield start, pcm


class FakeDiarizer:
    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail

    def __call__(self, wav, filename='audio.wav', *, client=None, timeout=None):
        self.calls += 1
        if self.fail:
            raise RuntimeError('diarizer down')
        with wave.open(io.BytesIO(wav)) as reader:
            frames = reader.readframes(reader.getnframes())
        values = np.frombuffer(frames, dtype=np.int16)
        voice = int(np.bincount(values[values > 0] // 1000).argmax()) - 1
        return VOICES[voice].reshape(1, -1).astype(np.float32)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('BATCH_ORIGINAL_IDENTITY_EVIDENCE_ENABLED', 'false')
    from utils.stt.owner_profile import recovery_db

    # This fixture supplies no enrolled owner audio. Keep the repair-state
    # dependency hermetic instead of invoking the real SDK client factory.
    monkeypatch.setattr(recovery_db, 'get_user_speaker_embedding_recovery_state', lambda uid: None)
    monkeypatch.setattr(stage, 'named_speaker_prompts_allowed', lambda uid: True)
    store = {}
    monkeypatch.setattr(stage, 'speaker_embedding_configured', lambda: True)
    monkeypatch.setattr(stage, 'download_speaker_embedding_cache', lambda uid, cid: store.get(cid))
    monkeypatch.setattr(stage, 'upload_speaker_embedding_cache', lambda uid, cid, data: store.__setitem__(cid, data))
    monkeypatch.setattr(stage.conversations_db, 'get_manual_speaker_receipt', lambda uid, cid: {})
    monkeypatch.setattr(stage.users_db, 'get_user_speaker_embedding', lambda uid: None)
    monkeypatch.setattr(stage.users_db, 'get_people', lambda uid: [])
    diarizer = FakeDiarizer()
    monkeypatch.setattr(stage, 'extract_embedding_from_bytes', diarizer)
    return store, diarizer


BASELINE_STAGE_SHA = '6b23e737acdfc0635fb33f3a6e956edd30645e64'
_STAGE_OVERRIDE_ENV = 'OMI_TEST_STAGE_MODULE'


def _load_baseline_stage():
    source = subprocess.run(
        ['git', 'show', f'{BASELINE_STAGE_SHA}:backend/utils/conversations/speaker_resolution.py'],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    # Pin historical consumer code ON after DEC-PRD-004 removes its config reader.
    source = source.replace(
        'from config.audio_timeline import live_speaker_span_resolution_enabled',
        'def live_speaker_span_resolution_enabled(): return True',
    )
    module = types.ModuleType('speaker_resolution_pinned_baseline')
    exec(compile(source, 'speaker_resolution.py', 'exec'), module.__dict__)
    return module


def _patch_stage_deps(monkeypatch, module, store, diarizer):
    monkeypatch.setattr(module, 'named_speaker_prompts_allowed', lambda uid: True)
    monkeypatch.setattr(module, 'speaker_embedding_configured', lambda: True)
    monkeypatch.setattr(module, 'download_speaker_embedding_cache', lambda uid, cid: store.get(cid))
    monkeypatch.setattr(module, 'upload_speaker_embedding_cache', lambda uid, cid, data: store.__setitem__(cid, data))
    monkeypatch.setattr(module, 'extract_embedding_from_bytes', diarizer)


@pytest.fixture
def stage_override(monkeypatch, env):
    """Literal red proof: OMI_TEST_STAGE_MODULE=baseline pins the stage to the
    pre-implementation module loaded verbatim from the pinned base commit."""
    if os.environ.get(_STAGE_OVERRIDE_ENV) != 'baseline':
        return None
    store, diarizer = env
    baseline = _load_baseline_stage()
    _patch_stage_deps(monkeypatch, baseline, store, diarizer)
    monkeypatch.setattr(
        baseline, 'iter_audio_chunk_pcm', lambda *args, **kwargs: stage.iter_audio_chunk_pcm(*args, **kwargs)
    )
    monkeypatch.setattr(stage, 'resolve_speakers_for_processing', baseline.resolve_speakers_for_processing)
    return baseline


ROUND3_RED_SHA = '50a7193d11'
ROUND3_RED_ENV = 'OMI_ROUND3_RED'


def _round3_module(name, relpath):
    source = subprocess.run(
        ['git', 'show', f'{ROUND3_RED_SHA}:backend/{relpath}'],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    # Pin historical consumer code ON after DEC-PRD-004 removes its config reader.
    source = source.replace(
        'from config.audio_timeline import live_speaker_span_resolution_enabled',
        'def live_speaker_span_resolution_enabled(): return True',
    )
    module = types.ModuleType(name)
    exec(compile(source, relpath, 'exec'), module.__dict__)
    return module


@pytest.fixture
def round3_stage(monkeypatch, env):
    """OMI_ROUND3_RED=1 pins the stage and placement gate to merged HEAD
    50a7193d11 (pre-implementation): the same assertions then run red."""
    if os.environ.get(ROUND3_RED_ENV) != '1':
        return None
    store, diarizer = env
    old_stage = _round3_module('round3_old_speaker_resolution', 'utils/conversations/speaker_resolution.py')
    old_placement = _round3_module('round3_old_audio_placement', 'utils/conversations/audio_placement.py')
    monkeypatch.setattr(old_stage, 'locate', old_placement.locate)
    monkeypatch.setattr(old_stage, 'AudioPlacement', old_placement.AudioPlacement)
    _patch_stage_deps(monkeypatch, old_stage, store, diarizer)
    monkeypatch.setattr(
        old_stage, 'iter_audio_chunk_pcm', lambda *args, **kwargs: stage.iter_audio_chunk_pcm(*args, **kwargs)
    )
    monkeypatch.setattr(stage, 'resolve_speakers_for_processing', old_stage.resolve_speakers_for_processing)
    return old_stage, old_placement


def _admit_any_inventory(uid, conversation, *args, audio, **kwargs):
    """Admit only fixture PCM, with no lazy listing or storage decode left over."""
    session = AudioChunkReadSession(uid, conversation.id, SR)
    session._chunks = []
    for source in audio:
        for start, pcm in source.chunks:
            path = f'fixture-{len(session._chunks)}'
            session._chunks.append(
                dict(
                    path=path,
                    generation=1,
                    timestamp=start,
                    span=dict(start=start, samples=len(pcm) // 2, sample_rate=SR),
                )
            )
            session.cache[path] = (pcm, 'none')
            source.downloads += 1
    return session


def _install_audio(monkeypatch, plan, seconds=4.0, offset=0.0):
    audio = FakeAudio(plan, seconds=seconds, offset=offset)
    monkeypatch.setattr(stage, 'iter_audio_chunk_pcm', audio)
    monkeypatch.setattr(stage, '_verified_read_session', lambda *a, **kw: _admit_any_inventory(*a, audio=[audio], **kw))
    return audio


def _span_flags(monkeypatch):
    monkeypatch.setenv('AUDIO_TIMELINE_V2', 'false')


def _capture_shifted_conversation(plan, *, seconds=4.0, shift=180.0, manifest=True):
    """Live-scoped segments whose capture window sits ``shift`` seconds past the provider origin."""
    conversation = _conversation(plan, seconds=seconds, scopes=[f'conn-{i}:0' for i in range(len(plan))])
    origin = STARTED.timestamp()
    for segment in conversation.transcript_segments:
        segment.audio_capture_start = origin + shift + segment.start
        segment.audio_capture_end = origin + shift + segment.end
    if manifest:
        total = len(plan) * seconds
        conversation.audio_files = [
            AudioFile(
                id='af1',
                uid='u1',
                conversation_id='c1',
                chunk_timestamps=[origin + shift],
                duration=total,
                chunk_spans=[ChunkSpan(start=origin + shift, end=origin + shift + total)],
            )
        ]
    return conversation


def test_fragmented_conversation_is_rewritten_to_one_id_per_voice(env, monkeypatch):
    plan = [0, 1, 2, 0, 1, 0] * 4
    _install_audio(monkeypatch, plan)
    conversation = _conversation(plan)

    stage.resolve_speakers_for_processing('u1', conversation)

    ids_by_voice = {}
    for segment, voice in zip(conversation.transcript_segments, plan):
        ids_by_voice.setdefault(voice, set()).add(segment.speaker_id)
        assert segment.speaker == f'SPEAKER_{segment.speaker_id}'
        assert segment.speaker_id_scope == 'conversation:c1'
    assert all(len(ids) == 1 for ids in ids_by_voice.values())
    resolution = conversation.speaker_resolution
    assert resolution.status == 'resolved'
    assert sorted(resolution.participant_speaker_ids) == sorted(next(iter(i)) for i in ids_by_voice.values())


def test_two_sync_batches_with_no_audio_withdraw_automatic_owner_claims():
    conversation = _conversation([0, 1], pcs=False, scopes=['sync:batch-a', 'sync:batch-b'])
    for segment in conversation.transcript_segments:
        segment.is_user = True
        segment.speaker_identity_status = 'user'
        segment.speaker_match_source = 'sync_embedding'

    stage.resolve_speakers_for_processing('u', conversation)

    assert conversation.speaker_resolution.status == 'unavailable'
    assert all(not segment.is_user for segment in conversation.transcript_segments)
    assert all(segment.speaker_identity_status == 'ambiguous' for segment in conversation.transcript_segments)


def test_cache_means_a_growing_conversation_embeds_each_segment_once(env, monkeypatch):
    store, diarizer = env
    plan = [0, 1] * 6
    _install_audio(monkeypatch, plan)
    stage.resolve_speakers_for_processing('u1', _conversation(plan))
    first_calls = diarizer.calls

    audio = _install_audio(monkeypatch, plan)
    stage.resolve_speakers_for_processing('u1', _conversation(plan))

    assert first_calls == len(plan)
    assert diarizer.calls == first_calls
    assert audio.downloads == 0
    assert set(stage.decode_cache(store['c1'])) == {f's{i}' for i in range(len(plan))}


@pytest.mark.parametrize('entitlement_failed', [False, True])
def test_owner_voiceprint_marks_the_owner_voice(env, monkeypatch, entitlement_failed):
    plan = [0, 1] * 6
    _install_audio(monkeypatch, plan)
    monkeypatch.setattr(stage.users_db, 'get_user_speaker_embedding', lambda uid: list(VOICES[0]))
    if entitlement_failed:

        def failed_entitlement(_uid):
            raise RuntimeError('synthetic entitlement failure')

        monkeypatch.setattr(stage, 'named_speaker_prompts_allowed', failed_entitlement)
    conversation = _conversation(plan)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'resolved'
    assert conversation.speaker_resolution.owner_profile_compared is (None if entitlement_failed else True)
    for segment, voice in zip(conversation.transcript_segments, plan):
        assert segment.is_user is (voice == 0)
        if voice == 0:
            assert segment.speaker_match_source == stage.MATCH_SOURCE


def test_receipt_keeps_the_labeled_id_on_the_whole_voice(env, monkeypatch):
    plan = [0, 1] * 6
    _install_audio(monkeypatch, plan)
    monkeypatch.setattr(
        stage.conversations_db,
        'get_manual_speaker_receipt',
        lambda uid, cid: {'speakers': {'4': {'generation': 1, 'person_id': 'nick', 'is_user': False}}},
    )
    conversation = _conversation(plan)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert {s.speaker_id for s, v in zip(conversation.transcript_segments, plan) if v == 0} == {4}


def test_manual_name_reaches_prompt_after_earlier_unlabeled_fragments_join_its_voice(env, monkeypatch):
    plan = [0] * 6
    _install_audio(monkeypatch, plan)
    receipt = {'speakers': {'4': {'generation': 1, 'person_id': 'nick', 'is_user': False}}}
    monkeypatch.setattr(stage.conversations_db, 'get_manual_speaker_receipt', lambda uid, cid: receipt)
    monkeypatch.setattr(stage.users_db, 'get_user_speaker_embedding', lambda uid: list(VOICES[0]))
    conversation = _conversation(plan)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert {segment.speaker_id for segment in conversation.transcript_segments} == {4}
    assert all(segment.person_id == 'nick' and not segment.is_user for segment in conversation.transcript_segments)
    assert all(segment.speaker_match_source is None for segment in conversation.transcript_segments)


def test_manual_receipt_is_applied_before_prompt_without_audio_or_resolution(env, monkeypatch):
    receipt = {'speakers': {'0': {'generation': 2, 'person_id': 'nick', 'is_user': False}}}
    monkeypatch.setattr(stage.conversations_db, 'get_manual_speaker_receipt', lambda uid, cid: receipt)
    conversation = _conversation([0], pcs=False)
    conversation.transcript_segments[0].is_user = True
    conversation.transcript_segments[0].speaker_match_source = 'sync_embedding'

    assert stage.resolve_speakers_for_processing('u1', conversation) is True

    segment = conversation.transcript_segments[0]
    assert segment.person_id == 'nick'
    assert not segment.is_user
    assert segment.speaker_match_source is None


def test_receipt_acknowledgement_requires_a_successful_read_and_application(env, monkeypatch):
    conversation = _conversation([0], pcs=False)
    assert stage.resolve_speakers_for_processing('u1', conversation) is True  # Confirmed empty.

    def fail_read(uid, conversation_id):
        raise RuntimeError('receipt store unavailable')

    monkeypatch.setattr(stage.conversations_db, 'get_manual_speaker_receipt', fail_read)
    assert stage.resolve_speakers_for_processing('u1', conversation) is False

    monkeypatch.setattr(
        stage.conversations_db,
        'get_manual_speaker_receipt',
        lambda uid, cid: {'speakers': {'0': {'generation': 1, 'person_id': 'nick', 'is_user': False}}},
    )
    assert stage.resolve_speakers_for_processing('u1', conversation) is True
    assert conversation.transcript_segments[0].person_id == 'nick'

    monkeypatch.setattr(
        stage.conversations_db,
        'get_manual_speaker_receipt',
        lambda uid, cid: {'segments': {'retired-segment': {'generation': 1, 'person_id': 'lost', 'is_user': False}}},
    )
    assert stage.resolve_speakers_for_processing('u1', conversation) is False


def test_without_stored_audio_fragmented_ids_are_marked_uncountable(env, monkeypatch):
    plan = [0, 1, 0, 1]
    conversation = _conversation(plan, pcs=False)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'unavailable'
    assert conversation.speaker_resolution.participant_speaker_ids == []
    assert [s.speaker_id for s in conversation.transcript_segments] == [0, 1, 2, 3]


def test_without_stored_audio_one_capture_scope_keeps_its_counts(env, monkeypatch):
    plan = [0, 1, 0, 1]
    conversation = _conversation(plan, pcs=False, scopes=['live:0'] * 4)
    for segment, voice in zip(conversation.transcript_segments, plan):
        segment.speaker_id = voice

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'capture'
    assert conversation.speaker_resolution.participant_speaker_ids == []  # 7.6s each, under 10s


def test_diarizer_outage_fails_open_on_capture_ids(env, monkeypatch):
    _, diarizer = env
    diarizer.fail = True
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan)
    conversation = _conversation(plan)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == stage.MAX_CONSECUTIVE_EMBED_FAILURES
    assert conversation.speaker_resolution.status == 'unavailable'
    assert [s.speaker_id for s in conversation.transcript_segments] == list(range(len(plan)))


def test_unexpected_error_never_breaks_processing(env, monkeypatch):
    def boom(uid, cid):
        raise RuntimeError('gcs down')

    monkeypatch.setattr(stage, 'download_speaker_embedding_cache', boom)
    conversation = _conversation([0, 1, 0, 1])

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'unavailable'


def test_kill_switch_leaves_the_conversation_untouched(env, monkeypatch):
    monkeypatch.setenv('CONVERSATION_SPEAKER_RESOLUTION_ENABLED', 'false')
    conversation = _conversation([0, 1])

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution is None


def test_cache_round_trip_and_corrupt_header_is_empty():
    entries = {'a': (1.5, np.arange(4, dtype=np.float32)), 'b': (2.0, np.ones(4, dtype=np.float32))}

    decoded = stage.decode_cache(stage.encode_cache(entries))

    assert set(decoded) == {'a', 'b'}
    np.testing.assert_allclose(decoded['a'][1], np.arange(4))
    assert stage.decode_cache(struct.pack('>I', 2) + b'{}') == {}
    assert stage.decode_cache(None) == {}


def test_decode_cache_fails_open_on_truncated_or_malformed_blob():
    # Header length claims more bytes than the blob actually carries.
    assert stage.decode_cache(struct.pack('>I', 100) + b'{"v":1,"ids":["a"]') == {}
    # Valid header but a matrix buffer that cannot reshape to the declared dim.
    header = b'{"v":1,"ids":["a","b"],"durations":[1.0,1.0],"dim":64}'
    blob = struct.pack('>I', len(header)) + header + b'\x00' * 4
    assert stage.decode_cache(blob) == {}


def test_started_at_anchors_a_naive_datetime_to_utc(monkeypatch):
    monkeypatch.setenv('TZ', 'America/Los_Angeles')
    time.tzset()
    try:
        conversation = _conversation([], scopes=[])
        conversation.started_at = datetime(2026, 9, 25, 12, 0, 0)  # no tzinfo
        conversation.created_at = conversation.started_at

        assert stage._started_at(conversation) == datetime(2026, 9, 25, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    finally:
        monkeypatch.delenv('TZ', raising=False)
        time.tzset()


def test_a_long_segment_overlapping_short_ones_is_still_embedded(env, monkeypatch):
    _, diarizer = env
    # s0 spans 0-50s (midpoint 25) but starts before s1 (4-7s, midpoint 5.5), so
    # start order is not midpoint order; chunk 0-20s holds only s1's midpoint.
    plan = [0, 1, 0]
    _install_audio(monkeypatch, [0] * 13)
    conversation = _conversation(plan)
    for segment, (start, end) in zip(conversation.transcript_segments, [(0.0, 50.0), (4.0, 7.0), (30.0, 33.0)]):
        segment.start, segment.end = start, end

    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == len(plan)


def test_live_scopes_are_not_resolved_until_their_audio_timeline_is_trusted(env, monkeypatch):
    _, diarizer = env
    plan = [0, 1, 0, 1]
    _install_audio(monkeypatch, plan)
    conversation = _conversation(plan, scopes=['conn-a:0', 'conn-a:0', 'conn-b:0', 'conn-b:0'])

    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == 0
    assert conversation.speaker_resolution.status == 'unavailable'
    assert [s.speaker_id for s in conversation.transcript_segments] == [0, 1, 2, 3]


def test_unproven_legacy_donor_abstains_without_blocking_other_sync_voices(env, monkeypatch):
    plan = [0, 1] * 6
    _install_audio(monkeypatch, plan)
    scopes = [f'sync:job-{i}' for i in range(len(plan))]
    scopes[0] = 'legacy-conversation:donor:0'
    conversation = _conversation(plan, scopes=scopes)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'resolved'
    assert conversation.transcript_segments[0].speaker_identity_status == SpeakerIdentityStatus.unknown
    assert len({s.speaker_id for s in conversation.transcript_segments[1:]}) == 2
    assert env[1].calls == len(plan) - 1


def test_a_resolved_conversation_that_grew_by_sync_resolves_again(env, monkeypatch):
    plan = [0, 1] * 6
    _install_audio(monkeypatch, plan)
    conversation = _conversation(plan)
    stage.resolve_speakers_for_processing('u1', conversation)
    conversation.transcript_segments[-1].speaker_id_scope = 'sync:new-chunk'
    conversation.transcript_segments[-1].speaker_id = 900

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'resolved'
    assert conversation.transcript_segments[-1].speaker_id == conversation.transcript_segments[1].speaker_id


def test_a_run_cut_short_reports_uncountable_then_resumes_to_resolved(env, monkeypatch):
    _, diarizer = env
    plan = [0, 1] * 6
    _install_audio(monkeypatch, plan)
    monkeypatch.setenv('CONVERSATION_SPEAKER_RESOLUTION_MAX_EMBEDDINGS', '4')
    conversation = _conversation(plan)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'unavailable'
    assert conversation.transcript_segments[-1].speaker_id == len(plan) - 1
    assert conversation.transcript_segments[-1].speaker_id_scope.startswith('sync:')

    monkeypatch.setenv('CONVERSATION_SPEAKER_RESOLUTION_MAX_EMBEDDINGS', '1500')
    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == len(plan)
    assert conversation.speaker_resolution.status == 'resolved'
    assert len({s.speaker_id for s in conversation.transcript_segments}) == 2


@pytest.mark.parametrize('distances,expected', [((0.40, 0.45), []), ((0.40, 0.63), [0]), ((0.631, 0.645), [])])
def test_resolution_replaces_capture_owner_guesses_with_joint_evidence(env, monkeypatch, distances, expected):
    plan = [0, 1] * 10
    _install_audio(monkeypatch, plan)
    conversation = _conversation(plan)
    for segment in conversation.transcript_segments:
        segment.is_user = True
        segment.speaker_identity_status = 'user'
        segment.speaker_match_source = 'sync_embedding'
    vectors = np.zeros_like(VOICES)
    for i, d in enumerate(distances):
        vectors[i, :2] = [1 - d, (-1) ** i * np.sqrt(1 - (1 - d) ** 2)]
    monkeypatch.setattr(__import__(__name__, fromlist=['VOICES']), 'VOICES', vectors)
    monkeypatch.setattr(stage.users_db, 'get_user_speaker_embedding', lambda uid: np.eye(1, 64)[0].tolist())
    stage.resolve_speakers_for_processing('u1', conversation)
    assert len({s.speaker_id for s in conversation.transcript_segments}) == 2
    assert {v for s, v in zip(conversation.transcript_segments, plan) if s.is_user} == set(expected)
    if distances == (0.40, 0.45):
        assert all(s.speaker_identity_status == 'ambiguous' for s in conversation.transcript_segments)
    # Persistence/client projection retains unnamed voices and the evidence state.
    restored = Conversation(**conversation.model_dump())
    assert [s.is_user for s in restored.transcript_segments] == [s.is_user for s in conversation.transcript_segments]


def test_span_flagged_live_conversation_resolves_on_the_capture_clock(env, monkeypatch):
    """Red proof: span-stored live audio resolves once storage and consumer flags are on."""
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == len(plan)
    ids_by_voice = {}
    for segment, voice in zip(conversation.transcript_segments, plan):
        ids_by_voice.setdefault(voice, set()).add(segment.speaker_id)
    assert all(len(ids) == 1 for ids in ids_by_voice.values())
    assert len({next(iter(ids)) for ids in ids_by_voice.values()}) == 2
    resolution = conversation.model_dump()['speaker_resolution']
    assert resolution['status'] == 'resolved'
    assert sorted(resolution['participant_speaker_ids']) == sorted(next(iter(i)) for i in ids_by_voice.values())

    first_calls = diarizer.calls
    stage.resolve_speakers_for_processing('u1', conversation)
    assert diarizer.calls == first_calls
    assert any(key.startswith('capture-span:') for key in stage.decode_cache(store['c1']))


def test_span_resolution_mixed_sync_and_capture_scopes_resolve(env, stage_override, monkeypatch):
    _span_flags(monkeypatch)
    _, diarizer = env
    plan = [0, 1] * 4
    sync_audio = FakeAudio(plan[:4])
    live_audio = FakeAudio(plan[4:], offset=196.0)

    def combined(uid, conversation_id, wanted, sample_rate=SR, **_kwargs):
        yield from sync_audio(uid, conversation_id, wanted, sample_rate=sample_rate)
        yield from live_audio(uid, conversation_id, wanted, sample_rate=sample_rate)

    monkeypatch.setattr(stage, 'iter_audio_chunk_pcm', combined)
    monkeypatch.setattr(
        stage,
        '_verified_read_session',
        lambda *a, **kw: _admit_any_inventory(*a, audio=[sync_audio, live_audio], **kw),
    )
    conversation = _capture_shifted_conversation(plan, manifest=False)
    origin = STARTED.timestamp()
    for segment in conversation.transcript_segments[:4]:
        segment.speaker_id_scope = f'sync:upload-{segment.id}'
        segment.audio_capture_start = segment.audio_capture_end = None
    conversation.audio_files = [
        AudioFile(
            id='af1',
            uid='u1',
            conversation_id='c1',
            chunk_timestamps=[origin],
            duration=16.0,
            chunk_spans=[ChunkSpan(start=origin, end=origin + 16.0)],
        ),
        AudioFile(
            id='af2',
            uid='u1',
            conversation_id='c1',
            chunk_timestamps=[origin + 196.0],
            duration=16.0,
            chunk_spans=[ChunkSpan(start=origin + 196.0, end=origin + 212.0)],
        ),
    ]

    stage.resolve_speakers_for_processing('u1', conversation)

    serialized = conversation.model_dump()['speaker_resolution']
    assert serialized['status'] == 'resolved'
    ids_by_voice = {}
    for segment, voice in zip(conversation.transcript_segments, plan):
        ids_by_voice.setdefault(voice, set()).add(segment.speaker_id)
        assert segment.speaker_id_scope == 'conversation:c1'
    assert all(len(ids) == 1 for ids in ids_by_voice.values())
    assert sorted(serialized['participant_speaker_ids']) == sorted(next(iter(i)) for i in ids_by_voice.values())
    assert diarizer.calls == len(plan)
    assert len({s.speaker_id for s in conversation.transcript_segments}) == 2


def test_span_resolution_abstains_for_unplaceable_segment_and_embeds_verified_subset(env, monkeypatch):
    _span_flags(monkeypatch)
    _, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)
    conversation.transcript_segments[3].audio_capture_start = None
    conversation.transcript_segments[3].audio_capture_end = None

    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == len(plan) - 1
    assert conversation.speaker_resolution.status == 'unavailable'
    assert conversation.transcript_segments[3].speaker_id == 3


def test_span_resolution_refuses_when_the_manifest_has_an_uncovered_hole(env, monkeypatch):
    _span_flags(monkeypatch)
    _, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)
    origin = STARTED.timestamp()
    conversation.audio_files = [
        AudioFile(
            id='af1',
            uid='u1',
            conversation_id='c1',
            chunk_timestamps=[origin + 180.0],
            duration=16.0,
            chunk_spans=[ChunkSpan(start=origin + 180.0, end=origin + 196.0)],
        )
    ]

    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == 0
    assert conversation.speaker_resolution.status == 'unavailable'


def test_shifted_capture_window_reembeds_only_the_shifted_entry(env, monkeypatch):
    _span_flags(monkeypatch)
    _, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)
    stage.resolve_speakers_for_processing('u1', conversation)
    assert conversation.speaker_resolution.status == 'resolved'
    first_calls = diarizer.calls

    segment = conversation.transcript_segments[2]
    segment.audio_capture_start += 5.0
    segment.audio_capture_end += 5.0
    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == first_calls + 1


def test_span_on_unplaceable_live_segment_cannot_reuse_bare_v1_cache(env, monkeypatch):
    """A bare legacy cache entry must not admit an unplaceable live segment."""
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)
    for segment in conversation.transcript_segments:
        segment.audio_capture_start = segment.audio_capture_end = None
    blob = stage.encode_cache({f's{i}': (3.8, np.ones(64, dtype=np.float32)) for i in range(len(plan))})
    store['c1'] = blob

    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == 0
    assert conversation.speaker_resolution.status == 'unavailable'
    assert store['c1'] == blob


def test_span_on_partial_capture_endpoint_refuses_even_with_v1_cache(env, monkeypatch):
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)
    for segment in conversation.transcript_segments:
        segment.audio_capture_end = None
    blob = stage.encode_cache({f's{i}': (3.8, np.ones(64, dtype=np.float32)) for i in range(len(plan))})
    store['c1'] = blob

    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == 0
    assert conversation.speaker_resolution.status == 'unavailable'
    assert store['c1'] == blob


@pytest.mark.parametrize('scope', ['conversation:c1', 'legacy-conversation:donor:0'])
def test_span_on_unplaceable_own_or_legacy_scope_reuses_historical_bare_cache(env, monkeypatch, scope):
    """Historically resolved scopes keep their v1 entries readable when the
    segment carries no capture window at all."""
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _conversation(plan, scopes=[scope] * len(plan))
    seed = {f's{i}': (3.8, VOICES[plan[i]]) for i in range(len(plan))}
    store['c1'] = stage.encode_cache(seed)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert diarizer.calls == 0
    assert conversation.speaker_resolution.status == 'resolved'
    assert len({s.speaker_id for s in conversation.transcript_segments}) == 2


@pytest.mark.parametrize('mode', ['sync', 'v2'])
def test_span_on_placeable_sync_and_v2_segments_with_capture_fields_reuse_bare_cache(env, monkeypatch, mode):
    """Sync/v2-placeable segments embed under their bare id even when private
    capture fields ride along; a second run embeds nothing."""
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan)
    scopes = [f'sync:upload-{i}' for i in range(len(plan))] if mode == 'sync' else ['conn:0'] * len(plan)
    conversation = _conversation(plan, scopes=scopes)
    origin = STARTED.timestamp()
    total = len(plan) * 4.0
    for segment in conversation.transcript_segments:
        segment.audio_capture_start = origin + segment.start
        segment.audio_capture_end = origin + segment.end
    conversation.audio_files = [
        AudioFile(
            id='af1',
            uid='u1',
            conversation_id='c1',
            chunk_timestamps=[origin],
            duration=total,
            chunk_spans=[ChunkSpan(start=origin, end=origin + total)],
        )
    ]
    if mode == 'v2':
        conversation.audio_timeline = AudioTimelineProvenance(version=2)

    stage.resolve_speakers_for_processing('u1', conversation)
    assert conversation.speaker_resolution.status == 'resolved'
    first_calls = diarizer.calls
    assert first_calls == len(plan)
    keys = set(stage.decode_cache(store['c1']))
    assert keys == {f's{i}' for i in range(len(plan))}

    stage.resolve_speakers_for_processing('u1', conversation)
    assert diarizer.calls == first_calls
    assert set(stage.decode_cache(store['c1'])) == keys


def test_shadow_placement_metrics_count_per_segment_and_reason_metrics_once_per_outcome(env, monkeypatch):
    _span_flags(monkeypatch)
    _, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)

    def placed(reason, outcome):
        before = (
            OMI_AUDIO_PLACEMENT_TOTAL.labels(reason=reason)._value.get(),
            OMI_CONVERSATION_SPEAKER_RESOLUTION_REASONS_TOTAL.labels(outcome=outcome, reason=reason)._value.get(),
        )
        conversation = _capture_shifted_conversation(plan)
        stage.resolve_speakers_for_processing('u1', conversation)
        return (
            OMI_AUDIO_PLACEMENT_TOTAL.labels(reason=reason)._value.get() - before[0],
            OMI_CONVERSATION_SPEAKER_RESOLUTION_REASONS_TOTAL.labels(outcome=outcome, reason=reason)._value.get()
            - before[1],
        )

    assert placed('capture_span', 'resolved') == (len(plan), 1)


def test_graduated_consumer_resolves_capture_windows_by_default(env, monkeypatch):
    """The graduated consumer resolves proven live windows with no env opt-in."""

    monkeypatch.setenv('AUDIO_TIMELINE_V2', 'false')
    _, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    before = OMI_AUDIO_PLACEMENT_TOTAL.labels(reason='capture_span')._value.get()

    conversation = _capture_shifted_conversation(plan)
    stage.resolve_speakers_for_processing('u1', conversation)

    assert OMI_AUDIO_PLACEMENT_TOTAL.labels(reason='capture_span')._value.get() == before + len(plan)
    assert diarizer.calls == len(plan)
    assert conversation.speaker_resolution.status == 'resolved'


def test_consumer_records_sync_reason_without_span_manifest(env, monkeypatch):
    """Sync-scoped segments still resolve without a span manifest."""

    _, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan)
    before = OMI_AUDIO_PLACEMENT_TOTAL.labels(reason='sync')._value.get()

    conversation = _conversation(plan)
    stage.resolve_speakers_for_processing('u1', conversation)

    assert OMI_AUDIO_PLACEMENT_TOTAL.labels(reason='sync')._value.get() == before + len(plan)
    assert conversation.speaker_resolution.status == 'resolved'
    assert diarizer.calls == len(plan)


def test_consumer_records_untrusted_clock_for_live_no_spans(env, monkeypatch):
    """An absent manifest records refusal for every unproven live window."""

    _, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    before = OMI_AUDIO_PLACEMENT_TOTAL.labels(reason='untrusted_clock')._value.get()

    conversation = _capture_shifted_conversation(plan, manifest=False)
    stage.resolve_speakers_for_processing('u1', conversation)

    assert OMI_AUDIO_PLACEMENT_TOTAL.labels(reason='untrusted_clock')._value.get() == before + len(plan)
    assert conversation.speaker_resolution.status == 'unavailable'
    assert diarizer.calls == 0


def test_span_on_single_live_scope_unplaceable_is_unavailable_not_capture(env, monkeypatch):
    """One capture scope would normally fall back to 'capture'; a consumer-ON
    refusal for an unplaceable embeddable segment must serialize
    'unavailable' instead."""
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan, manifest=False)
    for segment in conversation.transcript_segments:
        segment.speaker_id_scope = 'conn:0'

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.model_dump()['speaker_resolution']['status'] == 'unavailable'
    assert diarizer.calls == 0
    assert 'c1' not in store


@pytest.mark.parametrize('lost', ['endpoint', 'endpoint_and_cache'])
def test_span_on_resolved_own_scope_with_lost_endpoint_or_cache_is_unavailable(env, monkeypatch, lost):
    """After an ON resolution, an own-scope segment that loses its capture
    endpoint is unplaceable whether or not the cache survived; the
    consumer-ON refusal must report 'unavailable', not the single-scope
    'capture' fallback."""
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)
    stage.resolve_speakers_for_processing('u1', conversation)
    assert conversation.speaker_resolution.status == 'resolved'
    calls_after_on = diarizer.calls

    conversation.transcript_segments[2].audio_capture_start = None
    conversation.transcript_segments[2].audio_capture_end = None
    if lost == 'endpoint_and_cache':
        del store['c1']

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'unavailable'
    assert diarizer.calls == calls_after_on + (len(plan) - 1 if lost == 'endpoint_and_cache' else 0)


def _span_manifest(origin, spans, *, file_id='af1'):
    return AudioFile(
        id=file_id,
        uid='u1',
        conversation_id='c1',
        chunk_timestamps=[start for start, _ in spans],
        duration=max(end for _, end in spans) - origin,
        chunk_spans=[ChunkSpan(start=start, end=end) for start, end in spans],
    )


def test_span_on_overlapping_stored_spans_refuse_instead_of_embedding_wrong_voice(env, monkeypatch):
    """Two uploads whose spans cover the same window could be different PCM.
    Cutting from the union could feed one speaker's audio to another's
    embedding; the stage must refuse instead of resolving."""
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)
    origin = STARTED.timestamp() + 180.0
    conversation.audio_files = [
        _span_manifest(origin, [(origin, origin + 32.0)]),
        _span_manifest(origin, [(origin + 1.0, origin + 33.0)], file_id='af2'),
    ]

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'unavailable'
    assert diarizer.calls == 0
    assert 'c1' not in store


def test_off_resolution_stamps_durable_sync_audio_source(env, monkeypatch):
    """The provenance stamp lands even on OFF resolutions so a later ON run
    can recover after the embedding cache is lost."""
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan)
    conversation = _conversation(plan)

    stage.resolve_speakers_for_processing('u1', conversation)

    origin = STARTED.timestamp()
    for segment in conversation.transcript_segments:
        assert segment.audio_source == {
            'type': 'sync',
            'start': origin + segment.start,
            'end': origin + segment.end,
        }


@pytest.mark.parametrize('cache_state', ['missing', 'corrupt'])
def test_on_resolution_recovers_from_saved_source_after_cache_loss(env, monkeypatch, round3_stage, cache_state):
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan)
    conversation = _conversation(plan)
    stage.resolve_speakers_for_processing('u1', conversation)
    first_ids = {segment.id: segment.speaker_id for segment in conversation.transcript_segments}
    first_sources = {segment.id: segment.audio_source for segment in conversation.transcript_segments}
    assert diarizer.calls == len(plan)

    conversation = Conversation(**conversation.model_dump(mode='python'))
    if cache_state == 'missing':
        store.clear()
    else:
        store['c1'] = b'corrupt'

    _span_flags(monkeypatch)
    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'resolved'
    assert diarizer.calls == 2 * len(plan)
    assert {segment.id: segment.speaker_id for segment in conversation.transcript_segments} == first_ids
    assert {segment.id: segment.audio_source for segment in conversation.transcript_segments} == first_sources


def test_rebased_donor_segments_resolve_exact_pcm_windows(env, monkeypatch, round3_stage):
    """A merged donor's segments were re-based onto the survivor clock, which
    orphans the sync: scope; the stamped absolute window is what survives."""
    store, diarizer = env
    plan = [0, 1] * 4
    donor_audio = _install_audio(monkeypatch, plan)
    donor = _conversation(plan)

    stage.resolve_speakers_for_processing('u1', donor)
    assert donor.speaker_resolution.status == 'resolved'
    donor_ids = {segment.id: segment.speaker_id for segment in donor.transcript_segments}
    donor_sources = {segment.id: segment.audio_source for segment in donor.transcript_segments}

    survivor_started = STARTED - timedelta(hours=1)
    survivor_audio = FakeAudio([2], offset=-3600.0)
    survivor = Conversation(
        id='surv',
        created_at=survivor_started,
        started_at=survivor_started,
        finished_at=survivor_started,
        structured=Structured(),
        transcript_segments=[
            TranscriptSegment(
                id='surv0',
                text='survivor',
                speaker='SPEAKER_0',
                speaker_id=0,
                speaker_id_scope='sync:surv',
                is_user=False,
                start=0.0,
                end=3.8,
            )
        ],
        private_cloud_sync_enabled=True,
    )
    rebased = rebase_donor_segments(
        survivor.model_dump(mode='python'),
        [segment.model_dump(mode='python') for segment in survivor.transcript_segments],
        donor.model_dump(mode='python'),
        [segment.model_dump(mode='python') for segment in donor.transcript_segments],
    )
    merged = Conversation(
        id='merged',
        created_at=survivor_started,
        started_at=survivor_started,
        finished_at=donor.finished_at,
        structured=Structured(),
        transcript_segments=[TranscriptSegment(**dict(segment)) for segment in rebased],
        private_cloud_sync_enabled=True,
    )

    def all_audio(uid, cid, wanted, sample_rate=SR, **_kwargs):
        yield from survivor_audio(uid, cid, wanted, sample_rate)
        yield from donor_audio(uid, cid, wanted, sample_rate)

    monkeypatch.setattr(stage, 'iter_audio_chunk_pcm', all_audio)
    monkeypatch.setattr(
        stage,
        '_verified_read_session',
        lambda *a, **kw: _admit_any_inventory(*a, audio=[survivor_audio, donor_audio], **kw),
    )
    store.clear()
    _span_flags(monkeypatch)
    stage.resolve_speakers_for_processing('u1', merged)

    assert merged.speaker_resolution.status == 'resolved'
    donor_segments = [segment for segment in merged.transcript_segments if segment.id in donor_ids]
    assert len(donor_segments) == len(plan)
    assert donor_audio.downloads > 0
    vectors = stage.decode_cache(store['merged'])
    voice_ids = {}
    for index, segment in enumerate(donor_segments):
        voice = plan[index]
        voice_ids.setdefault(voice, set()).add(segment.speaker_id)
        assert int(np.argmax(vectors[segment.id][1])) == voice
        assert segment.audio_source == donor_sources[segment.id]
    assert all(len(ids) == 1 for ids in voice_ids.values())
    merged_voice_ids = {next(iter(ids)) for ids in voice_ids.values()}
    assert len(merged_voice_ids) == len(set(plan))
    survivor_segment = next(segment for segment in merged.transcript_segments if segment.id == 'surv0')
    assert int(np.argmax(vectors['surv0'][1])) == 2
    assert survivor_segment.speaker_id not in merged_voice_ids


def test_span_on_prepares_coverage_once_for_many_segments(env, monkeypatch, round3_stage):
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 20
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan, manifest=False)
    origin = STARTED.timestamp() + 180.0
    spans = [(origin + i * 4.0, origin + i * 4.0 + 4.0) for i in range(len(plan))]
    conversation.audio_files = [_span_manifest(origin, spans)]

    bound_calls = []
    real_bounds = db_audio_timeline.chunk_span_bounds

    def counting_bounds(span):
        bound_calls.append(span)
        return real_bounds(span)

    counted = [placement_module, audio_timeline_module, db_audio_timeline]
    if round3_stage is not None:
        counted.append(round3_stage[1])
    for module in counted:
        monkeypatch.setattr(module, 'chunk_span_bounds', counting_bounds)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'resolved'
    assert len(bound_calls) <= 2 * len(spans)


def test_span_on_prepares_coverage_once_per_stage(env, monkeypatch):
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)

    prepare_calls = []

    def counting_prepare(files, **kwargs):
        prepare_calls.append(files)
        return prepare_audio_coverage(files, **kwargs)

    monkeypatch.setattr(stage, 'prepare_audio_coverage', counting_prepare)

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'resolved'
    assert len(prepare_calls) == 1


def test_on_deadline_expiry_refuses_before_any_embedding(env, monkeypatch):
    _span_flags(monkeypatch)
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan, offset=180.0)
    conversation = _capture_shifted_conversation(plan)
    monkeypatch.setenv('CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS', '0')

    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'unavailable'
    assert diarizer.calls == 0


def test_on_saved_sync_source_in_ambiguous_manifest_still_refuses(env, monkeypatch):
    """A saved sync marker does not launder overlapping spans: the ambiguous
    stored window refuses rather than trusting the marker's coordinates."""
    store, diarizer = env
    plan = [0, 1] * 4
    _install_audio(monkeypatch, plan)
    conversation = _conversation(plan)
    stage.resolve_speakers_for_processing('u1', conversation)
    assert conversation.speaker_resolution.status == 'resolved'

    store.clear()
    _span_flags(monkeypatch)
    origin = STARTED.timestamp()
    total = len(plan) * 4.0
    conversation.audio_files = [
        _span_manifest(origin, [(origin, origin + total)]),
        _span_manifest(origin, [(origin + 1.0, origin + total + 1.0)], file_id='af2'),
    ]
    stage.resolve_speakers_for_processing('u1', conversation)

    assert conversation.speaker_resolution.status == 'unavailable'
    assert diarizer.calls == len(plan)


def test_grouping_shadow_reuses_cache_no_new_model_calls_and_manual_overlay(monkeypatch, env, caplog):
    store, diarizer = env
    plan = [0, 1, 0, 1]
    audio = _install_audio(monkeypatch, plan, seconds=8)
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': VOICES[0]})
    monkeypatch.setenv('SPEAKER_GROUPING_SHADOW', 'off')

    c = _conversation(plan, seconds=8)
    stage.resolve_speakers_for_processing('owner', c)
    calls, downloads = diarizer.calls, audio.downloads
    original_keys = [s.provider_speaker.copy() for s in c.transcript_segments]
    # Deserialize the persisted transcript before reprocessing: all public ids
    # and scopes now describe acoustic groups, but provider priors remain intact.
    c = Conversation(**c.model_dump())
    monkeypatch.setenv('SPEAKER_GROUPING_SHADOW', 'owner')
    monkeypatch.setenv('SPEAKER_GROUPING_SHADOW_UID_ALLOWLIST', 'owner')
    monkeypatch.setattr(
        stage.conversations_db,
        'get_manual_speaker_receipt',
        lambda *_: {
            'segments': {'s0': {'is_user': False, 'person_id': 'manual-person', 'use_for_speech_training': False}}
        },
    )
    with caplog.at_level('INFO'):
        stage.resolve_speakers_for_processing('owner', c)
    assert diarizer.calls == calls
    assert audio.downloads == downloads
    assert [s.provider_speaker for s in c.transcript_segments] == original_keys
    assert c.transcript_segments[0].person_id == 'manual-person'
    assert all(token == 'person:manual-person' for token in c.transcript_segments[0].speaker_grouping_shadow.values())
    assert caplog.text.count('event=speaker_grouping_shadow uid=') == 3
    assert caplog.text.count('surface=sync') == 3


def test_shadow_failure_does_not_withdraw_incumbent_resolution(monkeypatch, env):
    from utils.conversations import speaker_grouping_shadow as shadow

    plan = [0, 0]
    _install_audio(monkeypatch, plan, seconds=8)
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': VOICES[0]})

    monkeypatch.setenv('SPEAKER_GROUPING_SHADOW', 'cohort')
    monkeypatch.setenv('SPEAKER_GROUPING_SHADOW_PERCENT', '100')
    monkeypatch.setattr(shadow, 'count', lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('metric down')))
    c = _conversation(plan, seconds=8)
    stage.resolve_speakers_for_processing('owner', c)
    assert c.speaker_resolution.status == 'resolved'
    assert all(s.is_user for s in c.transcript_segments)
    assert all(s.speaker_grouping_shadow is None for s in c.transcript_segments)


@pytest.mark.parametrize('mixed', [False, True])
def test_persisted_batch_authority_survives_rollbacks_and_mixed_live_segments(monkeypatch, mixed):
    from unittest.mock import Mock

    monkeypatch.delenv('BATCH_PIPELINE_AUTHORITATIVE_LABELS_ENABLED', raising=False)
    monkeypatch.setenv('BATCH_CONVERSATION_SPEAKERS_ENABLED', 'false')
    monkeypatch.setattr(stage, 'authoritative_for', lambda _: False)
    monkeypatch.setattr(stage, 'resolution_enabled', lambda: True)
    resolver = Mock()
    monkeypatch.setattr(stage, '_resolve', resolver)
    conv = _conversation([0, 1], scopes=['final:batch:unit', 'sync:later' if mixed else 'final:batch:unit'])
    conv.transcript_segments[0].text = 'Edited synthetic text'
    before = [s.model_dump() for s in conv.transcript_segments]
    assert stage.resolve_speakers_for_processing('synthetic', conv)
    assert [s.model_dump() for s in conv.transcript_segments] == before
    assert conv.owner_recognition_diagnostics['current_resolver']['gate'] == 'batch_authoritative'
    assert conv.speaker_resolution.status == ('unavailable' if mixed else 'capture')
    resolver.assert_not_called()


def test_batch_authority_applies_existing_manual_receipt_without_resolver(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setenv('BATCH_CONVERSATION_SPEAKERS_ENABLED', 'false')
    monkeypatch.setattr(stage, 'resolution_enabled', lambda: True)
    resolver = Mock()
    monkeypatch.setattr(stage, '_resolve', resolver)
    conv = _conversation([0], scopes=['final:batch:unit'])
    monkeypatch.setattr(
        stage.conversations_db,
        'get_manual_speaker_receipt',
        lambda *args: {'segments': {'s0': {'is_user': False, 'person_id': 'synthetic-person'}}},
    )
    stage.resolve_speakers_for_processing('synthetic', conv)
    assert conv.transcript_segments[0].person_id == 'synthetic-person'
    assert conv.transcript_segments[0].speaker_label_source == 'manual'
    resolver.assert_not_called()


def test_batch_authority_reuses_owner_safe_abstention_for_legacy_scopes(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setenv('BATCH_CONVERSATION_SPEAKERS_ENABLED', 'false')
    monkeypatch.setattr(stage, 'resolution_enabled', lambda: True)
    resolver = Mock()
    monkeypatch.setattr(stage, '_resolve', resolver)
    conv = _conversation([0, 1, 2], scopes=['final:batch:unit', 'sync:one', 'sync:two'])
    for segment in conv.transcript_segments[1:]:
        segment.is_user = True
        segment.speaker_match_source = 'sync_embedding'
    stage.resolve_speakers_for_processing('synthetic', conv)
    assert all(not s.is_user for s in conv.transcript_segments)
    assert conv.transcript_segments[0].speaker_id_scope == 'final:batch:unit'
    assert conv.speaker_resolution.status == 'unavailable'
    resolver.assert_not_called()


@pytest.mark.parametrize('evidence_mode', ['off', 'serve'])
def test_batch_four_short_units_link_and_name_from_stored_pcm_then_reuse_cache(monkeypatch, env, evidence_mode):
    from utils.speakers import processing as evidence_processing

    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', evidence_mode)
    monkeypatch.delenv('BATCH_CONVERSATION_SPEAKERS_ENABLED', raising=False)
    monkeypatch.setattr(evidence_processing, '_roster', lambda *_: [])
    monkeypatch.setattr(evidence_processing.storage, 'store_evidence', lambda *a, **kw: None)
    monkeypatch.setattr(
        stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': VOICES[0], 'person': VOICES[1]}
    )
    plan = [0, 1] * 4
    audio = _install_audio(monkeypatch, plan, seconds=3)
    conv = _conversation(plan, seconds=3, scopes=[f'final:batch:unit{i // 2}' for i in range(8)])
    origin = STARTED.timestamp()
    conv.audio_files = [_span_manifest(origin, [(origin, origin + 24)])]
    for s in conv.transcript_segments:
        s.speaker_match_source = 'batch_pyannote'
        s.speaker_identity_status = 'no_match'
    assert stage.resolve_speakers_for_processing('synthetic', conv)
    assert conv.speaker_resolution.status == 'resolved'
    assert len({s.speaker_id for s in conv.transcript_segments}) == 2
    for s, voice in zip(conv.transcript_segments, plan):
        assert s.is_user == (voice == 0)
        assert s.person_id == ('person' if voice == 1 else None)
        assert s.provider_speaker['scope'].startswith('final:batch:')
    _, diarizer = env
    calls, downloads = diarizer.calls, audio.downloads
    before = [(s.speaker_id, s.provider_speaker, s.is_user, s.person_id) for s in conv.transcript_segments]
    conv = Conversation(**conv.model_dump())
    assert stage.resolve_speakers_for_processing('synthetic', conv)
    assert before == [(s.speaker_id, s.provider_speaker, s.is_user, s.person_id) for s in conv.transcript_segments]
    assert (diarizer.calls, audio.downloads) == (calls, downloads)


def test_batch_gap_and_segment_manual_edit_survive_naming(monkeypatch, env):
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'off')
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': VOICES[0]})
    plan = [0] * 4
    _install_audio(monkeypatch, plan, seconds=4)
    conv = _conversation(plan, scopes=[f'final:batch:unit{i}' for i in range(4)])
    origin = STARTED.timestamp()
    conv.audio_files = [_span_manifest(origin, [(origin, origin + 16)])]
    conv.transcript_segments[2].speaker_match_source = 'batch_abstention'
    conv.transcript_segments[2].speaker_identity_status = 'ambiguous'
    monkeypatch.setattr(
        stage.conversations_db,
        'get_manual_speaker_receipt',
        lambda *_: {'segments': {'s1': {'is_user': False, 'person_id': 'manual-person'}}},
    )
    assert stage.resolve_speakers_for_processing('synthetic', conv)
    assert conv.transcript_segments[0].is_user and conv.transcript_segments[3].is_user
    assert conv.transcript_segments[1].person_id == 'manual-person'
    assert conv.transcript_segments[1].speaker_label_source == 'manual'
    assert not conv.transcript_segments[2].is_user and conv.transcript_segments[2].person_id is None
    assert conv.transcript_segments[2].speaker_match_source == 'batch_abstention'


def test_manual_gap_receipt_does_not_turn_gap_into_acoustic_evidence(monkeypatch, env):
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'off')
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': VOICES[0]})
    _install_audio(monkeypatch, [0] * 3, seconds=4)
    conv = _conversation([0] * 3, scopes=[f'final:batch:{i}' for i in range(3)])
    conv.audio_files = [_span_manifest(STARTED.timestamp(), [(STARTED.timestamp(), STARTED.timestamp() + 12)])]
    conv.transcript_segments[1].speaker = 'BATCH_UNASSIGNED_unit_1'
    conv.transcript_segments[1].speaker_match_source = 'batch_abstention'
    monkeypatch.setattr(
        stage.conversations_db,
        'get_manual_speaker_receipt',
        lambda *_: {'segments': {'s1': {'is_user': False, 'person_id': 'manual-person'}}},
    )
    stage.resolve_speakers_for_processing('synthetic', conv)
    assert env[1].calls == 2
    assert conv.transcript_segments[1].person_id == 'manual-person'
    assert conv.transcript_segments[1].speaker == 'BATCH_UNASSIGNED_unit_1'
    assert conv.transcript_segments[1].speaker_id_scope == 'final:batch:1'


@pytest.mark.parametrize('evidence_mode', ['off', 'serve'])
def test_sync_off_kill_switch_preserves_incumbent_path_and_gap_participant_policy(monkeypatch, evidence_mode):
    from unittest.mock import Mock
    from utils.speakers import processing as evidence_processing

    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', evidence_mode)
    monkeypatch.setenv('BATCH_SYNC_OFF_CENTROIDS_ENABLED', 'false')
    monkeypatch.setattr(evidence_processing, '_roster', lambda *_: [])
    monkeypatch.setattr(evidence_processing.storage, 'store_evidence', lambda *a, **kw: None)
    resolver = Mock()
    monkeypatch.setattr(stage, '_resolve', resolver)
    conv = _conversation([0, 1], pcs=False, seconds=12, scopes=['final:batch:unit'] * 2)
    conv.transcript_segments[1].speaker = 'BATCH_UNASSIGNED_unit_1'
    conv.transcript_segments[1].speaker_match_source = 'batch_abstention'
    before = [s.model_dump() for s in conv.transcript_segments]
    assert stage.resolve_speakers_for_processing('synthetic', conv)
    resolver.assert_not_called()
    assert [s.model_dump() for s in conv.transcript_segments] == before
    assert conv.speaker_resolution.participant_speaker_ids == [0]


@pytest.mark.parametrize('evidence_mode', ['off', 'serve'])
def test_batch_incompatible_profile_preserves_established_owner_on_cached_reprocess(monkeypatch, env, evidence_mode):
    from utils.speakers import processing as evidence_processing

    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', evidence_mode)
    monkeypatch.setattr(evidence_processing, '_roster', lambda *_: [])
    monkeypatch.setattr(evidence_processing.storage, 'store_evidence', lambda *a, **kw: None)
    roster = {'user': VOICES[0]}
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: roster)
    _install_audio(monkeypatch, [0] * 4)
    conv = _conversation([0] * 4, scopes=[f'final:batch:unit{i}' for i in range(4)])
    conv.audio_files = [_span_manifest(STARTED.timestamp(), [(STARTED.timestamp(), STARTED.timestamp() + 16)])]
    stage.resolve_speakers_for_processing('synthetic', conv)
    assert all(s.is_user for s in conv.transcript_segments)
    calls = env[1].calls
    roster['user'] = np.ones(32)  # Cached fixture audio is in the 64-dimensional space.
    conv = Conversation(**conv.model_dump())
    stage.resolve_speakers_for_processing('synthetic', conv)
    assert all(s.is_user and s.speaker_identity_status == 'user' for s in conv.transcript_segments)
    assert len({s.speaker_id for s in conv.transcript_segments}) == 1
    assert env[1].calls == calls


def _span_chunk(path, start, seconds):
    return {
        'path': path,
        'generation': 1,
        'timestamp': start,
        'span': {'start': start, 'samples': seconds * stage.SAMPLE_RATE, 'sample_rate': stage.SAMPLE_RATE},
    }


def _manifest(*pieces):
    return [
        {
            'chunk_timestamps': [start for start, _ in pieces],
            'chunk_spans': [{'start': start, 'end': start + seconds} for start, seconds in pieces],
        }
    ]


def _per_window_session(monkeypatch, chunks, reads):
    class Session:
        def __init__(self, *args):
            self.deadline = float('inf')
            self.chunks = chunks
            self.limit_hit = False
            self.reason = 'none'
            self.cache = {}

        def in_budget(self):
            return True

        def release_pcm(self):
            self.cache.clear()

        def fetch(self, path):
            reads.append(path)
            seconds = next(c['span']['samples'] for c in chunks if c['path'] == path) // stage.SAMPLE_RATE
            return b'\x00\x00' * (seconds * stage.SAMPLE_RATE)

    monkeypatch.setattr(stage, 'AudioChunkReadSession', Session)


def _windows(*bounds):
    segments = [SimpleNamespace(id=f's{i}') for i in range(len(bounds))]
    placements = {f's{i}': stage.AudioPlacement(b, 'capture_span') for i, b in enumerate(bounds)}
    return segments, placements


def test_unreconciled_extents_name_only_the_disputed_audio():
    chunks = [_span_chunk('a', 100.0, 10), _span_chunk('b', 110.0, 10), _span_chunk('late', 500.0, 10)]
    expected = stage._manifest_inventory(_manifest((100.0, 10), (110.0, 10), (300.0, 10)))
    assert stage._unreconciled_extents(expected, chunks) == [(300.0, 310.0), (500.0, 510.0)]
    # Same timestamp, different length: both claims stay disputed.
    resized = stage._manifest_inventory(_manifest((100.0, 10), (110.0, 20), (500.0, 10)))
    assert stage._unreconciled_extents(resized, chunks) == [(110.0, 130.0), (110.0, 120.0)]
    # The listed name and the span must both agree with the manifest entry.
    renamed = [{**_span_chunk('moved', 300.0, 10), 'span': _span_chunk('moved', 100.0, 10)['span']}]
    one = stage._manifest_inventory(_manifest((100.0, 10)))
    assert stage._unreconciled_extents(one, renamed) == [(100.0, 110.0), (100.0, 110.0)]
    # A manifest entry without a span has an unknown end, so it stays unbounded.
    spanless = [{'chunk_timestamps': [100.0, 110.0, 500.0, 700.0]}]
    assert stage._unreconciled_extents(stage._manifest_inventory(spanless), chunks[:1])[-1] == (700.0, math.inf)


@pytest.mark.parametrize(
    'label,listed,manifest,verified,reads',
    [
        # The manifest names audio that is gone: only its windows abstain.
        ('deleted', [('a', 100.0, 10)], [(100.0, 10), (300.0, 10)], {'s0'}, ['a']),
        # An object the manifest never recorded, away from both windows.
        (
            'unrecorded',
            [('a', 100.0, 10), ('b', 300.0, 10), ('x', 900.0, 10)],
            [(100.0, 10), (300.0, 10)],
            {'s0', 's1'},
            ['a', 'b'],
        ),
        # An object the manifest never recorded, inside a window, is never decoded.
        ('intruder', [('a', 100.0, 10), ('b', 300.0, 10), ('x', 305.0, 10)], [(100.0, 10), (300.0, 10)], {'s0'}, ['a']),
    ],
)
def test_serve_refuses_only_windows_touching_an_inventory_dispute(
    monkeypatch, label, listed, manifest, verified, reads
):
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'serve')
    seen = []
    _per_window_session(monkeypatch, [_span_chunk(*c) for c in listed], seen)
    pending, placements = _windows((101.0, 104.0), (301.0, 308.0))
    session = stage._verified_read_session(
        'u1', SimpleNamespace(id='c1', transcript_segments=[]), _manifest(*manifest), pending, placements, float('inf')
    )
    assert session.verified_segment_ids == verified
    assert seen == reads


def test_serve_with_nothing_reconciled_still_refuses_the_recording(monkeypatch):
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'serve')
    metadata = {}
    monkeypatch.setattr(stage.owner_diagnostics, 'resolver_counts', lambda **fields: metadata.update(fields))
    reasons = []
    monkeypatch.setattr(stage, 'resolver_reason', reasons.append)
    seen = []
    _per_window_session(monkeypatch, [_span_chunk('x', 100.0, 10)], seen)
    pending, placements = _windows((101.0, 104.0))
    # A file with no chunk_timestamps proves nothing about the listed object.
    session = stage._verified_read_session(
        'u1', SimpleNamespace(id='c1', transcript_segments=[]), [{}], pending, placements, float('inf')
    )
    assert session is None and seen == []
    assert reasons == ['inventory_pair_mismatch']
    assert metadata['inventory_mode'] == 'per_window' and metadata['inventory_predicate'] == 'unreconciled_extent'


def test_outside_the_serve_cohort_a_count_mismatch_refuses_globally(monkeypatch):
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'shadow')
    metadata = {}
    monkeypatch.setattr(stage.owner_diagnostics, 'resolver_counts', lambda **fields: metadata.update(fields))
    reasons = []
    monkeypatch.setattr(stage, 'resolver_reason', reasons.append)
    seen = []
    _per_window_session(monkeypatch, [_span_chunk('a', 100.0, 10)], seen)
    pending, placements = _windows((101.0, 104.0))
    session = stage._verified_read_session(
        'u1',
        SimpleNamespace(id='c1', transcript_segments=[]),
        _manifest((100.0, 10), (300.0, 10)),
        pending,
        placements,
        float('inf'),
    )
    assert session is None and seen == []
    assert reasons == ['inventory_count_mismatch']
    assert metadata['inventory_mode'] == 'strict' and (metadata['expected_count'], metadata['actual_count']) == (2, 1)


@pytest.mark.parametrize('mode,widened', [('serve', True), ('shadow', False)])
def test_only_the_serve_cohort_widens_the_read_budget(monkeypatch, mode, widened):
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', mode)
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE_SERVE_PERCENT', '0')
    _per_window_session(monkeypatch, [_span_chunk('a', 100.0, 10)], [])
    pending, placements = _windows((101.0, 104.0))
    session = stage._verified_read_session(
        'u1',
        SimpleNamespace(id='c1', transcript_segments=[]),
        _manifest((100.0, 10)),
        pending,
        placements,
        float('inf'),
    )
    assert session.verified_segment_ids == {'s0'}
    assert getattr(session, 'max_downloads', None) == (stage.PER_WINDOW_MAX_DOWNLOADS if widened else None)
    assert getattr(session, 'max_pcm_bytes', None) == (stage.PER_WINDOW_MAX_PCM_BYTES if widened else None)


def test_owner_comparison_receipt_abstains_on_incompatible_owner_dimension_and_near_miss():
    from utils.conversations.speaker_resolution_inputs import owner_comparison_receipt
    from utils.stt.conversation_speakers import resolve_conversation_speakers

    segments = [
        TranscriptSegment(
            id='s0',
            text='Synthetic speech segment',
            speaker='SPEAKER_00',
            speaker_id=0,
            is_user=False,
            start=0.0,
            end=6.0,
        )
    ]
    vec64 = np.zeros(64, dtype=np.float32)
    vec64[0] = 1.0
    other64 = np.zeros(64, dtype=np.float32)
    other64[1] = 1.0
    stale_owner32 = np.zeros(32, dtype=np.float32)
    stale_owner32[0] = 1.0

    # Batch-authoritative pass: owner embedding has incompatible 32-dim shape while non-owner matches 64-dim.
    res = resolve_conversation_speakers(
        segments,
        {'s0': vec64},
        manual_speakers={},
        voiceprints={'user': stale_owner32, 'person-1': other64},
        embedding_seconds={'s0': 6.0},
        grouping='batch_authoritative',
        provider_keys={'s0': ('batch:1', 0)},
    )
    assert res is not None
    segments[0].speaker_identity_status = SpeakerIdentityStatus.no_match
    assert (
        owner_comparison_receipt(
            segments,
            res.speaker_ids,
            res.voice_identity_statuses,
            owner_voiceprint_available=res.owner_voiceprint_available,
            complete=res.coverage == 1.0,
            voice_distances=res.voice_distances,
        )
        is None
    )
    # Near-miss owner distance (0.55 < 0.70) also abstains; distant (0.85 >= 0.70) certifies.
    voice = res.speaker_ids['s0']
    assert (
        owner_comparison_receipt(
            segments,
            res.speaker_ids,
            {voice: SpeakerIdentityStatus.no_match},
            owner_voiceprint_available=True,
            complete=True,
            voice_distances={voice: {'user': 0.55}},
        )
        is None
    )
    assert (
        owner_comparison_receipt(
            segments,
            res.speaker_ids,
            {voice: SpeakerIdentityStatus.no_match},
            owner_voiceprint_available=True,
            complete=True,
            voice_distances={voice: {'user': 0.85}},
        )
        is True
    )


def test_strict_inventory_reports_first_failed_pair_predicate(monkeypatch):
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'shadow')
    metadata = {}
    monkeypatch.setattr(stage.owner_diagnostics, 'resolver_counts', lambda **fields: metadata.update(fields))
    _per_window_session(monkeypatch, [_span_chunk('a', 100.0, 10)], [])
    pending, placements = _windows((101.0, 104.0))
    manifest = _manifest((200.0, 10))
    manifest[0]['recording_id'] = 'other'
    assert (
        stage._verified_read_session(
            'u1', SimpleNamespace(id='c1', transcript_segments=[]), manifest, pending, placements, float('inf')
        )
        is None
    )
    assert metadata['inventory_predicate'] == 'timestamp_diff'
    assert metadata['recording_id_mismatch'] == 1


def test_final_record_bypass_is_distinct_from_global_disable(monkeypatch):
    monkeypatch.setattr(stage, 'authoritative_for', lambda _: True)
    conversation = _conversation([0], scopes=['final:session'])
    stage.resolve_speakers_for_processing('synthetic', conversation, final_pass_runner=lambda *a, **kw: None)
    assert conversation.owner_recognition_diagnostics['current_resolver']['gate'] == 'final_record_bypass'


# --- H03a: longest speech first once the budget cannot embed every pending segment ---


def _paced_fixture(monkeypatch, durations, *, latency, gap=0.5):
    """Contiguous stored audio, a fake clock that advances only inside embed calls."""
    from utils.conversations import speaker_embed_order

    clock = [0.0]
    fake_time = types.SimpleNamespace(monotonic=lambda: clock[0])
    monkeypatch.setattr(stage, 'time', fake_time)
    monkeypatch.setattr(speaker_embed_order, 'time', fake_time)
    segments, start = [], 0.0
    for i, seconds in enumerate(durations):
        segments.append(
            TranscriptSegment(
                id=f's{i}',
                text='hi',
                speaker='SPEAKER_0',
                speaker_id=0,
                is_user=False,
                start=start,
                end=start + seconds,
            )
        )
        start += seconds + gap
    conversation = Conversation(
        id='c1',
        created_at=STARTED,
        started_at=STARTED,
        finished_at=STARTED,
        structured=Structured(),
        transcript_segments=segments,
        private_cloud_sync_enabled=True,
    )
    samples = np.full(int((start + 20) * SR), 1000, dtype=np.int16).tobytes()
    session = AudioChunkReadSession('u1', 'c1', SR)
    session._chunks = []  # pyright: ignore[reportPrivateUsage]
    for offset in range(0, int(start + 20), 20):
        path = f'chunk-{offset}'
        pcm = samples[offset * SR * 2 : (offset + 20) * SR * 2]
        origin = STARTED.timestamp() + offset
        session._chunks.append(  # pyright: ignore[reportPrivateUsage]
            dict(
                path=path,
                generation=1,
                timestamp=origin,
                span=dict(start=origin, samples=len(pcm) // 2, sample_rate=SR),
            )
        )
        session.cache[path] = (pcm, 'none')
    calls = []

    def embed(wav, filename='audio.wav', *, client=None, timeout=None):
        clock[0] += latency
        calls.append(len(wav))
        return (np.arange(64, dtype=np.float32) + len(calls)).reshape(1, -1)

    monkeypatch.setattr(stage, 'extract_embedding_from_bytes', embed)
    return conversation, session, calls


def _run_paced(monkeypatch, durations, *, latency, chronological):
    from utils.conversations import speaker_embed_order

    if chronological:  # The pre-H03a order: never switch.
        monkeypatch.setattr(speaker_embed_order.EmbedPacer, 'exhausts', lambda *a: False)
    conversation, session, calls = _paced_fixture(monkeypatch, durations, latency=latency)
    cache, windows, seconds = {}, {}, {}
    diagnostics = stage.EmbeddingDiagnostics()
    embedded, stop = stage._embed_missing(  # pyright: ignore[reportPrivateUsage]
        'u1',
        conversation,
        list(conversation.transcript_segments),
        cache,
        BUDGET_SECONDS,
        session=session,
        diagnostics=diagnostics,
        evidence_seconds=seconds,
        measured_windows=windows,
    )
    resolution = stage.resolve_conversation_speakers(
        conversation.transcript_segments, {key: vector for key, (_, vector) in cache.items()}
    )
    coverage = resolution.coverage if resolution else 0.0
    return SimpleNamespace(
        embedded=embedded,
        stop=stop,
        calls=list(calls),
        cache={k: (d, v.tolist()) for k, (d, v) in cache.items()},
        windows=windows,
        seconds=seconds,
        diagnostics=diagnostics,
        coverage=coverage,
        outcome='resolved' if coverage >= stage.MIN_RESOLVED_COVERAGE else f'partial_{stop}',
    )


BUDGET_SECONDS = 45.0
# Short backchannels open the card; the long turns carrying most speech come later.
LONG_CARD = [2.0] * 30 + [25.0] * 8


def test_long_card_reaches_resolved_inside_the_same_budget_when_longest_speech_goes_first(monkeypatch):
    with monkeypatch.context() as patched:
        before = _run_paced(patched, LONG_CARD, latency=1.5, chronological=True)
    after = _run_paced(monkeypatch, LONG_CARD, latency=1.5, chronological=False)
    print(
        f"H03a bench: chronological coverage={before.coverage:.3f} outcome={before.outcome} "
        f"calls={len(before.calls)}; longest-first coverage={after.coverage:.3f} "
        f"outcome={after.outcome} calls={len(after.calls)}"
    )
    assert stage.speaker_budget.configured_seconds() == BUDGET_SECONDS
    assert stage.MIN_RESOLVED_COVERAGE == 0.9
    assert before.stop == 'budget' and before.outcome == 'partial_budget' and before.coverage < 0.6
    assert after.outcome == 'resolved' and after.coverage >= 0.9
    assert len(after.calls) <= len(before.calls)
    # Every long turn was embedded, each from its own placement window and cache key.
    assert {f's{i}' for i in range(30, 38)} <= set(after.cache)
    for key, (duration, _) in after.cache.items():
        assert duration == LONG_CARD[int(key[1:])]


@pytest.mark.parametrize('word_seconds', [None, 6.0])
def test_last_embed_prefers_dense_speech_over_a_long_pause(monkeypatch, word_seconds):
    conversation, session, calls = _paced_fixture(monkeypatch, [2.0, 20.0, 8.0], latency=2.0)
    # The long segment runs from 2.5s to 22.5s. Its speech is at the edges,
    # outside the centered [5s, 20s] candidate clip.
    path = 'chunk-0'
    pcm, _ = session.cache[path]
    assert pcm is not None
    session.cache[path] = (pcm[: 5 * SR * 2] + bytes(15 * SR * 2), 'none')
    conversation.transcript_segments[1].speaker_word_seconds = word_seconds
    cache = {}

    embedded, stop = stage._embed_missing(  # pyright: ignore[reportPrivateUsage]
        'u1', conversation, list(conversation.transcript_segments), cache, 3.0, session=session
    )

    assert (embedded, stop) == (2, 'budget')
    assert list(cache) == ['s0', 's2']
    assert len(calls) == 2


@pytest.mark.parametrize('durations', [[3.0] * 12, [2.0] * 6 + [20.0] * 2 + [1.5] * 4])
def test_card_that_fits_the_budget_embeds_identically_to_chronological_order(monkeypatch, durations):
    with monkeypatch.context() as patched:
        before = _run_paced(patched, durations, latency=1.0, chronological=True)
    after = _run_paced(monkeypatch, durations, latency=1.0, chronological=False)
    assert after.stop == before.stop == 'complete'
    # Call order is encoded in each vector, so equal caches prove equal order.
    for field in ('embedded', 'calls', 'cache', 'windows', 'seconds', 'diagnostics', 'coverage'):
        assert getattr(after, field) == getattr(before, field), field


def test_stage_resolution_is_unchanged_when_every_segment_fits(env, monkeypatch):
    from utils.conversations import speaker_embed_order

    store, _ = env
    plan = [0, 1, 2, 0, 1, 0] * 4
    monkeypatch.setattr(stage.users_db, 'get_user_speaker_embedding', lambda uid: list(VOICES[0]))

    def run():
        _install_audio(monkeypatch, plan)
        store.clear()
        conversation = _conversation(plan)
        conversation.transcript_segments[1].is_user = True
        stage.resolve_speakers_for_processing('u1', conversation)
        cache = {k: (d, v.tolist()) for k, (d, v) in stage.decode_cache(store['c1']).items()}
        segments = [
            (s.id, s.speaker_id, s.is_user, s.person_id, s.speaker_identity_status, s.speaker_match_source)
            for s in conversation.transcript_segments
        ]
        assert conversation.speaker_resolution is not None
        return conversation.speaker_resolution.model_dump(), segments, cache

    after = run()
    with monkeypatch.context() as patched:
        patched.setattr(speaker_embed_order.EmbedPacer, 'exhausts', lambda *a: False)
        before = run()
    assert after[0]['status'] == 'resolved'
    assert after == before


def test_pacer_and_order_are_pure_scheduling():
    from utils.conversations.speaker_embed_order import EmbedPacer, longest_first

    pacer = EmbedPacer()
    assert not pacer.exhausts(100, 1.0)  # Nothing observed: keep chronological order.
    pacer.observe(2.0)
    assert not pacer.exhausts(1, 0.0) and not pacer.exhausts(5, 10.0) and pacer.exhausts(6, 10.0)
    ordered = longest_first([('a', 1.0), ('b', 5.0), ('c', 1.0), ('d', 5.0)], lambda item: item[1])
    assert [name for name, _ in ordered] == ['b', 'd', 'a', 'c']


def test_manual_me_saved_during_resolution_reaches_the_notes_transcript(env, monkeypatch):
    plan = [0, 1] * 3
    _install_audio(monkeypatch, plan)
    me = {'speakers': {'0': {'generation': 2, 'person_id': None, 'is_user': True}}}
    reads = iter([{}, me])
    monkeypatch.setattr(stage.conversations_db, 'get_manual_speaker_receipt', lambda uid, cid: next(reads))
    conversation = _conversation(plan, pcs=False)

    assert stage.resolve_speakers_for_processing('u1', conversation) is True

    labeled = [s for s in conversation.transcript_segments if s.speaker_id == 0]
    assert labeled and all(s.is_user for s in labeled)


def test_failed_receipt_reread_keeps_the_receipt_already_read(env, monkeypatch):
    receipt = {'speakers': {'0': {'generation': 1, 'person_id': 'nick', 'is_user': False}}}
    calls = []

    def read(uid, cid):
        calls.append(cid)
        if len(calls) > 1:
            raise RuntimeError('receipt store unavailable')
        return receipt

    monkeypatch.setattr(stage.conversations_db, 'get_manual_speaker_receipt', read)
    conversation = _conversation([0], pcs=False)

    assert stage.resolve_speakers_for_processing('u1', conversation) is True
    assert len(calls) == 2
    assert conversation.transcript_segments[0].person_id == 'nick'
