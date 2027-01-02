"""TranslationCoordinator — orchestrates cost-effective real-time translation.

Replaces the scattered state in transcribe.py with a single coordinator that:
- Tracks per-segment committed text (prefix-safe)
- Gates translation on text stability signals
- Batches eligible segments into minimal provider API calls
- Integrates with ConversationLanguageState for monolingual gating
- Supports negative caching to avoid re-checking known target-language text

Issue #6155.
"""

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Dict, List, Optional, Set, Tuple

from models.transcript_segment import TranscriptSegment, SENTENCE_ENDERS
from database.translation_admission import (
    TranslationReservation,
    release_translation,
    reservation_is_current,
    reserve_translation,
)
from utils.translation import (
    TranslationNeed,
    TranslationStatus,
    classify_translation_need,
    TranslationService,
)
from utils.translation_core.metrics import get_translation_metrics
from config.translation import (
    TranslationProvider,
    resolve_ondemand_config,
    resolve_translation_profile,
    viewed_translation_profile,
)
from utils.translation_core.planner import TranslationMode
from utils.translation_demand import DemandPolicy, TranslationDemand
from utils.translation_language import (
    NLLB_SUPPORTED_TARGET_LANGUAGES,
    detect_language_with_confidence,
    expected_foreign_language,
)
from utils.executors import db_executor, sync_executor, run_blocking
from utils.translation_cache import ConversationLanguageState, should_persist_translation, _normalize_base_language  # type: ignore[reportPrivateUsage]  # internal helper, intentional cross-module use

logger = logging.getLogger(__name__)


@dataclass
class SegmentState:
    """Per-segment tracking state for the coordinator."""

    segment_id: str
    committed_text: str = ''  # last stable text we translated (or decided to skip)
    latest_text: str = ''
    last_update_at: float = 0.0
    assembled_translation: Optional[str] = None
    detected_lang: Optional[str] = None
    version: int = 0  # monotonic for stale-write protection
    speaker_id: Optional[int] = None
    waiting: bool = False  # put off as unfinished; sent once the speaker changes or the session ends


# Stability signal flags
STABILITY_PUNCTUATION = 'punctuation'  # sentence-ending punctuation detected
STABILITY_SPEAKER_SWITCH = 'speaker_switch'  # different speaker started
STABILITY_SILENCE_GAP = 'silence_gap'  # >700ms silence gap
STABILITY_IS_FINAL = 'is_final'  # STT provider marked as final
STABILITY_SOFT_BOUNDARY = 'soft_boundary'  # >=12 tokens or >=3s open

# Soft boundary thresholds
SOFT_BOUNDARY_TOKEN_COUNT = 12
SOFT_BOUNDARY_OPEN_SECONDS = 3.0

# Batch aggregation window
BATCH_WINDOW_SECONDS = 0.25  # 250ms aggregation window


def _is_text_stable(text: str, signals: Set[str]) -> bool:
    """Check if text is considered stable enough for translation."""
    if not text:
        return False
    # Explicit stability signals
    if signals & {STABILITY_PUNCTUATION, STABILITY_SPEAKER_SWITCH, STABILITY_SILENCE_GAP, STABILITY_IS_FINAL}:
        return True
    if STABILITY_SOFT_BOUNDARY in signals:
        return True
    # Auto-detect sentence-ending punctuation
    stripped = text.rstrip()
    if stripped and stripped[-1] in SENTENCE_ENDERS:
        return True
    return False


def _compute_stability_signals(
    text: str, last_update_at: float, now: float, prev_speaker_id: Optional[int], curr_speaker_id: Optional[int]
) -> Set[str]:
    """Compute stability signals from text content and timing."""
    signals: Set[str] = set()
    stripped = text.rstrip()
    if stripped and stripped[-1] in SENTENCE_ENDERS:
        signals.add(STABILITY_PUNCTUATION)
    if prev_speaker_id is not None and curr_speaker_id is not None and prev_speaker_id != curr_speaker_id:
        signals.add(STABILITY_SPEAKER_SWITCH)
    # Soft boundary: text open for >=3s
    if last_update_at > 0 and (now - last_update_at) >= SOFT_BOUNDARY_OPEN_SECONDS:
        signals.add(STABILITY_SOFT_BOUNDARY)
    # Soft boundary: >=12 tokens
    token_count = len(text.split())
    if token_count >= SOFT_BOUNDARY_TOKEN_COUNT:
        signals.add(STABILITY_SOFT_BOUNDARY)
    return signals


