"""Join one memory operation to existing gateway attempts without changing attribution or retries."""

import json
import logging
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import uuid4

from config.llm_spend import memory_model_call_reuse_enabled

logger = logging.getLogger(__name__)


@dataclass
class Unit:
    lane: str
    enabled: bool
    decisions: Counter[str] = field(default_factory=Counter[str])
    requests: list[str] = field(default_factory=list[str])
    quality: str = 'unverified'
    unlinked: int = 0
    committed: int = 0
    reviews: int = 0
    intake_size: int = 0
    planned_no_call_reviews: int = 0
    dispatches: int = 0


_current: ContextVar[Unit | None] = ContextVar('memory_receipt', default=None)


def _emit(unit: Unit) -> None:
    logger.info(
        'event=memory_reuse_unit %s',
        json.dumps({'unit': str(uuid4()), **vars(unit)}, separators=(',', ':')),
    )


@contextmanager
def observe(lane: str, *, intake_size: int = 0):
    unit = Unit(lane, memory_model_call_reuse_enabled(), intake_size=intake_size)
    token = _current.set(unit)
    try:
        yield unit
    except BaseException:
        unit.quality = 'failed'
        raise
    finally:
        _current.reset(token)
        # A generic memories usage scope is a voice unit only after a checkpoint decision.
        # L2 opens only for a nonempty intake. Keep even pre-dispatch failures
        # and batches whose request links were lost.
        if lane == 'memory-l2' or unit.decisions or (lane != 'memory-l1' and (unit.requests or unit.unlinked)):
            try:
                _emit(unit)
            except Exception:
                logger.warning('event=memory_reuse_receipt_failed')


def needs_voice_scope(owner_changed: bool) -> bool:
    # The extractor nests track_usage inside the conversation's usage scope.
    unit = _current.get()
    return unit is None or (unit.lane == 'memory-l1' and (owner_changed or not unit.decisions))


def decision(lane: str, outcome: str) -> None:
    unit = _current.get()
    if unit and unit.lane == lane:
        unit.decisions[outcome] += 1
        if lane == 'memory-l1' and outcome in ('exact_checkpoint', 'reused', 'compatible_reuse'):
            unit.quality = 'checkpoint_hit'


def quality(lane: str, outcome: str) -> None:
    unit = _current.get()
    if unit and unit.lane == lane:
        unit.quality = outcome


def plan_no_call_reviews(count: int) -> None:
    unit = _current.get()
    if unit and unit.lane == 'memory-l2':
        unit.planned_no_call_reviews += count


def dispatch_intake() -> None:
    unit = _current.get()
    if unit and unit.lane == 'memory-l2':
        unit.dispatches += 1


def settled(review: bool) -> None:
    unit = _current.get()
    if unit and unit.lane == 'memory-l2':
        unit.committed += 1
        unit.reviews += int(review)


def attach_request(feature: str | None, headers: dict[str, str]) -> None:
    unit = _current.get()
    if not unit or feature != unit.lane.replace('-', '_') or (unit.lane == 'memory-l1' and not unit.decisions):
        return
    # The gateway already accepts an opaque UUID and generates its own distinct
    # invocation and attempt keys. Never replace an explicit caller request ID.
    if any(str(key).lower() == 'x-omi-request-id' for key in headers):
        unit.unlinked += 1
        return
    request = str(uuid4())
    headers['X-Omi-Request-Id'] = request
    unit.requests.append(request)
