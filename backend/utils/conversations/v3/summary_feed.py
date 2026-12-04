"""The summary a builder task is writing, shown while it is written (reliability experiment ``summary_as_written``).

Baseline: the summary of a conversation its user ended is written by the builder task, with a model call
that returns its answer whole. A client that opens the conversation meanwhile asks
``GET /v1/conversations/{id}/summary/stream``, is refused (409, another writer holds the summary) and
polls the conversation until the text is stored.

With the experiment on, the builder's model call streams, and each finished section goes to a short-lived
Redis list for that conversation (the feed) with a wake on a channel. The stream route follows the feed
instead of answering 409: it sends the sections in the framing the foreground stream already uses, then
the ordinary ``done`` frame once the summary is stored. Nothing about what is stored, or when, changes:
only a complete, fenced result is stored, exactly as before, and text shown from a pass that then fails
is replaced by whatever the next pass stores.

The list is the record and the channel only a wake: a follower that starts late reads the sections
already written, and one that misses a wake re-reads within a second. A follower also re-reads the row
every few seconds, so a lost feed costs that interval and nothing else. Everything here is best effort:
a Redis fault leaves the pass and the stored summary untouched.

Feed entries, in order: ``g:<pass>`` when a pass begins, ``s:<markdown>`` per section, then ``e:stored``
or ``e:failed``.
"""

import asyncio
import logging
import time
from contextlib import contextmanager

from google.api_core.exceptions import GoogleAPICallError, RetryError
from fastapi import HTTPException

from config import reliability_experiments
from database import redis_db
from utils.conversations.v3 import metrics, policy
from utils.sync import stage as sync_stage

logger = logging.getLogger(__name__)

EXPERIMENT = reliability_experiments.SUMMARY_AS_WRITTEN_FLAG_KEY
FEED_SECONDS = 600
FEED_MAX_ENTRIES = 400
FOLLOW_SECONDS = 150
RECHECK_SECONDS = 5
BEAT_SECONDS = 1
SETTLED_STATES = frozenset({'done', 'failed'})


def enabled(uid: str | None) -> bool:
    return reliability_experiments.enabled(EXPERIMENT, uid)


def key(uid: str, cid: str) -> str:
    return sync_stage.redis_key(f'v3_summary_feed:{uid}:{cid}')


def channel(uid: str, cid: str) -> str:
    return key(uid, cid) + ':wake'


class Feed:
    """One builder pass's side of the feed. Every method swallows its own faults."""

    def __init__(self, uid: str, cid: str, token: str, *, sections_wanted: bool = True):
        self.uid, self.cid, self.token = uid, cid, token
        # False for a row whose summary must not be shown before it is stored (a native manual binding:
        # the foreground stream withholds its sections too); the model call then returns whole, as before.
        self.sections_wanted = sections_wanted
        self.stored_sent = False
        self.sections = 0
        # After one Redis fault the pass writes no more: a slow or absent Redis costs it one timeout, not one
        # per section.
        self.silenced = False

    def _push(self, entry: str) -> None:
        if self.silenced:
            return
        try:
            name = key(self.uid, self.cid)
            pipe = redis_db.r.pipeline()
            pipe.rpush(name, entry)
            pipe.expire(name, FEED_SECONDS)
            pipe.publish(channel(self.uid, self.cid), entry[:1])
            pipe.execute()
        except Exception as error:
            self.silenced = True
            logger.warning('event=v3_summary_feed outcome=error exception_type=%s', type(error).__name__)

    def begin(self) -> 'Feed':
        try:
            # A conversation rewritten many times inside the feed's lifetime starts a fresh list.
            if int(redis_db.r.llen(key(self.uid, self.cid)) or 0) > FEED_MAX_ENTRIES:
                redis_db.r.delete(key(self.uid, self.cid))
        except Exception as error:
            self.silenced = True
            logger.warning('event=v3_summary_feed outcome=error exception_type=%s', type(error).__name__)
        self._push('g:' + str(self.token))
        return self

    def emit(self, text: str) -> None:
        """The notes model finished one section (called on the model call's thread)."""
        if self.stored_sent or not text:
            return
        self.sections += 1
        self._push('s:' + text)

    def stored(self) -> None:
        """The summary is stored: followers read the row and finish."""
        if not self.stored_sent:
            self.stored_sent = True
            self._push('e:stored')
            metrics.safe_metric(lambda: metrics.SUMMARY_FEED_PASSES.labels('stored').inc())
            metrics.safe_metric(lambda: metrics.SUMMARY_FEED_SECTIONS.inc(self.sections))

    def close(self) -> None:
        """The pass ended. One that stored nothing tells followers this text will not be stored."""
        if not self.stored_sent:
            self.stored_sent = True
            self._push('e:failed')
            metrics.safe_metric(lambda: metrics.SUMMARY_FEED_PASSES.labels('failed').inc())


