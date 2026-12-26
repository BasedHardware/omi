"""On-open Standard notes through the existing prompt/pipeline seam.

Section events use the chat line protocol. Only a complete, revision-fenced
result is stored. The notes finish, are stored and give back their lease even
when the reader leaves: a person who comes back finds them.
"""

from database import conversations_v3_leases as leases

from database import conversations_v3_processing as writers

import asyncio
import base64
import json
import logging
from datetime import datetime, timedelta, timezone
from collections.abc import AsyncIterator
from typing import Any
from fastapi import HTTPException

from config.conversations_v3 import live_recap_enabled
from config.llm_spend import background_flex_retry_enabled
from database import conversations, conversations_v3 as store
from database.conversations_v3_fence import ProcessingPersistenceFenced
from database.firestore_transaction_retry import FirestoreContentionExhausted
from models.conversation import Conversation
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.admission import excluded_by_r20261026_02
from utils.conversations import media_disclosure, quality_levers
from utils.conversations.llm_input_dedupe import observe_foreground_completion
from utils.conversations.summary_delivery import present
from utils.conversations.v3 import Conflict, models, planner, policy, recap_telemetry, visibility
from utils.conversations.v3.triggers import enqueue
from utils.observability.fallback import record_fallback
from utils.executors import run_blocking, db_executor, llm_executor, start_background_task
from utils.subscription import should_skip_omi_paid_postprocessing


def fresh(row):
    covers, end = row.get('summary_covers_through'), row.get('finished_at')
    return bool(covers and end and end - covers < timedelta(minutes=5))


def summary_eligible(row):
    if is_pre_pairing_quarantined(row) or policy.awaiting_end_transcript(row):
        return False
    if row.get('processing_tier') == 'historical':
        # Historical rows summarize only through POST .../summary/open (its caps and gates).
        return False
    if row.get('v3_derived') and row.get('terminal_no_derived_effects') and not row.get('transcript_segments'):
        # The silent manual Finish row (v3/silent_finish.py): terminal, no speech, empty-state title. Other terminal
        # rows (budget-waiting, recovery minimum) keep their transcript and their existing eligibility.
        return False
    if row.get('v3_derived') and excluded_by_r20261026_02(row):
        return False  # ruling: R-20261026-02
    return not row.get('v3_derived') or (
        row.get('kind') not in {'media', 'background'}
        and (
            policy.manual_intent(row)
            or planner.word_count(row.get('transcript_segments') or []) >= visibility.MIN_HOME_WORDS
        )
    )


def done(row):
    structured = row.get('structured') or {}
    # Released apps hide the writing section on an empty success, leaving no retry while detail is processing.
    if row.get('status') == 'processing' and not present(structured):
        return _UNAVAILABLE
    if title := conversations.effective_user_title(row.get('user_title')):
        structured = {**structured, 'title': title}
    content = {'structured': structured, 'summary_covers_through': row.get('summary_covers_through')}
    return 'done: ' + base64.b64encode(json.dumps(content, default=str).encode()).decode() + '\n\n'


def write(uid, row, emit, emit_title=None):
    # Preserve the Q12-owned notes pipeline rather than duplicating its prompt.
    from utils.conversations.process_conversation import _get_structured  # pyright: ignore[reportPrivateUsage]
    from utils.generated_compute import generated_compute_scope

    live_recap = recap_telemetry.active()
    preserve_title = row.get('title_locked') or (
        not live_recap and row.get('v3_unlocked') and (row.get('structured') or {}).get('title')
    )
    with (
        generated_compute_scope(uid),
        models.notes_mode(
            uid,
            foreground=True,
            emit=emit,
            emit_title=None if preserve_title or row.get('user_title') else emit_title,
            backfilled=bool(row.get('v3_derived') and row.get('backfilled')),
        ),
        observe_foreground_completion(None if live_recap else row),
    ):
        structured, _discarded = _get_structured(
            uid, row.get('language') or 'en', Conversation(**row), live_recap=live_recap
        )
    if preserve_title:
        structured.title = quality_levers.synthesized_title(
            row, (row.get('structured') or {}).get('title', ''), structured.title, overview=structured.overview
        )
        structured.emoji = (row.get('structured') or {}).get('emoji', '💬')
    # Stream final sections too when the existing notes writer returned a cache
    # or deterministic minimum and produced no token callback.
    return structured.model_dump()


def text_frame(kind: str, text: str) -> str:
    escaped = text.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '__CRLF__')
    return f'{kind}: {escaped}\n\n'


def section_frame(markdown: str) -> str:
    """One streamed section in the chat SSE framing: newlines travel as __CRLF__, which the app decodes."""
    return text_frame('data', markdown)


