"""Speaker tag prompts: a bounded daily set and atomic manual answers.

Owner checks bind one complete played excerpt, consume a durable conversation
quota and never grant enrollment consent. Paid naming cards retain the existing
manual tagging and quality-gated, preference-controlled teaching behavior.
"""

from utils.conversations import generation_disclosure, history_gate
from utils.conversations.layer import read_product as read_product_conversation
import asyncio
import contextvars
import hashlib
import json
import logging
import threading
import time
import uuid
from concurrent.futures import Future, TimeoutError as FutureTimeoutError
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple, Union, cast

import numpy as np

from config.speaker_prior import pinned_speaker_prior_enabled
from database.speaker_profile_authority import publication_fields, source_deleted
from database.conversation_markers import ConversationMarkersUnavailable
from database import owner_confirmation as owner_confirmation_db
from database import conversations as conversations_db
from database import redis_db
from database import users as users_db
from database import voice_profiles as voice_profiles_db
from database._client import get_firestore_client
from models.speaker_tag_prompts import (
    IgnoredVoice,
    IgnoredVoicesResponse,
    SpeakerTagPromptAnswer,
    SpeakerTagPromptAnswerRequest,
    SpeakerTagPromptSegmentIdentity,
    SpeakerTagPromptAnswerResponse,
    SpeakerTagPromptKind,
    SpeakerTagPromptOrigin,
    SpeakerTagPromptQualityOutcome,
    SpeakerTagPromptsResponse,
)
from models.person_confidence import SOURCE_CARD
from utils.text_utils import compute_text_containment
from utils.observability.speaker_tag_prompts import (
    SPEAKER_TAG_PROMPT_ANSWERS,
    SPEAKER_TAG_PROMPT_QUALITY,
    SPEAKER_TAG_PROMPT_REQUESTS,
    SPEAKER_TAG_PROMPT_SETS,
    SPEAKER_TAG_PROMPT_VOICE_SAMPLES,
    SPEAKER_TAG_PROMPTS_SERVED,
    SPEAKER_TAG_PROMPTS_SKIPPED,
    VOICE_PROFILE_SETTING_CHANGES,
    OWNER_CONFIRMATION_EVENTS,
)
from utils.product_telemetry import emit_product_event
from utils.ignored_voice_markers import retire_exclusion_markers
from utils.executors import (
    ExecutorSaturatedError,
    db_executor,
    run_blocking,
    speaker_tag_verify_executor,
    sync_executor,
)
from utils.conversations.audio_placement import CAPTURE_RETRY_MIN_SHIFT_SECONDS, capture_shift
from utils.conversations.teaching_placement import (
    OMI_SPEAKER_CAPTURE_RETRY_TOTAL,
    recover_teaching_clip,
    teaching_source,
    require_same_source,
    source_refuses_teaching,
)
from utils.manual_speaker_assignments import teaching_segment_ids
from utils.speaker_learning_jobs import run_authorized_owner_learning, run_authorized_person_learning
from utils.speaker_sample import verify_and_transcribe_sample, verify_and_transcribe_sample_in_worker
from utils.speaker_tag_prompts.clips import CLIP_SAMPLE_RATE, conversation_clip_pcm, pcm_to_wav
from utils.speaker_learning_policy import union_seconds
from utils.owner_voice_evidence import authorized_owner_segments
from utils.speaker_tag_prompts.owner_confirmation import (
    FIELD as OWNER_CONFIRMATION_FIELD,
    MAX_CONSTITUENTS,
    StaleOwnerConfirmation,
    binding_for,
    voice_key,
)
from utils.speaker_tag_prompts.selection import (
    MAX_CLIP_SECONDS,
    MAX_GAP_SECONDS,
    MIN_CLIP_SECONDS,
    PROMPT_WINDOW,
    prompt_id,
    speaker_id_of,
    select_prompts,
)
from utils.stt import server_text_send
from utils.stt.speaker_embedding import extract_embedding_from_bytes
from utils.speaker_permissions import named_speaker_prompts_allowed
from utils.speakers.name_evidence import enabled as speaker_name_evidence_enabled
from utils.stt.speaker_match import mean_embedding
from utils.speaker_tag_prompts import embedding_cache as owner_embedding_cache
from utils.speaker_tag_prompts.recurring import metric_origin, current_ids

logger = logging.getLogger(__name__)

SHOW_COOLDOWN = timedelta(hours=20)
DISMISSED_COOLDOWN = timedelta(days=7)
DISMISSALS_BEFORE_BACKOFF = 3
EMPTY_RECHECK = timedelta(hours=2)
RECENT_CONVERSATION_LIMIT = 30
VERIFY_CACHE_SECONDS = 12 * 60 * 60
VERIFY_ERROR_CACHE_SECONDS = 5 * 60
LIST_VERIFY_BUDGET_SECONDS = 8.0
MIN_EXPECTED_CONTAINMENT = 0.7
_inflight_verifications: Dict[str, Future[Optional[bytes]]] = {}
_inflight_lock = threading.RLock()

ScheduleTask = Callable[..., None]


class TagPromptInvalid(Exception):
    """The answer does not fit the prompt."""


def _cooldown_until(state: Dict[str, Any]) -> Optional[datetime]:
    last_shown = voice_profiles_db.as_utc(state.get('last_shown_at'))
    if last_shown is None:
        return None
    streak = int(state.get('consecutive_dismissals') or 0)
    wait = DISMISSED_COOLDOWN if streak >= DISMISSALS_BEFORE_BACKOFF else SHOW_COOLDOWN
    return last_shown + wait


def _verification_cache_key(uid: str, conversation: Mapping[str, Any], start: float, end: float, text: str) -> str:
    # Hash every private field and the current audio manifest. Nothing identifying
    # or transcribed enters Redis keys or metrics labels in plaintext.
    payload = json.dumps(
        [uid, conversation['id'], start, end, text, conversation.get('audio_files'), conversation.get('language')],
        sort_keys=True,
        default=str,
    )
    return 'speaker_tag_clip_v2:' + hashlib.sha256(payload.encode()).hexdigest()


def clip_expected_text(conversation: Mapping[str, Any], start: float, end: float) -> str:
    """The overlapping single-speaker transcript used to check a requested clip."""
    relevant = [
        segment
        for segment in conversation.get('transcript_segments') or []
        if float(segment.get('start') or 0) < end and float(segment.get('end') or 0) > start
    ]
    if not relevant or len({speaker_id_of(segment) for segment in relevant}) != 1:
        return ''
    excerpts = []
    for segment in relevant:
        raw_text = (segment.get('text') or '').strip()
        words = raw_text.split()
        unspaced = len(words) == 1 and len(raw_text) >= 12
        if unspaced:
            words = list(raw_text)
        segment_start = float(segment.get('start') or 0)
        segment_end = float(segment.get('end') or 0)
        duration = segment_end - segment_start
        if duration > 0 and words:
            # Segment boundaries can be much wider than the cut. Keep a small
            # boundary margin for word timing uncertainty, but do not require a
            # ten-second clip to contain a whole minute-long segment.
            first = max(0, int((start - segment_start) / duration * len(words)) - 2)
            last = min(len(words), int((end - segment_start) / duration * len(words)) + 3)
            words = words[first:last]
        excerpts.append(''.join(words) if unspaced else ' '.join(words))
    return ' '.join(excerpts).strip()


