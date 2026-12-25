"""Bounded metadata contract; never accept arbitrary payloads into diagnostics."""

import json
import math
import re
from collections.abc import Mapping
from typing import Any

FIELD = 'owner_recognition_diagnostics'
MAX_BYTES = 8192
MAX_LIVE_GENERATIONS = 4
MAX_SCOPES = 8
MAX_COUNT = 2**31 - 1
# Code-owned proof outcomes; identifiers and arbitrary exception messages never
# become labels. Keep current resolver snapshots separate from immutable first.
PROOF_REASONS = frozenset('''no_job no_result job_owner_mismatch job_unit_mismatch binding_owner_mismatch
    receipt_missing artifact_row_missing artifact_cleaned artifact_kind_mismatch artifact_owner_mismatch
    artifact_unit_mismatch generation_mismatch erasure uri_mismatch skipped_expired skipped_merged skipped_shared_unit
    projection_segment_missing projection_text_mismatch projection_point_words projection_unassigned_words
    unit_pcm_format unit_duration endpoint_unconfigured private_cloud_disabled
    inventory_pair_mismatch inventory_count_mismatch decoded_coverage_hole decoded_overlap decoded_duration_mismatch
    manifest_unvalidated no_proven_window uncovered_window global_manifest_ambiguity stale_generation
    read_budget other'''.split())

GATES = frozenset(('global_disabled', 'skip_automatic_non_claimed', 'final_record_bypass', 'batch_authoritative'))
STAGES = frozenset(('reference_read_s', 'artifact_decode_s', 'embedding_s', 'revalidation_s'))
# The processing path that ran the resolver (utils/conversations/speaker_budget.py).
RESOLVER_PATHS = frozenset(('end', 'summary', 'backfill', 'finalization', 'backlog', 'auto_retry', 'labels', 'other'))
READ_STOPS = frozenset(('deadline', 'cap'))

REASONS = frozenset('''other enqueued no_prints unplaced queue_full already_labeled already_mapped missing_speaker
    no_pcm window_outside_buffer segment_shorter_than_minimum no_fresh_audio window_shorter_than_minimum
    stale_generation rejected manual_decision voice_capacity embedding_budget authority_unavailable rejector_tail_reserved
    profile_invalid profile_ineligible profile_missing profile_failed profile_loaded evidence_pending extraction_failed cancelled
    comparison published scores_disabled scores_generated scores_failed flush_failed rollover finalized drain
    disabled batch_authoritative empty_transcript private_cloud_disabled endpoint_unconfigured no_audio no_eligible all_short
    no_vectors global_manifest_ambiguity zero_text_window invalid_text_window uncovered_window
    manifest_unvalidated capture_coverage_hole placement_deadline no_proven_window listing_limit
    inventory_metadata_invalid manifest_inventory_invalid inventory_count_mismatch inventory_pair_mismatch
    blob_missing blob_read_failed blob_decode_failed read_budget decoded_duration_mismatch decoded_overlap
    decoded_coverage_hole embedding_failed resolved partial budget max_embeddings diarizer_unavailable
    capacity_full no_clip clip_too_short chunk_boundary invalid_vector missing_vector failed no_embeddings unaligned_audio
    voice socket both'''.split()) | PROOF_REASONS | GATES