def paid_notes_refused(uid, row):
    """The custom-STT allowance that process_conversation applies before Omi-paid notes."""
    if row.get('uses_custom_stt') is not True:
        return False
    source = row.get('source')
    return should_skip_omi_paid_postprocessing(
        uid, uses_custom_stt=True, source=getattr(source, 'value', source) if source is not None else None
    )


_LIVE_UNAVAILABLE = 'error: {"detail":"live_recap_unavailable"}\n\n'
_UNAVAILABLE = 'error: {"detail":"Summary unavailable; poll conversation detail"}\n\n'
_NOT_FOUND = 'error: {"detail":"Conversation not found"}\n\n'


def _record(observation: recap_telemetry.RecapObservation | None, outcome: str) -> None:
    if observation is not None:
        observation.record(outcome)


async def prepare(
    uid, row, *, live=False, promote_llm=False, observation: recap_telemetry.RecapObservation | None = None
):
    def check_cohort():
        if live and not live_recap_enabled(uid):
            _record(observation, 'cohort_revoked')
            raise HTTPException(404, 'live_recap_unavailable')

    check_cohort()
    is_fresh = (
        bool(await run_blocking(db_executor, writers.read_live_summary, uid, row, exact=True)) if live else fresh(row)
    )
    check_cohort()
    if is_fresh or not summary_eligible(row):
        return None
    if await run_blocking(db_executor, paid_notes_refused, uid, row):
        _record(observation, 'paid_notes_refused')
        # No foreground model work: the stream serves the stored row, as processing would.
        return None
    check_cohort()
    try:
        if promote_llm and background_flex_retry_enabled() and not live:
            token = await run_blocking(db_executor, writers.acquire_open_summary, uid, row['id'])
        else:
            token = await run_blocking(db_executor, leases.acquire, uid, 'summary-' + row['id'])
    except Conflict as error:
        if str(error) != 'account_deletion':
            raise
        _record(observation, 'admission_refused')
        raise HTTPException(403, 'account_deletion_in_progress') from error
    if token is None:
        _record(observation, 'lease_conflict')
        raise HTTPException(409, 'summary_in_progress')
    if live and not live_recap_enabled(uid):
        await run_blocking(db_executor, leases.release, uid, 'summary-' + row['id'], token)
        _record(observation, 'cohort_revoked')
        raise HTTPException(404, 'live_recap_unavailable')
    return token


async def _owner_card(uid, row):
    """What the owner may see of the card, as in every other reader, and whether nothing is left out of it."""
    card = await run_blocking(db_executor, media_disclosure.read_card, uid, row['id'], row, owner=True, current=True)
    return card.view, media_disclosure.keeps_notes(card, row)


async def _stored(uid, row, recap=None):
    """The answer from what is stored: the row's own notes, or the ``recap`` of a live recording."""
    try:
        view, whole = await _owner_card(uid, row)
    except media_disclosure.CardUnreadable:
        return _UNAVAILABLE
    if recap is not None:
        if view is None:
            return _NOT_FOUND
        return done(recap if whole else {})
    return done(view) if view is not None else _NOT_FOUND


def stream(uid: str, row: dict[str, Any], **options: Any) -> AsyncIterator[str]:
    """The frames of ``_frames``, which owns the lease and runs in a task of its own.

    A closed phone cancels the response at any await, before the first frame or inside a
    ``finally``. Tied to it, the lease stayed for its full life and the paid notes were dropped.
    Call this inside the running loop.
    """
    # Only progress and errors are ready to send. Read protected content on the consumer's turn:
    # the owner can change the card while this task is ahead of a slow reader.
    frames: asyncio.Queue[str | AsyncIterator[str] | None] = asyncio.Queue()

    async def produce():
        try:
            async for frame in _frames(uid, row, **options):
                frames.put_nowait(frame)
        finally:
            frames.put_nowait(None)

    work = start_background_task(produce(), name='v3-summary-stream')

    async def read():
        while (frame := await frames.get()) is not None:
            if isinstance(frame, str):
                yield frame
            else:
                async for payload in frame:
                    yield payload
        await work

    return read()


