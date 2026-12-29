"""One observation per recording left by this socket. No persistence or billing reads."""

import json
import logging
from hashlib import sha256
from itertools import product
from time import monotonic

from prometheus_client import Counter

from config.batch_pipeline_vendor_failover import MIN_SPEECH_SECONDS_DEFAULT
from utils.product_metrics import sanitize_app_build

logger = logging.getLogger(__name__)
PROVIDERS = ('deepgram', 'modulate', 'parakeet', 'soniox', 'none', 'other')
PLATFORMS = ('ios', 'android', 'desktop', 'other')
OUTCOMES = ('words', 'words_unsaved', 'no_audio', 'not_attached', 'uncertain', 'short', 'no_speech', 'speech_no_words')
RECORDINGS = Counter(
    'omi_live_recording_transcript_outcome_total',
    'Recording exits per listen socket, including reconnects',
    ['provider', 'platform', 'outcome'],
)
for labels in product(PROVIDERS, PLATFORMS, OUTCOMES):
    RECORDINGS.labels(*labels)


class RecordingSTT:
    """All entry points run via telemetry_call. Only retain counts and bounded categories."""

    def __init__(self, host):
        self.host = host
        self.provider = 'none'
        self.finished = False
        self._reset(False)

    def _reset(self, uncertain):
        self.samples = self.words = self.speech_samples = 0
        self.changed = self.error = self.scored = self.unscored = self.lost = False
        self.pending_since = None
        self.uncertain = uncertain

    def audio(self, samples):
        self.samples += samples

    def score(self, samples, speech):
        self.scored = True
        if speech:
            self.speech_samples += samples
            if self.pending_since is None:
                self.pending_since = monotonic()

    def connected(self, provider):
        provider = provider if provider in PROVIDERS else 'other'
        self.changed |= self.provider not in ('none', provider)
        self.provider = provider

    def failed(self):
        self.error = True

    def gate_lost(self):
        self.unscored = True

    def unsaved(self, cid=None):
        # A late batch can belong to a recording this socket already left.
        self.lost |= cid is None or cid == self.host.state.current_conversation_id

    def committed(self, cid, segments):
        if isinstance(cid, dict):
            cid = cid.get('id')
        if cid == self.host.state.current_conversation_id:
            self.pending_since = None
            self.words += sum(len((segment.text or '').split()) for segment in segments)
        else:
            self.uncertain = True

    def finish(self):
        if not self.finished:
            self.finished = True
            self.leave(self.host.state.current_conversation_id)

    def leave(self, cid):
        if not cid:
            return
        receiver, buffered = None, False
        try:
            receiver = getattr(self.host, 'receiver', None)
            if not self.finished:
                transcripts = getattr(self.host, 'transcripts', None)
                # Bound unanswered speech by Parakeet's first-text deadline. Its pending probe can lock.
                buffered = bool(
                    (self.pending_since is not None and monotonic() - self.pending_since < 12)
                    or getattr(getattr(receiver, 'live_hold', None), 'paused', False)
                    or getattr(getattr(receiver, 'stt_socket', None), '_tail_bytes', 0)
                    or getattr(receiver, '_replay_tail_bytes', 0)
                    or getattr(receiver, '_replay_ingesting', False)
                    or getattr(transcripts, 'segment_buffer', None)
                    or getattr(transcripts, 'unsaved_segments', None)
                    or getattr(transcripts, '_v2_legacy_fallback', None)
                )
        except Exception:
            buffered = True
        try:
            self._emit(cid, receiver, buffered)
        finally:
            self._reset(buffered)
            if getattr(receiver, 'stt_socket', None) is None and not any(getattr(receiver, 'stt_sockets_multi', ())):
                self.provider = 'none'

    def _emit(self, cid, receiver, buffered):
        host = self.host
        context = getattr(host, 'client_device_context', None)
        platform = str(getattr(context, 'platform', '')).lower()
        if platform in ('macos', 'windows', 'linux', 'mac'):
            platform = 'desktop'
        if platform not in PLATFORMS:
            platform = 'other'
        rate = host.request.sample_rate
        speech = self.speech_samples / rate if self.scored else None
        if self.unscored and (speech or 0) < MIN_SPEECH_SECONDS_DEFAULT:
            speech = None  # Audio after the gate failed was not scored.
        clock = getattr(receiver, 'speech_clock', None)
        if clock is not None and not clock.failed:
            speech = (clock.detected_ms - getattr(self, '_batch_baseline', 0)) / 1000
            self._batch_baseline = clock.detected_ms
        error = self.error or getattr(host.state, 'stt_terminal_failure', False)
        attached = self.provider != 'none'
        reason = None
        if not attached:
            if getattr(host, 'use_custom_stt', False) or getattr(host, 'local_preview_batch', False):
                reason = 'own_speech_engine'
            elif getattr(host, 'server_batch_only', False):
                reason = 'batch'
            elif getattr(receiver, 'cap_paused', False) or getattr(host.state, 'fair_use_dg_budget_exhausted', False):
                reason = 'limit'
            elif error:
                reason = 'provider_error'
            elif getattr(receiver, 'cloud_live_suppressed', False):
                reason = 'speech_gate'
            else:
                reason = 'unknown'
        uncertain = buffered or self.uncertain
        if self.words:
            outcome = 'words'
        elif self.lost:
            outcome = 'words_unsaved'
        elif not self.samples:
            outcome = 'no_audio'
        elif not attached:
            outcome = 'not_attached'
        elif speech is None:
            outcome = 'uncertain'
        elif self.samples < 10 * rate or 0 < speech < MIN_SPEECH_SECONDS_DEFAULT:
            outcome = 'short'
        elif uncertain:
            outcome = 'uncertain'
        else:
            outcome = 'speech_no_words' if speech else 'no_speech'
        event = dict(
            event='live_recording_transcript',
            recording_correlation_id=sha256(cid.encode()).hexdigest()[:16],
            platform=platform,
            app_build=sanitize_app_build(getattr(context, 'app_version', None)),
            audio_ms=round(self.samples * 1000 / rate),
            speech_ms=round(speech * 1000) if speech is not None else None,
            words=self.words,
            attached=attached,
            reason=reason,
            provider=self.provider,
            provider_changed=self.changed,
            provider_error=error,
            rollover_uncertain=uncertain,
            outcome=outcome,
        )
        try:
            logger.info(json.dumps(event))
        finally:
            RECORDINGS.labels(self.provider, platform, outcome).inc()
