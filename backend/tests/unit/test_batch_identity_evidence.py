"""Synthetic unit evidence continuity: no packet data, credentials or inference."""

from copy import deepcopy
from dataclasses import replace
import time

import numpy as np
import pytest

from tests.unit.test_batch_final_pass import lane, UID
from utils.conversations import speaker_resolution as stage, final_pass_batch as batch
from utils.conversations.speaker_resolution_inputs import transcript_membership
from database.batch_final_pass import ReferenceUnavailable
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from models.conversation import Conversation

REAL_RESOLVE = stage._resolve


@pytest.fixture
def original(lane, monkeypatch):
    monkeypatch.setenv('BATCH_ORIGINAL_IDENTITY_EVIDENCE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_FINAL_PASS_ENABLED', 'false')
    monkeypatch.setattr(stage, '_resolve', REAL_RESOLVE)
    monkeypatch.setattr(stage, 'speaker_embedding_configured', lambda: True)
    monkeypatch.setattr(stage, '_embed_missing', lambda *a, **kw: pytest.fail('additive sentence embedding'))
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': np.eye(1, 256)[0]})
    cache = {}
    calls = []
    monkeypatch.setattr(stage, 'download_speaker_embedding_cache', lambda *a: cache.get('body'))
    monkeypatch.setattr(stage, 'upload_speaker_embedding_cache', lambda *a: cache.update(body=a[-1]))

    def embed(clip, *a, **kwargs):
        calls.append(clip)
        return np.eye(1, 256)[0]

    monkeypatch.setattr(stage, 'extract_embedding_from_bytes', embed)
    lane.conversation.audio_files = []
    return lane, cache, calls


def resolve(lane):
    assert stage.resolve_speakers_for_processing(UID, lane.conversation)
    return lane.conversation


def test_original_units_ignore_rebased_playback_and_replace_sentence_pass(original):
    lane, cache, calls = original
    before = [(s.id, s.text, s.start, s.end) for s in lane.conversation.transcript_segments]
    conversation = resolve(lane)
    assert all(s.is_user for s in conversation.transcript_segments)
    assert conversation.speaker_resolution.status == 'resolved'
    assert len(calls) == 2 and not lane.gpu  # One call per unit label; no final-pass/STT call.
    assert len({s.speaker_id for s in conversation.transcript_segments}) == 1
    assert before == [(s.id, s.text, s.start, s.end) for s in conversation.transcript_segments]
    assert sum(s.speaker_word_seconds for s in conversation.transcript_segments) == pytest.approx(10.8)
    lane.conversation = Conversation(**conversation.model_dump())
    resolve(lane)
    assert len(calls) == 2  # True pinned centroid cache hits, no extra extraction.


def test_late_unit_append_after_first_resolve_requires_current_membership(original):
    lane, cache, calls = original
    later = deepcopy(lane.conversation.transcript_segments[1:])
    lane.conversation.transcript_segments = lane.conversation.transcript_segments[:1]
    resolve(lane)
    first = deepcopy(lane.conversation.owner_recognition_diagnostics['first_resolver'])
    old_key = lane.conversation.speaker_resolution.input_membership_sha256
    lane.conversation.transcript_segments.extend(later)
    raw = lane.conversation.model_dump()
    raw.update(status='completed', updated_at='synthetic-revision')
    assert transcript_membership(raw['transcript_segments']) != old_key
    assert stage.completed_identity_retry_skip_reason(raw) is None
    resolve(lane)
    assert lane.conversation.speaker_resolution.input_membership_sha256 == transcript_membership(
        lane.conversation.transcript_segments
    )
    assert len(calls) == 2 and all(s.is_user for s in lane.conversation.transcript_segments)
    assert lane.conversation.owner_recognition_diagnostics['first_resolver'] == first
    assert lane.conversation.owner_recognition_diagnostics['current_resolver']['segments'] == 2


def test_changed_audio_generation_cannot_reuse_old_cached_centroid(original, monkeypatch):
    lane, cache, calls = original
    resolve(lane)
    lane.items['unit-a'] = replace(lane.items['unit-a'], audio_uri='gs://fake/unit-a#2')
    resolve(lane)
    assert len(calls) == 3


