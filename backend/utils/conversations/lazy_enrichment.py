"""Invisible work on the current settled row; never regenerates visible notes."""

from utils.conversations.layer import read_product as read_product_conversation
import hashlib
import json
import time
from contextlib import suppress
from functools import partial

from config import historical_tier
from utils.llm.background_flex import MEMORY_FEATURES, background_flex
from utils.sync import processing_hold

from database import conversations as conversations_db
from database.conversation_effect_fence import ConversationEffectFenced, ConversationEffectSource
from database.conversation_markers import deleted_ids
from models.memory_contracts import MemoryExtractionError
from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL, python_owns_finalization
from utils.conversations.factory import deserialize_conversation
from utils.conversations.silent_redrive import is_silent_redrive
from utils.observability.fallback import record_fallback

CHECKPOINT = 'demand_enrichment_applied_hash'


# One record per kind of paid call: {'source': hash of the input last tried, 'tried': {input hash: calls}, 'retry_at',
# 'done' | 'given_up': the input that ended so}. Memories also keep 'finished': {'tasks' | 'vector' | 'goals': input
# hash}, so that a retry skips them. A mark names its input, so a late write can never close a newer version.
MEMORIES, APP = 'demand_memories', 'demand_app'

# The most calls of each kind: 8 for the same input, over about 19 hours, and 40 in a conversation's whole life.
RETRY_WAITS = tuple(minutes * 60 for minutes in (5, 15, 45, 120, 240, 360, 360, 5))
MAX_CALLS_EVER = 40
SOURCE_CHANGED_SECONDS = 120


def fingerprint(conversation) -> str:
    # Only effective inputs, not processing/engagement timestamps or this checkpoint.
    row = conversation.model_dump(mode='json')
    fields = ('transcript_segments', 'structured', 'photos', 'source', 'language')
    return hashlib.sha256(json.dumps({key: row.get(key) for key in fields}, sort_keys=True).encode()).hexdigest()


def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _words(row: dict) -> str:
    """What the memory extractor reads: not the notes or tasks, nor a translation that lands later."""
    segments = [
        {key: value for key, value in segment.items() if key != 'translations'}
        for segment in row.get('transcript_segments') or []
    ]
    text = (row.get('external_data') or {}).get('text')
    return _hash([segments, row.get('photos'), row.get('source'), row.get('language'), text])


class _CallLimit(Exception):
    """No paid call of this kind is left for this input."""


class _Progress:
    """What one settled version still needs. A paid call is counted on the exact row that was read, before it is made."""

    def __init__(self, uid: str, conversation_id: str, conversation, row: dict):
        self.uid, self.id, self.conversation, self.row = uid, conversation_id, conversation, row
        dumped = conversation.model_dump(mode='json')
        # Hashed up front: the steps may change the conversation object.
        self.digest, self.words = fingerprint(conversation), _words(dumped)
        self.notes = _hash([self.words, dumped.get('structured')])
        self.version = row.get('updated_at')
        self.marks: dict = {}
        self.owed_until: float | None = None
        self.refused: Exception | None = None

    def _record(self, field: str) -> dict:
        return self.row.get(field) or {}

    @property
    def owes_memories(self) -> bool:
        record = self._record(MEMORIES)
        return record.get('source') == self.words and self.words not in (record.get('done'), record.get('given_up'))

    def _update(self, patch: dict) -> None:
        self.version = conversations_db.update_unchanged_conversation(self.uid, self.id, self.version, patch)

    def _claim(self, field: str, source: str) -> None:
        stored = self._record(field)
        same, tried = stored.get('source') == source, stored.get('tried') or {}
        if same and stored.get('done') != source and stored['retry_at'] > time.time():
            raise processing_hold.ProcessingDeferred('paid_call_unanswered', stored['retry_at'])
        calls = tried.get(source, 0)
        if calls >= len(RETRY_WAITS) or sum(tried.values()) >= MAX_CALLS_EVER:
            why = 'provider_5xx'
            record_fallback(component='other', from_mode=field, to_mode='given_up', reason=why, outcome='exhausted')
            raise _CallLimit
        record = {'source': source, 'tried': {**tried, source: calls + 1}, 'retry_at': time.time() + RETRY_WAITS[calls]}
        if same and 'finished' in stored:
            record['finished'] = stored['finished']
        self._update({field: record})
        self.row[field] = record

    def step(self, name: str, run) -> None:
        if name == 'memories':
            self._extract(run)
        elif name == 'app':
            self._run_app(run)
        else:
            source = self.digest if name == 'vector' else self.notes
            finished = self.marks.setdefault('finished', dict(self._record(MEMORIES).get('finished') or {}))
            if finished.get(name) != source:
                run()
                finished[name] = source

    def _run_app(self, run) -> None:
        if self._record(APP).get('done') == self.notes:
            return

        def claim():
            try:
                self._claim(APP, self.notes)
            except Exception as error:
                self.refused = error  # the app runner reports a failure without raising it
                raise

        run(resumable_effect_authorizer=claim)
        if isinstance(self.refused, _CallLimit):
            return
        if self.refused is not None:
            raise self.refused
        results = {
            'apps_results': [result.dict() for result in self.conversation.apps_results],
            'suggested_summarization_apps': self.conversation.suggested_summarization_apps,
        }
        called = self._record(APP).get('source') == self.notes
        if called:
            results[f'{APP}.done'] = self.notes
        if called or any((self.row.get(key) or []) != value for key, value in results.items()):
            self._update(results)

    def _extract(self, run) -> None:
        record = self._record(MEMORIES)
        if self.words in (record.get('done'), record.get('given_up')):
            return
        if self.owes_memories and record['retry_at'] > time.time():
            self.owed_until = record['retry_at']
            return
        claim = partial(self._claim, MEMORIES, self.words)
        try:
            try:
                run(raise_when_extractor_unavailable=True, before_model_call=claim)
            except MemoryExtractionError:
                if self._record(MEMORIES) == record:
                    claim()  # a model that cannot even be reached must not be tried for ever
                self.owed_until = self._record(MEMORIES)['retry_at']
                return
        except _CallLimit:
            self.marks['given_up'] = self.words
            return
        if self.owes_memories:
            self.marks['done'] = self.words

    def _marks(self) -> dict:
        return {f'{MEMORIES}.{name}': value for name, value in self.marks.items()}

    def keep(self, source: ConversationEffectSource) -> None:
        """After a failure, remember the parts that did finish."""
        if any(self.marks.values()):
            with suppress(ConversationEffectFenced):
                conversations_db.record_batch_enrichment(self.uid, source, None, self._marks())

    def close(self, source: ConversationEffectSource, eager: dict | None) -> None:
        """Finish this version, or leave its memories owed and come back for them.

        While they are owed no finished mark is written, so that a worker on the previous release does them too.
        """
        if self.owed_until is not None:
            self.keep(source)
            raise processing_hold.ProcessingDeferred('paid_call_unanswered', self.owed_until)
        if 'finished' not in self._record(MEMORIES):
            self.marks.pop('finished', None)  # nothing was ever retried: the checkpoint is enough
        if eager is not None:
            patch = {**eager, CHECKPOINT: self.digest, **self._marks()}
            conversations_db.record_batch_enrichment(self.uid, source, None, patch)
        else:
            # Every value names the input it closes, so this needs no version check and costs no read.
            conversations_db.record_demand_enrichment_checkpoint(self.uid, self.id, self.digest, **self._marks())