def _deleted(uid: str, conversation: Mapping[str, Any]) -> bool:
    if conversation.get('updated_at') is None:
        return False
    try:
        if conversation.get('recording') or conversation.get('claims'):
            require_same_source(uid, conversation['id'], conversation)
            return False
        return source_deleted(get_firestore_client(), uid, conversation['id'], conversation) or source_refuses_teaching(
            uid, conversation['id']
        )
    except Exception as error:
        raise ConversationMarkersUnavailable() from error


class _PromptDeleted(server_text_send.SourceUnavailable):
    pass


def _check_prompt(uid, conversation):
    if _deleted(uid, conversation):
        raise _PromptDeleted()


def verified_clip_pcm(
    uid: str,
    conversation: Mapping[str, Any],
    start: float,
    end: float,
    expected_text: str,
    pcm: Optional[bytes] = None,
    verification_deadline: Optional[float] = None,
) -> Optional[bytes]:
    """Return playable PCM only after a matching transcription or cached verdict."""
    if not expected_text:
        SPEAKER_TAG_PROMPTS_SKIPPED.labels(reason='verify_failed').inc()
        return None
    if verification_deadline is not None and time.monotonic() >= verification_deadline:
        raise FutureTimeoutError()
    key = _verification_cache_key(uid, conversation, start, end, expected_text)
    cached = redis_db.get_generic_cache(key)
    try:
        pcm = pcm if pcm is not None else conversation_clip_pcm(uid, conversation, start, end)
    except Exception as error:
        logger.warning('speaker tag clip verification failed error_type=%s', type(error).__name__)
        SPEAKER_TAG_PROMPTS_SKIPPED.labels(reason='verify_error').inc()
        return None
    # A legacy file's encoded-size duration can overstate the decoded tail.
    # Reject a truncated cut even if its first seconds happen to transcribe.
    minimum_bytes = max(0, int((end - start - 0.02) * CLIP_SAMPLE_RATE)) * 2
    if not pcm or len(pcm) < minimum_bytes:
        SPEAKER_TAG_PROMPTS_SKIPPED.labels(reason='uncovered').inc()
        return None
    pcm_digest = hashlib.sha256(pcm).hexdigest()
    if verification_deadline is not None and time.monotonic() >= verification_deadline:
        raise FutureTimeoutError()
    if _deleted(uid, conversation):
        return None
    if isinstance(cached, dict) and cached.get('pcm_sha256') == pcm_digest:
        if cached.get('valid') is False:
            SPEAKER_TAG_PROMPTS_SKIPPED.labels(reason=cached.get('reason', 'verify_failed')).inc()
            return None
        if cached.get('valid') is True:
            return pcm
    try:
        with server_text_send.sound_of(uid, check=lambda: _check_prompt(uid, conversation)):
            if verification_deadline is None:
                _transcript, valid, reason = asyncio.run(
                    verify_and_transcribe_sample(
                        pcm_to_wav(pcm), CLIP_SAMPLE_RATE, expected_text, language=conversation.get('language')
                    )
                )
            else:
                _transcript, valid, reason = verify_and_transcribe_sample_in_worker(
                    pcm_to_wav(pcm),
                    CLIP_SAMPLE_RATE,
                    expected_text,
                    conversation.get('language'),
                    verification_deadline,
                )
    except _PromptDeleted:
        return None
    except server_text_send.SourceUnavailable as error:
        raise ConversationMarkersUnavailable() from error
    except ConversationMarkersUnavailable:
        raise
    except Exception:
        _transcript, valid, reason = None, False, 'transcription_failed'
    if _deleted(uid, conversation):
        return None
    if verification_deadline is not None and time.monotonic() >= verification_deadline:
        raise FutureTimeoutError()
    if valid:
        valid = bool(_transcript) and compute_text_containment(expected_text, _transcript) >= MIN_EXPECTED_CONTAINMENT
    if not valid:
        is_error = reason.startswith('transcription_failed')
        SPEAKER_TAG_PROMPTS_SKIPPED.labels(reason='verify_error' if is_error else 'verify_failed').inc()
        redis_db.set_generic_cache(
            key,
            {'pcm_sha256': pcm_digest, 'valid': False, 'reason': 'verify_error' if is_error else 'verify_failed'},
            ttl=VERIFY_ERROR_CACHE_SECONDS if is_error else VERIFY_CACHE_SECONDS,
        )
        return None
    redis_db.set_generic_cache(key, {'pcm_sha256': pcm_digest, 'valid': True}, ttl=VERIFY_CACHE_SECONDS)
    return pcm


def _submit_list_verification(
    uid: str, conversation: Mapping[str, Any], start: float, end: float, expected_text: str, deadline: float
) -> Future[Optional[bytes]]:
    """Share identical checks and reject distinct work when the small pool is full."""
    key = _verification_cache_key(uid, conversation, start, end, expected_text)
    with _inflight_lock:
        existing = _inflight_verifications.get(key)
        if existing is not None:
            return existing
        context = contextvars.copy_context()

        def verify_in_context() -> Optional[bytes]:
            return context.run(
                verified_clip_pcm,
                uid,
                conversation,
                start,
                end,
                expected_text,
                verification_deadline=deadline,
            )

        future = speaker_tag_verify_executor.submit(verify_in_context)
        _inflight_verifications[key] = future

        def clear(done: Future[Optional[bytes]]) -> None:
            with _inflight_lock:
                if _inflight_verifications.get(key) is done:
                    del _inflight_verifications[key]
            if not done.cancelled():
                error = done.exception()
                if isinstance(error, FutureTimeoutError):
                    logger.info('speaker tag list verification deadline reached')
                elif error is not None:
                    logger.error(
                        'speaker tag list verification failed error_type=%s', type(error).__name__, exc_info=error
                    )

        future.add_done_callback(clear)
        return future


