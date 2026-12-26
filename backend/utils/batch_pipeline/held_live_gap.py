"""Held files the live lane owns: does that lane have the same minutes, and if not, may the file stand alone?

Intake refuses a held file whose conversation belongs to the live lane, for good. The file's words then exist only
if the lane stored the same minutes itself. ``judge`` answers that from the lane's stored-audio spans. Every answer
is counted. Only ``missing`` is admitted, as its own recording. ``HELD_LIVE_GAP_ADMIT=off`` stops that.
"""

from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
import io
import logging
import os
import time
from typing import Any
import wave

from fastapi.responses import JSONResponse

from config.capture_retention import RETAINED_AT
from config.record_audio import require_record_audio_barrier
from database import held_live_target
from database.recording_cuts import shows_deletion
from utils.audio_timeline import validated_chunk_spans
from utils.batch_pipeline import go_backfill, go_session_intake
from utils.batch_pipeline.audio import RATE, AudioUnit, audio_unit
from utils.batch_pipeline.held_coverage import HeldDecoder
from utils.executors import db_executor, run_blocking, storage_executor
from utils.observability.held_content import record_live_gap, record_live_gap_admitted
from utils.observability.reasons import HeldLiveGapOutcome as Verdict

logger = logging.getLogger(__name__)

# The lane may still be writing its last pieces right after the recording ends.
SETTLED_SECONDS = 3600
# Clocks of the two copies can differ a little. Near the lane's audio we rather lose a word than write it twice.
MARGIN_SECONDS = 1.0
MISSING_BELOW = 0.2
COVERED_FROM = 0.8

Window = tuple[float, float]
Decoder = Callable[[float], Iterator[AudioUnit]]


@dataclass(frozen=True)
class HeldFile:
    """``start`` is the file's own time on the stored capture clock."""

    uid: str
    conversation_id: str | None
    content_id: str
    path: str
    start: float
    channel: int | None = None
    source: str | None = None


@dataclass(frozen=True)
class Gap:
    verdict: Verdict
    windows: tuple[Window, ...] = ()


def admits() -> bool:
    return os.getenv('HELD_LIVE_GAP_ADMIT', 'on').strip().lower() == 'on'


def _on_v3(file: HeldFile) -> bool:
    """Whether intake will mark the new recording for the v3 builder: its own question, so both answer the same.

    The older route shows every file with words as an untitled row on Home, even one of five seconds. Without a
    clear yes the file waits.
    """
    from utils.conversations.v3 import triggers

    try:
        return triggers.admits_new(file.uid, {'source': file.source or 'omi'})
    except Exception as error:
        logger.warning('event=held_live_gap_builder outcome=unknown exception_type=%s', type(error).__name__)
        return False


def _settled(target: Mapping[str, Any], now: float) -> bool:
    try:
        require_record_audio_barrier(target)
    except ValueError:
        return False
    finished = target.get('finished_at')
    return isinstance(finished, datetime) and finished.timestamp() + SETTLED_SECONDS <= now


def _uncovered(spans: list[Window], start: float, end: float) -> tuple[Window, ...]:
    windows, at = [], start
    for low, high in spans:
        if high <= at:
            continue
        if low >= end:
            break
        if low > at:
            windows.append((at, low))
        at = high
    if at < end:
        windows.append((at, end))
    return tuple(windows)


def _taken(target: Mapping[str, Any], content_id: str, channel: int | None) -> list[Window]:
    """Minutes other held files of this recording already brought in: the phone's copy and the server's, for example."""
    return [
        (entry['start'], entry['end'])
        for entry in target.get(held_live_target.TAKEN) or []
        if entry['content_id'] != content_id and (None in (channel, entry['channel']) or channel == entry['channel'])
    ]


def judge(
    target: Mapping[str, Any] | None,
    start: float,
    end: float,
    *,
    now: float,
    legal_hold: bool = False,
    content_id: str = '',
    channel: int | None = None,
) -> Gap:
    """``start`` and ``end`` are the file's own times on the stored capture clock."""
    if not target or target.get('deleted') or target.get('sync_merged_into'):
        return Gap(Verdict.GONE)
    if shows_deletion(target) or target.get('v3_audio_purge_pending') or target.get('v3_audio_erased'):
        # The person deleted a conversation cut from this recording. The rest of it stays, but which minutes of
        # the file they wanted gone is not worth a guess.
        return Gap(Verdict.GONE)
    if (
        legal_hold
        or target.get('pre_pairing_quarantined')
        or target.get('is_locked')
        or target.get('processing_deferred')
        or target.get('sync_processing_hold')
        or RETAINED_AT in target
    ):
        return Gap(Verdict.ON_HOLD)
    if (
        target.get('discarded')
        or target.get('record_audio_partial')
        or target.get('record_upload_failed')
        # The lane accepted phone files that are not in its stored-audio list yet.
        or target.get('record_wal_handoff_present')
    ):
        return Gap(Verdict.UNPROVEN)
    if not _settled(target, now):
        return Gap(Verdict.NOT_CLOSED)
    spans = validated_chunk_spans(target.get('audio_files'))
    if target.get('record_lane_owner') != 'batch_live_v1' or spans is None or end <= start:
        # Without spans the lane may have the minutes and simply not say so.
        return Gap(Verdict.UNPROVEN)
    lane = [(low - MARGIN_SECONDS, high + MARGIN_SECONDS) for low, high in spans]
    # No margin around held files: they follow each other without a gap, and each would lose a second.
    windows = _uncovered(sorted([*lane, *_taken(target, content_id, channel)]), start, end)
    covered = (end - start - sum(high - low for low, high in windows)) / (end - start)
    if covered >= COVERED_FROM:
        return Gap(Verdict.COVERED, windows)
    if covered >= MISSING_BELOW:
        return Gap(Verdict.PARTLY, windows)
    return Gap(Verdict.MISSING, windows)


