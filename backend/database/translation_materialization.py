"""Validate display translation provenance and merge results against a single decoded transcript."""

import hashlib
from typing import NamedTuple

from database.translation_admission import TranslationReservation
from models.transcript_segment import legacy_conversation_segment_id
from utils.llm.model_constants import LUNA_MODEL


class TranslationWrite(NamedTuple):
    segment_id: str
    source_text: str
    target: str
    translated_text: str
    source_hint: str = ''
    policy_version: str = 'legacy'
    reservation: TranslationReservation | None = None


def _merge_translation(selected, metadata, entry: TranslationWrite) -> bool:
    segment_id, source_text, target, translated_text, source_hint, policy_version, _ = entry
    source_digest = hashlib.sha256(source_text.encode('utf-8')).hexdigest()
    value_digest = hashlib.sha256(translated_text.encode('utf-8')).hexdigest()
    by_target = metadata.get(segment_id)
    if not isinstance(by_target, dict):
        by_target = {}
    prior = by_target.get(target)
    existing = next((value for value in selected.get('translations', []) or [] if value.get('lang') == target), None)
    if (
        policy_version == 'legacy'
        and isinstance(prior, dict)
        and prior.get('policy') == 'viewed_v1'
        and prior.get('source') == source_digest
        and isinstance(existing, dict)
        and prior.get('translation') == hashlib.sha256(existing.get('text', '').encode('utf-8')).hexdigest()
    ):
        return False
    selected['translations'] = [
        value for value in selected.get('translations', []) or [] if value.get('lang') != target
    ] + [{'lang': target, 'text': translated_text}]
    by_target[target] = {
        'source': source_digest,
        'translation': value_digest,
        'source_hint': source_hint.strip().lower() or 'detect-v1',
        'policy': policy_version,
        # Policy model identity; provider usage records the actual route, including BYOK.
        'model': LUNA_MODEL if policy_version == 'viewed_v1' else 'legacy-configured',
        'prompt': 'v1' if policy_version == 'viewed_v1' else 'legacy',
    }
    metadata[segment_id] = by_target
    return True


def is_current(metadata, segment, target, policy_version, source_hint) -> bool:
    if not isinstance(metadata, dict):
        return False
    segment_records = metadata.get(segment.get('id'))
    record = segment_records.get(target) if isinstance(segment_records, dict) else None
    stored_translations = segment.get('translations')
    candidates = stored_translations if isinstance(stored_translations, list) else []
    translation = next((item for item in candidates if isinstance(item, dict) and item.get('lang') == target), None)
    source_text = segment.get('text')
    translated_text = translation.get('text') if isinstance(translation, dict) else None
    return bool(
        isinstance(record, dict)
        and isinstance(source_text, str)
        and isinstance(translated_text, str)
        and record.get('source') == hashlib.sha256(source_text.encode('utf-8')).hexdigest()
        and record.get('translation') == hashlib.sha256(translated_text.encode('utf-8')).hexdigest()
        and record.get('policy') == policy_version
        and record.get('source_hint') == (source_hint.strip().lower() or 'detect-v1')
    )


def merge_translations(conversation_id, segments, projected, metadata, allowed, reservation_is_current):
    """Keep accepted positions aligned with the queued receipts, including unchanged viewed results."""
    positions = {}
    for index, segment in enumerate(segments):
        positions.setdefault(segment.get('id') or legacy_conversation_segment_id(conversation_id, index), index)
    accepted = {}
    changed = False
    # Reject expired reservations individually when a retry also contains unrelated results.
    reservations = {entry.reservation for _, entry in allowed}
    invalid = set()
    if len(reservations) > 1:
        invalid = {r for r in reservations if r is not None and not reservation_is_current(r)}
    used = set()
    for i, entry in allowed:
        if entry.reservation in invalid:
            continue
        index = positions.get(entry.segment_id)
        if index is None or projected[index].get('text') != entry.source_text:
            continue
        selected = segments[index]
        if _merge_translation(selected, metadata, entry):
            changed = True
            if entry.reservation is not None:
                used.add(entry.reservation)
            accepted[i] = {
                **selected,
                'text': entry.source_text,
                **({'original_text': selected['text']} if projected is not segments else {}),
            }
        else:
            # An existing viewed translation takes precedence over a legacy result.
            accepted[i] = selected
    return accepted, changed, used