def _owner_group_evidence(
    uid: str, conversation: Mapping[str, Any], runs: list, owner: list, deadline: float
) -> Optional[Tuple[Any, float, str]]:
    """Pool complete constituent clips, then select ambiguity and centroid representative.

    No competing person print is loaded. A bounded roster that cannot be fully
    evidenced is withheld rather than ranked by labels or a partial pool.
    """
    if not runs or len(runs) > MAX_CONSTITUENTS:
        return None
    owner_vector = np.asarray(owner, dtype=np.float32).reshape(-1)
    owner_norm = np.linalg.norm(owner_vector)
    if not np.isfinite(owner_vector).all() or owner_norm <= 0:
        return None
    groups = {}
    cached_entries = owner_embedding_cache.load(uid, conversation['id'])
    cache_changed = False
    by_id = {s.get('id'): s for s in conversation.get('transcript_segments') or []}
    for run in runs:
        if time.monotonic() >= deadline:
            raise FutureTimeoutError()
        pcm = verified_clip_pcm(uid, conversation, run.start, run.end, run.text, verification_deadline=deadline)
        if pcm is None:
            return None
        pcm_digest = hashlib.sha256(pcm).hexdigest()
        cached = cached_entries.get(pcm_digest)
        vector = np.asarray(cached['vector'], dtype=np.float32).reshape(-1) if cached else None
        if vector is None:
            if _deleted(uid, conversation):
                return None
            with server_text_send.sound_of(uid, check=lambda: _check_prompt(uid, conversation)):
                vector = np.asarray(
                    extract_embedding_from_bytes(pcm_to_wav(pcm), timeout=max(0.01, deadline - time.monotonic())),
                    dtype=np.float32,
                ).reshape(-1)
            if _deleted(uid, conversation):
                return None
            if vector.shape == owner_vector.shape and np.isfinite(vector).all() and np.linalg.norm(vector) > 0:
                cached_entries[pcm_digest] = {
                    'vector': vector.tolist(),
                    'expires_at': time.time() + owner_embedding_cache.TTL_SECONDS,
                }
                cache_changed = True
        if (
            vector.size > owner_embedding_cache.MAX_DIMENSIONS
            or vector.shape != owner_vector.shape
            or not np.isfinite(vector).all()
            or np.linalg.norm(vector) <= 0
        ):
            return None
        vector = vector / np.linalg.norm(vector)
        # The group is a scoped diarized speaker; separate captures and source
        # windows cannot be collapsed just because their numeric speaker repeats.
        segment = by_id.get(run.segment_ids[0])
        if segment is None:
            return None
        groups.setdefault(voice_key(segment), []).append((run, vector, pcm_digest))
    if cache_changed:
        owner_embedding_cache.save(uid, conversation['id'], cached_entries)
    choices = []
    for members in groups.values():
        centroid = mean_embedding([vector.reshape(1, -1) for _, vector, _ in members]).reshape(-1)
        if not np.any(centroid):
            continue
        distance = float(1 - np.dot(centroid, owner_vector / owner_norm))
        representative = min(members, key=lambda item: (float(1 - np.dot(item[1], centroid)), item[0].start))
        choices.append((abs(distance - 0.50), representative[0].start, representative[0], distance, representative[2]))
    if not choices or time.monotonic() >= deadline or _deleted(uid, conversation):
        return None
    _, _, run, distance, pcm_digest = min(choices, key=lambda item: item[:2])
    return run, distance, pcm_digest


def get_prompts(uid: str, now: Optional[datetime] = None, *, owner_excerpt: bool = False) -> SpeakerTagPromptsResponse:
    now = voice_profiles_db.as_utc(now) or datetime.now(timezone.utc)
    settings, owner_has_voice = voice_profiles_db.get_voice_profile_context(uid)
    save_others = settings['save_other_voice_profiles']
    if not settings['speaker_tag_prompts_enabled']:
        SPEAKER_TAG_PROMPT_REQUESTS.labels(status='disabled').inc()
        return SpeakerTagPromptsResponse(status='disabled', save_other_voice_profiles=save_others)

    state = voice_profiles_db.get_tag_prompt_state(uid)
    first_time = not state.get('first_shown_at')
    cooldown_until = _cooldown_until(state)
    if cooldown_until and cooldown_until > now:
        SPEAKER_TAG_PROMPT_REQUESTS.labels(status='cooldown').inc()
        return SpeakerTagPromptsResponse(
            status='cooldown',
            first_time=first_time,
            save_other_voice_profiles=save_others,
            next_eligible_at=cooldown_until,
        )
    last_empty = voice_profiles_db.as_utc(state.get('last_empty_check_at'))
    if last_empty is not None and last_empty + EMPTY_RECHECK > now:
        SPEAKER_TAG_PROMPT_REQUESTS.labels(status='recently_checked').inc()
        return SpeakerTagPromptsResponse(
            status='no_candidates',
            first_time=first_time,
            save_other_voice_profiles=save_others,
            next_eligible_at=last_empty + EMPTY_RECHECK,
        )

    named_allowed = named_speaker_prompts_allowed(uid)
    conversations = conversations_db.get_conversations(
        # created_at >= started_at, so this existing indexed range is a superset of conversations that
        # started in the window; selection then applies the started_at bound.
        uid,
        limit=RECENT_CONVERSATION_LIMIT,
        start_date=now - PROMPT_WINDOW,
        end_date=now,
    )
    conversations = generation_disclosure.context(uid, conversations)
    stored_people = [person for person in users_db.get_people(uid) if person.get('id')] if named_allowed else []
    people = {person['id']: person.get('name') or '' for person in stored_people}
    pinned = {person['id'] for person in stored_people if person.get('pinned') is True}
    deadline = time.monotonic() + LIST_VERIFY_BUDGET_SECONDS
    timed_out = False
    owner_embedding = users_db.get_user_speaker_embedding(uid) if owner_has_voice and owner_excerpt else None
    owner_clips = {}

    def owner_evidence(conversation, runs):
        nonlocal timed_out
        if not owner_embedding or not runs:
            return None
        owner_print = owner_embedding
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            return None
        try:
            context = contextvars.copy_context()

            def evidence_in_context() -> Optional[Tuple[Any, float, str]]:
                return context.run(_owner_group_evidence, uid, conversation, runs, owner_print, deadline)

            future = speaker_tag_verify_executor.submit(evidence_in_context)
            result = future.result(timeout=remaining)
            if result is not None:
                run, distance, pcm_digest = result
                owner_clips[conversation['id']] = (run.segment_ids, pcm_digest)
                return run, distance
        except (FutureTimeoutError, ExecutorSaturatedError):
            timed_out = True
        except Exception as error:
            logger.warning('owner question evidence unavailable error_type=%s', type(error).__name__)
            timed_out = True
        return None

    def verify_in_budget(conversation: Mapping[str, Any], prompt: Any, _expected: str) -> bool:
        nonlocal timed_out
        if prompt.kind == SpeakerTagPromptKind.owner_check:
            return conversation['id'] in owner_clips
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            return False
        try:
            future = _submit_list_verification(
                uid,
                conversation,
                prompt.clip_start,
                prompt.clip_end,
                clip_expected_text(conversation, prompt.clip_start, prompt.clip_end),
                deadline,
            )
            return future.result(timeout=remaining) is not None
        except FutureTimeoutError:
            timed_out = True
            return False
        except ExecutorSaturatedError:
            timed_out = True
            return False
        except Exception as error:
            logger.warning('speaker tag list verification failed error_type=%s', type(error).__name__)
            timed_out = True
            return False

    recurring_ids = current_ids(uid, conversations)
    prompts = select_prompts(
        conversations,
        now=now,
        owner_has_voice=owner_has_voice,
        named_allowed=named_allowed,
        answered=voice_profiles_db.answered_prompt_ids(state, now),
        people=people,
        recurring_uid=uid,
        recurring_profile_ids=recurring_ids,
        stored_people=stored_people,
        pinned=pinned,
        ignored=voice_profiles_db.ignored_voice_keys(state),
        prior_enabled=pinned_speaker_prior_enabled(),
        name_evidence=speaker_name_evidence_enabled(),
        verify=verify_in_budget,
        owner_evidence=owner_evidence,
        on_skip=lambda reason: SPEAKER_TAG_PROMPTS_SKIPPED.labels(reason=reason).inc(),
    )
    claimed = []
    for prompt in prompts:
        if prompt.kind == SpeakerTagPromptKind.owner_check:
            conversation = next(c for c in conversations if c['id'] == prompt.conversation_id)
            binding = binding_for(conversation, prompt)
            binding['selected_pcm_sha256'] = owner_clips[prompt.conversation_id][1]
            try:
                if not owner_confirmation_db.record(uid, prompt.conversation_id, 'claim', binding):
                    continue
            except StaleOwnerConfirmation:
                continue
            prompt.evidence_id = binding['evidence_id']
            prompt.receipt_generation = binding['receipt_generation']
            prompt.speaker_id_scope = binding['speaker_id_scope']
            prompt.audio_capture_run = binding['audio_capture_run']
        claimed.append(prompt)
    prompts = claimed
    if not prompts:
        if not timed_out:
            voice_profiles_db.mark_tag_prompts_empty(uid, now)
        SPEAKER_TAG_PROMPT_REQUESTS.labels(status='no_candidates').inc()
        return SpeakerTagPromptsResponse(
            status='no_candidates', first_time=first_time, save_other_voice_profiles=save_others
        )
    SPEAKER_TAG_PROMPT_REQUESTS.labels(status='ok').inc()
    for prompt in prompts:
        SPEAKER_TAG_PROMPTS_SERVED.labels(
            kind=prompt.kind.value,
            origin=metric_origin(
                uid,
                next(c for c in conversations if c['id'] == prompt.conversation_id),
                prompt.segment_ids,
                prompt.origin.value,
                recurring_ids,
            ),
        ).inc()
    return SpeakerTagPromptsResponse(prompts=prompts, first_time=first_time, save_other_voice_profiles=save_others)