def _judge_file(file: HeldFile, target: Mapping[str, Any] | None, seconds: float) -> Gap:
    return judge(
        target,
        file.start,
        file.start + seconds,
        now=time.time(),
        legal_hold=held_live_target.on_legal_hold(file.uid),
        content_id=file.content_id,
        channel=file.channel,
    )


async def look(file: HeldFile) -> Gap:
    """Judge one refused file and count it. A failed read is ``unproven``: it never changes what happens to the file."""
    seconds = 0.0
    try:
        seconds = await run_blocking(storage_executor, wav_seconds, file.path)
        target = await run_blocking(db_executor, held_live_target.read, file.uid, file.conversation_id or '')
        gap = await run_blocking(db_executor, _judge_file, file, target, seconds)
    except Exception as error:
        logger.warning('event=held_live_gap outcome=unproven exception_type=%s', type(error).__name__)
        gap = Gap(Verdict.UNPROVEN)
    record_live_gap(gap.verdict, seconds, sum(high - low for low, high in gap.windows))
    return gap


def take(file: HeldFile, gap: Gap) -> bool:
    """Asked again right before the file is sent: the answer must be the same, and these minutes are noted as taken.

    Preparing the audio takes a while. A deletion, a hold or another copy of the same minutes in between wins.
    """
    seconds = wav_seconds(file.path)
    entry = {'content_id': file.content_id, 'start': file.start, 'end': file.start + seconds, 'channel': file.channel}
    return held_live_target.take(
        file.uid, file.conversation_id or '', entry, lambda target: _judge_file(file, target, seconds) == gap
    )


def wav_seconds(path: str) -> float:
    with wave.open(path, 'rb') as audio:
        return audio.getnframes() / audio.getframerate()


def only_missing(decoder: Decoder, windows: tuple[Window, ...]) -> Decoder:
    """The same units without the minutes the lane already has, so no word and no second counts twice."""

    def decode(max_seconds: float) -> Iterator[AudioUnit]:
        for unit in decoder(max_seconds):
            stored = unit.capture_at if unit.stored_capture_at is None else unit.stored_capture_at
            end = stored + unit.duration_seconds
            if any(low <= stored and end <= high for low, high in windows):
                yield unit
                continue
            with wave.open(io.BytesIO(unit.wav), 'rb') as audio:
                pcm = audio.readframes(audio.getnframes())
            for low, high in windows:
                first = round((max(low, stored) - stored) * RATE)
                last = min(round((min(high, end) - stored) * RATE), len(pcm) // 2)
                if first >= last:
                    continue
                shift = first / RATE
                cut = audio_unit(unit.capture_at + shift, pcm[2 * first : 2 * last])
                yield replace(
                    cut, stored_capture_at=None if unit.stored_capture_at is None else unit.stored_capture_at + shift
                )

    return decode


async def stand_alone(
    file: HeldFile,
    decoder: HeldDecoder,
    on_go: bool,
    admit: Callable[[Decoder, Callable[[], bool]], Awaitable[JSONResponse | None]],
) -> JSONResponse | None:
    """Intake's answer for the file as its own recording, or None: the release passes the file over."""
    if on_go:
        # An earlier try may have been taken in although its answer was lost. Never judge or send that file again,
        # also not when the switch went off in between: Go is already transcribing it.
        prior = await run_blocking(storage_executor, go_backfill.receipt, file.uid, file.content_id)
        if prior['found']:
            return go_session_intake.queued_response(prior['job_id'], 'backfill', 1, prior['segments'])
    gap = await look(file)
    if gap.verdict is not Verdict.MISSING or not on_go or not admits():
        return None
    if not await run_blocking(db_executor, _on_v3, file):
        return None
    response = await admit(only_missing(decoder, gap.windows), partial(take, file, gap))
    if response is not None and response.status_code == 202:
        record_live_gap_admitted()
    # 200: other lanes already have what the live lane lacks, so there was nothing left to take in.
    return None if response is not None and response.status_code == 200 and not decoder.all_covered else response
