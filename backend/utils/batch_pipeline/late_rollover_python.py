"""The part of ``late_rollover.py`` for people on the Python engine, under a switch of its own.

Python batch intake is refused for everything that Go cannot take over (BATCH_PIPELINE_PYTHON_INTAKE_REFUSE), because
it has to reach zero before Python's serving can be turned off. This is the one exception to that: missing speech of
an account the switch names, up to two hours a day each. ``omi_batch_rollout_intake_total`` counts it under its own
reason, ``late_rollover``. Once an account is on Go nothing new is taken for it.

Before serving is turned off, turn this switch off and wait until ``waiting`` finds nothing
(docs/runbooks/batch-runtime-ramp.md): what is left behind then never gets words, and the phone waits for it for good.
"""

from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from functools import partial
import json
from types import SimpleNamespace
from typing import Any

from fastapi.responses import JSONResponse

from config import historical_tier, reliability_experiments
from database.batch_engine_pin import EnginePin, read_pin
from database.batch_pipeline_privacy import privacy_owner_key
from database.late_rollover_reads import python_uploads
from database.sync_record_wait_cache import give_back_late_speech, take_late_speech
from utils.batch_pipeline.recording_coverage import Unclear
from utils.executors import db_executor, run_blocking
from utils.sync.capture import chunk_identity
from utils.sync.clock_run import OWN_RUN_PREFIX

Admit = Callable[..., Awaitable[JSONResponse | None]]
# More than any of the people it is for has waiting, so one day is enough, and a phone in a loop costs two hours.
DAY_LIMIT_SECONDS = 7200.0
# Live listening may use up minutes before the GPU gets to a unit, and a unit without minutes is never released.
SPARE_SECONDS = 600.0
# An upload in an unknown language takes no longer unit (intake.SAMPLE_SCAN_SECONDS).
UNIT_SECONDS = 600
FINISHED = ('completed', 'owner_cancelled')
UNREAD = EnginePin('python', 0)  # until the owner row is read


def enabled(uid: str) -> bool:
    return reliability_experiments.enabled(reliability_experiments.LATE_ROLLOVER_PYTHON_FLAG_KEY, uid)


def owner_and_receipt(store: Any, uid: str, late_id: str) -> tuple[EnginePin, bool]:
    """The engine that owns the account, and whether this very upload was taken before, by Python or earlier by Go."""

    def read(tx):
        return read_pin(tx.get('owners', privacy_owner_key(uid))), bool(tx.get('content', f'{uid}/{late_id}'))

    return store.run_read_only(read)


def took(store: Any, uid: str, late_id: str) -> bool:
    """Whether Python took this very upload before the account moved to Go. It still makes words of it."""
    receipt = store.run_read_only(lambda tx: tx.get('content', f'{uid}/{late_id}'))
    return bool(receipt) and receipt.get('engine') != 'go'


def own_run(late_id: str) -> str:
    """Keeps the speech out of every conversation that exists, on the projector too (ProjectionBinding.own_run)."""
    return OWN_RUN_PREFIX + late_id


def admission(admit: Admit, late_id: str, cid: str) -> Admit:
    """The ordinary intake for a new conversation. Deleting ``cid`` still stops the audio at every later step."""
    return partial(admit, own_run=own_run(late_id), intake_context={'capture_source_conversation_id': cid})


async def replay(admit: Admit, late_id: str, pin: EnginePin) -> JSONResponse | None:
    """The first answer to this very upload. Whatever the ordinary intake would do over again is refused."""

    def decode(maximum):
        raise ValueError('an upload that was taken before is never taken again')

    response = await admit(content_id=late_id, decode=decode, routing_pin=pin)
    if (
        response is not None
        and response.status_code < 300
        and json.loads(bytes(response.body)).get('status') == 'failed'
    ):
        raise Unclear('python_failed')  # the phone keeps its file either way, but a 202 marks it as uploaded
    return response


def conversations(uid: str, source: str, device: str, late_id: str, starts: list[float]) -> list[str]:
    """What the projector will call the new conversation, whichever unit of the upload makes it."""
    return [chunk_identity(uid, source, device, False, start, clock_run=own_run(late_id)) for start in starts]


def quiet(start: float, now: float) -> bool:
    """Whether the projector makes speech of this age quiet, on v3 cards or not: no push, webhook, app or task."""
    return historical_tier.batch_historical_only({}, SimpleNamespace(capture_at=start, capture_time_trust=None), now)


@asynccontextmanager
async def allowance(uid: str, speech: float, minutes: Any):
    """Hold this much of the person's day while the upload is admitted. A refused or failed one gives it back.

    Without minutes a unit would wait on the server, and closed Python intake never releases those
    (serving.tick_allowance_holds). So what is left has to pay for everything sent today, billed already or not, and
    ten minutes more.
    """
    if minutes is None or not minutes.managed:
        raise Unclear('python_no_minutes')
    key, today = await run_blocking(db_executor, take_late_speech, uid, speech)
    try:
        if today > DAY_LIMIT_SECONDS:
            raise Unclear('python_limit')
        if minutes.remaining_seconds is not None and today + SPARE_SECONDS > minutes.remaining_seconds:
            raise Unclear('python_no_minutes')
        yield
    except Exception:
        await run_blocking(db_executor, give_back_late_speech, key, speech)
        raise


def waiting(store: Any) -> tuple[int, int]:
    """How many uploads have not reached a conversation yet, and how many Python has taken in all.

    Text that is held back counts as waiting. Speech of a recording the person deleted since does not.
    """

    def finished(tx, upload: dict) -> bool:
        if tx.get('content', f"{upload['owner_id']}/{upload['content_id']}").get('status') in FINISHED:
            return True
        return all(tx.get('jobs', unit).get('state') == 'privacy_blocked' for unit in upload['segment_ids'])

    uploads = python_uploads(store.client, store.namespace)
    left = [upload for upload in uploads if not store.run_read_only(partial(finished, upload=upload))]
    return len(left), len(uploads)