def mark_shown(uid: str, prompt_ids: List[str], now: Optional[datetime] = None, *, set_shown: bool = True) -> bool:
    now = now or datetime.now(timezone.utc)
    first_time = voice_profiles_db.record_tag_prompts_shown(uid, now) if set_shown else False
    conversations = conversations_db.get_conversations(
        uid, limit=RECENT_CONVERSATION_LIMIT, start_date=now - PROMPT_WINDOW, end_date=now
    )
    for conversation in conversations:
        binding = conversation.get(OWNER_CONFIRMATION_FIELD) or {}
        if binding.get('prompt_id') not in prompt_ids:
            continue
        try:
            if owner_confirmation_db.record(uid, conversation['id'], 'shown', binding):
                OWNER_CONFIRMATION_EVENTS.labels(event='shown').inc()
        except StaleOwnerConfirmation:
            continue
    if set_shown:
        SPEAKER_TAG_PROMPT_SETS.labels(event='shown').inc()
        emit_product_event(
            uid=uid,
            event='Speaker Tag Prompts Shown',
            properties={'prompt_count': len(prompt_ids), 'first_time': first_time},
        )
    return first_time


def mark_dismissed(uid: str, now: Optional[datetime] = None) -> int:
    streak = voice_profiles_db.record_tag_prompts_dismissed(uid, now or datetime.now(timezone.utc))
    SPEAKER_TAG_PROMPT_SETS.labels(event='dismissed').inc()
    return streak


def update_settings(uid: str, updates: Dict[str, bool], source: Optional[str]) -> Dict[str, bool]:
    before = voice_profiles_db.get_voice_profile_settings(uid)
    voice_profiles_db.set_voice_profile_settings(uid, updates)
    after = {**before, **updates}
    for key, value in updates.items():
        if before.get(key) == value:
            continue
        VOICE_PROFILE_SETTING_CHANGES.labels(setting=key, enabled=str(value).lower(), source=source or 'settings').inc()
        emit_product_event(
            uid=uid,
            event='Voice Profile Setting Changed',
            properties={'setting': key, 'enabled': value, 'source': source or 'settings'},
        )
    return after


# ---------------------------------------------------------------------------
# Answers
# ---------------------------------------------------------------------------

_ALLOWED_ANSWERS = {
    SpeakerTagPromptKind.owner_check: {
        SpeakerTagPromptAnswer.me,
        SpeakerTagPromptAnswer.not_me,
        SpeakerTagPromptAnswer.skip,
    },
    SpeakerTagPromptKind.confirm_person: {
        SpeakerTagPromptAnswer.me,
        SpeakerTagPromptAnswer.person,
        SpeakerTagPromptAnswer.new_person,
        SpeakerTagPromptAnswer.someone_else,
        SpeakerTagPromptAnswer.skip,
        SpeakerTagPromptAnswer.not_a_person,
    },
    SpeakerTagPromptKind.identify: {
        SpeakerTagPromptAnswer.me,
        SpeakerTagPromptAnswer.person,
        SpeakerTagPromptAnswer.new_person,
        SpeakerTagPromptAnswer.someone_else,
        SpeakerTagPromptAnswer.skip,
        SpeakerTagPromptAnswer.not_a_person,
    },
}
_NAMED_ANSWERS = {SpeakerTagPromptAnswer.person, SpeakerTagPromptAnswer.new_person}


def effective_answer(request: SpeakerTagPromptAnswerRequest) -> SpeakerTagPromptAnswer:
    """ "Someone else" that names who it is behaves like picking that person (the correction path)."""
    if request.answer == SpeakerTagPromptAnswer.someone_else:
        if request.person_id:
            return SpeakerTagPromptAnswer.person
        if request.name:
            return SpeakerTagPromptAnswer.new_person
    return request.answer


