"""One bounded process owner for optional playback discovery, never audio PCM."""

import asyncio
import logging
import os
from collections import OrderedDict
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from google.api_core.exceptions import InvalidArgument
from prometheus_client import Counter

if TYPE_CHECKING:
    from utils.pusher_audio_projection import PusherAudioProjection

from config.pusher_record import close_refresh_retry_enabled
from utils.observability.queue_flow import record_queue_rows
from utils.executors import playback_metadata_executor, playback_debt_executor, run_blocking, start_background_task
from database import record_projection_rebuild
from utils.pusher_receive_metrics import observe_work
from utils.observability.fallback import record_fallback
from utils.ws_drain import PUSHER_DRAIN

logger = logging.getLogger(__name__)
MAX_CONVERSATIONS = 128
MAX_PATHS = 2048
WORKERS = 2
# A failed closing refresh is the last one its recording gets, so it runs again after each delay.
CLOSE_RETRY_SECONDS = (15.0, 60.0, 180.0)
CLOSE_RETRIES = Counter(
    'omi_pusher_close_refresh_retries_total',
    'Closing playback refresh retry outcomes and closing updates finished or dropped during drain.',
    ['outcome'],
)
for _outcome in (
    'scheduled',
    'recovered',
    'exhausted',
    'skipped',
    'drain_finished',
    'drain_dropped',
    'drain_permanent',
):
    CLOSE_RETRIES.labels(_outcome).inc(0)


@dataclass
class Refresh:
    uid: str
    cid: str
    paths: tuple[str, ...]
    closing: bool
    callback: Callable[[str, bool | None], None] | None
    observed_update_time: Any = None
    attempt: int = 0
    settled: bool = False