def test_generation_changed_during_embedding_vetoes_identity_and_cache(original, monkeypatch):
    lane, cache, calls = original

    def change(clip, *a, **kw):
        calls.append(clip)
        lane.items['unit-a'] = replace(lane.items['unit-a'], privacy_generation=1)
        return np.eye(1, 256)[0]

    monkeypatch.setattr(stage, 'extract_embedding_from_bytes', change)
    conversation = resolve(lane)
    assert conversation.speaker_resolution.status == 'unavailable'
    assert not any(s.is_user for s in conversation.transcript_segments)
    assert not cache


@pytest.mark.parametrize('reason', ['skipped_shared_unit', 'skipped_merged', 'skipped_expired', 'erasure'])
def test_reference_refusals_never_fall_back_to_playback(original, monkeypatch, reason):
    lane, cache, calls = original

    def refuse(*a, **kw):
        raise (
            ReferenceUnavailable('failed_incomplete_coverage', reason)
            if reason == 'erasure'
            else ReferenceUnavailable(reason)
        )

    monkeypatch.setattr(batch, 'load_reference', refuse)
    conversation = resolve(lane)
    assert not calls and not cache and not any(s.is_user for s in conversation.transcript_segments)
    assert conversation.speaker_resolution.status == 'unavailable'


def test_privacy_fence_blocks_all_audio_reads(original, monkeypatch):
    lane, cache, calls = original

    def refuse(*a, **kw):
        raise BatchPrivacyBlocked('privacy_generation_changed')

    monkeypatch.setattr(batch, 'load_reference', refuse)
    monkeypatch.setattr(lane.artifacts, 'fetch_audio', lambda *a, **kw: pytest.fail('privacy bypass'))
    resolve(lane)
    assert not calls and not cache


def test_projection_text_mismatch_stays_unknown(original):
    lane, cache, calls = original
    lane.conversation.transcript_segments[0].text = 'Synthetic corrected sentence.'
    resolve(lane)
    assert not lane.conversation.transcript_segments[0].is_user
    assert lane.conversation.transcript_segments[1].is_user
    assert len(calls) == 1


def test_identity_thresholds_and_margin_are_unchanged(original, monkeypatch):
    lane, cache, calls = original
    # Identical enrolled owner/person vectors must still abstain on the 0.10 margin.
    monkeypatch.setattr(
        stage,
        'load_voiceprints_for_resolution',
        lambda *a, **kw: {'user': np.eye(1, 256)[0], 'person': np.eye(1, 256)[0]},
    )
    resolve(lane)
    assert not any(s.is_user or s.person_id for s in lane.conversation.transcript_segments)
    from utils.speakers.policy import FINALIZE
    from utils.stt.speaker_match import SPEAKER_MATCH_MARGIN, SPEAKER_MATCH_MIN_EVIDENCE_SECONDS

    assert FINALIZE.distance == 0.50
    assert SPEAKER_MATCH_MARGIN == 0.10 and SPEAKER_MATCH_MIN_EVIDENCE_SECONDS == 5


def test_overlapping_units_do_not_multiply_five_second_identity_evidence(original, monkeypatch):
    lane, cache, calls = original
    # Both units cover the same <5s acoustic interval, despite distinct IDs.
    lane.items['unit-b'] = replace(lane.items['unit-b'], capture_at=lane.items['unit-a'].capture_at)
    lane.payload['words'] = [dict(word='Synthetic.', timestamp=[0.2, 4.2])]
    from utils.batch_pipeline.projection_segments import projection_segments

    lane.conversation.transcript_segments = [
        s for item in lane.items.values() for s in projection_segments(item, lane.binding, lane.payload)
    ]
    resolve(lane)
    assert len(calls) == 2
    assert not any(s.is_user for s in lane.conversation.transcript_segments)


def test_distance_boundary_remains_strict(original, monkeypatch):
    lane, cache, calls = original
    owner = np.zeros(256)
    owner[:2] = [0.4999, np.sqrt(1 - 0.4999**2)]  # Just beyond 0.50, clear of float32 rounding.
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': owner})
    resolve(lane)
    assert not any(s.is_user for s in lane.conversation.transcript_segments)
    from utils.speakers.policy import FINALIZE

    assert not FINALIZE.accepts(0.50)