def quality_outcome(
    origin: SpeakerTagPromptOrigin,
    answer: SpeakerTagPromptAnswer,
    *,
    person_id: Optional[str],
    suggested_person_id: Optional[str],
    person_enrolled: bool,
) -> SpeakerTagPromptQualityOutcome:
    """Map one answer to a bounded quality observation (see models)."""
    Q = SpeakerTagPromptQualityOutcome
    if answer == SpeakerTagPromptAnswer.skip:
        return Q.skipped
    if origin == SpeakerTagPromptOrigin.auto_user:
        return Q.owner_auto_confirmed if answer == SpeakerTagPromptAnswer.me else Q.owner_auto_rejected
    if origin == SpeakerTagPromptOrigin.auto_person:
        if answer == SpeakerTagPromptAnswer.person and person_id and person_id == suggested_person_id:
            return Q.person_auto_confirmed
        return Q.person_auto_corrected
    if answer == SpeakerTagPromptAnswer.me:
        return Q.owner_missed
    if answer == SpeakerTagPromptAnswer.not_me:
        return Q.owner_unmatched_not_owner
    if answer in _NAMED_ANSWERS:
        return Q.person_missed_known if person_enrolled else Q.person_not_enrolled
    return Q.unknown_voice


def _resolve_person(
    uid: str, request: SpeakerTagPromptAnswerRequest, answer: SpeakerTagPromptAnswer
) -> Tuple[str, Dict[str, Any], bool]:
    if answer == SpeakerTagPromptAnswer.person:
        if not request.person_id:
            raise TagPromptInvalid('person_id is required')
        found: Optional[Dict[str, Any]] = users_db.get_person(uid, request.person_id)
        if not found:
            raise LookupError('Person not found')
        return request.person_id, found, False
    name = (request.name or '').strip()
    if len(name) < 2:
        raise TagPromptInvalid('name is required')
    existing = users_db.get_person_by_name(uid, name)
    if existing:
        return existing['id'], existing, False
    now = datetime.now(timezone.utc)
    person_id = str(uuid.uuid4())
    person: Dict[str, Any] = {'id': person_id, 'name': name, 'created_at': now, 'updated_at': now}
    # Stage a new person with the speaker assignment transaction. If its account
    # fence rejects the write, neither the person nor the label is committed.
    return person_id, person, True


def _apply_owner_answer(
    uid: str, request: SpeakerTagPromptAnswerRequest, now: datetime
) -> SpeakerTagPromptAnswerResponse:
    if (
        request.answer not in {SpeakerTagPromptAnswer.me, SpeakerTagPromptAnswer.not_me, SpeakerTagPromptAnswer.skip}
        or request.person_id is not None
        or request.name is not None
        or request.suggested_person_id is not None
    ):
        raise TagPromptInvalid('Owner questions accept only Yes, No or Skip')
    try:
        if not request.evidence_id:
            raise StaleOwnerConfirmation('Owner question needs played excerpt evidence')
        evidence = dict(
            prompt_id=request.prompt_id,
            evidence_id=request.evidence_id,
            segment_ids=request.segment_ids,
            speaker_id=request.speaker_id,
        )
        if request.answer == SpeakerTagPromptAnswer.skip:
            owner_confirmation_db.record(uid, request.conversation_id, 'skip', evidence)
            raw = read_product_conversation(conversations_db.get_conversation, uid, request.conversation_id)
            identities = []
        else:
            raw, resolved, *_ = conversations_db.assign_conversation_speaker(
                uid,
                request.conversation_id,
                is_user=request.answer == SpeakerTagPromptAnswer.me,
                person_id=None,
                segment_ids=request.segment_ids,
                speaker_id=request.speaker_id,
                segment_only=True,
                use_for_speech_training=False,
                evidence_source=SOURCE_CARD,
                rejection=(
                    {'kind': 'not_me', 'person_id': None} if request.answer == SpeakerTagPromptAnswer.not_me else None
                ),
                owner_confirmation=evidence,
            )
            identities = [
                SpeakerTagPromptSegmentIdentity(id=s['id'], is_user=s['is_user'], person_id=s.get('person_id'))
                for s in raw['transcript_segments']
                if s['id'] in resolved
            ]
        if raw is None:
            raise StaleOwnerConfirmation('Conversation not found')
    except (StaleOwnerConfirmation, LookupError, PermissionError, ValueError) as error:
        OWNER_CONFIRMATION_EVENTS.labels(event='stale_rejected').inc()
        raise StaleOwnerConfirmation('Owner question is stale; refresh the conversation') from error
    event = {
        SpeakerTagPromptAnswer.me: 'yes',
        SpeakerTagPromptAnswer.not_me: 'no',
        SpeakerTagPromptAnswer.skip: 'skip',
    }[request.answer]
    OWNER_CONFIRMATION_EVENTS.labels(event=event).inc()
    # Quality uses the server's origin, never a client-supplied label.
    origin = (raw.get(OWNER_CONFIRMATION_FIELD) or {})['origin']
    if origin == 'mixed' and request.answer != SpeakerTagPromptAnswer.skip:
        # One mixed answered excerpt is its own denominator, not a uniform
        # owner precision/recall observation. Keep the released response enum.
        outcome = SpeakerTagPromptQualityOutcome.unknown_voice
        quality_label = 'owner_mixed_yes' if request.answer == SpeakerTagPromptAnswer.me else 'owner_mixed_no'
    else:
        outcome = quality_outcome(
            # A binary owner answer cannot judge a named person's identity.
            SpeakerTagPromptOrigin.unnamed if origin in {'mixed', 'auto_person'} else SpeakerTagPromptOrigin(origin),
            request.answer,
            person_id=None,
            suggested_person_id=None,
            person_enrolled=False,
        )
        quality_label = outcome.value
    voice_profiles_db.record_tag_prompt_answered(uid, request.prompt_id, now)
    SPEAKER_TAG_PROMPT_ANSWERS.labels(
        kind='owner_check', answer=request.answer.value, origin=request.origin.value
    ).inc()
    SPEAKER_TAG_PROMPT_QUALITY.labels(outcome=quality_label).inc()
    return SpeakerTagPromptAnswerResponse(
        quality_outcome=outcome, conversation_id=request.conversation_id, segment_identities=identities
    )