class PlaybackCoordinator:
    def __init__(self):
        self.pending: OrderedDict[tuple[str, str], Refresh] = OrderedDict()
        self.active: dict[tuple[str, str], Refresh] = {}
        self.tasks: set[asyncio.Task] = set()
        # Timers only: no task, socket or shutdown ever waits for one.
        self.retries: dict[tuple[str, str], tuple[Refresh, asyncio.TimerHandle]] = {}
        self.cache: OrderedDict[tuple[str, str], PusherAudioProjection] = OrderedDict()
        self.loop = asyncio.get_running_loop()
        self.draining = False
        self.finisher: asyncio.Task | None = None
        self.finished_in_drain = 0
        self.dropped_in_drain = 0
        self.permanent_in_drain = 0

    def _drop(self, count=1, *, permanent=False):
        if not self.draining:
            return
        if permanent:
            self.permanent_in_drain += count
            CLOSE_RETRIES.labels('drain_permanent').inc(count)
        else:
            self.dropped_in_drain += count
            CLOSE_RETRIES.labels('drain_dropped').inc(count)

    def begin_drain(self):
        # preStop still has live sockets. Keep accepting their final batches and
        # running close retries until lifespan takes over from the socket drain.
        self.draining = True

    def finish_on_shutdown(self):
        # The shared shutdown waiter snapshots tasks once. Track the queue, not
        # just the two workers alive now, within its existing four-second window.
        for _, timer in self.retries.values():
            timer.cancel()
        self.finisher = start_background_task(self._finish(), name='pusher:finish_playback', finish_on_shutdown=True)

    async def _finish(self):
        try:
            while self.tasks or self.retries:
                # Promote timers only as space opens in the bounded queue.
                while self.retries and len(self.active) + len(self.pending) < MAX_CONVERSATIONS:
                    self._retry(next(iter(self.retries)))
                await asyncio.wait(self.tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self._drop(
                len(self.retries)
                + sum(job.closing and not job.settled for job in (*self.active.values(), *self.pending.values()))
            )
            # The last scrape can precede shutdown.
            logger.warning(
                'event=playback_drain finished=%d dropped=%d permanent=%d',
                self.finished_in_drain,
                self.dropped_in_drain,
                self.permanent_in_drain,
            )
            self.pending.clear()
            self.retries.clear()

    def submit(self, uid, cid, paths, closing, callback, *, observed_update_time=None):
        key = uid, cid
        if self.finisher is not None and (not closing or self.finisher.done() or self.finisher.cancelling()):
            if closing:
                self._drop()
                logger.warning('event=playback_drain_late_close')
            return None  # distinguish shutdown from a full queue
        prior = self.pending.get(key)
        paths = tuple(dict.fromkeys([*(prior.paths if prior else ()), *(paths or ())]))
        keys = set(self.active) | set(self.pending) | {key}
        weight = (
            sum(len(job.paths) for job in self.active.values())
            + sum(len(job.paths) for k, job in self.pending.items() if k != key)
            + len(paths)
        )
        if len(keys) > MAX_CONVERSATIONS or weight > MAX_PATHS:
            if closing:
                self._drop()
            return False
        # This newer refresh covers a waiting retry, and stays a closing one.
        waiting = self.retries.pop(key, None)
        if waiting is not None:
            waiting[1].cancel()
        closing = closing or waiting is not None or bool(prior and prior.closing)
        self.pending[key] = Refresh(uid, cid, paths, closing, callback, observed_update_time)
        self._start()
        return True

    def _start(self):
        # Never spawn a successor outside the shutdown cancellation snapshot.
        if self.finisher is not None and (self.finisher.cancelling() or self.finisher.done()):
            return
        while len(self.tasks) < WORKERS and set(self.pending) - self.active.keys():
            # Reserve the key synchronously, before another submit can start work.
            key = next(key for key in self.pending if key not in self.active)
            if self.draining:
                key = next((k for k, job in self.pending.items() if job.closing and k not in self.active), key)
            self.active[key] = self.pending.pop(key)
            task = start_background_task(self._work(key), name='pusher:playback_metadata')
            self.tasks.add(task)
            task.add_done_callback(partial(self._done, key))

    def _done(self, key, task):
        job = self.active.pop(key)
        self.tasks.discard(task)
        if task.cancelled() and self.finisher is None:
            if not self.draining:
                self.pending.clear()
                return
            if job.closing and not job.settled:
                self._drop()
        if not self.loop.is_closed():
            self._start()

    def _retry_later(self, key, job, error) -> bool:
        if not job.closing or not close_refresh_retry_enabled():
            return False
        newer = self.pending.get(key)
        if newer is not None:
            newer.closing = True  # Already queued; it only has to be a full refresh.
            return True
        if job.attempt >= len(CLOSE_RETRY_SECONDS):
            CLOSE_RETRIES.labels('exhausted').inc()
            return False
        # A socket-only drain has no lifespan owner for the retry.
        if (
            isinstance(error, InvalidArgument)
            or (PUSHER_DRAIN.draining and not self.draining)
            or len(self.retries) >= MAX_CONVERSATIONS
            or (self.finisher is not None and job.attempt)
        ):
            CLOSE_RETRIES.labels('skipped').inc()
            return False
        # A closing refresh lists everything, so the retry needs no paths.
        again = replace(job, paths=(), attempt=job.attempt + 1)
        if self.finisher is not None:
            # No timer can outlive lifespan. Give a first transient failure one
            # last pass behind already queued closes, never a tight retry loop.
            self.pending[key] = again
        else:
            timer = self.loop.call_later(CLOSE_RETRY_SECONDS[job.attempt], self._retry, key)
            self.retries[key] = again, timer
        CLOSE_RETRIES.labels('scheduled').inc()
        return True

    def _retry(self, key):
        job, _ = self.retries.pop(key)
        if (PUSHER_DRAIN.draining and not self.draining) or len(self.active) + len(self.pending) >= MAX_CONVERSATIONS:
            CLOSE_RETRIES.labels('skipped').inc()
            self._drop()
            return
        self.pending[key] = job
        self._start()

    async def wait_owner(self, uid):
        while any(key[0] == uid for key in self.active.keys() | self.pending.keys()):
            tasks = list(self.tasks)
            if not tasks:
                return
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

    async def _work(self, key):
        # Lazy import avoids a cache/coordinator import cycle; no import-time IO.
        from utils.pusher_audio_projection import PusherAudioProjection
        from utils.speaker_learning_jobs import schedule_person_voice_learning_retry

        job = self.active[key]
        cache = self.cache.pop(key, None) or PusherAudioProjection(job.uid)
        try:
            with observe_work('drain_refresh'):
                applied = await run_blocking(
                    playback_metadata_executor, cache.refresh, job.cid, list(job.paths), force=job.closing
                )
            # A failure retiring the marker must not repeat a successful refresh.
            job.settled = True
            if self.draining and job.closing and applied is True:
                self.finished_in_drain += 1
                CLOSE_RETRIES.labels('drain_finished').inc()
            if job.callback is not None:
                job.callback(job.cid, applied)
            if applied is None:
                if job.closing:
                    self._drop()
                record_fallback(
                    component='pusher',
                    from_mode='playback_metadata',
                    to_mode='durable_repair',
                    reason='input_missing',
                    outcome='degraded',
                )
            if job.attempt:
                CLOSE_RETRIES.labels('exhausted' if applied is None else 'recovered').inc()
            if applied:
                schedule_person_voice_learning_retry(job.uid, job.cid)
            if applied is True and job.closing and job.observed_update_time is not None:
                retired = await run_blocking(
                    playback_debt_executor,
                    record_projection_rebuild.retire_observed,
                    job.uid,
                    job.cid,
                    observed_update_time=job.observed_update_time,
                )
                record_queue_rows('record_projection_rebuild', 'done' if retired else 'noop')
                # TODO(#27242): count first insertion and fenced CronJob retirement
                # in database.record_projection_rebuild after the marker consumer lands.
                # mark_many currently upserts; its acknowledgement cannot prove inflow.
            self.cache[key] = cache
            # Bound cached inventories as well as queued path arguments globally.
            while (
                len(self.cache) > MAX_CONVERSATIONS
                or sum(
                    sum(len(item.chunks) for item in state.inventory.values() if item is not None)
                    for state in self.cache.values()
                )
                > MAX_PATHS
            ):
                self.cache.popitem(last=False)
        except asyncio.CancelledError:
            record_fallback(
                component='pusher',
                from_mode='playback_metadata',
                to_mode='durable_repair',
                reason='cancelled',
                outcome='degraded',
            )
            raise
        except Exception as error:
            # Write-ahead debt already exists. A worker failure changes no seal proof.
            record_fallback(
                component='pusher',
                from_mode='incremental_audio_files',
                to_mode='audio_file_listing',
                reason='other',
                outcome='degraded',
            )
            # The class only: messages can hold private paths.
            logger.warning(
                'event=playback_refresh_failed exception_type=%s closing=%s attempt=%d',
                type(error).__name__,
                job.closing,
                job.attempt,
            )
            if not job.settled and job.closing and not self._retry_later(key, job, error):
                self._drop(permanent=isinstance(error, InvalidArgument))
            job.settled = True


_owner: PlaybackCoordinator | None = None
_pid = 0


def coordinator():
    global _owner, _pid
    loop = asyncio.get_running_loop()
    if _owner is None or _pid != os.getpid() or (_owner.loop is not loop and not _owner.tasks):
        _owner, _pid = PlaybackCoordinator(), os.getpid()
    if _owner.loop is not loop:
        raise RuntimeError('playback coordinator belongs to another active loop')
    return _owner
