"""When the live socket must re-read its conversation row (SCA-6366).

Pure decisions for ``LiveConversationController.lifecycle_loop``. The Redis epoch
is a hint: any doubt (bind, a changed/reset/missing value, a pending writer, a
Redis error, a degraded pod, ``FALLBACK_SECONDS`` since the last read) means
read Firestore. In ``shadow`` the 5 s poll stays authoritative and
:func:`shadow_step` compares the serve decision with what the poll saw.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping

from config import listen_lifecycle_epoch as epoch_config
from config import listen_reconnect
from database.conversation_epoch import EpochObservation
from utils.observability.listen_epoch import record_detect_delay, record_reread, record_shadow

logger = logging.getLogger(__name__)

CLOSED_FLAGS = ('deleted', 'discarded', 'is_locked', 'deferred', 'finalization_job_id', 'server_batch_audio_closed')
# Shadow outcome and detection path for each serve re-read reason.
_OUTCOME = {
    'epoch': 'signalled',
    'pending': 'signalled',
    'fallback': 'fallback_only',
    'error': 'redis_error',
    'missing': 'key_missing',
    'reset': 'nonce_reset',
    'degraded': 'degraded',
}


@dataclass
class EpochState:
    """Process-local, per socket, keyed by ``conversation_id``. Never authoritative."""

    conversation_id: str
    seen: str | None
    read_at: datetime
    row: dict[str, Any] | None = None
    fingerprint: dict[str, Any] = field(default_factory=dict)
    change_seen_at: datetime | None = None
    changed: tuple[str, ...] = ()


def _parts(value: str | None) -> tuple[str | None, int]:
    if not value or ':' not in value:
        return None, -1
    nonce, _, counter = value.rpartition(':')
    return nonce, int(counter) if counter.isdigit() else -1


def reread_reason(
    state: EpochState | None, conversation_id: str, observation: EpochObservation, now: datetime
) -> str | None:
    """None means the cached row may be used this iteration."""
    if observation.pod_degraded:
        return 'degraded'
    if state is None or state.conversation_id != conversation_id:
        return 'bind'
    if observation.error:
        return 'error'
    if observation.missing:
        return 'missing'
    if observation.value != state.seen:
        (nonce, counter), (seen_nonce, seen_counter) = _parts(observation.value), _parts(state.seen)
        return 'epoch' if nonce == seen_nonce and counter > seen_counter else 'reset'
    if observation.pending:
        return 'pending'
    if (now - state.read_at).total_seconds() >= epoch_config.FALLBACK_SECONDS:
        return 'fallback'
    return None


def bound(conversation_id: str, observation: EpochObservation, now: datetime, row: Any = None) -> EpochState:
    """State after a full read. ``seen`` is the value read before that read; an error leaves it unknown."""
    return EpochState(
        conversation_id=conversation_id,
        seen=None if observation.error else observation.value,
        read_at=now,
        row=dict(row) if isinstance(row, Mapping) else None,
        fingerprint=fingerprint(row),
    )


def fingerprint(row: Mapping[str, Any] | None) -> dict[str, Any]:
    """The externally written fields the lifecycle decision depends on."""
    if not row:
        return {'exists': False}
    producer = listen_reconnect.producer(row)
    external = row.get('external_data')
    external = external if isinstance(external, Mapping) else {}
    context = external.get('calendar_meeting_context')
    context = context if isinstance(context, Mapping) else {}
    link = row.get('calendar_event')
    return {
        'exists': True,
        'status': str(row.get('status')),
        'producer': (producer.get('token'), producer.get('phase'), str(producer.get('boundary_at'))),
        'closed_flags': tuple(bool(row.get(flag)) for flag in CLOSED_FLAGS),
        'calendar': context.get('calendar_event_id')
        or external.get('calendar_event_id')
        or (link.get('event_id') if isinstance(link, Mapping) else None),
    }


def changed_fields(before: Mapping[str, Any], after: Mapping[str, Any]) -> tuple[str, ...]:
    if before.get('exists') != after.get('exists'):
        return ('exists',)
    return tuple(
        name for name in ('status', 'producer', 'closed_flags', 'calendar') if before.get(name) != after.get(name)
    )


def shadow_step(
    state: EpochState | None,
    conversation_id: str,
    observation: EpochObservation,
    now: datetime,
    fresh_row: Mapping[str, Any] | None,
) -> EpochState:
    """Simulate serve against the authoritative poll read ``fresh_row`` and count the difference."""
    if state is None or state.conversation_id != conversation_id:
        shadow_finish(state, now)
        record_reread(epoch_config.SHADOW, 'degraded' if observation.pod_degraded else 'bind')
        return bound(conversation_id, observation, now, fresh_row)
    reason = reread_reason(state, conversation_id, observation, now)
    current = fingerprint(fresh_row)
    changed = changed_fields(state.fingerprint, current)
    if reason is None:
        if changed and state.change_seen_at is None:
            state.change_seen_at, state.changed = now, changed
            for name in changed:
                record_shadow('missed', name)
            logger.info(
                'event=listen_epoch_shadow outcome=missed fields=%s finalization_job=%s finalization_reason=%s',
                ','.join(changed),
                bool((fresh_row or {}).get('finalization_job_id')),
                bool(((fresh_row or {}).get('external_data') or {}).get('conversation_finalization_reason')),
            )
        return state
    record_reread(epoch_config.SHADOW, reason)
    outcome = _OUTCOME[reason]
    if changed or state.changed:
        record_detect_delay(reason, (now - (state.change_seen_at or now)).total_seconds())
        for name in state.changed or changed:
            record_shadow(outcome, name)
    elif reason in {'epoch', 'pending'}:
        record_shadow('spurious')
    else:
        record_shadow(outcome)
    return bound(conversation_id, observation, now, fresh_row)


def shadow_finish(state: EpochState | None, now: datetime) -> None:
    """The poll moved on with a change serve had not read: serve would have read at the fallback."""
    if state is None or state.change_seen_at is None:
        return
    due = (state.read_at - state.change_seen_at).total_seconds() + epoch_config.FALLBACK_SECONDS
    record_detect_delay('fallback', due)
    for name in state.changed:
        record_shadow('fallback_only', name)