def apply_answer(
    uid: str,
    request: SpeakerTagPromptAnswerRequest,
    schedule: Optional[ScheduleTask] = None,
    now: Optional[datetime] = None,
) -> SpeakerTagPromptAnswerResponse:
    """Apply one answer. ``schedule(fn, **kwargs)`` runs slow voice work after the response."""
    now = now or datetime.now(timezone.utc)
    if request.kind == SpeakerTagPromptKind.owner_check:
        return _apply_owner_answer(uid, request, now)
    # A kind edit must not turn an issued owner excerpt into the legacy
    # whole-speaker naming/learning path, even when its evidence token is omitted.
    if request.prompt_id == prompt_id(request.conversation_id, request.speaker_id, SpeakerTagPromptKind.owner_check):
        OWNER_CONFIRMATION_EVENTS.labels(event='stale_rejected').inc()
        raise StaleOwnerConfirmation('Owner excerpt cannot authorize a naming answer')
    if request.answer not in _ALLOWED_ANSWERS[request.kind]:
        raise TagPromptInvalid(f'{request.answer.value} is not a valid answer for {request.kind.value}')
    if request.evidence_id is not None:
        raise TagPromptInvalid('Owner excerpt cannot authorize a naming answer')
    answer = effective_answer(request)
    if answer not in _ALLOWED_ANSWERS[request.kind]:
        raise TagPromptInvalid(f'{answer.value} is not a valid answer for {request.kind.value}')
    # Naming a voice by hand is free on every plan; only automatic non-owner suggestions are paid
    # (get_prompts withholds them), so an answer to an already-served card is never refused here.

    conversation = read_product_conversation(conversations_db.get_conversation, uid, request.conversation_id) or {}
    origin = metric_origin(
        uid, conversation, request.segment_ids, request.origin.value, current_ids(uid, [conversation])
    )
    person_id: Optional[str] = None
    person_to_create: Optional[Dict[str, Any]] = None
    person_enrolled = False
    voice_sample_queued = False
    if answer in _NAMED_ANSWERS:
        person_id, person, is_new_person = _resolve_person(uid, request, answer)
        if is_new_person:
            person_to_create = person
        person_enrolled = bool(person.get('speaker_embedding'))

    if answer == SpeakerTagPromptAnswer.me:
        conversation, resolved = _assign(
            uid, request, is_user=True, person_id=None, train=False, owner_segment_ids=request.segment_ids
        )
        # A card "Me"/person answer replaces any live not_a_person exclusion,
        # so the ignored-voice marker must retire through the same shared
        # reconciliation the live sheet uses (the router-only copy used to
        # leave the positively assigned voice listed as ignored).
        retire_exclusion_markers(
            uid,
            conversation.get('id') or request.conversation_id,
            conversation,
            resolved,
            speaker_id=request.speaker_id,
            logger_=logger,
        )
        if schedule is not None:
            assigned = set(resolved) & {s.get('id') for s in conversation.get('transcript_segments') or []}
            segment_ids = [sid for sid in request.segment_ids if sid in assigned]
            if segment_ids:
                schedule(
                    run_authorized_owner_learning,
                    uid=uid,
                    conversation_id=conversation.get('id') or request.conversation_id,
                    segment_ids=segment_ids,
                    card_generation=(conversation.get('manual_speaker_assignments') or {}).get('generation', 0),
                )
                voice_sample_queued = True
    elif person_id is not None:
        settings = voice_profiles_db.get_voice_profile_settings(uid)
        train = settings['save_other_voice_profiles']
        conversation, resolved = _assign(
            uid,
            request,
            is_user=False,
            person_id=person_id,
            train=train,
            person_to_create=person_to_create,
        )
        retire_exclusion_markers(
            uid,
            conversation.get('id') or request.conversation_id,
            conversation,
            resolved,
            speaker_id=request.speaker_id,
            logger_=logger,
        )
        if not train:
            SPEAKER_TAG_PROMPT_VOICE_SAMPLES.labels(target='person', outcome='disabled_by_user').inc()
        elif schedule is not None:
            schedule(
                run_authorized_person_learning,
                uid=uid,
                person_id=person_id,
                conversation_id=conversation.get('id') or request.conversation_id,
                segment_ids=teaching_segment_ids(conversation.get('transcript_segments') or [], resolved),
            )
            SPEAKER_TAG_PROMPT_VOICE_SAMPLES.labels(target='person', outcome='queued').inc()
            voice_sample_queued = True
    elif answer in {
        SpeakerTagPromptAnswer.not_me,
        SpeakerTagPromptAnswer.someone_else,
        SpeakerTagPromptAnswer.not_a_person,
    }:
        # The automatic label was wrong: record an explicit "not the owner / not them".
        if answer == SpeakerTagPromptAnswer.not_a_person:
            rejection = {'kind': 'not_a_person', 'person_id': None}
        elif answer == SpeakerTagPromptAnswer.not_me:
            rejection = {'kind': 'not_me', 'person_id': None}
        elif request.kind == SpeakerTagPromptKind.confirm_person:
            if not request.suggested_person_id:
                raise TagPromptInvalid('person_id is required')
            rejection = {'kind': 'not_person', 'person_id': request.suggested_person_id}
        else:
            rejection = (
                {'kind': 'not_a_person', 'person_id': None}
                if request.answer == SpeakerTagPromptAnswer.not_a_person
                else None
            )
        conversation, resolved = _assign(uid, request, is_user=False, person_id=None, train=False, rejection=rejection)
        # Any newer non-not_a_person answer supersedes an earlier exclusion:
        # retire_exclusion_markers distinguishes rejection kinds, so the stale
        # not_a_person marker is cleared for not_me / not_person / unnamed
        # answers while a still-winning not_a_person keeps (and re-records)
        # its marker below.
        retire_exclusion_markers(
            uid,
            conversation.get('id') or request.conversation_id,
            conversation,
            resolved,
            speaker_id=request.speaker_id,
            logger_=logger,
        )
        if answer == SpeakerTagPromptAnswer.not_a_person:
            resolved_ids = set(resolved)
            speaker_ids = {
                speaker_id_of(segment)
                for segment in conversation.get('transcript_segments') or []
                if segment.get('id') in resolved_ids
            }
            for speaker_id in sorted(speaker_ids):
                voice_profiles_db.record_ignored_voice(
                    uid,
                    conversation['id'],
                    speaker_id,
                    now,
                    assignment_generation=(conversation.get('manual_speaker_assignments') or {}).get('generation'),
                )

    outcome = quality_outcome(
        request.origin,
        answer,
        person_id=person_id,
        suggested_person_id=request.suggested_person_id,
        person_enrolled=person_enrolled,
    )
    voice_profiles_db.record_tag_prompt_answered(uid, request.prompt_id, now)
    SPEAKER_TAG_PROMPT_ANSWERS.labels(
        kind=request.kind.value,
        answer=answer.value,
        origin=origin,
    ).inc()
    SPEAKER_TAG_PROMPT_QUALITY.labels(outcome=outcome.value).inc()
    emit_product_event(
        uid=uid,
        event='Speaker Tag Prompt Answered',
        properties={
            'kind': request.kind.value,
            'origin': origin,
            'answer': answer.value,
            'quality_outcome': outcome.value,
            'first_time': request.first_time,
            'voice_sample_queued': voice_sample_queued,
        },
    )
    return SpeakerTagPromptAnswerResponse(
        person_id=person_id, quality_outcome=outcome, voice_sample_queued=voice_sample_queued
    )


