"""Observe committed batch transitions using the winning transaction's existing read and write sets."""

from collections import Counter
import logging
from typing import TypedDict

from utils.observability.queue_flow import record_queue_rows
from utils.observability.queue_flow_transaction import stage_queue_rows

logger = logging.getLogger(__name__)


# Each job participates in one processing stage. Moving between stages is a drain
# for the old stage and admission for the new one. Leases/retries stay in-stage.
def _processing_state(row):
    state = row.get('state')
    if state == 'allowance_held':
        return 'parked'
    if state in ('ready', 'retry', 'leased'):
        decision = row.get('compute_decision')
        return 'parked' if isinstance(decision, dict) and decision.get('outcome') == 'held' else 'live'
    return None


def result_queue(row):
    if row.get('state') != 'result_ready':
        return None
    # Stable across gate flips: ordinary fresh completions cannot mask a stopped releaser.
    route = row.get('stt_route')
    if isinstance(route, dict) and route.get('stt_route') == 'provider' and row.get('fresh_capture') is not True:
        return 'batch_backlog_release'
    return 'batch_result_ready'


def _transition(before, after):
    if before == 'live' and after != 'live':
        return 'parked' if after == 'parked' else 'done'
    if after == 'live' and before != 'live':
        return 'released' if before == 'parked' else 'in'
    return None


def _recovery_state(row):
    state = row.get('recovery_state')
    if state in ('failed_held', 'parked'):
        return 'parked'
    if state in ('held', 'prepared', 'running'):
        return 'live'
    return None


def _quarantine_state(row):
    if row.get('state') == 'quarantine_parked':
        return 'parked'
    if row.get('state') == 'quarantined':
        return 'parked' if row.get('recovery_state') == 'failed_held' else 'live'
    return None


def _job_events(before, after):
    for queue, classify in (
        ('batch_jobs', _processing_state),
        ('batch_quarantine', _quarantine_state),
        ('batch_recovery', _recovery_state),
    ):
        if event := _transition(classify(before), classify(after)):
            yield queue, event
    previous, current = result_queue(before), result_queue(after)
    if previous != current:
        if previous:
            yield previous, 'done'
        if current:
            yield current, 'in'
    old_hold = before.get('state') == 'allowance_held'
    new_hold = after.get('state') == 'allowance_held'
    if old_hold != new_hold:
        yield 'batch_allowance', 'parked' if new_hold else 'released'


def _job_drain(queue, before, after):
    state = after.get('state')
    if not after or state == 'privacy_blocked':
        disposition = 'deleted'
    elif state == 'dead':
        disposition = 'dead_letter'
    elif state in ('partial_retired', 'provider_superseded') or (
        queue == 'batch_recovery' and after.get('recovery_state') == 'cancelled'
    ):
        disposition = 'retired'
    elif queue in ('batch_result_ready', 'batch_backlog_release', 'batch_quarantine', 'batch_recovery'):
        disposition = 'released'
    else:
        disposition = 'done'
    if queue == 'batch_jobs':
        return before.get('enqueued_at'), disposition
    if queue in ('batch_result_ready', 'batch_backlog_release'):
        # GPU completion and all recovery writers stamp the entry to result_ready.
        # Older provider completions stamp only their successful intent settlement.
        accepted = before.get('ready_at')
        route, intent = before.get('stt_route'), before.get('provider_intent')
        if (
            accepted is None
            and before.get('recovery_state') != 'recovered'
            and isinstance(route, dict)
            and route.get('stt_route') == 'provider'
            and isinstance(intent, dict)
            and not intent.get('failure')
        ):
            accepted = intent.get('settled_at')
        return accepted, disposition
    # A projection can put a committed job in recovery without a quarantine admission.
    if queue == 'batch_recovery' and before.get('held_requeued_at') is not None:
        # The scheduler can preserve recovery_state across another quarantine episode.
        return None, disposition
    return (before.get('quarantined_at') if before.get('state') == 'quarantined' else None), disposition


class _DrainFields(TypedDict, total=False):
    accepted_at: object
    disposition: str


def _drain_fields(accepted: object, disposition: str) -> _DrainFields:
    return {'accepted_at': accepted, 'disposition': disposition} if accepted is not None else {}


def _projection_state(state):
    if state in ('ready', 'pending', 'persisted'):
        return 'live'
    return 'parked' if state == 'quarantine_held' else None


def projection_event(before, after):
    return _transition(_projection_state(before), _projection_state(after))


def _projection_samples(before, after):
    if event := projection_event(before.get('projection_state'), after):
        fields: _DrainFields = {}
        if event == 'done':
            disposition = 'deleted' if after == 'erased' else 'retired' if after is None else 'done'
            fields = _drain_fields(before.get('committed_at'), disposition)
        yield 'batch_projection', event, fields


def _job_samples(before, after):
    for queue, event in _job_events(before, after):
        fields: _DrainFields = {}
        if event == 'done':
            fields = _drain_fields(*_job_drain(queue, before, after))
        elif queue == 'batch_allowance' and event == 'released':
            disposition = 'deleted' if not after or after.get('state') == 'privacy_blocked' else 'released'
            fields = _drain_fields(before.get('allowance_held_at'), disposition)
        yield queue, event, fields


def stage_projection(tx, before, after):
    for queue, event, fields in _projection_samples(before, after):
        stage_queue_rows(tx, queue, event, **fields)


def stage_job(tx, before, after):
    for queue, event, fields in _job_samples(before, after):
        stage_queue_rows(tx, queue, event, **fields)


def observe_commit(view):
    """Blind writes have no before-image. Never read a row or infer a creation for telemetry."""
    try:
        counts = Counter()
        for address in view.writes.keys() | view.patches.keys():
            table, _ = address
            if table not in ('jobs', 'results') or address not in view.cache:
                continue
            before = view.cache[address]
            after = view.writes.get(address, before)
            if address in view.patches:
                after = {**after, **view.patches[address]}
            if before.get('shadow') or after.get('shadow'):
                continue
            samples = (
                _job_samples(before, after)
                if table == 'jobs'
                else _projection_samples(before, after.get('projection_state'))
            )
            for queue, event, fields in samples:
                if fields:
                    record_queue_rows(queue, event, **fields)
                else:
                    counts[queue, event] += 1
        if view.provider_admissions:
            counts['provider_stt_outbox', 'in'] += len(view.provider_admissions)
        for (queue, event), count in counts.items():
            record_queue_rows(queue, event, count)
    except Exception as error:
        logger.warning('event=batch_queue_flow outcome=unavailable error_type=%s', type(error).__name__)
