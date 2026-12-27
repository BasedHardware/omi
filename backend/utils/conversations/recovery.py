"""Pure helpers shared by the self-heal recovery admission fence and verifier.

No Firestore, model clients, or clock: ``database/conversation_finalization_jobs``
evaluates these inside its outbox transaction, so nothing here may touch those.
Project imports supply pure policy predicates. Firestore document dicts and
``Structured`` models go through the same definitions so admission and
verification cannot drift.
"""

from __future__ import annotations

import json
import os
import unicodedata
from collections.abc import Mapping
from typing import Any

from config import server_batch
from utils.conversations.fragment_visibility import is_relevance_discarded
from utils.conversations.home_titles import is_fallback_title

RECOVERY_MAX_AUDIO_FILE_IDS = 256
RECOVERY_QUIET_MINIMUM_MAX_WORDS = 12

_RICH_STRUCTURED_FIELDS = ('overview', 'sections', 'action_items', 'events')
# A gist is content the deterministic minimum would drop, so it protects a row
# from replacement and from a discard. It is not part of ``structured_is_rich``:
# that predicate also gates the typed recovery refusal and must stay aligned with
# ``summary_delivery.present``, which does not treat a gist as a summary.
_PROTECTED_STRUCTURED_TEXT_FIELDS = ('title', 'overview', 'gist')
_PROTECTED_STRUCTURED_LIST_FIELDS = ('sections', 'action_items', 'events')

TERMINAL_NO_DERIVED_EFFECTS_FIELD = 'terminal_no_derived_effects'


def recovery_minimum_terminal_enabled() -> bool:
    """Kill switch for ending a recovery whose enrichment returned only a minimum."""
    return os.getenv('LISTEN_FINALIZATION_RECOVERY_MINIMUM_TERMINAL_ENABLED', 'false').strip().lower() in {
        '1',
        'true',
        'yes',
        'on',
    }


def recovery_empty_structure_minimum_enabled() -> bool:
    """Kill switch (on unless set off) for completing a keep verdict whose enrichment returned nothing."""
    value = os.getenv('LISTEN_FINALIZATION_EMPTY_STRUCTURE_MINIMUM_ENABLED')
    if value is None:
        return True
    return value.strip().lower() not in {'0', 'false', 'no', 'off'}


def _field(structured: Any, name: str) -> Any:
    if isinstance(structured, Mapping):
        return structured.get(name)
    return getattr(structured, name, None)


def recovery_transcript_word_count(conversation: Any) -> int:
    """Count decoded transcript words without logging or retaining transcript text."""
    segments = _field(conversation, 'transcript_segments') or []
    parts = []
    for segment in segments:
        text = _field(segment, 'text')
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
    text = ' '.join(parts)
    if not text:
        return 0
    # Match the relevance floor's CJK approximation: two wide characters per
    # word. Other scripts use whitespace tokens, which errs toward retaining
    # a short transcript rather than discarding a real utterance.
    wide_chars = sum(unicodedata.east_asian_width(char) in ('W', 'F', 'H') for char in text)
    if wide_chars > len(text) * 0.3:
        return wide_chars // 2
    return len(text.split())


def recovery_transcript_below_content_floor(conversation: Any) -> bool:
    """Whether a non-empty recovery transcript is short enough for a quiet minimum.

    This never discards. The existing deterministic relevance rules run first
    and remain the only path that may discard; short contentful speech is kept
    with a minimum title rather than requiring an enriched summary.
    """
    words = recovery_transcript_word_count(conversation)
    return 0 < words <= RECOVERY_QUIET_MINIMUM_MAX_WORDS


def recovery_terminal_minimum_output(conversation: Any) -> bool:
    """Whether recovery durably kept a non-empty terminal minimum title."""
    structured = _field(conversation, 'structured')
    title = _field(structured, 'title')
    return bool(_field(conversation, 'terminal_no_derived_effects')) and isinstance(title, str) and bool(title.strip())


_RECOVERY_SKIP_RULES = frozenset({'empty_transcript', 'filler_only', 'mic_check', 'no_content_words'})


def recovery_rule_discard(decision: Any) -> bool:
    """Only the original content-free rule ids may skip paid recovery notes.

    Deterministic outage decisions and future rule ids are not admission proof.
    """
    return (
        _field(decision, 'verdict') == 'discard'
        and _field(decision, 'decided_by') == 'rule'
        and _field(decision, 'reason') in _RECOVERY_SKIP_RULES
    )


def structured_is_rich(structured: Any) -> bool:
    """Whether the structured payload holds model-enriched content.

    The deterministic minimum keeps every rich field empty, so any non-empty
    one proves enrichment ran. A recovery attempt that would persist only the
    minimum must be refused: completing the job on it would hide the failure.
    """
    for name in _RICH_STRUCTURED_FIELDS:
        value = _field(structured, name)
        if isinstance(value, str):
            if value.strip():
                return True
        elif value:
            return True
    return False


def stored_structure_is_replaceable(structured: Any) -> bool:
    """Whether recovery may replace this stored structure with the deterministic minimum.

    No content and no real title. A placeholder label ("Discussion notes") is not
    a title, so a row that only carries one is still replaceable; a
    ``server_minimum`` stand-in is provisional by definition (2026-11-16
    incident). One owner for the rule: the recovery guard and the
    post-enrichment eligibility both call this.
    """
    if _field(structured, 'title_provenance') == 'server_minimum':
        # A stand-in title is provisional; only real content blocks replacement.
        return not structured_is_rich(structured)
    return not structured_has_protected_content(structured)