def _assign(
    uid: str,
    request: SpeakerTagPromptAnswerRequest,
    *,
    is_user: bool,
    person_id: Optional[str],
    train: bool,
    rejection: Optional[Dict[str, Any]] = None,
    owner_segment_ids: Optional[List[str]] = None,
    person_to_create: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """Label the whole diarized speaker in that conversation, like "apply to all" in the tag sheet."""
    assignment_options: Dict[str, Any] = {}
    if owner_segment_ids:
        assignment_options['owner_segment_ids'] = owner_segment_ids
    if rejection:
        assignment_options['rejection'] = rejection
    if person_to_create is not None:
        assignment_options['person_to_create'] = person_to_create
    raw, resolved, _removed, _before = conversations_db.assign_conversation_speaker(
        uid,
        request.conversation_id,
        person_id=person_id,
        is_user=is_user,
        speaker_id=request.speaker_id,
        use_for_speech_training=train,
        evidence_source=SOURCE_CARD,
        **assignment_options,
    )
    raw.pop('_speaker_learning_queued', None)
    return raw, resolved


# ---------------------------------------------------------------------------
# Ignored voices ("Not a Person")
# ---------------------------------------------------------------------------

IGNORED_VOICES_LIST_LIMIT = 50


def list_ignored_voices(uid: str) -> IgnoredVoicesResponse:
    entries = voice_profiles_db.ignored_voices(voice_profiles_db.get_tag_prompt_state(uid))
    ids = list(dict.fromkeys(entry['conversation_id'] for entry in entries))
    rows = [c for c in conversations_db.get_conversations_by_id_without_photos(uid, ids) if c] if ids else []
    conversations = {c.get('id'): c for c in history_gate.apply(uid, generation_disclosure.context(uid, rows))}
    voices = []
    for entry in entries:
        conversation = conversations.get(entry['conversation_id'])
        if not conversation or conversation.get('deleted'):
            continue
        voices.append(
            IgnoredVoice(
                conversation_id=entry['conversation_id'],
                speaker_id=entry['speaker_id'],
                ignored_at=voice_profiles_db.as_utc(entry.get('ignored_at')) or datetime.now(timezone.utc),
                conversation_title=((conversation.get('structured') or {}).get('title') or '').strip(),
                conversation_started_at=voice_profiles_db.as_utc(
                    conversation.get('started_at') or conversation.get('created_at')
                ),
            )
        )
        if len(voices) == IGNORED_VOICES_LIST_LIMIT:
            break
    return IgnoredVoicesResponse(voices=voices)


def restore_ignored_voice(uid: str, conversation_id: str, speaker_id: int) -> bool:
    """Undo "Not a Person"; Omi may ask about this voice again."""
    prompt_ids = [prompt_id(conversation_id, speaker_id, kind) for kind in SpeakerTagPromptKind]
    return voice_profiles_db.remove_ignored_voice(uid, conversation_id, speaker_id, prompt_ids)


# ---------------------------------------------------------------------------
# Owner voice sample
# ---------------------------------------------------------------------------


def _pool(vectors: List[List[float]]) -> List[float]:
    centroid = mean_embedding([np.asarray(vector, dtype=np.float32).reshape(1, -1) for vector in vectors])
    return centroid.flatten().tolist()


def owner_clip_window(
    conversation: Dict[str, Any],
    segment_ids: List[str],
    *,
    return_key: bool = False,
    consented: Optional[Set[str]] = None,
) -> Optional[Union[Tuple[float, float, str], Tuple[float, float, str, Tuple[Any, int]]]]:
    """The confirmed stretch, if it is still the owner's and long enough: (start, end, text).

    A whole-speaker label may resolve to several captures; choose the longest
    contiguous owner run (same capture scope + speaker id, gaps at most
    MAX_GAP_SECONDS) whose distinct speech reaches MIN_CLIP_SECONDS, then
    center-crop to MAX_CLIP_SECONDS. Cross-scope duplicates are ignored; a
    non-owner or a different speaker overlapping the window in the same scope
    rejects that run. With ``consented`` (every segment id the owner currently
    allows teaching from), an overlapping owner segment outside it rejects the
    run too: its speech would ride inside the clip without consent.
    """
    wanted = set(segment_ids)
    all_segments = list(conversation.get('transcript_segments') or [])
    chosen = [segment for segment in all_segments if segment.get('id') in wanted and segment.get('is_user')]
    if len(chosen) != len(wanted):
        return None
    if any(
        segment.get('audio_alignment') == 'unplaced' or segment.get('start') is None or segment.get('end') is None
        for segment in chosen
    ):
        return None
    groups: Dict[Tuple[Any, int], List[Dict[str, Any]]] = {}
    for segment in chosen:
        groups.setdefault((segment.get('speaker_id_scope'), speaker_id_of(segment)), []).append(segment)
    best = None
    for members in groups.values():
        members.sort(key=lambda segment: float(segment.get('start') or 0))
        scope, speaker_id = members[0].get('speaker_id_scope'), speaker_id_of(members[0])
        runs: List[List[Dict[str, Any]]] = [[]]
        for segment in members:
            previous = runs[-1]
            if previous and float(segment.get('start') or 0) - float(previous[-1].get('end') or 0) > MAX_GAP_SECONDS:
                runs.append([])
            runs[-1].append(segment)
        for run in runs:
            speech = union_seconds([(float(s.get('start') or 0), float(s.get('end') or 0)) for s in run])
            if speech < MIN_CLIP_SECONDS:
                continue
            start = float(run[0].get('start') or 0)
            end = max(float(s.get('end') or 0) for s in run)
            if end - start > MAX_CLIP_SECONDS:
                center = (start + end) / 2
                start, end = center - MAX_CLIP_SECONDS / 2, center + MAX_CLIP_SECONDS / 2
                speech = union_seconds(
                    [
                        (max(float(s.get('start') or 0), start), min(float(s.get('end') or 0), end))
                        for s in run
                        if float(s.get('end') or 0) > start and float(s.get('start') or 0) < end
                    ]
                )
                if speech < MIN_CLIP_SECONDS:
                    continue
            impure = any(
                s.get('audio_alignment') != 'unplaced'
                and s.get('start') is not None
                and s.get('end') is not None
                and s.get('speaker_id_scope') == scope
                and float(s.get('start') or 0) < end
                and float(s.get('end') or 0) > start
                and (
                    speaker_id_of(s) != speaker_id
                    or not s.get('is_user')
                    or (consented is not None and s.get('id') not in consented)
                )
                for s in all_segments
            )
            if impure:
                continue
            text = ' '.join(
                (s.get('text') or '').strip()
                for s in run
                # Overlapping, not contained: the quality gate checks the clip's words are contained in this
                # text, so a cropped long segment must still contribute its words.
                if float(s.get('start') or 0) < end and float(s.get('end') or 0) > start
            ).strip()
            if not text:
                continue
            if best is None or speech > best[0]:
                best = (speech, start, end, text, (scope, speaker_id))
    if best is None:
        return None
    if return_key:
        return best[1], best[2], best[3], best[4]
    return cast(Tuple[float, float, str], (best[1], best[2], best[3]))


async def store_owner_voice_sample(
    uid: str, conversation_id: str, segment_ids: List[str], *, card_generation: Optional[int] = None
) -> str:
    """Verify a "That's me" clip and pool it into the owner's voiceprint. Returns the outcome label.

    The outcome is attributable: beyond the Prometheus counter, one log line
    names the outcome with the conversation id (never the uid). The
    2026-09-25 incident left a client-side "succeeded=true" answer with no
    owner_voice_confirmation and no trace beyond an unlabeled counter; the
    recording session id is not on this path (prompts are answered after the
    socket closed), so the conversation id is the join key.
    """
    outcome = 'error'
    try:
        conversation = await run_blocking(db_executor, conversations_db.get_conversation, uid, conversation_id)
        if not conversation:
            outcome = 'clip_not_clean'
            return outcome
        conversation, segment_ids, check_source = await run_blocking(
            db_executor, teaching_source, uid, conversation_id, conversation, segment_ids
        )
        if not conversation or check_source is None:
            outcome = 'stale_assignment'
            return outcome
        authorized = authorized_owner_segments(conversation, segment_ids, card_generation=card_generation)
        if set(authorized) != set(segment_ids) or not authorized:
            outcome = 'stale_assignment'
            return outcome
        # Everything the owner currently allows teaching from, not only this job's
        # segments: an earlier confirmed segment may overlap the window, an opted-out one must not.
        consented = set(
            authorized_owner_segments(
                conversation,
                [s['id'] for s in conversation.get('transcript_segments') or [] if s.get('id')],
                card_generation=card_generation,
            )
        )
        window = owner_clip_window(conversation, authorized, return_key=True, consented=consented)
        if window is None:
            outcome = 'clip_not_clean'
            return outcome
        start, end, text, (win_scope, win_speaker) = cast(Tuple[float, float, str, Tuple[Any, int]], window)
        language = conversation.get('language') or await run_blocking(
            db_executor, users_db.get_user_language_preference, uid
        )

        # Cut at the legacy position first, with its bounded text search. Only if that yields no
        # verified speech and the receiver recorded hearing this window somewhere else (reconnects
        # and failover pull the text and audio clocks apart) is it cut once more there. Every cut
        # faces the same verification, and a failed retry reports what the legacy cut found.
        async def cut(prefer_capture: bool) -> Tuple[str, bytes, str]:
            pcm = await run_blocking(
                sync_executor,
                conversation_clip_pcm,
                uid,
                conversation,
                start,
                end,
                caller='owner_confirmation',
                prefer_capture=prefer_capture,
            )
            if not pcm:
                return 'no_audio', b'', ''
            pcm = pcm[: int(round((end - start) * CLIP_SAMPLE_RATE)) * 2]
            if len(pcm) < int(MIN_CLIP_SECONDS * CLIP_SAMPLE_RATE) * 2:
                return 'clip_not_clean', b'', ''
            clip_wav = pcm_to_wav(pcm)
            await run_blocking(db_executor, check_source)
            with server_text_send.sound_of(uid, check=check_source):
                _, clip_valid, clip_reason = await verify_and_transcribe_sample(
                    clip_wav, CLIP_SAMPLE_RATE, text, language=language
                )
            if clip_valid:
                return '', clip_wav, clip_reason
            failed = 'transient_failure' if clip_reason.startswith('transcription_failed') else 'rejected_quality'
            return failed, b'', clip_reason

        failure, wav, reason = await cut(False)
        if failure == 'rejected_quality' and reason.startswith('text_mismatch'):
            run_contributors = [
                s
                for s in conversation['transcript_segments']
                if s.get('id') in authorized
                and s.get('speaker_id_scope') == win_scope
                and speaker_id_of(s) == win_speaker
                and s.get('start', end) < end
                and s.get('end', start) > start
            ]
            if run_contributors:
                recovered = await recover_teaching_clip(
                    uid,
                    conversation,
                    start,
                    end,
                    text,
                    language,
                    CLIP_SAMPLE_RATE,
                    check_source=check_source,
                    anchor_offset=start - min(float(s.get('start') or 0) for s in run_contributors),
                )
                if recovered is not None:
                    failure, wav = '', pcm_to_wav(recovered[0])
        use_capture = False
        shift = capture_shift(conversation, start, end)
        if (
            failure
            and failure != 'transient_failure'
            and shift is not None
            and abs(shift) >= CAPTURE_RETRY_MIN_SHIFT_SECONDS
        ):
            OMI_SPEAKER_CAPTURE_RETRY_TOTAL.labels(target='owner', outcome='attempted').inc()
            capture_failure, capture_wav, _ = await cut(True)
            if not capture_failure:
                failure, wav, use_capture = '', capture_wav, True
        if failure:
            outcome = failure
            return outcome
        await run_blocking(db_executor, check_source)
        with server_text_send.sound_of(uid, check=check_source):
            embedding = await run_blocking(sync_executor, extract_embedding_from_bytes, wav, 'owner_confirmation.wav')
        if not np.isfinite(embedding).all() or not np.any(embedding):
            outcome = 'rejected_embedding'
            return outcome
        await run_blocking(db_executor, check_source)

        def store(**kwargs):
            return voice_profiles_db.add_owner_voice_confirmation(
                uid, embedding.flatten().tolist(), _pool, **publication_fields(conversation), **kwargs
            )

        stored = await run_blocking(
            db_executor,
            store,
            conversation_id=conversation_id,
            expected_receipt_generation=(conversation.get('manual_speaker_assignments') or {}).get('generation', 0),
            card_generation=card_generation,
            # Record every consented segment inside the selected run's window: the
            # confirmation retracts by intersection, so each contributor must be named,
            # and overlapping owner segments from another capture scope must not be
            # retracted by a later edit in this scope.
            segment_ids=[
                s['id']
                for s in conversation['transcript_segments']
                if s.get('id') in consented
                and s.get('speaker_id_scope') == win_scope
                and speaker_id_of(s) == win_speaker
                # Only segments that put audio in the clip: zero-duration provider
                # points and unplaced text contribute none, and naming them would let
                # an edit to that text retract or block a sample it never fed.
                and s.get('audio_alignment') != 'unplaced'
                and s.get('start') is not None
                and s.get('end') is not None
                and float(s['end']) > float(s['start'])
                and float(s['start']) < end
                and float(s['end']) > start
            ],
        )
        if not stored:
            outcome = 'stale_assignment'
            return outcome
        outcome = 'stored'
        if use_capture:
            OMI_SPEAKER_CAPTURE_RETRY_TOTAL.labels(target='owner', outcome='stored').inc()
        return outcome
    except Exception as error:
        logger.error('speaker tag prompt owner sample failed error_type=%s', type(error).__name__)
        return outcome
    finally:
        SPEAKER_TAG_PROMPT_VOICE_SAMPLES.labels(target='owner', outcome=outcome).inc()
        logger.info(
            'speaker tag prompt owner sample outcome=%s conversation=%s',
            outcome,
            conversation_id,
        )