@pytest.mark.parametrize('positive', [True, False])
def test_embedding_attempt_cap_abstains_without_extra_sentence_or_final_pass(original, monkeypatch, positive):
    from utils.conversations.admission import owner_absence_conclusive

    lane, cache, calls = original
    if not positive:
        monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': np.eye(2, 256)[1]})
    conversation = lane.conversation
    sid = conversation.transcript_segments[-1].id
    lane.receipts.update(segments={sid: dict(is_user=False, person_id='manual')})
    assert stage.resolve_speakers_for_processing(UID, conversation, max_embedding_attempts=1)
    assert len(calls) == 1 and not lane.gpu
    assert conversation.speaker_resolution.status == 'unavailable'
    assert not conversation.speaker_resolution.owner_profile_compared
    assert not owner_absence_conclusive(conversation.transcript_segments, conversation.speaker_resolution)
    assert conversation.transcript_segments[-1].person_id == 'manual'
    diag = conversation.owner_recognition_diagnostics['current_resolver']
    assert diag['effective_attempt_cap'] == 1 and diag['qualified_owner_matches'] == int(positive)
    assert diag['owner_profile_available'] and diag['stop_reason'] == 'max_embeddings'


def test_manual_excerpt_stays_authoritative(original):
    lane, cache, calls = original
    sid = lane.conversation.transcript_segments[0].id
    lane.receipts.update(segments={sid: dict(is_user=False, person_id='synthetic-manual')})
    resolve(lane)
    assert lane.conversation.transcript_segments[0].person_id == 'synthetic-manual'
    assert lane.conversation.transcript_segments[0].speaker_label_source == 'manual'


def test_word_time_metadata_is_storage_only(original):
    lane, cache, calls = original
    conversation = resolve(lane)
    assert 'speaker_word_seconds' in conversation.model_dump()['transcript_segments'][0]
    assert 'speaker_word_seconds' not in conversation.model_dump(mode='json')['transcript_segments'][0]
    assert conversation.model_dump()['speaker_resolution']['input_membership_sha256']
    assert 'input_membership_sha256' not in conversation.model_dump(mode='json')['speaker_resolution']
    assert 'input_membership_sha256' not in conversation.speaker_resolution.model_json_schema()['properties']


def test_mixed_live_and_wal_unit_provenance_uses_each_original_pair(original):
    lane, cache, calls = original
    from utils.batch_pipeline.projection_segments import projection_segments

    for unit, store in (('unit-a', 'batch'), ('unit-b', 'sync')):
        lane.items[unit] = replace(lane.items[unit], timing_store=store)
    lane.conversation.transcript_segments = [
        s for item in lane.items.values() for s in projection_segments(item, lane.binding, lane.payload)
    ]
    for i, segment in enumerate(lane.conversation.transcript_segments):
        segment.start += 200 + i * 200
        segment.end += 200 + i * 200
    resolve(lane)
    assert len(calls) == 2 and all(s.is_user for s in lane.conversation.transcript_segments)
    assert {s.provider_speaker['timing_store'] for s in lane.conversation.transcript_segments} == {'batch', 'sync'}


def test_sync_off_source_binding_cannot_become_durable_sync_on_evidence(original, monkeypatch):
    lane, cache, calls = original
    reference = batch.load_reference

    def sync_off_reference(*args, **kwargs):
        item, uri, binding, policy = reference(*args, **kwargs)
        return item, uri, replace(binding, private_cloud_sync_enabled=False), policy

    monkeypatch.setattr(batch, 'load_reference', sync_off_reference)
    resolve(lane)
    assert not calls and not cache
    assert not any(s.is_user for s in lane.conversation.transcript_segments)


