"""Synchronous leaf operation called in the existing bounded shadow worker."""

import logging
import math
import time
import uuid
from models.diarization import OMI_EMBEDDING_SPACE
from utils.stt.conversation_speakers import OWNER_IDENTITY, unit_voice_vector, voice_cosine_distance
from utils.stt.speaker_identity import OMI_SPEAKER_ID_SENTINEL
from utils.stt.speaker_match import OWNER_NEAR_MISS_THRESHOLD
from models.speaker_label_provenance import project_source
from utils.observability.fallback import record_fallback
from utils.stt.diarization import get_diarizer_backend, LegacyAHC, diarize
from utils.stt.diarization_eval import score_words
from utils.stt.diarization_turns import exclusive_from_activity

import httpx
from prometheus_client import Counter, Histogram

from models.transcript_segment import TranscriptSegment
from utils.conversations.final_pass_errors import error_details
from utils.conversations.final_pass_dependencies import transient_cause
from utils.conversations.final_pass_assignment import assign_words, name_centroids, skip_single_speaker

OUTCOMES = Counter('omi_transcription_final_pass_total', 'Pyannote final-pass outcomes', ['outcome', 'lane'])
LATENCY = Histogram('omi_transcription_final_pass_latency_seconds', 'Pyannote final-pass latency', ['lane'])
AGREEMENT = Histogram('omi_transcription_final_pass_agreement', 'Word-weighted speaker agreement with legacy', ['lane'])
OWNER_DELTA = Histogram(
    'omi_transcription_final_pass_owner_delta_ratio',
    'Absolute word-time owner share change versus current resolver',
    ['lane'],
    buckets=(0, 0.01, 0.05, 0.1, 0.2, 0.5, 1),
)


def _owner_name_decisive(decisions, centroids, cache) -> bool:
    """Certify owner absence only when every rejected voice was compatibly compared and cleared near-miss."""
    owner_entry = cache.get(OWNER_IDENTITY)
    owner_vector = unit_voice_vector(owner_entry['embedding']) if isinstance(owner_entry, dict) else None
    if owner_vector is None:
        return False
    for speaker, decision in decisions.items():
        if decision.accepted:
            continue
        if decision.best_id is None or decision.owner_contended:
            return False
        centroid_entry = centroids.get(speaker)
        centroid_vector = unit_voice_vector(centroid_entry['embedding']) if isinstance(centroid_entry, dict) else None
        if centroid_vector is None or centroid_vector.shape != owner_vector.shape:
            return False
        owner_distance = voice_cosine_distance(centroid_vector, owner_vector)
        if not math.isfinite(owner_distance) or owner_distance < OWNER_NEAR_MISS_THRESHOLD:
            return False
    return True