async def _frames(
    uid: str,
    row: dict[str, Any],
    *,
    token=None,
    live=False,
    allow_generation=True,
    observation: recap_telemetry.RecapObservation | None = None,
):
    async def cohort_revoked():
        if not live or live_recap_enabled(uid):
            return False
        if token:
            await run_blocking(db_executor, leases.release, uid, 'summary-' + row['id'], token)
        _record(observation, 'cohort_revoked')
        return True

    async def stored(recap=None):
        answer = await _stored(uid, row, (recap or {}) if live else None)
        if live and not live_recap_enabled(uid):
            _record(observation, 'cohort_revoked')
            yield _LIVE_UNAVAILABLE
            return
        if answer in (_UNAVAILABLE, _NOT_FOUND):
            _record(observation, 'stream_failed')
        else:
            _record(observation, 'cache_hit' if recap and answer == done(recap) else 'no_eligible_input')
        yield answer

    if await cohort_revoked():
        yield _LIVE_UNAVAILABLE
        return
    cached = await run_blocking(db_executor, writers.read_live_summary, uid, row, exact=True) if live else None
    if await cohort_revoked():
        yield _LIVE_UNAVAILABLE
        return
    is_fresh = bool(cached) if live else fresh(row)
    if live and token is None and not is_fresh and summary_eligible(row):
        yield _LIVE_UNAVAILABLE
        return
    if is_fresh or not summary_eligible(row):
        if token:
            await run_blocking(db_executor, leases.release, uid, 'summary-' + row['id'], token)
            token = None
        yield stored(cached)
        return
    if not allow_generation:
        # Ordinary reads may stream the stored projection, but cannot acquire
        # a writer or start paid work. An explicit detail open opts in above.
        yield stored(cached)
        return
    token = token or await prepare(uid, row)
    if token is None:
        # prepare() returns no lease only when the custom-STT allowance refuses Omi-paid notes:
        # serve the stored row and spend no model work.
        yield stored()
        return
    cid = row['id']
    fallback_open = not live and bool(row.get('v3_unlocked'))
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue(maxsize=128)
    sent = set()

    writing = held = False
    user_title = row.get('user_title')

    def deliver(kind, text):
        nonlocal writing
        if not writing:
            writing = True
            queue.put_nowait((None, 'stage: writing\n\n'))
        if (kind != 'data' or text not in sent) and not queue.full():
            if kind == 'data':
                sent.add(text)
            queue.put_nowait((text, text_frame(kind, text)))

    def emit(text):
        if not live and row.get(policy.NATIVE_MANUAL_BINDING) is None:
            loop.call_soon_threadsafe(deliver, 'data', text)

    def emit_title(text):
        if row.get(policy.NATIVE_MANUAL_BINDING) is None:
            loop.call_soon_threadsafe(deliver, 'title', text)

    async def may_send():
        """A piece can be deleted while the model writes. From then on its text waits for the save."""
        nonlocal held, user_title
        if not held:
            try:
                view, whole = await _owner_card(uid, row)
                held = not whole
                if view is not None:
                    user_title = view.get('user_title')
            except media_disclosure.CardUnreadable:
                held = True
        return not held

    async def send(text, frame):
        if text is None or await may_send():
            if not (frame.startswith('title: ') and user_title):
                yield frame
        else:
            sent.discard(text)

    async def finish(structured):
        nonlocal held
        held = False  # The save rechecked any text held back during a transient read failure.
        for section in structured.get('sections') or []:
            text = (
                '## '
                + str(section.get('heading') or section.get('title') or '')
                + '\n\n'
                + str(section.get('body_markdown') or '')
            )
            if text not in sent:
                if not await may_send():
                    yield _UNAVAILABLE
                    return
                sent.add(text)
                yield section_frame(text)
        if not await may_send():
            yield _UNAVAILABLE
            return
        yield done(
            {
                **row,
                'user_title': user_title,
                'structured': structured,
                'summary_covers_through': row.get('finished_at'),
            }
        )

    def write_now():
        # The last look before the model: the client may take a while to read the frames before this.
        media_disclosure.refuse_reduced_card(uid, row)
        if not live:
            return write(uid, row, emit, emit_title)
        if not live_recap_enabled(uid):
            return None
        with recap_telemetry.scoped(uid, observation):
            return write(uid, row, emit)

    worker = None
    try:
        snapshot = await run_blocking(
            db_executor, lambda: store.user_conversations(store.get_firestore_client(), uid).document(cid).get()
        )
        if not snapshot.exists or (snapshot.to_dict() or {}).get('deleted'):
            yield _NOT_FOUND
            return
        decoded = await run_blocking(db_executor, store.decode_row, uid, snapshot)
        if decoded is None:
            yield _NOT_FOUND
            return
        if not live and policy.live_summary_target(decoded) and not decoded.get('v3_unlocked'):
            yield 'error: {"detail":"Conversation not available"}\n\n'
            return
        if live:
            if not live_recap_enabled(uid):
                _record(observation, 'cohort_revoked')
                yield _LIVE_UNAVAILABLE
                return
            if not policy.live_summary_target(decoded) or decoded.get('id') != cid:
                _record(observation, 'stale_target')
                yield 'error: {"detail":"Conversation not available"}\n\n'
                return
            cached = await run_blocking(db_executor, writers.read_live_summary, uid, decoded, exact=True)
        if (live and cached) or (not live and fresh(decoded)) or not summary_eligible(decoded):
            await run_blocking(db_executor, leases.release, uid, 'summary-' + cid, token)
            token = None
            row = decoded
            yield stored(cached)
            return
        view, whole = await _owner_card(uid, decoded)
        if view is None:
            yield _NOT_FOUND
            return
        if not whole:
            row = decoded
            yield stored()
            return
        if live:
            if not live_recap_enabled(uid):
                _record(observation, 'cohort_revoked')
                yield _LIVE_UNAVAILABLE
                return
            if decoded.get('uses_custom_stt') != row.get('uses_custom_stt') and await run_blocking(
                db_executor, paid_notes_refused, uid, decoded
            ):
                _record(observation, 'paid_notes_refused')
                yield _LIVE_UNAVAILABLE
                return
        row = decoded
        if row.get('recording') or row.get('is_locked'):
            yield 'error: {"detail":"Conversation not available"}\n\n'
            return
        if row.get(policy.NATIVE_MANUAL_BINDING) is not None and not await run_blocking(
            db_executor, writers.admit_native_summary, uid, cid, token, snapshot.update_time
        ):
            yield 'error: {"detail":"Summary unavailable; poll conversation detail"}\n\n'
            return
        # run_blocking is awaited by a tracked task and never holds a DB worker
        # while waiting on a model. Request cancellation cannot authorize a write.
        if not live:
            yield 'stage: reading\n\n'
        worker = start_background_task(run_blocking(llm_executor, write_now), name='v3-summary-open')
        from utils.conversations.v3.service import renew_until_done

        keeper = start_background_task(renew_until_done(uid, 'summary-' + cid, token, worker), name='v3-summary-lease')
        while not worker.done() or not queue.empty():
            try:
                text, frame = await asyncio.wait_for(queue.get(), timeout=1)
            except asyncio.TimeoutError:
                if not worker.done():
                    yield ': heartbeat\n\n'
                continue
            yield send(text, frame)
        structured = await worker
        await keeper
        if structured is None or (live and not live_recap_enabled(uid)):
            _record(observation, 'cohort_revoked')
            yield _LIVE_UNAVAILABLE
            return
        if not live:
            yield 'stage: finalizing\n\n'
            await asyncio.sleep(0)  # Let a waiting reader take the last streamed section before the save.
        armed = await run_blocking(
            db_executor,
            writers.store_summary,
            uid,
            row['id'],
            token,
            snapshot.update_time,
            structured,
            row.get('finished_at'),
            original_snapshot=snapshot,
            verify=lambda client, tx: media_disclosure.refuse_reduced_card(uid, row, client=client, transaction=tx),
            **({'live_input': row} if live else {}),
        )
        if live and not live_recap_enabled(uid):
            _record(observation, 'cohort_revoked')
            yield _LIVE_UNAVAILABLE
            return
        _record(observation, 'notes_committed')
        if armed or fallback_open:
            await _wake_created(uid)
        yield finish(structured)
    except asyncio.CancelledError:
        _record(observation, 'cancelled')
        if worker and not worker.done():
            # Only a stopping server cancels this task. The blocking model thread
            # cannot be cancelled: retain its lease until it exits.
            await asyncio.shield(worker)
        raise
    except (
        models.BackfillNotesDeletionBlocked,
        models.BackfillNotesAdmissionTimeout,
        # Not a failed summary: the builder settles a card whose pieces changed or are still being written.
        media_disclosure.CardUnreadable,
        ProcessingPersistenceFenced,
        FirestoreContentionExhausted,
    ):
        _record(observation, 'stream_failed')
        yield _UNAVAILABLE
    except Exception:
        _record(observation, 'stream_failed')
        if not live and row.get('v3_derived') and not policy.needs_open_reconcile(row):
            try:
                await run_blocking(
                    db_executor,
                    writers.fail_processing,
                    uid,
                    cid,
                    token,
                    row.get('sync_content_revision'),
                    content_hash=await run_blocking(db_executor, writers.processing_hash, row),
                )
            except store.Conflict:
                pass  # A newer owner/content revision keeps its own presentation.
        yield _UNAVAILABLE
    finally:
        if token is not None:
            await run_blocking(db_executor, leases.release, uid, 'summary-' + cid, token)


async def _wake_created(uid):
    """The builder drain delivers the created fanout; a lost wake waits for the owner's next reconcile."""
    try:
        await run_blocking(
            db_executor, enqueue, uid, source='processing_retry', at=datetime.now(timezone.utc) + timedelta(minutes=1)
        )
    except Exception as error:
        logging.getLogger(__name__).warning(
            'event=v3_created_wake outcome=deferred exception_type=%s', type(error).__name__
        )
        record_fallback(
            component='other', from_mode='dispatch', to_mode='none', reason='enqueue_failed', outcome='degraded'
        )