def verified_recovery_discard(discarded: Any, decision: Any) -> bool:
    """An explicit recovery relevance discard is a valid terminal outcome.

    The processor stores the decision before completing the job. Requiring its
    trigger and verdict prevents an old discard flag or a title-only minimum
    from passing the self-heal verifier without enrichment.
    """
    return (
        discarded is True
        and isinstance(decision, Mapping)
        and decision.get('trigger') == 'server_recovery'
        and decision.get('verdict') == 'discard'
    )


def structured_has_protected_content(structured: Any, user_title: Any = None) -> bool:
    """Whether regenerating the row could overwrite content worth keeping.

    Admission and discard-commit predicate: unlike ``structured_is_rich`` (which verifies new
    enrichment actually landed), a real ``title`` — set by the user or by an
    earlier successful pass — and the user-authored ``user_title`` field each
    make the row ineligible even with no notes, so recovery never clobbers a
    useful title for a deterministic-minimum replacement. A placeholder label
    ("Discussion notes") is not a real title and protects nothing (2026-11-16
    incident).
    """
    if isinstance(user_title, str):
        if user_title.strip():
            return True
    elif user_title:
        return True
    for name in _PROTECTED_STRUCTURED_TEXT_FIELDS:
        value = _field(structured, name)
        if not isinstance(value, str):
            continue
        # A placeholder label is not a real title; every other text field is content.
        if _real_title(value) if name == 'title' else value.strip():
            return True
    return any(_field(structured, name) for name in _PROTECTED_STRUCTURED_LIST_FIELDS)


def _real_title(value: str) -> bool:
    """Exactly the stored fallback labels and Home's wait label are not titles."""
    text = value.strip()
    return bool(text) and not is_fallback_title(text) and text.rstrip('.…').strip().lower() != 'transcribing'


def recovery_batch_audio_pending(conversation: Any) -> bool:
    """A batch-owned capture with retained audio still owes its batch transcript.

    Its live transcript is only a preview, so a content-free preview proves
    nothing about the audio; a discard would drop the batch obligation.
    """
    return _field(conversation, 'record_lane_owner') == 'batch_live_v1' and bool(_field(conversation, 'audio_files'))


def raw_transcript_bytes(conversation: Mapping[str, Any]) -> int:
    """Byte length of the raw encoded transcript field, never its text.

    ``transcript_segments`` may be a compressed/encoded blob or a decoded
    segment list. The byte count is a content fingerprint the follow-up tick
    compares after completion without ever logging transcript text.
    """
    raw = conversation.get('transcript_segments')
    if raw is None:
        return 0
    if isinstance(raw, str):
        return len(raw.encode('utf-8'))
    if isinstance(raw, (bytes, bytearray)):
        return len(raw)
    return len(json.dumps(raw, sort_keys=True, default=str).encode('utf-8'))


def recovery_audio_file_ids(conversation: Mapping[str, Any]) -> list[str] | None:
    """Sorted durable audio-file ids, or ``None`` when the row cannot be tracked.

    The verification fingerprint must describe every stored file: an oversized
    list, a non-mapping entry, or a missing/blank id all refuse rather than
    silently narrowing the set the follow-up tick preserves.
    """
    audio_files = conversation.get('audio_files')
    if not audio_files:
        return []
    if not isinstance(audio_files, (list, tuple)) or len(audio_files) > RECOVERY_MAX_AUDIO_FILE_IDS:
        return None
    if not all(isinstance(entry, Mapping) and entry.get('id') for entry in audio_files):
        return None
    return sorted(str(entry['id']) for entry in audio_files)


def native_preview_capture_authorized(capture: Mapping[str, Any]) -> bool:
    """A previously admitted, private native preview may still owe a transcript."""
    return (
        capture.get('record_lane_owner') == 'batch_live_v1'
        and not server_batch.owned(capture)
        and capture.get('private_cloud_sync_enabled') is True
        and capture.get('data_protection_level', 'enhanced') in ('standard', 'enhanced')
        and not is_relevance_discarded(capture)
        and not any(capture.get(key) for key in ('deleted', 'is_locked', 'uses_custom_stt', 'sync_merged_into'))
    )


def sealed_native_capture_owes_transcript(capture: Mapping[str, Any]) -> bool:
    """Require the producer's full upload seal and a durable audio reference."""
    return (
        native_preview_capture_authorized(capture)
        and capture.get('record_audio_closed') is True
        and not any(
            capture.get(key)
            for key in (
                'deferred',
                'record_audio_partial',
                'record_upload_failed',
                'record_upload_sessions',
                'record_projection_revision',
                'has_photos',
            )
        )
        and bool(recovery_audio_file_ids(capture))
    )


class RecoveryStructureUnavailableError(RuntimeError):
    """SERVER_RECOVERY kept a row but produced only the deterministic minimum.

    Raised before persistence so the row keeps its in-progress content and
    lifecycle status untouched; the durable finalization workflow owns the
    terminal disposition through its existing dead-letter path.
    """
