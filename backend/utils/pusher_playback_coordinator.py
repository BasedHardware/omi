"""One bounded process owner for optional playback discovery, never audio PCM."""

import asyncio
import logging
import os
from collections import OrderedDict
from dataclasses import dataclass, replace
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
    'Failed closing playback refreshes: scheduled again, recovered by a retry, or left to the durable marker '
    '(exhausted, or skipped for a drain, full queue or permanent error)',
    ['outcome'],
)
for _outcome in ('scheduled', 'recovered', 'exhausted', 'skipped'):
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


class PlaybackCoordinator:
    def __init__(self):
        self.pending: OrderedDict[tuple[str, str], Refresh] = OrderedDict()
        self.active: dict[tuple[str, str], Refresh] = {}
        self.tasks: set[asyncio.Task] = set()
        # Timers only: no task, socket or shutdown ever waits for one.
        self.retries: dict[tuple[str, str], tuple[Refresh, asyncio.TimerHandle]] = {}
        self.cache: OrderedDict[tuple[str, str], PusherAudioProjection] = OrderedDict()
        self.loop = asyncio.get_running_loop()

    def submit(self, uid, cid, paths, closing, callback, *, observed_update_time=None):
        key = uid, cid
        prior = self.pending.get(key)
        paths = tuple(dict.fromkeys([*(prior.paths if prior else ()), *(paths or ())]))
        keys = set(self.active) | set(self.pending) | {key}
        weight = (
            sum(len(job.paths) for job in self.active.values())
            + sum(len(job.paths) for k, job in self.pending.items() if k != key)
            + len(paths)
        )
        if len(keys) > MAX_CONVERSATIONS or weight > MAX_PATHS:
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
        while len(self.tasks) < WORKERS and set(self.pending) - self.active.keys():
            # Reserve the key synchronously, before another submit can start work.
            key = next(key for key in self.pending if key not in self.active)
            self.active[key] = self.pending.pop(key)
            task = start_background_task(self._work(key), name='pusher:playback_metadata')
            self.tasks.add(task)
            task.add_done_callback(self._done)

    def _done(self, task):
        self.tasks.discard(task)
        if task.cancelled():
            self.pending.clear()
        elif not self.loop.is_closed():
            self._start()

    def _retry_later(self, key, job, error):
        if not job.closing or not close_refresh_retry_enabled():
            return
        newer = self.pending.get(key)
        if newer is not None:
            newer.closing = True  # Already queued; it only has to be a full refresh.
            return
        if job.attempt >= len(CLOSE_RETRY_SECONDS):
            CLOSE_RETRIES.labels('exhausted').inc()
            return
        if isinstance(error, InvalidArgument) or PUSHER_DRAIN.draining or len(self.retries) >= MAX_CONVERSATIONS:
            CLOSE_RETRIES.labels('skipped').inc()
            return
        # A closing refresh lists everything, so the retry needs no paths.
        again = replace(job, paths=(), attempt=job.attempt + 1)
        timer = self.loop.call_later(CLOSE_RETRY_SECONDS[job.attempt], self._retry, key)
        self.retries[key] = again, timer
        CLOSE_RETRIES.labels('scheduled').inc()

    def _retry(self, key):
        job, _ = self.retries.pop(key)
        if PUSHER_DRAIN.draining or len(self.active) + len(self.pending) >= MAX_CONVERSATIONS:
            CLOSE_RETRIES.labels('skipped').inc()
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
            if job.callback is not None:
                job.callback(job.cid, applied)
            if applied is None:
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
            self._retry_later(key, job, error)
        finally:
            self.active.pop(key, None)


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