@contextmanager
def open(uid: str, row, token: str):
    """The feed of the pass that is about to write ``row``'s summary; yields None when it has none.

    Only the summary of a conversation its user ended is streamed: somebody asked for it and is likely
    watching. Every other summary keeps the model call that returns whole, as does every account the
    experiment is off for. The pass's begin is written before the pass claims the row, so a follower
    that sees the row as writing never reads an earlier pass's end as this one's.
    """
    feed = None
    wanted = (
        row and policy.manual_intent(row) and not (row.get('backfilled') or row.get('deleted') or row.get('is_locked'))
    )
    if wanted and enabled(uid):
        feed = Feed(uid, row['id'], token, sections_wanted=row.get(policy.NATIVE_MANUAL_BINDING) is None).begin()
    try:
        yield feed
    finally:
        if feed is not None:
            feed.close()


def text_stored(row) -> bool:
    """Whether the row carries the summary of its current content while the pass that wrote it still runs.

    The claim of a pass sets ``status`` to processing and only the stored write of the summary sets it back,
    so an owed row that reads completed with a summary present was written by the pass in flight.
    """
    return bool(
        row.get('v3_derived')
        and row.get('v3_process_pending') is True
        and getattr(row.get('status'), 'value', row.get('status')) == 'completed'
        and row.get('summary_output_present')
    )


def finished(row) -> bool:
    """Whether a follower has nothing more to wait for: the text is stored, or the row owes no summary."""
    return text_stored(row) or not row.get('v3_process_pending') or row.get('tile_state') in SETTLED_STATES


async def following(uid: str, row, read, frames, *, current_generation=None):
    """What the stream route answers, in place of 409, while another writer holds ``row``'s summary.

    Returns an async generator of stream frames, or None when there is nothing to follow (the caller
    then answers 409 as before): the conversation has no feed and its summary is not stored either.
    ``read`` is an awaitable returning the row as it stands; ``frames`` gives the route's own framing
    (``section`` and ``done``), so this module does not import the stream module that uses it.
    """
    if not row.get('v3_derived'):
        return None
    try:
        redis = await redis_db.get_async_redis_client()
        entries = await redis.lrange(key(uid, row['id']), 0, -1)
    except Exception as error:
        logger.warning('event=v3_summary_follow outcome=no_feed exception_type=%s', type(error).__name__)
        redis, entries = None, []

    async def current():
        # A row that can no longer be read (deleted, locked) ends the stream as an unavailable summary.
        try:
            return await read()
        except HTTPException as error:
            if error.status_code not in {402, 404}:
                raise
            return None

    if entries and current_generation is not None:
        generation = next((entry[2:] for entry in reversed(entries) if entry.startswith('g:')), None)
        try:
            valid = generation is not None and await current_generation(generation)
        except (GoogleAPICallError, RetryError) as error:
            logger.warning('event=v3_summary_follow outcome=lease_read_error exception_type=%s', type(error).__name__)
            metrics.safe_metric(lambda: metrics.SUMMARY_FOLLOWS.labels('lease_read_error').inc())
            return None
        if not valid:
            metrics.safe_metric(lambda: metrics.SUMMARY_FOLLOWS.labels('stale_feed').inc())
            return None

    if not entries:
        if not text_stored(row):
            outcome = 'redis_error_at_open' if redis is None else 'nothing_to_follow'
            metrics.safe_metric(lambda: metrics.SUMMARY_FOLLOWS.labels(outcome).inc())
            return None

        async def stored_now():
            metrics.safe_metric(lambda: metrics.SUMMARY_FOLLOWS.labels('stored_at_open').inc())
            yield frames.done(row)

        return stored_now()
    return _follow(uid, row['id'], redis, current, frames)