def test_terminal_final_pass_snapshot_cannot_certify_late_membership(original):
    lane, cache, calls = original
    later = deepcopy(lane.conversation.transcript_segments[1:])
    lane.conversation.transcript_segments = lane.conversation.transcript_segments[:1]
    resolve(lane)
    assert lane.conversation.speaker_resolution.status == 'resolved'
    lane.conversation.transcript_segments.extend(later)
    assert stage.resolve_speakers_for_processing(
        UID, lane.conversation, skip_automatic=True, final_pass_runner=lambda *a, **kw: None
    )
    assert len(calls) == 1
    assert lane.conversation.speaker_resolution.status == 'unavailable'
    assert lane.conversation.speaker_resolution.input_membership_sha256 == transcript_membership(
        lane.conversation.transcript_segments
    )


@pytest.mark.parametrize('change', ['append', 'timing_only'])
def test_stale_membership_resets_only_typed_speaker_result_when_inference_is_skipped(original, change):
    lane, cache, calls = original
    later = deepcopy(lane.conversation.transcript_segments[1:])
    lane.conversation.transcript_segments = lane.conversation.transcript_segments[:1]
    resolve(lane)
    conversation = lane.conversation
    conversation.speaker_resolution.version = 7
    lifecycle_status = conversation.status
    if change == 'append':
        conversation.transcript_segments.extend(later)
    else:
        conversation.transcript_segments[0].start += 1
        conversation.transcript_segments[0].end += 1
    assert stage.resolve_speakers_for_processing(UID, conversation, skip_automatic=True, claim_state='stale')
    diagnostics = conversation.owner_recognition_diagnostics
    assert diagnostics['current_resolver']['gate'] == 'skip_automatic_non_claimed'
    assert diagnostics['current_resolver']['claim_state'] == 'stale'
    assert diagnostics['first_resolver']['qualified_owner_matches'] == 1
    assert conversation.status == lifecycle_status
    assert conversation.speaker_resolution.status == 'unavailable'
    assert conversation.speaker_resolution.version == 7
    assert conversation.speaker_resolution.participant_speaker_ids == []
    assert conversation.speaker_resolution.input_membership_sha256 == transcript_membership(
        conversation.transcript_segments
    )
    assert len(calls) == 1


@pytest.mark.parametrize('units', [22, 65])
def test_stage_exhaustion_records_elapsed_time(original, monkeypatch, units):
    from types import SimpleNamespace
    from utils.conversations import batch_identity_evidence as evidence
    from utils.batch_pipeline.artifact_reads import ArtifactReadLimit

    lane, cache, calls = original
    tick = [0.0]
    source = lane.conversation.transcript_segments[0]
    segments = []
    for i in range(units):
        seg = deepcopy(source)
        seg.id = f'seg-{i}'
        seg.speaker_id_scope = f'final:batch:unit-{i}'
        seg.provider_speaker = {**(seg.provider_speaker or {}), 'scope': seg.speaker_id_scope}
        segments.append(seg)
    lane.conversation.transcript_segments = segments
    monkeypatch.setattr(evidence, 'time', SimpleNamespace(monotonic=lambda: tick[0]))

    def read(store, uid, conversation, scopes, budget, diagnostics, failure):
        assert len(scopes) == units
        for scope in scopes:
            tick[0] += 1
            if tick[0] >= 45:
                raise ArtifactReadLimit('deadline')
        return {}

    def decode(*args, **kwargs):
        tick[0] = 45.0
        raise ArtifactReadLimit('deadline')
        yield  # Decoder does its reads while the caller advances it.

    monkeypatch.setattr(batch, 'decode_unit_evidence', decode)
    monkeypatch.setattr(batch, 'read_unit_references', read)
    result = resolve(lane)
    diag = result.owner_recognition_diagnostics['current_resolver']
    assert diag['reference_read_s'] == min(units, 45)
    assert diag['artifact_decode_s'] == max(0, 45 - units)
    assert diag['stop_stage'] == ('reference_read_s' if units == 65 else 'artifact_decode_s')
    assert diag['stop_reason'] == 'read_budget'
    if units == 65:
        assert diag['reason'] == 'read_budget'
    assert diag['scopes_count'] == units
    assert not calls and not cache and not result.speaker_resolution.owner_profile_compared