COUNTS = frozenset(
    '''enqueued attempted successful failed comparisons owner_comparisons published scores_generated
    pending_queue pending_tasks eligible short segments embeddable pending cache_hits new_embeddings valid_vectors
    clip_skips embed_failures excluded_id excluded_speaker requested invalid_vectors missing_vectors stale clips
    profile_failures owner_profile_available scores_present budget_voice budget_socket budget_both
    expected_count actual_count effective_attempt_cap qualified_owner_matches scopes_count recording_id_mismatch'''.split()
)
DURATIONS = (
    frozenset(
        (
            'pcm_seconds',
            'evidence_seconds',
            'speech_seconds',
            'elapsed_seconds',
            'coverage',
            'revalidation_wait_s',
            'limit_s',
        )
    )
    | STAGES
)
IDS = ('uid', 'conversation', 'socket', 'recording', 'scope')
ENUMS = frozenset(('reason', 'stop', 'status', 'pass', 'scores'))
ENUM_VALUES = REASONS | frozenset(
    ('first', 'late', 'capture', 'unavailable', 'absent', 'present', 'none', 'complete', 'done')
)
CATEGORIES = {
    'gate': GATES,
    'claim_state': {'claimed', 'stale', 'terminal', 'exhausted', 'early'},
    'audio_store': {'conversation_id', 'recording_id'},
    'inventory_mode': {'strict', 'per_window'},
    'inventory_predicate': {
        'bounds_invalid',
        'timestamp_diff',
        'span_presence_mismatch',
        'endpoint_diff',
        'unreconciled_extent',
    },
    'stop_stage': STAGES,
    'path': RESOLVER_PATHS,
    # Why an audio read stopped with read_budget: the resolver's own deadline, or a fixed cap (the 30 s
    # read cap, object/byte caps, attempt cap, a failed listing) that more time would not lift.
    'read_stop': READ_STOPS,
    'stop_reason': ENUM_VALUES,
}


def identifier(value):
    # IDs only, bounded and safe for single-line structured logs.
    return re.sub(r'[^A-Za-z0-9_.:@/-]', '_', value[:128]) if isinstance(value, str) else ''


def summary(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, Any] = {key: identifier(value.get(key)) for key in IDS if isinstance(value.get(key), str)}
    for key in ('generation', 'sequence', *COUNTS):
        number = value.get(key)
        if isinstance(number, (int, bool)) and number >= 0:
            result[key] = min(int(number), MAX_COUNT)
    for key in DURATIONS:
        number = value.get(key)
        if isinstance(number, (int, float)) and number >= 0 and (isinstance(number, int) or math.isfinite(number)):
            result[key] = round(float(min(number, 1e9)), 3)
    for key in ENUMS:
        if isinstance(value.get(key), str) and value[key] in ENUM_VALUES:
            result[key] = value[key]
    for key, allowed in CATEGORIES.items():
        category = value.get(key)
        if isinstance(category, str) and category in allowed:
            result[key] = category
    reasons = value.get('reasons')
    if isinstance(reasons, Mapping):
        result['reasons'] = {
            key: min(int(number), MAX_COUNT)
            for key, number in reasons.items()
            if key in REASONS and isinstance(number, (int, bool)) and number >= 0
        }
    scopes = value.get('scopes')
    if isinstance(scopes, list):
        result['scopes'] = [identifier(scope) for scope in scopes[:MAX_SCOPES] if isinstance(scope, str)]
    return result


def normalize(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    live = value.get('live')
    result: dict[str, Any] = {'version': 1}
    if isinstance(live, list):
        result['live'] = [row for item in live[-MAX_LIVE_GENERATIONS:] if (row := summary(item))]
    first = summary(value.get('first_resolver'))
    if first:
        result['first_resolver'] = first
    latest = summary(value.get('current_resolver'))
    if latest:
        result['current_resolver'] = latest
    # No values other than whitelisted metadata; deterministic encoded size bound.
    while len(json.dumps(result, separators=(',', ':')).encode()) > MAX_BYTES and result.get('live'):
        result['live'].pop(0)
    if len(json.dumps(result, separators=(',', ':')).encode()) > MAX_BYTES:
        result.pop('current_resolver', None)
    return result if result.get('live') or first or latest else {}


def merge(current: Any, incoming: Any) -> dict[str, Any]:
    current, incoming = normalize(current), normalize(incoming)
    rows = {}
    for row in [*current.get('live', []), *incoming.get('live', [])]:
        key = (row.get('socket', ''), row.get('conversation', ''), row.get('generation', 0))
        if key not in rows or row.get('sequence', 0) >= rows[key].get('sequence', 0):
            rows[key] = row
    return normalize(
        {
            'live': list(rows.values()),
            # First processing diagnosis is immutable across late repair/reprocessing.
            'first_resolver': current.get('first_resolver') or incoming.get('first_resolver'),
            'current_resolver': incoming.get('current_resolver') or current.get('current_resolver'),
        }
    )