def run_final_pass(
    pcm,
    words,
    resolution,
    cache,
    *,
    deadline,
    conversation_id,
    segments=(),
    vectors=None,
    owner_reserved=False,
    lane='legacy',
    include_assignments=False,
    diarizer_backend=None,
    record_outcome=True,
):
    began = time.monotonic()
    try:
        skipped = skip_single_speaker(resolution)
        backend = LegacyAHC() if skipped else (diarizer_backend or get_diarizer_backend())
        output = diarize(
            pcm,
            backend,
            deadline=deadline,
            segments=segments,
            vectors=vectors or {},
            resolution=resolution,
        )
        # Legacy labels are scoped per upload until AHC resolves them. Compare
        # the actual segment projection, never reused window-local SPEAKER_00.
        legacy_turns = [
            {'start': s.start, 'end': s.end, 'speaker': f'{s.speaker_id_scope or "legacy"}:{s.speaker_id}'}
            for s in segments
            if s.speaker_id is not None and s.speaker_id >= 0 and s.end > s.start
        ]
        legacy_words = assign_words(words, exclusive_from_activity(legacy_turns)) if legacy_turns else words
        assigned = assign_words(words, output['turns'])
        decisions = (
            name_centroids(
                output['centroids'], {k: v['embedding'] for k, v in cache.items()}, owner_reserved=owner_reserved
            )
            if output['embedding_space'] == OMI_EMBEDDING_SPACE
            else {}
        )
        if output['embedding_space'] != OMI_EMBEDDING_SPACE:
            record_fallback(
                component='stt_selection',
                from_mode='centroid_naming',
                to_mode='anonymous_speakers',
                reason='capability_mismatch',
                outcome='degraded',
            )
        speakers = {s: i for i, s in enumerate(sorted({t['speaker'] for t in output['turns']}))}
        segments = []
        # Keep word clocks, avoiding postprocess_words' first-word rebase.
        for word in assigned:
            speaker = word['speaker']
            decision = decisions.get(speaker)
            identity = decision.person_id if decision else None
            left, right = word['timestamp']
            if segments and speaker is not None and segments[-1].speaker == speaker and left - segments[-1].end < 1:
                segments[-1].text += ' ' + word['text']
                segments[-1].end = right
            else:
                segments.append(
                    TranscriptSegment(
                        id=str(uuid.uuid5(uuid.NAMESPACE_URL, f'omi/final-pass/{conversation_id}/{len(segments)}')),
                        text=word['text'],
                        start=left,
                        end=right,
                        speaker=speaker,
                        speaker_id=speakers.get(speaker, OMI_SPEAKER_ID_SENTINEL),
                        speaker_id_scope=f"final:{output['provenance']['backend']}:{conversation_id}",
                        is_user=identity == 'user',
                        person_id=identity if identity not in (None, 'user') else None,
                        speaker_match_source='final_centroid:' + output['version'],
                        speaker_label_source=project_source(
                            {
                                'is_user': identity == 'user',
                                'person_id': identity if identity != 'user' else None,
                                'speaker_match_source': 'final_centroid',
                            }
                        ),
                        # A voice naming never evaluated (no centroid, under the evidence floor, no
                        # compatible prints) is unknown: no new evidence must not revoke an earlier
                        # resolver or manual-free decision. Only an evaluated, rejected voice is no_match.
                        speaker_identity_status=(
                            'user'
                            if identity == 'user'
                            else 'not_user' if identity else 'no_match' if decision is not None else 'unknown'
                        ),
                    )
                )
        # Compare anonymous voices with a permutation-invariant overlap mapping.
        total = len(words)
        agreement = (
            score_words([{'speaker': w.get('speaker')} for w in legacy_words], [w['speaker'] for w in assigned])[
                'accuracy_1to1'
            ]
            or 0.0
        )
        AGREEMENT.labels(lane=lane).observe(agreement)
        outcome = 'skipped_single' if skipped else 'diarized'
        if record_outcome:
            OUTCOMES.labels(lane=lane, outcome=outcome).inc()
        return segments, {
            **({'assignments': assigned, 'centroids': output['centroids']} if include_assignments else {}),
            'outcome': outcome,
            'agreement': agreement,
            'word_count': total,
            'speaker_count': len(speakers),
            'overlap_seconds': sum(t['end'] - t['start'] for t in output['overlaps']),
            'version': output['version'],
            'provenance': output['provenance'],
            'embedding_space': output['embedding_space'],
            'naming_outcome': (
                'compatible' if output['embedding_space'] == OMI_EMBEDDING_SPACE else 'incompatible_space'
            ),
            # Certify no_match labels as owner absence only when the owner print was
            # dimension-compatible and every rejected voice cleared the near-miss band.
            'owner_name_decisive': _owner_name_decisive(decisions, output['centroids'], cache),
        }
    except Exception as error:
        if lane == 'batch' and transient_cause(error) is not None:
            raise  # The batch adapter owns durable retry custody and counting.
        reason = 'timeout' if isinstance(error, (TimeoutError, httpx.TimeoutException)) else 'service'
        details = error_details(error)
        logging.getLogger(__name__).warning(
            'event=final_pass outcome=failed exception_type=%s reason=%s location=%s',
            details['exception_type'],
            details['reason'],
            details['location'],
        )
        if record_outcome:
            OUTCOMES.labels(lane=lane, outcome='failed:' + reason).inc()
        record_fallback(
            component='stt_selection',
            from_mode='whole_conversation_diarizer',
            to_mode='legacy_speaker_matching',
            reason='timeout' if reason == 'timeout' else 'other',
            outcome='degraded',
        )
        return None, {'outcome': 'failed:' + reason, **details}
    finally:
        LATENCY.labels(lane=lane).observe(time.monotonic() - began)