@pytest.mark.parametrize('stage_name', ['reference', 'decode'])
@pytest.mark.parametrize(
    'stops_at, error, stop', [(45.0, 'artifact read deadline', 'deadline'), (3.0, 'artifact byte limit', 'cap')]
)
def test_a_read_stop_names_the_deadline_or_a_cap(original, monkeypatch, stage_name, stops_at, error, stop):
    """Only a read that stopped at the resolver's own deadline counts as out of time for a labels run."""
    from types import SimpleNamespace
    from utils.conversations import batch_identity_evidence as evidence
    from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
    from utils.observability import owner_recognition_diagnostics as owner_diagnostics

    lane, cache, calls = original
    tick = [0.0]
    monkeypatch.setattr(evidence, 'time', SimpleNamespace(monotonic=lambda: tick[0]))

    def read(store, uid, conversation, units, budget, diagnostics, failure):
        if stage_name == 'reference':
            tick[0] = stops_at
            raise ArtifactReadLimit(error)
        return {'u': ('item', 'uri', SimpleNamespace(private_cloud_sync_enabled=True), 'policy')}

    def decode(uid, conversation, references, store, artifacts, budget, deadline_arg, *a, **kw):
        # The decode loop runs to the work deadline (the resolver's, less the revalidation reserve).
        tick[0] = budget.deadline if error == 'artifact read deadline' else stops_at
        raise ArtifactReadLimit(error)
        yield

    monkeypatch.setattr(batch, 'read_unit_references', read)
    monkeypatch.setattr(batch, 'decode_unit_evidence', decode)
    token = owner_diagnostics._RESOLVER.set({})
    try:
        reasons = []
        result = evidence.load(
            UID,
            lane.conversation,
            45.0,
            cache={},
            clip_seconds={},
            extract=lambda *a, **kw: pytest.fail('no read, no embedding'),
            max_attempts=10,
            reason=reasons.append,
        )
        assert (result is None) is (stage_name == 'reference')
        row = owner_diagnostics._RESOLVER.get()
    finally:
        owner_diagnostics._RESOLVER.reset(token)
    assert reasons == ['read_budget'] and row['stop_reason'] == 'read_budget' and row['read_stop'] == stop
    assert owner_diagnostics.ran_out_of_time(row) is (stop == 'deadline')


def test_attempt_cap_embeds_the_label_with_the_most_speech_first(original):
    from utils.batch_pipeline.projection_segments import projection_segments

    lane, _, calls = original
    # A short backchannel label precedes the long turn in word order.
    lane.payload['words'] = [dict(word='Yeah.', timestamp=[0.2, 1.4]), dict(word='Long turn.', timestamp=[1.8, 7.8])]
    lane.payload['diarization'] = {
        'turns': [dict(start=0, end=1.6, speaker='SPEAKER_00'), dict(start=1.6, end=8, speaker='SPEAKER_01')]
    }
    lane.conversation.transcript_segments = [
        s for item in lane.items.values() for s in projection_segments(item, lane.binding, lane.payload)
    ]
    assert stage.resolve_speakers_for_processing(UID, lane.conversation, max_embedding_attempts=1)
    # One attempt: the 6s label, not the 1.2s backchannel listed first.
    assert len(calls) == 1 and len(calls[0]) > 5 * 32000


def test_service_without_staging_bucket_refuses_before_any_read(original, monkeypatch, caplog):
    """Pusher has no staging bucket: refuse typed, never raise RuntimeError from artifacts_for (SCA-8151)."""
    from utils.batch_pipeline import artifact_policy

    lane, cache, calls = original
    monkeypatch.delenv('BUCKET_BATCH_PIPELINE', raising=False)
    monkeypatch.setattr(batch, 'artifacts_for', artifact_policy.artifacts_for)
    monkeypatch.setattr(batch, 'read_unit_references', lambda *a, **kw: pytest.fail('read without a bucket'))
    result = resolve(lane)
    assert result.speaker_resolution.status == 'unavailable'
    assert result.owner_recognition_diagnostics['current_resolver']['reason'] == 'endpoint_unconfigured'
    assert 'event=batch_identity_evidence' not in caplog.text
    assert not calls and not cache


