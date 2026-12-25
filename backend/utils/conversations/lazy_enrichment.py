"""Invisible work on the current settled row; never regenerates visible notes."""

from utils.conversations.layer import read_product as read_product_conversation
import hashlib
import json
import logging
import time

from google.api_core.exceptions import FailedPrecondition

from config import historical_tier
from utils.llm.background_flex import MEMORY_FEATURES, background_flex
from utils.sync import processing_hold

from database import conversations as conversations_db
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    ConversationEffectSource,
    ConversationEffectSourceChanged,
)
from models.memory_contracts import MemoryExtractionError
from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL, python_owns_finalization
from utils.conversations.factory import deserialize_conversation
from utils.conversations.silent_redrive import is_silent_redrive
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

CHECKPOINT = 'demand_enrichment_applied_hash'
# {'source': words hash, 'state': below, 'attempts': calls for these words, 'calls': calls ever, 'retry_at': seconds}
MEMORIES = 'demand_memories'
OWED, DONE, GIVEN_UP = 'owed', 'done', 'given_up'
# {'apps' | 'tasks' | 'vector': hash of the input it finished}
STEPS = 'demand_enrichment_steps'

# A hard limit on paid memory calls: 8 for the same words, over about 19 hours, and 40 in a conversation's whole life.
MEMORY_RETRY_WAITS = tuple(minutes * 60 for minutes in (5, 15, 45, 120, 240, 360, 360, 5))
MAX_MEMORY_CALLS = len(MEMORY_RETRY_WAITS)
MAX_MEMORY_CALLS_EVER = 40
SOURCE_CHANGED_SECONDS = 120


def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def fingerprint(conversation) -> str:
    # Only effective inputs, not processing/engagement timestamps or this checkpoint.
    row = conversation.model_dump(mode='json')
    fields = ('transcript_segments', 'structured', 'photos', 'source', 'language')
    return _hash({key: row.get(key) for key in fields})


def _words(row: dict) -> str:
    """What the memory extractor reads. It never reads the notes or tasks, nor a translation that lands later."""
    segments = [
        {key: value for key, value in segment.items() if key != 'translations'}
        for segment in row.get('transcript_segments') or []
    ]
    text = (row.get('external_data') or {}).get('text')
    return _hash([segments, row.get('photos'), row.get('source'), row.get('language'), text])


def _notes(row: dict) -> str:
    """The notes that make tasks. Ticking a task off is not a reason to write the tasks again."""
    structured = dict(row.get('structured') or {})
    ticks = {'completed', 'completed_at', 'updated_at'}
    structured['action_items'] = [
        {key: value for key, value in item.items() if key not in ticks} for item in structured.get('action_items') or []
    ]
    return _hash([_words(row), structured])


class _CallLimit(Exception):
    """No paid memory call is left for this conversation."""


class _Settled(Exception):
    """Another worker finished these memories first."""


class _Progress:
    """Which parts of one settled version are finished, so that a repeat runs only what is missing.

    A paid memory call is written down before it is made. A crash, a second worker or an edit can then
    neither hide a call nor bring the next one forward.
    """

    def __init__(self, uid: str, conversation, row: dict, source: ConversationEffectSource):
        self.uid, self.conversation, self.row, self.source = uid, conversation, row, source
        dumped = conversation.model_dump(mode='json')
        # Hashed up front: the steps may change the conversation object.
        self.digest = fingerprint(conversation)
        self.words, notes = _words(dumped), _notes(dumped)
        self.inputs = {'apps': notes, 'tasks': notes, 'vector': self.digest}
        self.finished = row.get(STEPS) or {}
        self.memories = self._same_words(row.get(MEMORIES) or {})
        self.claimed = False
        self.owed_until: float | None = None

    def _same_words(self, stored: dict) -> dict:
        return stored if stored.get('source') == self.words else {}

    @property
    def owes_memories(self) -> bool:
        return self.memories.get('state') == OWED

    def _write(self, change) -> dict:
        return conversations_db.update_demand_enrichment(self.uid, self.source, change)

    def step(self, name: str, run) -> None:
        if name == 'memories':
            self._extract(run)
        elif self.finished.get(name) != self.inputs[name]:
            run()
            done: dict = {f'{STEPS}.{name}': self.inputs[name]}
            if name == 'apps':
                # The app's text replaces the stored one, so this write needs the exact row that was read.
                done['apps_results'] = [result.dict() for result in self.conversation.apps_results]
                done['suggested_summarization_apps'] = self.conversation.suggested_summarization_apps
                try:
                    conversations_db.record_batch_enrichment(self.uid, self.source, self.row['updated_at'], done)
                except FailedPrecondition as error:
                    raise ConversationEffectSourceChanged('conversation changed while its app ran') from error
            else:
                self._write(lambda _stored: done)

    def _claim(self) -> None:
        def claim(stored):
            mine = self._same_words(stored)
            if mine.get('state') in (DONE, GIVEN_UP):
                raise _Settled
            if mine.get('state') == OWED and mine['retry_at'] > time.time():
                raise processing_hold.ProcessingDeferred('memory_unavailable', mine['retry_at'])
            attempts, calls = mine.get('attempts', 0), stored.get('calls', 0)
            if attempts >= MAX_MEMORY_CALLS or calls >= MAX_MEMORY_CALLS_EVER:
                raise _CallLimit
            return {
                MEMORIES: {
                    'source': self.words,
                    'state': OWED,
                    'attempts': attempts + 1,
                    'calls': calls + 1,
                    'retry_at': time.time() + MEMORY_RETRY_WAITS[attempts],
                }
            }

        self.memories = self._write(claim)[MEMORIES]
        self.claimed = True

    def _settle(self, state: str) -> None:
        def settle(stored):
            if not self._same_words(stored) and stored.get('calls', 0) < MAX_MEMORY_CALLS_EVER:
                return {}  # a newer version of the words owns the record now
            return {MEMORIES: {**stored, 'source': self.words, 'state': state, 'retry_at': None}}

        self._write(settle)
        self.owed_until = None
        if state == GIVEN_UP:
            logger.warning('event=demand_enrichment outcome=memories_given_up conversation_id=%s', self.conversation.id)
            record_fallback(
                component='other',
                from_mode='demand_memory_extraction',
                to_mode='given_up',
                reason='provider_5xx',
                outcome='exhausted',
            )

    def _extract(self, run) -> None:
        if self.memories.get('state') in (DONE, GIVEN_UP):
            return
        if self.owes_memories and self.memories['retry_at'] > time.time():
            self.owed_until = self.memories['retry_at']
            return
        try:
            try:
                run(raise_when_extractor_unavailable=True, before_model_call=self._claim)
            except MemoryExtractionError:
                if not self.claimed:
                    self._claim()  # a model that cannot even be reached must not be tried for ever
                if self.memories['attempts'] >= MAX_MEMORY_CALLS or self.memories['calls'] >= MAX_MEMORY_CALLS_EVER:
                    raise _CallLimit
                self.owed_until = self.memories['retry_at']
                return
        except _CallLimit:
            self._settle(GIVEN_UP)
            return
        except _Settled:
            self.owed_until = None
            return
        except processing_hold.ProcessingDeferred as error:  # another worker made this call
            self.owed_until = error.available_at
            return
        if self.owes_memories:
            self._settle(DONE)

    def finish(self, fields: dict | None = None) -> None:
        """Close this version, or leave only its memories owed and ask to come back for them."""
        patch = dict(fields or {})
        if self.owed_until is None:
            patch[CHECKPOINT] = self.digest
        if patch:
            self._write(lambda _stored: patch)
        if self.owed_until is not None:
            raise processing_hold.ProcessingDeferred('memory_unavailable', self.owed_until)


