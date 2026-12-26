"""Exact effective-input fingerprints, stored only after successful feature output.

No transcript or prompt is stored in the fingerprint fields. Unsupported input
objects fail closed instead of silently stringifying two distinct inputs alike.
"""

from __future__ import annotations

from config.llm_input_versions import (
    L1_REUSABLE_PREVIOUS_VERSIONS,
    NOTES_REUSABLE_PREVIOUS_VERSIONS,
    NOTES_UNSCALED_PREVIOUS_VERSION,
    prompt_version,
)
from config.memory_l1_admission import noise_skip_enabled
from config.llm_input_legacy import (
    LEGACY_DEPENDENCY_VERSIONS,
    LEGACY_IMPLEMENTATIONS,
    LEGACY_ROUTING,
    LEGACY_PROMPT_VERSIONS,
)

import dataclasses
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from copy import deepcopy
import hashlib
import json
import os
from functools import lru_cache
from importlib.metadata import version as distribution_version
from pathlib import Path
from datetime import date, datetime
from enum import Enum
from typing import Any

import openai
from prometheus_client import Counter
from pydantic import BaseModel, ValidationError
from models.structured import Structured
from utils.conversations.processing_steps import blocking_step, run_inline
from utils.summary_quality import clean_structured, capture_availability

from utils.conversations.summary_delivery import present as summary_present
from utils.llm import margin_attribution
from config.sync_reprocess import dedupe_enabled

from utils.sync.repeat_work_metrics import record_feature
from utils.task_intelligence import reminder_policy
from database import notes_quality_repair
from utils.observability.fallback import record_fallback
from config.llm_spend import memory_model_call_reuse_enabled
from utils.observability import memory_call_reuse
from utils.observability.rejection_reuse import RejectionImpact
from utils.observability.reasons import NotesQualityRepairReason, ReasonFamily, reason_label

SKIPPED = Counter(
    'conversation_llm_input_dedupe_skipped_total', 'Successful conversation feature input reused', ['feature']
)
MISSES = Counter(
    'conversation_llm_input_dedupe_misses_total',
    'Conversation feature calls evaluated with no reusable input',
    ['feature'],
)
CHECKPOINT_ERRORS = Counter(
    'conversation_llm_input_dedupe_checkpoint_errors_total',
    'Input hash matched but the stored output checkpoint was unusable',
    ['feature'],
)
QUALITY_REGENERATIONS = Counter(
    'conversation_notes_quality_regenerations_total',
    'Admitted single quality-regeneration attempts for visible unchanged notes',
    ['reason'],
)
QUALITY_FILTER_HASH = 'notes_quality_filter_input_hash'
NOTES_HASH = 'notes_llm_input_hash'
NOTES_OUTPUT_HASH = 'notes_llm_output_hash'
L1_HASH = 'l1_llm_input_hash'
# Serialization and model wrappers can change effective inputs without a source
# edit. Installed distributions are immutable for this process; read them once.
INSTALLED_DEPENDENCY_VERSIONS = tuple((name, distribution_version(name)) for name in ('pydantic', 'langchain-core'))