class TranslationCoordinator:
    """Orchestrates real-time translation for a single WebSocket session.

    ## Architecture

    This coordinator implements SINGLE-PHASE translation: every stable text
    update is sent in full to the configured translation provider with the
    complete segment text. See DD-008 design doc
    (`deep-dives/DD-008-design-review.md`) for the planned TWO-PHASE
    architecture (streaming deltas + final full-sentence translation).

    ## Data Flow

    observe() → [stability gates] → batch_buffer → _flush_batch()
        → translate_outcomes() → [LRU → Redis → provider chain]
        → on_translation_ready() → Firestore persist + WebSocket push

    ## Cost Note

    Because we send full text (not delta), each evolving segment generates
    multiple overlapping translations, so cost scales with redundant chars.
    Translation runs on Luna (feature 'translation', gpt-6-luna). The priced
    source of truth is llm_gateway/config/cost_rate_cards.yaml card
    openai.gpt-6-luna.2026-09-22: $0.10/M input and $0.60/M output tokens,
    and the gateway ledger records actual spend. At ~4 chars/token the
    translated text alone is ~$0.025/M chars in and ~$0.15/M chars out, before
    prompt overhead. The old "$4,282/mo for 284M chars" figure was the Google
    Translate V3 era and no longer applies.

    ## Key Trade-off

    Translation quality (full context) vs cost (redundant chars).
    Currently optimized for quality. See DD-008 for path to both.
    """

    def __init__(
        self,
        target_language: str,
        translation_service: TranslationService,
        on_translation_ready: Callable[[str, str, str, str], Awaitable[bool | asyncio.Future[bool] | None]],
        language_state: Optional[ConversationLanguageState] = None,
        source_language: str = "",
        expected_languages: Tuple[str, ...] = (),
        realtime_interpreter: bool = False,
        uid: str = '',
        demand: TranslationDemand | None = None,
        spawn_task: Callable[..., asyncio.Task[None]] | None = None,
    ):
        self.target_language = target_language
        self.target_base = _normalize_base_language(target_language) or ''
        self.translation_service = translation_service
        self.on_translation_ready = on_translation_ready
        self.language_state = language_state or ConversationLanguageState(target_language)
        self.source_language = source_language
        self.expected_languages = expected_languages
        self.realtime_interpreter = realtime_interpreter
        self.uid = uid
        self.demand = demand
        self._spawn_task = spawn_task
        self._inflight_tasks: set[asyncio.Task[None]] = set()
        self._result_context: dict[tuple[str, str], tuple[str, str, TranslationReservation | None]] = {}
        self._decision_metrics = get_translation_metrics()
        self._conversation_id: Optional[str] = None
        self._unsupported_target_logged = False

        self._segment_states: Dict[str, SegmentState] = {}
        self._version_counter = 0
        self._batch_buffer: List[Tuple[str, str, str, int]] = []  # (segment_id, text, conversation_id, version)
        self._batch_task: Optional[asyncio.Task[None]] = None
        self._flushing = False
        self._active = True
        self._last_speaker_id: Optional[int] = None  # tracks last speaker for switch detection

        # Metrics
        self.metrics = {
            'mono_gate_skips': 0,
            'classify_skips': 0,
            'classify_defers': 0,
            'classify_translates': 0,
            'batch_api_calls': 0,
            'negative_cache_sets': 0,
            'prefix_resets': 0,
        }

    def _next_version(self) -> int:
        self._version_counter += 1
        return self._version_counter

    def _get_or_create_state(self, segment_id: str) -> SegmentState:
        if segment_id not in self._segment_states:
            self._segment_states[segment_id] = SegmentState(segment_id=segment_id)
        return self._segment_states[segment_id]

    def _admission(self) -> DemandPolicy:
        config = resolve_ondemand_config()
        if self.realtime_interpreter or not config.gate_enabled or self.demand is None:
            return DemandPolicy.legacy_unknown
        return self.demand.snapshot().policy

    def _target_language_supported(self) -> bool:
        """Whether the active provider lane can serve this session's target.

        The viewed policy is Luna-only and serves any target; every other lane
        dispatches to the session service's primary provider, and an NLLB
        primary rejects targets outside NLLB_SUPPORTED_TARGET_LANGUAGES with a
        400 on every call.
        """
        if self.target_base in NLLB_SUPPORTED_TARGET_LANGUAGES:
            return True
        if self._admission() == DemandPolicy.viewed:
            return True
        return self.translation_service.primary_provider() != TranslationProvider.nllb

    def result_context(
        self, segment_id: str, conversation_id: str
    ) -> tuple[str, str, TranslationReservation | None] | None:
        return self._result_context.get((conversation_id, segment_id))

    def demand_changed(self) -> None:
        if self._admission() in {DemandPolicy.hidden, DemandPolicy.lease_expired, DemandPolicy.closed}:
            self._batch_buffer.clear()
            self._cancel_batch_timer()

    async def observe(
        self,
        updated_segments: List[TranscriptSegment],
        removed_ids: List[str],
        conversation_id: str,
    ) -> None:
        """Process updated segments and queue eligible ones for translation.

        Args:
            updated_segments: Segments that were added or modified.
            removed_ids: Segment IDs that were removed (merged away).
            conversation_id: Current conversation ID.
        """
        if updated_segments and not self._target_language_supported():
            self._decision_metrics.decision(self.target_language, 'skip', 'unsupported_target')
            if not self._unsupported_target_logged:
                logger.warning(
                    'Skipping live translation for this session: target language %r is not supported'
                    ' by the NLLB provider chain',
                    self.target_language,
                )
                self._unsupported_target_logged = True
            return

        if not self._active and not self._flushing:
            return

        if self._conversation_id is not None and self._conversation_id != conversation_id:
            # Prior evidence is conversation-scoped, not socket-lifetime evidence.
            self.language_state = ConversationLanguageState(self.target_language)
            self._segment_states.clear()
            self._batch_buffer.clear()
            self._cancel_batch_timer()
            self._last_speaker_id = None
        self._conversation_id = conversation_id
        for seg_id in removed_ids:
            self._segment_states.pop(seg_id, None)

        now = time.monotonic()
        for segment in updated_segments:
            await self._observe_segment(segment, conversation_id, now)

        self._restart_batch_timer()

    async def _observe_segment(self, segment: TranscriptSegment, conversation_id: str, now: float) -> None:
        if not segment or not segment.id:
            return

        text = segment.text.strip() if segment.text else ''
        if not text:
            return

        state = self._get_or_create_state(segment.id)
        state.speaker_id = segment.speaker_id
        state.waiting = False
        if self._admission() in {DemandPolicy.hidden, DemandPolicy.lease_expired, DemandPolicy.closed}:
            self._invalidate_segment_work(segment.id, state)
            state.latest_text = text
            state.last_update_at = now
            self._decision_metrics.decision(self.target_language, 'skip', 'no_demand')
            return
        if segment.speaker_id is not None:
            self._queue_waiting(conversation_id, next_speaker_id=segment.speaker_id)
        if not self.realtime_interpreter and not self.language_state.source_is_plausible(text, self.expected_languages):
            self._invalidate_segment_work(segment.id, state)
            state.latest_text = text
            state.last_update_at = now
            self.metrics['classify_defers'] += 1
            self._decision_metrics.decision(self.target_language, 'defer', 'out_of_profile')
            return
        if await self._reconcile_changed_prefix(segment.id, text, state, conversation_id, now):
            return

        new_text = text[len(state.committed_text) :].strip() if state.committed_text else text
        if not new_text:
            state.latest_text = text
            state.last_update_at = now
            return

        old_last_update_at = state.last_update_at
        state.latest_text = text
        state.last_update_at = now

        foreign_clause = expected_foreign_language(new_text, self.target_language, self.expected_languages)
        skip_mono = (
            self.language_state.observe_detection(foreign_clause, 1.0, speaker_id=segment.speaker_id)
            if foreign_clause
            else self.language_state.observe(new_text, speaker_id=segment.speaker_id)
        )
        if skip_mono and not self.language_state.should_probe():
            await self._commit_target_language_text(state, text, 'mono_gate_skips')
            return

        signals = _compute_stability_signals(
            new_text,
            old_last_update_at,
            now,
            self._last_speaker_id,
            segment.speaker_id,
        )
        self._last_speaker_id = segment.speaker_id
        need = classify_translation_need(
            new_text,
            self.target_language,
            is_stable=_is_text_stable(new_text, signals),
        )

        if foreign_clause and _is_text_stable(new_text, signals):
            need = TranslationNeed.TRANSLATE
        if need == TranslationNeed.SKIP:
            await self._commit_target_language_text(state, text, 'classify_skips')
        elif need == TranslationNeed.DEFER:
            self.metrics['classify_defers'] += 1
            self._decision_metrics.decision(self.target_language, 'defer', 'uncertain')
            state.waiting = True
        else:
            self._queue_translation(segment.id, text, conversation_id, state)

    def _queue_waiting(self, conversation_id: str, next_speaker_id: Optional[int] = None) -> None:
        """Send lines put off as unfinished: nothing more is coming once someone else speaks or the session ends."""
        for segment_id, state in self._segment_states.items():
            if not state.waiting:
                continue
            if next_speaker_id is not None and state.speaker_id in (None, next_speaker_id):
                continue
            state.waiting = False
            new_text = state.latest_text[len(state.committed_text) :].strip()
            if (
                expected_foreign_language(new_text, self.target_language, self.expected_languages)
                or classify_translation_need(new_text, self.target_language, is_stable=True)
                == TranslationNeed.TRANSLATE
            ):
                self._queue_translation(segment_id, state.latest_text, conversation_id, state)

    async def _reconcile_changed_prefix(
        self,
        segment_id: str,
        text: str,
        state: SegmentState,
        conversation_id: str,
        now: float,
    ) -> bool:
        """Reconcile a non-prefix update, returning whether cached work handled it."""
        if not state.committed_text or text.startswith(state.committed_text):
            return False

        # Invalidate before cache I/O so an in-flight result cannot win a stale write.
        self._invalidate_segment_work(segment_id, state)
        version = state.version
        text_hash = hashlib.md5(text.encode()).hexdigest()
        cached = (
            None
            if self._admission() == DemandPolicy.viewed
            else await run_blocking(
                db_executor,
                self.translation_service.get_cached_translation,
                text_hash,
                self.target_language,
            )
        )
        if (
            self._segment_states.get(segment_id) is not state
            or state.version != version
            or self._conversation_id != conversation_id
        ):
            return True
        if cached is None:
            state.committed_text = ''
            state.assembled_translation = None
            state.detected_lang = None
            self.metrics['prefix_resets'] += 1
            return False

        translated_text = cached['text']
        detected_lang = cached.get('detected_lang', '')
        if not should_persist_translation(text, translated_text, detected_lang, self.target_language):
            self._decision_metrics.decision(self.target_language, 'rejected_by_guard', 'output_guard')
            if ' '.join(text.split()) == ' '.join(translated_text.split()):
                # A genuine no-op cache hit can commit this exact source prefix;
                # it cannot publish a badge or establish a foreign prior.
                self._invalidate_segment_work(segment_id, state)
                self._adopt_cached_prefix(state, text, text, '', now)
                self.metrics['prefix_resets'] += 1
                return True
            # Re-evaluate the current source. A rejected legacy cache value must
            # not become the committed prefix of later transcript revisions.
            state.committed_text = ''
            state.assembled_translation = None
            state.detected_lang = None
            self.metrics['prefix_resets'] += 1
            return False

        accepted = await self.on_translation_ready(segment_id, translated_text, detected_lang, conversation_id)
        if accepted is False:
            state.committed_text = ''
            state.assembled_translation = None
            state.detected_lang = None
            return False
        self._adopt_cached_prefix(state, text, translated_text, detected_lang, now)
        return True

    @staticmethod
    def _adopt_cached_prefix(
        state: SegmentState,
        text: str,
        translated_text: str,
        detected_lang: str,
        now: float,
    ) -> None:
        state.committed_text = text
        state.assembled_translation = translated_text
        state.detected_lang = detected_lang
        state.latest_text = text
        state.last_update_at = now

    async def _commit_target_language_text(
        self,
        state: SegmentState,
        text: str,
        skip_metric: str,
    ) -> None:
        """Commit a local skip and persist its shared negative-cache decision."""
        self.metrics[skip_metric] += 1
        self._decision_metrics.decision(self.target_language, 'skip', 'target_language')
        state.committed_text = text
        text_hash = hashlib.md5(text.encode()).hexdigest()
        config = resolve_ondemand_config()
        if self._admission() == DemandPolicy.viewed:
            await run_blocking(
                db_executor,
                self.translation_service.set_negative_cache,
                text_hash,
                self.target_language,
                profile=viewed_translation_profile(resolve_translation_profile(), config),
                source_language=self.source_language,
            )
        else:
            await run_blocking(
                db_executor,
                self.translation_service.set_negative_cache,
                text_hash,
                self.target_language,
            )
        self.metrics['negative_cache_sets'] += 1

    def _queue_translation(
        self,
        segment_id: str,
        text: str,
        conversation_id: str,
        state: SegmentState,
    ) -> None:
        """Queue full text for provider context; delta translation remains deferred by DD-008."""
        self.metrics['classify_translates'] += 1
        self._decision_metrics.decision(self.target_language, 'translate', 'eligible')
        version = self._next_version()
        state.version = version
        if self._admission() == DemandPolicy.viewed:
            self._batch_buffer = [entry for entry in self._batch_buffer if entry[0] != segment_id]
            if len(self._batch_buffer) >= 200:
                self._batch_buffer.pop(0)
        self._batch_buffer.append((segment_id, text, conversation_id, version))

    def _invalidate_segment_work(self, segment_id: str, state: SegmentState) -> None:
        state.version = self._next_version()
        self._batch_buffer = [entry for entry in self._batch_buffer if entry[0] != segment_id]
        self._cancel_batch_timer()

    def _cancel_batch_timer(self) -> None:
        if self._batch_task and not self._batch_task.done():
            self._batch_task.cancel()
        self._batch_task = None

    def _spawn(self, coro: Awaitable[None], name: str) -> asyncio.Task[None]:
        task = self._spawn_task(coro, name=name) if self._spawn_task is not None else asyncio.ensure_future(coro)
        self._inflight_tasks.add(task)
        task.add_done_callback(self._inflight_tasks.discard)
        return task

    async def wait_inflight(self) -> None:
        tasks = [task for task in self._inflight_tasks if not task.done()]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _restart_batch_timer(self) -> None:
        if not self._batch_buffer:
            return
        self._cancel_batch_timer()
        self._batch_task = self._spawn(self._flush_after_batch_window(), 'translation_batch_timer')

    async def _flush_after_batch_window(self) -> None:
        await asyncio.sleep(BATCH_WINDOW_SECONDS)
        # Shield provider work from timer cancellation once flushing has begun.
        provider_task = self._spawn(self._flush_batch(), 'translation_batch_provider')
        await asyncio.shield(provider_task)

    async def _flush_batch(self):
        """Translate all queued segments in a single batched API call.

        This method is shielded from cancellation to prevent losing in-flight results.
        """
        batch = list(self._batch_buffer)
        self._batch_buffer.clear()
        self._batch_task = None

        if not batch:
            return

        # Deduplicate and prepare translation units
        # Only translate segments whose version still matches (stale-write protection)
        valid_units: List[Tuple[str, str, str, int]] = []
        for seg_id, text, conv_id, version in batch:
            state = self._segment_states.get(seg_id)
            if not state or state.version != version:
                continue
            valid_units.append((seg_id, text, conv_id, version))

        if not valid_units:
            return

        admission = self._admission()
        if admission in {DemandPolicy.hidden, DemandPolicy.lease_expired, DemandPolicy.closed}:
            return
        config = resolve_ondemand_config()
        viewed = admission == DemandPolicy.viewed
        if viewed and not config.spend_configured:
            self._decision_metrics.decision(self.target_language, 'defer', 'budget_denied')
            return
        profile = viewed_translation_profile(resolve_translation_profile(), config) if viewed else None

        remaining_units: List[Tuple[str, str, str, int]] = []
        if viewed:
            selected_units: List[Tuple[str, str, str, int]] = []
            selected_chars = 0
            for unit in reversed(valid_units):
                if len(unit[1]) > config.max_chars:
                    self._decision_metrics.decision(self.target_language, 'defer', 'oversized')
                    continue
                if len(selected_units) < config.max_segments and selected_chars + len(unit[1]) <= config.max_chars:
                    selected_units.append(unit)
                    selected_chars += len(unit[1])
                else:
                    remaining_units.append(unit)
            valid_units = list(reversed(selected_units))
            if not valid_units:
                return

        # Prepare (unit_id, text) pairs for batch API
        api_units: List[Tuple[str, str]] = [(seg_id, text) for seg_id, text, _, _ in valid_units]

        reservation = None
        if viewed:
            # Match the detail-read revision for the same canonical segment page.
            # The generation stays on each queued work item; it is not source content.
            revision = hashlib.sha256(repr(api_units).encode('utf-8')).hexdigest()
            reservation, reason = await run_blocking(
                db_executor,
                reserve_translation,
                self.uid,
                valid_units[0][2],
                self.target_language,
                revision,
                'viewed_v1',
                sum(len(text) for _, text in api_units) + config.max_output_tokens * 4,
                config.uid_daily_chars,
                config.global_daily_chars,
                provider_deadline_seconds=config.deadline_seconds,
            )
            if reservation is None:
                self._decision_metrics.decision(self.target_language, 'defer', reason)
                return
            # Kill-switch + demand recheck AFTER the await (Luna R3-3): the
            # reservation path can park this task in Redis while visibility
            # hides/expires or the gate flips off. Never dispatch then.
            current_config = resolve_ondemand_config()
            if (
                not current_config.gate_enabled
                or self.demand is None
                or self.demand.snapshot().policy != DemandPolicy.viewed
            ):
                await run_blocking(db_executor, release_translation, reservation, 0)
                self._decision_metrics.decision(self.target_language, 'defer', 'no_demand')
                return

        self.metrics['batch_api_calls'] += 1
        logger.info(f"translate_coordinator [batch] units={len(api_units)}")

        actual_chars = sum(len(text) for _, text in api_units)
        batch_succeeded = False
        try:
            # Run the sync provider call in a thread pool to avoid blocking the event loop
            if viewed:
                outcomes = await run_blocking(
                    sync_executor,
                    self.translation_service.translate_outcomes,
                    self.target_language,
                    api_units,
                    source_language=self.source_language,
                    mode=TranslationMode.whole_text,
                    profile=profile,
                )
            else:
                outcomes = await run_blocking(
                    sync_executor,
                    self.translation_service.translate_outcomes,
                    self.target_language,
                    api_units,
                    source_language=self.source_language,
                )
            if len(outcomes) != len(valid_units):
                raise RuntimeError('Translation service returned the wrong number of outcomes')
            batch_succeeded = True
            actual_chars += sum(
                len(outcome.text) for outcome in outcomes if outcome.status == TranslationStatus.translated
            )

            pending = []
            for outcome, (seg_id, original_text, conv_id, version) in zip(outcomes, valid_units):
                if reservation is not None and not await run_blocking(db_executor, reservation_is_current, reservation):
                    break
                state = self._segment_states.get(seg_id)
                if (
                    not state
                    or state.version != version
                    or (self._conversation_id is not None and self._conversation_id != conv_id)
                ):
                    continue
                if viewed and not resolve_ondemand_config().gate_enabled:
                    continue
                if outcome.status == TranslationStatus.failed:
                    continue

                # Check if translation is meaningful
                target_base = self.target_base
                if not should_persist_translation(
                    original_text,
                    outcome.text,
                    outcome.detected_language,
                    target_base,
                ):
                    if outcome.status != TranslationStatus.unchanged:
                        self._decision_metrics.decision(self.target_language, 'rejected_by_guard', 'output_guard')
                    detected_base = _normalize_base_language(outcome.detected_language) or ''
                    if outcome.status == TranslationStatus.unchanged:
                        if outcome.detected_language:
                            # Legacy no-op signal can exit mono mode, but cannot establish
                            # an unexpected language in the source-admission prior.
                            self.language_state.observe_detection(outcome.detected_language, 1.0)
                        local_language, local_confidence = detect_language_with_confidence(original_text)
                        if (
                            detected_base == target_base
                            and _normalize_base_language(local_language) == target_base
                            and local_confidence >= 0.90
                        ):
                            # Only target-language no-ops belong in the negative cache.
                            text_hash = hashlib.md5(original_text.encode()).hexdigest()
                            if viewed:
                                await run_blocking(
                                    db_executor,
                                    self.translation_service.set_negative_cache,
                                    text_hash,
                                    self.target_language,
                                    profile=profile,
                                    source_language=self.source_language,
                                )
                            else:
                                await run_blocking(
                                    db_executor,
                                    self.translation_service.set_negative_cache,
                                    text_hash,
                                    self.target_language,
                                )
                            self.metrics['negative_cache_sets'] += 1
                        state.committed_text = original_text
                    continue

                # Notify via callback
                self._result_context[(conv_id, seg_id)] = (
                    original_text,
                    'viewed_v1' if viewed else 'legacy',
                    reservation,
                )
                try:
                    accepted = await self.on_translation_ready(
                        seg_id,
                        outcome.text,
                        outcome.detected_language,
                        conv_id,
                    )
                    if isinstance(accepted, asyncio.Future):
                        pending.append((accepted, state, version, original_text, outcome))
                    elif accepted is not False:
                        state.committed_text = original_text
                        state.assembled_translation = outcome.text
                        state.detected_lang = outcome.detected_language
                finally:
                    self._result_context.pop((conv_id, seg_id), None)

            # Queue every result before waiting. The transaction still needs the Redis reservation
            # below, and a newer observation may supersede a queued version before the next tick.
            for receipt, state, version, original_text, outcome in pending:
                if await receipt and state.version == version:
                    state.committed_text = original_text
                    state.assembled_translation = outcome.text
                    state.detected_lang = outcome.detected_language

        except (RuntimeError, ValueError) as error:
            logger.error('TranslationCoordinator batch error: %s', error)
        finally:
            if reservation is not None:
                await run_blocking(
                    db_executor,
                    release_translation,
                    reservation,
                    actual_chars,
                )
            if batch_succeeded and remaining_units and self._admission() == DemandPolicy.viewed:
                self._batch_buffer.extend(reversed(remaining_units))
                self._restart_batch_timer()

    async def flush(self):
        """Flush all pending translations before session cleanup."""
        self._flushing = True

        self._cancel_batch_timer()
        await self.wait_inflight()
        if self._admission() not in {DemandPolicy.hidden, DemandPolicy.lease_expired, DemandPolicy.closed}:
            if self._conversation_id is not None:
                self._queue_waiting(self._conversation_id)
            await self._flush_batch()
        else:
            self._batch_buffer.clear()

        self._segment_states.clear()
        self._flushing = False
        self._active = False

    def handle_segment_merge(self, merge_map: Dict[str, str]):
        """Update tracking when segments are merged.

        merge_map: {removed_id -> surviving_id} — text from removed segments
        was merged into the surviving segment.
        """
        for removed_id, surviving_id in merge_map.items():
            removed_state = self._segment_states.pop(removed_id, None)
            if removed_state and surviving_id in self._segment_states:
                # The surviving segment's text changed — reset its committed state
                # so the full text gets re-evaluated
                self._segment_states[surviving_id].committed_text = ''
                self._segment_states[surviving_id].assembled_translation = None
