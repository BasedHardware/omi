"""CPU-only audio proof for native records with auto or untrusted language pins.

The learned profile admits capture custody, never a Parakeet route. Every 30 s
of audio must pass both independent classifiers. Refusal freezes
``und`` for the unchanged worker barrier and fenced multilingual recovery.
"""

import json

from config.audio_archive import derived_audio_bucket
from config.batch_pipeline_language import (
    admission_language_exclusion_enabled,
    multilingual_profile_routing_enabled,
    pin_untrusted,
)
from config.record_wal_storage import canonical_regional_bucket
from config.server_batch import AUTO_LANGUAGES, SUPPORTED, UNSUPPORTED
from config.stt_provider_policy import normalized_stt_language
from utils.batch_pipeline.audio import audio_unit
from utils.batch_pipeline.retention import batch_artifact_authorize
from utils.batch_pipeline.language_probe_authorization import ServingLanguageProbeGuard
from utils.batch_pipeline.recovery_disposition import inspect_audio
from utils.batch_pipeline.source_audio import MAGIC, materialize, read_reference
from utils.other.storage import private_cloud_sync_bucket
from utils.stt import batch_language, language_gate, server_text_send
from utils.executors import (
    batch_serving_executor,
    db_executor,
    record_language_executor,
    run_blocking,
    storage_executor,
)


async def authorize_record_language(store, artifacts, item, language, *, subscription_out=None):
    """Use the profile from the admission's existing privacy authorization."""
    code = normalized_stt_language(language)
    if code in UNSUPPORTED or not admission_language_exclusion_enabled() or not multilingual_profile_routing_enabled():
        if subscription_out is not None and code not in SUPPORTED and code not in AUTO_LANGUAGES:
            protection = await run_blocking(
                db_executor, batch_artifact_authorize, store, item, subscription_out=subscription_out
            )
            return protection, False
        return await run_blocking(db_executor, artifacts.authorize, item), False
    snapshots = {}
    protection = await run_blocking(db_executor, batch_artifact_authorize, store, item, snapshots=snapshots)
    subscription = snapshots['user'].get('subscription')
    if subscription_out is not None and isinstance(subscription, dict):
        subscription_out.update(subscription)
    return protection, pin_untrusted(snapshots['user'])


def classify_probe(probe, guard):
    """One bounded pair of network calls, on the isolated language pool."""
    vendor = batch_language.detect(probe, before_probe=guard)
    guard.raise_if_denied()
    if not vendor.parakeet_safe or vendor.evidence != 'audio_lid':
        return None
    if not guard():
        guard.raise_if_denied()
        return None
    verdict = language_gate.self_detect(probe, surface='batch')
    _, seconds = batch_language.probe_wav(probe)
    if verdict is None or abs(verdict.audio_seconds - seconds) > 0.1 or not verdict.parakeet:
        return None
    return vendor


async def classify_wav(item, wav, guard):
    """Whole unit, no first-window inheritance; no ASR text or primary-language hint."""
    pcm, _, spans = await run_blocking(batch_serving_executor(), inspect_audio, item, wav)
    refused = {'stt_language': 'und', 'stt_language_evidence': 'unavailable', 'stt_language_confidence': 0.0}
    if not spans:
        return refused  # The worker owns the independent silence disposition.
    language, confidence, windows = None, 1.0, 0
    step = 30 * 32000
    # Scan the original timeline, including gaps and speech strict VAD missed.
    # The worker's model VAD may hear speech outside the strict CPU spans.
    starts = [max(0, min(offset, len(pcm) - step)) for offset in range(0, len(pcm), step)]
    speech_first = await speech_windows_only(item.owner_id)
    if speech_first:
        # speech_first_lid: a window without a second of strict speech has no language to prove, and near-silence
        # reads as Japanese or Norwegian to the vendor; it must not refuse the whole unit to und.
        starts = speech_starts(starts, spans, step)
        if not starts:
            return refused
    # Overlap the final short tail, so it is not classified out of context.
    for start in starts:
        window = pcm[start : start + step]
        if speech_first:
            packed = b''.join(
                pcm[max(start, int(span['start'] * 16000) * 2) : min(start + step, int(span['end'] * 16000) * 2)]
                for span in spans
            )
            if len(packed) >= batch_language.SPEECH_FLOOR_SECONDS * 32000:
                window = packed
        probe = audio_unit(0, window).wav
        with server_text_send.sound_of(item.owner_id):
            vendor = await run_blocking(record_language_executor, classify_probe, probe, guard)
        if vendor is None:
            return refused
        language = language or vendor.language
        confidence = min(confidence, vendor.confidence)
        windows += 1
    return {
        'stt_language': language,
        'stt_language_evidence': 'audio_lid',
        'stt_language_confidence': confidence,
        'stt_language_windows': windows,
    }


async def speech_windows_only(owner_id) -> bool:
    from config import reliability_experiments

    await reliability_experiments.warm(owner_id, reliability_experiments.SPEECH_FIRST_LID_FLAG_KEY)
    return reliability_experiments.enabled(reliability_experiments.SPEECH_FIRST_LID_FLAG_KEY, owner_id)


def speech_starts(starts, spans, step):
    """The window starts (PCM byte offsets) holding at least SPEECH_FLOOR_SECONDS of strict speech.

    When no single window does but the unit does, the window with the most speech is kept, so a unit with a second of
    speech spread thin is still proven, never frozen silent."""
    floor = batch_language.SPEECH_FLOOR_SECONDS

    def speech(start):
        begin, end = start / 32000, (start + step) / 32000
        return sum(max(0.0, min(end, span['end']) - max(begin, span['start'])) for span in spans)

    measured = {start: speech(start) for start in dict.fromkeys(starts)}
    kept = [start for start, seconds in measured.items() if seconds >= floor]
    if kept or sum(span['end'] - span['start'] for span in spans) < floor:
        return kept
    return [max(measured, key=lambda start: measured[start])]


async def prove_manifest(store, artifacts, item, manifest):
    """Re-authorize before source IO and each classifier; keep references immutable."""
    if normalized_stt_language(manifest['context'].get('stt_language')) not in AUTO_LANGUAGES:
        return manifest
    await run_blocking(db_executor, artifacts.authorize, item)
    allowed = {private_cloud_sync_bucket, derived_audio_bucket(), canonical_regional_bucket()}
    key = artifacts.key_for_owner(item.owner_id)
    wav = await run_blocking(
        storage_executor,
        materialize,
        MAGIC + json.dumps(manifest, separators=(',', ':')).encode(),
        item,
        lambda ref: read_reference(artifacts.client, ref, item.owner_id, item.conversation_id, allowed, key),
    )
    guard = ServingLanguageProbeGuard(store, item, authorize=batch_artifact_authorize)
    proof = await classify_wav(item, wav, guard)
    guard.raise_if_denied()
    await run_blocking(db_executor, artifacts.authorize, item)
    return {**manifest, 'context': {**manifest['context'], **proof}}