def canonical(value: Any) -> Any:
    if isinstance(value, Enum):
        return canonical(value.value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return {'date': value.isoformat()}
    if isinstance(value, bytes):
        return {'bytes_sha256': hashlib.sha256(value).hexdigest()}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return canonical(dataclasses.asdict(value))
    if isinstance(value, BaseModel):
        return canonical(value.model_dump(mode='python'))
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise TypeError('LLM input mappings require string keys')
        return {key: canonical(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((canonical(item) for item in value), key=lambda item: json.dumps(item, sort_keys=True))
    if isinstance(value, (tuple, list)):
        return [canonical(item) for item in value]
    raise TypeError(f'Unsupported LLM input type: {type(value).__name__}')


@lru_cache(maxsize=2)
def _legacy_implementation_digest(feature: str) -> str:
    # Invalidate persisted results on prompt/schema/orchestration edits as well
    # as input changes. Source files are read lazily; dependencies are snapshotted
    # at import so both key modes use the same installed-version identity.
    root = Path(__file__).resolve().parents[1]
    paths = [
        'conversations/process_conversation.py',
        'llm/jev_client.py',
        'llm/model_config.py',
        'llm/model_constants.py',
        'llm/clients.py',
        'llm/providers.py',
        '../config/jev_decisions.py',
        'llm/conversation_prompt_context.py',
        'llm/memories.py',
        'llm/working_observations.py',
        'llm/conversation_processing.py',
        'llm/conversation_notes_prompts.py',
        'llm/notes_packet.py',
        'llm/notes_output.py',
        'llm/notes_lengths.py',
        'llm/notes_effort.py',
        'llm/notes_output_contract.py',
        'llm/notes_identity.py',
        'llm/output_language.py',
        'llm/speaker_evidence_prompt.py',
        'llm/notes_short_clip.py',
        'llm/notes_language_inputs.py',
        'llm/conversation_title_people.py',
        'llm/meeting_notes_rich_prompts.py',
        'llm/meeting_notes_presentation.py',
        'llm/meeting_notes_validation.py',
        'memory/rejected_memory_feedback.py',
        'prompts.py',
        '../models/structured.py',
        '../models/structured_extraction.py',
        '../models/memory_contracts.py',
        '../models/conversation.py',
        '../models/memories.py',
    ]
    dependencies = '|'.join(f'{name}:{version}' for name, version in INSTALLED_DEPENDENCY_VERSIONS).encode()
    return hashlib.sha256(b''.join((root / path).read_bytes() for path in paths) + dependencies).hexdigest()


# Routing is part of the effective model input, even if the prompt did not change.
ROUTING_SOURCES = (
    'llm/model_config.py',
    'llm/model_constants.py',
    'llm/clients.py',
    'llm/providers.py',
    'llm/jev_client.py',
    '../config/jev_decisions.py',
)


@lru_cache(maxsize=1)
def routing_digest() -> str:
    root = Path(__file__).resolve().parents[1]
    return hashlib.sha256(b''.join((root / path).read_bytes() for path in ROUTING_SOURCES)).hexdigest()


def stable_implementation(feature: str) -> str:
    dependencies = '|'.join(f'{name}:{version}' for name, version in INSTALLED_DEPENDENCY_VERSIONS)
    return f'{prompt_version(feature)}:{routing_digest()}:{dependencies}'


def implementation_digest(feature: str) -> str:
    return stable_implementation(feature) if noise_skip_enabled() else _legacy_implementation_digest(feature)


def _fingerprint(feature: str, inputs: Any, implementation: str) -> str:
    value = {'feature': feature, 'implementation': implementation, 'input': canonical(inputs)}
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def fingerprint(feature: str, inputs: Any) -> str:
    return _fingerprint(feature, inputs, implementation_digest(feature))


def _matches(saved: str | None, feature: str, inputs: Any, digest: str) -> bool:
    if saved == digest:
        return True
    # Accept both modes across a rollback. Never make a flag flip buy the same
    # eligible work again. Historical keys are allowed only for the same routing
    # and compatible prompt sources/dependencies; exact inputs + output validation
    # still apply. A dependency bump deliberately recomputes once per input.
    implementations = {stable_implementation(feature), _legacy_implementation_digest(feature)}
    unscaled_notes = feature == 'notes' and isinstance(inputs, dict) and 'scaled_detail' not in inputs
    compatible_versions = {NOTES_UNSCALED_PREVIOUS_VERSION if unscaled_notes else prompt_version(feature)}
    if feature == 'l1':
        compatible_versions.update(L1_REUSABLE_PREVIOUS_VERSIONS)
    if unscaled_notes:
        # Exact unchanged short/flag-off packets reuse notes-3 output, then are
        # restamped with the current digest. This never schedules any work.
        suffix = stable_implementation(feature).split(':', 1)[1]
        implementations.add(f'{NOTES_UNSCALED_PREVIOUS_VERSION}:{suffix}')
    if (
        INSTALLED_DEPENDENCY_VERSIONS == LEGACY_DEPENDENCY_VERSIONS
        and routing_digest() == LEGACY_ROUTING
        and compatible_versions.intersection(LEGACY_PROMPT_VERSIONS[feature])
    ):
        implementations.update(LEGACY_IMPLEMENTATIONS[feature])
        implementations.update(f'{version}:{routing_digest()}' for version in LEGACY_PROMPT_VERSIONS[feature])
        dependencies = '|'.join(f'{name}:{version}' for name, version in INSTALLED_DEPENDENCY_VERSIONS)
        implementations.update(
            f'{version}:{routing_digest()}:{dependencies}' for version in LEGACY_PROMPT_VERSIONS[feature]
        )
    if feature == 'l1':
        suffix = stable_implementation(feature).split(':', 1)[1]
        implementations.update(f'{version}:{suffix}' for version in L1_REUSABLE_PREVIOUS_VERSIONS)
    if saved and feature == 'notes':
        for version in NOTES_REUSABLE_PREVIOUS_VERSIONS:
            old_inputs = deepcopy(inputs)
            if isinstance(old_inputs, dict) and 'scaled_detail' in old_inputs:
                old_inputs['scaled_detail']['version'] = version
            old_implementation = version + ':' + stable_implementation(feature).split(':', 1)[1]
            if saved == _fingerprint(feature, old_inputs, old_implementation):
                return True
    return bool(saved) and any(saved == _fingerprint(feature, inputs, item) for item in implementations)


def _stored(uid: str, conversation: Any, *, db_client: Any = None) -> dict[str, Any]:
    from database import conversations

    # L1 already has an injected persistence client. Its checkpoint is metadata
    # only, so use the raw read seam without resolving a second global client.
    row = (
        conversations.get_conversation_raw_snapshot(uid, conversation.id, firestore_client=db_client)
        if db_client is not None
        else conversations.get_conversation(uid, conversation.id)
    )
    if not row or row.get('deleted'):
        return {}
    if row.get('sync_content_revision') != getattr(conversation, 'sync_content_revision', None):
        return {}
    return row


# The retired notes-packet-v2 serve arm keyed reuse on this pair. Every account
# now takes the legacy packet; the literal keeps existing fingerprints valid.
_NOTES_PACKET_IDENTITY: dict[str, Any] = {'mode': 'legacy', 'version': 1}


def _scaled_notes_identity(prefix: Any) -> dict[str, Any] | None:
    from utils.conversations.relevance_rules import transcript_word_count
    from utils.llm.notes_lengths import length_guide, scaled_length_range

    data = prefix if isinstance(prefix, dict) else vars(prefix) if hasattr(prefix, '__dict__') else {}
    context = data.get('shaped_context') or (
        'FULL TRANSCRIPT\n' + data.get('context', '').split('FULL TRANSCRIPT\n', 1)[-1]
    )
    words = transcript_word_count(context)
    bounds = scaled_length_range(words)
    return {'version': prompt_version('notes'), 'range': bounds, 'guidance': length_guide(words)} if bounds else None


def notes(uid: str, conversation: Any, prefix: Any, generate, hashes: dict[str, str] | None, **kwargs):
    return run_inline(notes_steps(uid, conversation, prefix, blocking_step(generate), hashes, **kwargs))


def _notes_inputs(uid: str, prefix: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    inputs = {
        'prefix': prefix,
        'arguments': arguments,
        'notes_packet': dict(_NOTES_PACKET_IDENTITY),
        # The retired action-items-v2 serve arm keyed reuse on this flag; no account ever served it.
        # The literal keeps existing fingerprints valid.
        'action_items_v2': False,
        'tier_escalation': os.getenv('NOTES_TIER_ESCALATION_ENABLED', ''),
        'shaped_notes_mode': os.getenv('OMI_SHAPED_AGENT_MODE', 'off'),
        'notes_agent': os.getenv('CONVERSATION_NOTES_AGENT_ENABLED', 'true').strip().lower(),
    }
    scaled_detail = _scaled_notes_identity(prefix)
    if scaled_detail is not None:
        inputs['scaled_detail'] = scaled_detail
    return inputs


def _loaded_completion_cohort(uid: str, row: dict[str, Any], prefix: Any, arguments: dict[str, Any]) -> str:
    try:
        if row.get('discarded') or not (row.get(NOTES_HASH) and row.get(NOTES_OUTPUT_HASH)):
            return _completion_cohort(row, False)
        inputs = _notes_inputs(uid, prefix, arguments)
        matched = _matches(row[NOTES_HASH], 'notes', inputs, fingerprint('notes', inputs))
        return _completion_cohort(row, matched)
    except Exception:
        # Observation must leave generation available even for unsupported fingerprint inputs.
        return 'unknown'


_foreground_completion_row: ContextVar[dict[str, Any] | None] = ContextVar('foreground_notes_completion', default=None)


@contextmanager
def observe_foreground_completion(row: dict[str, Any] | None):
    """Pass the loaded checkpoint without changing the legacy hashed prompt pipeline."""
    token = _foreground_completion_row.set(row)
    try:
        yield
    finally:
        _foreground_completion_row.reset(token)


def notes_steps(uid: str, conversation: Any, prefix: Any, generate, hashes: dict[str, str] | None, **kwargs):
    with margin_attribution.conversation_scope(getattr(conversation, 'id', None)):
        try:
            return (yield from _notes_steps(uid, conversation, prefix, generate, hashes, **kwargs))
        except openai.BadRequestError as error:
            if error.param != 'conversation_cap':
                raise
            raise margin_attribution.SummaryCapReached from error


def _notes_steps(uid: str, conversation: Any, prefix: Any, generate, hashes: dict[str, str] | None, **kwargs):
    open_loop_out = kwargs.pop('open_loop_out', None)
    if kwargs.get('task_intelligence_capture') and reminder_policy.enabled():
        kwargs['reminder_source'] = reminder_policy.source_input(conversation)
    if not dedupe_enabled() or hashes is None:
        completion_row = _foreground_completion_row.get()
        if completion_row is None:
            return (yield from generate(prefix, uid=uid, open_loop_out=open_loop_out, **kwargs))
        with margin_attribution.observe(revision=_loaded_completion_cohort(uid, completion_row, prefix, kwargs)):
            return (yield from generate(prefix, uid=uid, open_loop_out=open_loop_out, **kwargs))
    inputs = _notes_inputs(uid, prefix, kwargs)
    digest = fingerprint('notes', inputs)
    row = _stored(uid, conversation) if getattr(conversation, 'id', None) else {}
    saved = None
    repair_inputs = deepcopy(inputs)
    scaled_repair = repair_inputs.get('scaled_detail')
    if isinstance(scaled_repair, dict):
        scaled_repair.pop('version', None)
    repair_key = _fingerprint('notes', repair_inputs, 'quality-repair-v1')
    matched_input = _matches(row.get(NOTES_HASH), 'notes', inputs, digest) and not row.get('discarded')
    if matched_input and row.get(NOTES_OUTPUT_HASH):
        try:
            candidate = Structured.model_validate(row.get('structured'))
            if row[NOTES_OUTPUT_HASH] == output_fingerprint(candidate) and (
                summary_present(candidate) or row.get(QUALITY_FILTER_HASH) == repair_key
            ):
                saved = candidate
        except ValidationError:
            pass  # An unusable optional checkpoint is an ordinary cache miss.
    regenerate = False
    if saved is not None:
        violation = _quality_violation(row.get('structured') or {})
        if violation and summary_present(saved) and notes_quality_repair.visible(row):
            regenerate = _claim_quality_repair(uid, conversation, row, repair_key)
            if regenerate:
                QUALITY_REGENERATIONS.labels(
                    reason=reason_label(ReasonFamily.NOTES_QUALITY_REPAIR, violation, NotesQualityRepairReason)
                ).inc()
        # Deterministic cleanup always runs, including after a failed/exhausted repair.
        saved = Structured.model_validate(clean_structured(saved.model_dump()))
    if saved is not None and not regenerate:
        output = saved
        SKIPPED.labels(feature='notes').inc()
        record_feature(uid, conversation, 'notes', 'reused')
    else:
        if matched_input and saved is None:
            CHECKPOINT_ERRORS.labels(feature='notes').inc()
        MISSES.labels(feature='notes').inc()
        record_feature(uid, conversation, 'notes', 'invoked')
        with margin_attribution.observe(revision=_completion_cohort(row, matched_input)):
            output = yield from generate(prefix, uid=uid, open_loop_out=open_loop_out, **kwargs)
    if saved is not None and not summary_present(output):
        hashes[QUALITY_FILTER_HASH] = repair_key
    hashes[NOTES_HASH] = digest
    hashes[NOTES_OUTPUT_HASH] = output_fingerprint(output)
    return output


def _completion_cohort(row, matched_input):
    if not row or row.get('discarded'):
        return 'unknown'
    if row.get(NOTES_HASH) and row.get(NOTES_OUTPUT_HASH):
        # Foreground writes can replace the output without restamping the checkpoint.
        try:
            candidate = Structured.model_validate(row.get('structured'))
            if row[NOTES_OUTPUT_HASH] != output_fingerprint(candidate):
                return 'unknown'
        except (TypeError, ValueError):
            return 'unknown'
        return 'same_revision' if matched_input else 'changed_revision'
    if (
        row.get('v3_derived')
        and not row.get('v3_notes_written')
        and not row.get('summary_covers_through')
        and not row.get(NOTES_HASH)
        and not row.get(NOTES_OUTPUT_HASH)
    ):
        try:
            if not summary_present(row.get('structured')):
                return 'first_completion'
        except TypeError:
            pass  # A malformed legacy checkpoint cannot establish first completion.
    return 'unknown'


def _quality_violation(structured: dict[str, Any]) -> NotesQualityRepairReason | None:
    texts = [structured.get(key) for key in ('title', 'overview', 'gist')]
    sections = [section for section in structured.get('sections') or [] if isinstance(section, dict)]
    texts.extend(text for section in sections for text in (section.get('heading'), section.get('body_markdown')))
    if any(capture_availability(text) for text in texts):
        return NotesQualityRepairReason.CAPTURE_AVAILABILITY
    if not str(structured.get('title') or '').strip() or any(
        not str(section.get('heading') or '').strip() for section in sections
    ):
        return NotesQualityRepairReason.EMPTY_HEADING
    return None


def _claim_quality_repair(uid: str, conversation: Any, row: dict[str, Any], key: str) -> bool:
    try:
        return notes_quality_repair.claim(
            uid,
            conversation.id,
            key,
            expected_revision=row.get('sync_content_revision'),
            expected_input=row.get(NOTES_HASH),
            expected_output=row.get(NOTES_OUTPUT_HASH),
        )
    except Exception:
        # No admission proof: reuse filtered output; never spend on uncertainty.
        record_fallback(
            component='conversation_notes',
            from_mode='quality_repair',
            to_mode='saved_output',
            reason='other',
            outcome='degraded',
        )
        return False


def output_fingerprint(output: Any) -> str:
    return hashlib.sha256(
        json.dumps(canonical(output), sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


def invalidate_l1(uid: str, conversation: Any, *, db_client: Any = None) -> bool:
    """A flag-off successful replacement must not leave an older hash trusted.

    Metadata only: no memory/transcript/output mutation. The update-time fence
    preserves a newer checkpoint if a peer completed while this read was in flight.
    """
    from google.api_core.exceptions import FailedPrecondition, NotFound
    from google.cloud import firestore
    from database._client import get_firestore_client

    client = db_client if db_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation.id)
    snapshot = ref.get()
    row = snapshot.to_dict() if snapshot.exists else None
    if not row or not row.get(L1_HASH):
        return False
    try:
        ref.update({L1_HASH: None}, option=firestore.LastUpdateOption(snapshot.update_time))
    except (FailedPrecondition, NotFound):
        return False
    return True


def l1_input(
    uid: str, conversation: Any, inputs: Any, *, db_client: Any = None, impact: RejectionImpact | None = None
) -> tuple[str | None, bool]:
    if not dedupe_enabled():
        return None, False
    digest = fingerprint('l1', inputs)
    saved = _stored(uid, conversation, db_client=db_client).get(L1_HASH)
    matched = _matches(saved, 'l1', inputs, digest)
    original = None
    # A display translation can land after extraction. Neither the L1 prompt
    # nor quote/subject binding consumes it. Prove the previous, untranslated
    # input exactly without changing any stored keys or the source segments.
    if 'prefix' in inputs and 'segments' in inputs:
        segments = inputs['segments']
        if not saved:
            outcome = 'no_checkpoint'
        elif matched:
            outcome = 'exact_checkpoint'
        elif not memory_model_call_reuse_enabled():
            outcome = 'disabled'
        elif not any(getattr(segment, 'translations', None) for segment in segments):
            outcome = 'no_translation'
        else:
            original = {**inputs, 'segments': [s.model_copy(update={'translations': []}) for s in segments]}
            # A compatible key-mode change must not defeat a translation-only
            # match. Apply exactly the same compatibility rules as above.
            original_digest = fingerprint('l1', original)
            matched = _matches(saved, 'l1', original, original_digest)
            outcome = 'input_changed'
            if matched:
                outcome = 'reused' if saved == original_digest else 'compatible_reuse'
        memory_call_reuse.record('memory-l1', outcome)
    if impact is not None and saved and not matched:
        # Only credit the filter if these exact inputs would otherwise have reused the checkpoint.
        # The diagnostic must never make an old checkpoint eligible or change extraction.
        with suppress(Exception):
            if impact.cache_already_filtered:
                impact.reason = 'unknown_cache'
            elif impact.previous is not None:
                for variant in (inputs, original):
                    if variant is not None:
                        prior = {**variant, 'rejected_examples': impact.previous}
                        if _matches(saved, 'l1', prior, fingerprint('l1', prior)):
                            impact.reason = 'confirmed'
                            break
    if matched:
        SKIPPED.labels(feature='l1').inc()
    else:
        MISSES.labels(feature='l1').inc()
    record_feature(uid, conversation, 'l1', 'reused' if matched else 'invoked')
    return digest, matched


def l1_succeeded(uid: str, conversation: Any, digest: str | None, *, db_client: Any = None) -> bool:
    if digest is None:
        return invalidate_l1(uid, conversation, db_client=db_client)
    from google.cloud import firestore
    from database._client import get_firestore_client

    client = db_client if db_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation.id)

    @firestore.transactional
    def commit(transaction: Any) -> bool:
        snapshot = ref.get(transaction=transaction)
        row = snapshot.to_dict() if snapshot.exists else None
        if not row or row.get('deleted') or row.get('discarded'):
            return False
        # An older run must never mark a newer transcript successfully handled.
        if row.get('sync_content_revision') != getattr(conversation, 'sync_content_revision', None):
            return False
        transaction.update(ref, {L1_HASH: digest})
        return True

    return commit(client.transaction())