async def _follow(uid, cid, redis, read, frames, *, seconds=FOLLOW_SECONDS, recheck=RECHECK_SECONDS):
    began = time.monotonic()
    deadline = began + seconds
    subscription = sub = None
    try:
        subscription = redis.pubsub()
        sub = await subscription.__aenter__()
        await sub.subscribe(channel(uid, cid))
    except Exception as error:
        logger.warning('event=v3_summary_follow outcome=no_wake exception_type=%s', type(error).__name__)
        sub = None

    async def woke(timeout) -> bool:
        if sub is None:
            await asyncio.sleep(timeout)
            return False
        try:
            return bool(await sub.get_message(ignore_subscribe_messages=True, timeout=timeout))
        except Exception:
            await asyncio.sleep(timeout)
            return False

    outcome = 'cancelled'
    sections = 0
    try:
        cursor = 0
        current = None  # the pass whose sections are being sent
        superseded = False
        checked = time.monotonic()
        first = True
        while True:
            try:
                entries = await redis.lrange(key(uid, cid), cursor, -1)
            except Exception:
                entries = []
            if first:
                # A late follower starts at the newest pass: older passes' text was replaced or never stored.
                first = False
                start = max((i for i, entry in enumerate(entries) if entry.startswith('g:')), default=0)
                cursor, entries = start, entries[start:]
            cursor += len(entries)
            for entry in entries:
                kind, body = entry[:1], entry[2:]
                if kind == 'g':
                    # A second pass while following (the first failed and is run again): its text would land
                    # after the first pass's sections, so only its end is awaited.
                    superseded = current is not None and body != current
                    current = current or body
                elif kind == 's':
                    if not superseded:
                        sections += 1
                        yield frames.section(body)
                elif entry == 'e:stored':
                    outcome = 'stored'
                    row = await read()
                    yield frames.done(row) if row is not None else frames.unavailable()
                    return
                elif entry == 'e:failed':
                    # The pass stored nothing. A row that owes nothing more ends the wait; one still owed is
                    # written by a later pass, whose end is awaited without its text.
                    superseded = True
                    row = await read()
                    if row is None or finished(row):
                        outcome = 'ended_unstored'
                        yield frames.done(row) if row is not None else frames.unavailable()
                        return
            if entries:
                checked = time.monotonic()
            elif time.monotonic() - checked >= recheck:
                # The row is the authority: a feed that lost its end still finishes here.
                checked = time.monotonic()
                row = await read()
                if row is None or finished(row):
                    outcome = 'stored_by_recheck'
                    yield frames.done(row) if row is not None else frames.unavailable()
                    return
            if time.monotonic() >= deadline:
                # Still being written: the client goes back to polling, as after a 409.
                outcome = 'timeout'
                yield frames.in_progress()
                return
            if not await woke(BEAT_SECONDS):
                yield ': heartbeat\n\n'
    except Exception:
        outcome = 'stream_error'
        raise
    finally:
        metrics.safe_metric(lambda: metrics.SUMMARY_FOLLOWS.labels(outcome).inc())
        metrics.safe_metric(lambda: metrics.SUMMARY_FOLLOW_SECTIONS.observe(sections))
        if subscription is not None:
            try:
                await subscription.__aexit__(None, None, None)
            except Exception:
                pass