def test_reserve_scales_with_units_and_never_takes_most_of_the_budget():
    from utils.conversations import batch_identity_evidence as evidence

    one = evidence.revalidation_reserve(0, [], 45)
    many = evidence.revalidation_reserve(47, [0.2] * 47, 45)
    waves = -(-48 // evidence.REVALIDATION_WORKERS)
    assert one == pytest.approx(2 * 0.5 * 1.5 + 4)
    assert many == pytest.approx(2 * waves * 0.2 * 1.5 + 4)
    assert evidence.revalidation_reserve(300, [1.0] * 300, 45) == pytest.approx(18)
    assert evidence.revalidation_reserve(0, [], 5) == pytest.approx(2)


def test_check_all_runs_concurrently_and_keeps_context():
    import contextvars
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from utils.conversations import batch_identity_evidence as evidence

    marker = contextvars.ContextVar('marker', default=None)
    workers = evidence.batch_identity_revalidation_executor._max_workers
    checks_per_call = max(2, (workers + 1) // 2)
    total_checks = checks_per_call * 2
    barrier = threading.Barrier(min(workers, total_checks), timeout=5)
    seen = []
    active = 0
    max_active = 0
    lock = threading.Lock()

    def run(value):
        nonlocal active, max_active
        marker.set(value)

        def check():
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            barrier.wait()
            seen.append(marker.get())
            with lock:
                active -= 1
            return True

        return evidence.check_all([check] * checks_per_call)

    with ThreadPoolExecutor(max_workers=2) as callers:
        futures = [callers.submit(run, value) for value in ('first', 'second')]
        assert all(future.result(timeout=10) for future in futures)
    assert max_active == min(workers, total_checks)
    assert sorted(seen) == sorted(['first'] * checks_per_call + ['second'] * checks_per_call)
    assert not evidence.check_all([lambda: True, lambda: False])

    def refuse():
        raise PermissionError('batch evidence changed')

    with pytest.raises(PermissionError):
        evidence.check_all([lambda: True, refuse])


def test_decoding_stops_in_time_for_revalidation(original, monkeypatch):
    """A long conversation keeps its decoded units instead of failing revalidation past the deadline."""
    from types import SimpleNamespace
    from utils.conversations import batch_identity_evidence as evidence
    from utils.batch_pipeline.artifact_reads import ArtifactReadLimit

    lane, cache, calls = original
    tick = [0.0]
    monkeypatch.setattr(evidence, 'time', SimpleNamespace(monotonic=lambda: tick[0]))
    deadline = 45.0
    checked = []

    def validate():
        if tick[0] >= deadline:
            raise ArtifactReadLimit('artifact read deadline')
        checked.append(tick[0])
        return True

    def read(store, uid, conversation, units, budget, diagnostics, failure):
        return {'u': ('item', 'uri', SimpleNamespace(private_cloud_sync_enabled=True), 'policy')}

    def decode(uid, conversation, references, store, artifacts, budget, deadline_arg, *a, **kw):
        assert deadline_arg == deadline
        while True:
            tick[0] += 2.0  # Each unit costs two seconds of reads.
            if tick[0] >= budget.deadline:
                raise ArtifactReadLimit('artifact read deadline')
            yield SimpleNamespace(segment_id='u', capture_at=0), b'', [], validate

    monkeypatch.setattr(batch, 'read_unit_references', read)
    monkeypatch.setattr(batch, 'decode_unit_evidence', decode)
    reasons = []
    result = evidence.load(
        UID,
        lane.conversation,
        deadline,
        cache={},
        clip_seconds={},
        extract=lambda *a, **kw: pytest.fail('no labels to embed'),
        max_attempts=10,
        reason=reasons.append,
    )
    assert reasons == ['read_budget']
    assert tick[0] < deadline
    result.validate()  # Later revalidation still has time left.
    assert checked and max(checked) < deadline


def test_read_timeout_after_a_unit_keeps_its_partial_vector(original, monkeypatch):
    from types import SimpleNamespace
    from utils.conversations import batch_identity_evidence as evidence
    from utils.batch_pipeline.artifact_reads import ArtifactReadLimit

    lane, _, _ = original
    segment = lane.conversation.transcript_segments[0]
    tick = [0.0]
    monkeypatch.setattr(evidence, 'time', SimpleNamespace(monotonic=lambda: tick[0]))
    monkeypatch.setattr(
        evidence.voice_centroids,
        'extract',
        lambda wav, turns, capture_at, extractor, **kwargs: (
            kwargs['measured_windows'].__setitem__('SPEAKER_00', [(0.0, 2.0)])
            or {'labels': [{'label': 'SPEAKER_00', 'vector': np.eye(1, 256)[0], 'seconds': 2.0}]}
        ),
    )

    def read(store, uid, conversation, units, budget, diagnostics, failure):
        return {'u': ('item', 'uri', SimpleNamespace(private_cloud_sync_enabled=True), 'policy')}

    def decode(uid, conversation, references, store, artifacts, budget, deadline_arg, *a, **kw):
        kw['identity_turns']['u'] = [{'speaker': 'SPEAKER_00', 'start': 0.0, 'end': 2.0}]
        yield (
            SimpleNamespace(segment_id='u', capture_at=0),
            b'',
            [
                {
                    'segment_id': segment.id,
                    'projection_speaker': ('projection', 'SPEAKER_00'),
                    'timestamp': (0.0, 2.0),
                }
            ],
            lambda: True,
        )
        raise ArtifactReadLimit('synthetic read deadline after a completed unit')

    monkeypatch.setattr(batch, 'read_unit_references', read)
    monkeypatch.setattr(batch, 'decode_unit_evidence', decode)
    result = evidence.load(
        UID,
        lane.conversation,
        45.0,
        cache={},
        clip_seconds={},
        extract=lambda *a, **kw: np.eye(1, 256)[0],
        max_attempts=10,
        reason=lambda _: None,
    )
    assert segment.id in result.vectors
    assert result.vectors[segment.id].shape == (256,)


def _counted_checks(original, monkeypatch, *, cached):
    """Two decoded units; count every reference check by where it runs."""
    from utils.conversations import batch_identity_evidence as evidence

    lane, cache, calls = original
    checks = []
    decode = batch.decode_unit_evidence
    phase = ['decode']

    def counting(*args, **kwargs):
        for item, pcm, words, validate in decode(*args, **kwargs):

            def check(validate=validate):
                checks.append(phase[0])
                return validate()

            yield item, pcm, words, check

    monkeypatch.setattr(batch, 'decode_unit_evidence', counting)
    real_load = evidence.load

    def load(*args, **kwargs):
        result = real_load(*args, **kwargs)
        phase[0] = 'publication'
        return result

    monkeypatch.setattr(evidence, 'load', load)
    if cached:
        resolve(lane)
        lane.conversation = Conversation(**lane.conversation.model_dump())
        checks.clear()
        phase[0] = 'decode'
    conversation = resolve(lane)
    return conversation, checks, calls


def test_new_embedding_checks_its_unit_inline_and_twice_before_publication(original, monkeypatch):
    conversation, checks, calls = _counted_checks(original, monkeypatch, cached=False)
    assert conversation.speaker_resolution.status == 'resolved' and len(calls) == 2
    # One inline check per unit sent for embedding, then one pass before the
    # cache upload and one before publication (no pass at the end of load).
    assert checks == ['decode'] * 2 + ['publication'] * 4


def test_cached_units_skip_the_serial_check_and_the_post_upload_pass(original, monkeypatch):
    conversation, checks, calls = _counted_checks(original, monkeypatch, cached=True)
    assert conversation.speaker_resolution.status == 'resolved' and len(calls) == 2
    # No audio leaves for embedding and nothing is uploaded: one pass remains.
    assert checks == ['publication'] * 2


def test_revocation_after_load_still_vetoes_publication(original, monkeypatch):
    lane, cache, calls = original
    real = stage.load_voiceprints_for_resolution

    def revoke(*a, **kw):
        lane.items['unit-a'] = replace(lane.items['unit-a'], privacy_generation=1)
        return real(*a, **kw)

    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', revoke)
    conversation = resolve(lane)
    assert conversation.speaker_resolution.status == 'unavailable'
    assert not any(s.is_user for s in conversation.transcript_segments)
    assert not cache


def test_check_all_reports_its_queue_wait():
    from utils.conversations import batch_identity_evidence as evidence

    waits = []
    assert evidence.check_all([lambda: True] * 3, waits.append)
    assert len(waits) == 1 and waits[0] >= 0


def _with_gaps(lane, monkeypatch, gap_seconds=1.0):
    """Each unit: 3 s of named speech, then ``gap_seconds`` no diarizer turn covers (a ``batch_abstention`` row)."""
    from utils.batch_pipeline.projection_segments import projection_segments

    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': np.eye(2, 256)[1]})
    lane.payload['diarization']['turns'] = [{'start': 0, 'end': 2.9, 'speaker': 'SPEAKER_00'}]
    segments = [s for item in lane.items.values() for s in projection_segments(item, lane.binding, lane.payload)]
    for i, segment in enumerate(segments):
        segment.start, segment.end = 900 + i * 4, 900 + i * 4 + (gap_seconds if i % 2 else 3)
    lane.conversation.transcript_segments = segments
    assert [s.speaker_match_source for s in segments] == ['batch_pyannote', 'batch_abstention'] * 2
    return segments


def test_diarizer_gaps_do_not_hold_back_resolved_but_owner_receipt_stays_raw(original, monkeypatch):
    from utils.conversations.admission import blocks_personal_extraction, owner_absence_conclusive
    from utils.conversations.v3.quality_guards import _owner_compared

    lane, cache, calls = original
    gaps = [s.id for s in _with_gaps(lane, monkeypatch) if s.speaker_match_source == 'batch_abstention']
    conversation = resolve(lane)
    resolution = conversation.speaker_resolution
    diag = conversation.owner_recognition_diagnostics['current_resolver']
    # A quarter of the speech is gap speech: raw coverage 0.75, status counted on the named speech only.
    assert resolution.status == 'resolved' and diag['reason'] == 'resolved' and diag['coverage'] == 0.75
    # The owner comparison still needs every row placed.
    assert resolution.owner_profile_compared is None and not _owner_compared(resolution)
    rows = {s.id: s for s in conversation.transcript_segments}
    assert all(rows[g].speaker_identity_status == 'ambiguous' for g in gaps)
    assert all(rows[g].speaker_match_source == 'batch_abstention' and not rows[g].is_user for g in gaps)
    # Gap speech abstains even under a compared receipt: memories and action items are never blocked by it.
    assert not owner_absence_conclusive(conversation.transcript_segments, resolution)
    assert not owner_absence_conclusive(
        conversation.transcript_segments, {'status': 'resolved', 'owner_profile_compared': True}
    )
    assert not blocks_personal_extraction(conversation, 'memories')
    assert not blocks_personal_extraction(conversation, 'action_items')


def test_conversation_with_over_a_third_gap_speech_stays_partial(original, monkeypatch):
    lane, cache, calls = original
    _with_gaps(lane, monkeypatch, gap_seconds=1.6)
    conversation = resolve(lane)
    assert conversation.speaker_resolution.status == 'unavailable'
    assert conversation.owner_recognition_diagnostics['current_resolver']['reason'] == 'partial'


def test_gapless_non_owner_conversation_still_gets_the_owner_receipt(original, monkeypatch):
    lane, cache, calls = original
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *a, **kw: {'user': np.eye(2, 256)[1]})
    resolution = resolve(lane).speaker_resolution
    assert resolution.status == 'resolved' and resolution.owner_profile_compared is True


def test_uncovered_speech_that_is_not_a_gap_still_counts(original, monkeypatch):
    lane, cache, calls = original
    lost, _, heard, gap = _with_gaps(lane, monkeypatch)
    lost.text = 'Synthetic corrected sentence.'  # No vector, not a diarizer gap.
    # 1.5 s lost, 8 s heard, 2 s gaps: lost plus gaps stays under the ceiling, so only the rule can tell them apart.
    lost.end, heard.end, gap.start, gap.end = lost.start + 1.5, heard.start + 8, heard.start + 9, heard.start + 10
    conversation = resolve(lane)
    assert conversation.speaker_resolution.status == 'unavailable'
    assert conversation.owner_recognition_diagnostics['current_resolver']['reason'] == 'partial'