def enrich_settled(
    uid: str, conversation_id: str, language: str, *, eager_revision: int | None = None, source_snapshot=None
) -> None:
    from utils.conversations import generation_disclosure
    from utils.conversations.process_conversation import apply_settled_enrichment

    kwargs = {'source_snapshot': source_snapshot} if source_snapshot is not None else {}
    row = read_product_conversation(conversations_db.get_conversation, uid, conversation_id, **kwargs)
    if (
        not row
        or row.get('deleted')
        or row.get('discarded')
        or is_silent_redrive(row)
        or historical_tier.is_historical(row)
        or deleted_ids(uid, [conversation_id])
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
    if not generation_disclosure.conversation_allowed(uid, conversation):
        return
    progress = _Progress(uid, conversation_id, conversation, row)
    if eager_revision is not None:
        if row.get('id') != conversation_id or row.get('uid', uid) != uid or not row.get('summary_completed_at'):
            return
        if type(eager_revision) is not int or eager_revision <= 0 or row.get('sync_content_revision') != eager_revision:
            return
        if row.get('go_eager_applied_revision') == eager_revision and not progress.owes_memories:
            return
    elif row.get(CHECKPOINT) == progress.digest and not progress.owes_memories:
        return
    source = ConversationEffectSource(
        conversation_id, row.get('sync_content_revision'), row.get('finalization_owner_epoch')
    )
    try:
        if eager_revision is not None:
            _apply_eager(uid, conversation, source, progress)
            return
        # Durable background work: memory extraction may try Flex first (gateway Standard reserve on fallback).
        with background_flex(getattr(conversation, 'finished_at', None), features=MEMORY_FEATURES, after_deadline=True):
            apply_settled_enrichment(uid, conversation, step=progress.step)
        progress.close(source, None)
    except ConversationEffectFenced as error:
        # The conversation changed or went away while this ran. The next wake reads what is there then.
        raise processing_hold.ProcessingDeferred('source_changed', time.time() + SOURCE_CHANGED_SECONDS) from error
    except Exception as error:
        if not isinstance(error, processing_hold.ProcessingDeferred):
            progress.keep(source)
        raise


def _apply_eager(uid, conversation, source, progress):
    from utils.conversations.process_conversation import apply_eager_sync_enrichment
    from utils.conversations.reprocess_contract import (
        DERIVED_EFFECTS_TRANSCRIPT_FIELD,
        derived_effects_transcript_digest,
    )

    transcript = derived_effects_transcript_digest(conversation.transcript_segments)
    apply_eager_sync_enrichment(uid, conversation, effect_source=source, step=progress.step)
    progress.close(source, {DERIVED_EFFECTS_TRANSCRIPT_FIELD: transcript, 'go_eager_applied_revision': source.revision})
