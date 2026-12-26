"""Sticky multilingual LID per conversation at sync intake (``BATCH_LANGUAGE_DECISION_REUSE_ENABLED``).

A conversation whose audio the vendor already routed multilingual is not probed again on every
unit of every upload. Invariants:

- Only a confident vendor answer naming a language Parakeet does not serve is recorded or reused
  (``_sticky``). A Parakeet-safe unit keeps its own probe, so a later unit in another language still
  leaves Parakeet and no unit inherits a Parakeet route. A low-confidence or supported-language answer
  (for example noisy English) is never recorded, so one noisy unit cannot move a conversation off
  Parakeet. A stored decision the current rules would not record is a miss, never reused.
- One point read per upload (lazily, at the first unit that would probe) and at most one write, in a
  transaction fenced like every batch intake write (owner privacy generation, conversation tombstones);
  a refused fence writes nothing.
- Any read or write error falls back to today's probe; a write error never fails the upload.
- The switch off, an upload without a conversation, or a declared input language: no I/O at all.
"""

import logging
import math
from datetime import datetime, timezone

from config.batch_pipeline_language import language_decision_reuse_enabled
from config.prerecorded_language import audio_lid_confidence_floor, language_class
from database import batch_pipeline_language_decisions as decisions_store
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.executors import db_executor, run_blocking
from utils.stt import batch_language

logger = logging.getLogger(__name__)


def _sticky(decision) -> bool:
    """A confident vendor LID answer in a language Parakeet does not serve; never noise or an unsure English."""
    return (
        decision.evidence == 'audio_lid'
        and language_class(decision.language) == 'unsupported'
        and isinstance(decision.confidence, (int, float))
        and not isinstance(decision.confidence, bool)
        and math.isfinite(decision.confidence)
        and decision.confidence >= audio_lid_confidence_floor(decision.probe_seconds)
    )


def _count(outcome: str) -> None:
    try:
        batch_language.DECISION_REUSE.labels(outcome).inc()
    except Exception:
        pass


class ConversationLanguageMemo:
    """Per-upload view of one conversation's sticky multilingual decision."""

    def __init__(self, store, uid: str, conversation_id: str | None, input_language) -> None:
        self.store, self.uid = store, uid
        self.conversation_id = conversation_id if isinstance(conversation_id, str) else ''
        self.enabled = (
            bool(self.conversation_id)
            and language_decision_reuse_enabled()
            and batch_language.would_probe(input_language)
        )
        self._read = False
        self._failed = False  # a read error: probe as today and never write blind
        self._written = False
        self._live: batch_language.LanguageDecision | None = None

    def _client(self):
        return self.store.client

    async def reusable(self) -> 'batch_language.LanguageDecision | None':
        """The conversation's live multilingual decision for this unit, or None to probe it."""
        if not self.enabled:
            return None
        if not self._read:
            self._read = True
            try:
                result = await run_blocking(
                    db_executor,
                    lambda: decisions_store.read(self._client(), self.store.namespace, self.uid, self.conversation_id),
                )
            except Exception as error:
                self._failed = True
                _count('read_error')
                logger.warning(
                    'event=batch_language_decision_reuse outcome=read_error exception_type=%s', type(error).__name__
                )
                return None
            self._live = self._decision(result.live)
            if self._live is None:
                _count('miss')
        if self._live is None:
            return None
        _count('reused')
        batch_language.record_decision(self._live)
        return self._live

    @staticmethod
    def _decision(stored) -> 'batch_language.LanguageDecision | None':
        if stored is None:
            return None
        decision = batch_language.LanguageDecision(
            stored.language, stored.confidence, stored.evidence, stored.probe_seconds
        )
        # The floors may have moved since it was recorded: a decision no longer sticky is re-probed, never inherited.
        return decision if _sticky(decision) else None

    async def remember(self, decision, item) -> None:
        """Record a fresh probe's multilingual answer once per upload, fenced like every batch intake write.

        ``item`` is the probed unit's ``WorkItem``: its owner, source conversations and the privacy
        generation intake authorized. The write runs in one store transaction that re-proves that
        generation and the conversations' tombstones (``record``); a refusal writes nothing, counts
        ``fenced`` and leaves the upload exactly as it was with its own probe answer.
        """
        if not self.enabled or not self._read or self._failed or self._written or self._live is not None:
            return
        if not _sticky(decision):
            return
        self._written = True
        conversation_ids = tuple(
            value
            for value in (item.conversation_id, getattr(item, 'capture_source_conversation_id', None))
            if isinstance(value, str) and value
        )

        def write():
            stored = decisions_store.storable(
                decision.language, decision.confidence, decision.evidence, decision.probe_seconds
            )
            if stored is None:
                return False, None
            return self.store.run(
                lambda view: decisions_store.record(
                    view,
                    self.uid,
                    self.conversation_id,
                    stored,
                    conversation_ids=conversation_ids,
                    expected_generation=item.privacy_generation,
                    reusable=lambda live: self._decision(live) is not None,
                    now=datetime.now(timezone.utc),
                )
            )

        try:
            written, live = await run_blocking(db_executor, write)
        except BatchPrivacyBlocked:
            # The owner or conversation was erased (or its generation moved) after this upload was
            # authorized: nothing is recreated. The upload keeps its own probe answer.
            _count('fenced')
            logger.info('event=batch_language_decision_reuse outcome=fenced')
            return
        except Exception as error:
            _count('write_error')
            logger.warning(
                'event=batch_language_decision_reuse outcome=write_error exception_type=%s', type(error).__name__
            )
            return
        if live is None:
            return
        # Every write transaction counts once: recorded, or adopted when a concurrent upload's live
        # decision was kept (never overwritten); fenced and write_error are counted above.
        _count('recorded' if written else 'adopted')
        # Later units of this upload reuse the live decision: this one, or one a concurrent upload
        # recorded first (kept, never overwritten).
        self._live = self._decision(live)