def enrich_settled(
    uid: str, conversation_id: str, language: str, *, eager_revision: int | None = None, source_snapshot=None
) -> None:
    from utils.conversations.process_conversation import apply_settled_enrichment

    kwargs = {'source_snapshot': source_snapshot} if source_snapshot is not None else {}
    row = read_product_conversation(conversations_db.get_conversation, uid, conversation_id, **kwargs)
    if (
        not row
        or row.get('deleted')
        or row.get('discarded')
        or row.get('sync_merged_into')
        or is_silent_redrive(row)
        or historical_tier.is_historical(row)
    ):
        return
    if not python_owns_finalization(row):
        raise processing_hold.ProcessingDeferred(FINALIZATION_OWNER_REFUSAL, time.time() + 120)
    # Active capture and a smart-merge donor never own final enrichment.
    if row.get('status') != 'completed':
        raise RuntimeError('conversation has not settled')
    if (row.get('smart_merge') or {}).get('survivor_id'):
        return
    state = row.get(processing_hold.FIELD) or {}
    if state.get('held'):
        # Intake keeps status completed while the transcript is ahead of notes.
        # Even past the quiet deadline, full processing must settle this revision
        # before tasks/memories may consume it (including while budget-paused).
        raise processing_hold.ProcessingDeferred('sync_hold', time.time() + 120)
    conversation = deserialize_conversation(row)
    source = ConversationEffectSource(
        conversation_id, row.get('sync_content_revision'), row.get('finalization_owner_epoch')
    )
    progress = _Progress(uid, conversation, row, source)
    if eager_revision is not None:
        if row.get('id') != conversation_id or row.get('uid', uid) != uid or not row.get('summary_completed_at'):
            return
        if type(eager_revision) is not int or eager_revision <= 0 or row.get('sync_content_revision') != eager_revision:
            return
        if row.get('go_eager_applied_revision') == eager_revision and not progress.owes_memories:
            return
    elif row.get(CHECKPOINT) == progress.digest:
        return
    try:
        if eager_revision is not None:
            _apply_eager(uid, conversation, row, eager_revision, progress)
            return
        # Durable background work: memory extraction may try Flex first (gateway Standard reserve on fallback).
        with background_flex(getattr(conversation, 'finished_at', None), features=MEMORY_FEATURES, after_deadline=True):
            apply_settled_enrichment(uid, conversation, step=progress.step)
        progress.finish()
    except ConversationEffectFenced as error:
        # The conversation changed or went away while this ran. The next wake reads what is there then.
        raise processing_hold.ProcessingDeferred('source_changed', time.time() + SOURCE_CHANGED_SECONDS) from error


def _apply_eager(uid, conversation, row, revision, progress):
    from utils.conversations.process_conversation import apply_eager_sync_enrichment, apply_settled_enrichment
    from utils.conversations.reprocess_contract import (
        DERIVED_EFFECTS_TRANSCRIPT_FIELD,
        derived_effects_transcript_digest,
    )

    if row.get('go_eager_applied_revision') == revision:  # only the memories are still owed
        apply_settled_enrichment(
            uid, conversation, include_vector=False, effect_source=progress.source, step=progress.step
        )
        progress.finish()
        return
    transcript = derived_effects_transcript_digest(conversation.transcript_segments)
    apply_eager_sync_enrichment(uid, conversation, effect_source=progress.source, step=progress.step)
    progress.finish({DERIVED_EFFECTS_TRANSCRIPT_FIELD: transcript, 'go_eager_applied_revision': revision})
