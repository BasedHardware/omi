"""Translate committed logical row transitions into batch decision records."""

from .canonical import instant, seconds
from .records import decision

# Scheduler, discovery and projection scheduling state has no durable effect of
# its own. Restrict exceptions to known tables or known bookkeeping fields.
BOOKKEEPING_TABLES = frozenset(
    {'owners', 'queues', 'control', 'pull_claims', 'gpus', 'allowance_holds', 'merge_holds', 'backlog_release'}
)
JOB_BOOKKEEPING = frozenset(
    {
        'next',
        'queue_next',
        'lease_until',
        'available_at',
        'state',
        'compute_decision',
        'compute_admission_token',
        'policy_parts',
        'client_status',
        'packing_observation',
        'requires_compute_admission',
    }
)
RESULT_BOOKKEEPING = frozenset(
    {
        'projection_outbox_due_at',
        'projection_outbox_token',
        'projection_outbox_reason',
        'projection_outbox_kind',
        'projection_followup_due_at',
        'projection_finish_due_at',
        'expires_at',
    }
)


def _changes(before, after) -> set[str]:
    return {
        key
        for key in before.keys() | after.keys()
        if key not in before or key not in after or before[key] != after[key]
    }


def _issued(**tokens):
    return {key: value for key, value in tokens.items() if value is not None and value != ''}


def _job(key, before, after, now):
    state = after.get('state')
    previous = before.get('state')
    owner = after['owner_id']

    def record(boundary, disposition, **payload):
        return decision(boundary, 'unit', key, owner, disposition, **payload)

    if previous in {None, 'record_pending'} and state != 'record_pending':
        binding = after.get('projection_binding') or {}
        policy = after.get('policy') or {}
        disposition = 'held_unfunded' if state == 'allowance_held' else 'enqueued'
        if after.get('source_alias_of') or after.get('source_alias'):
            disposition = 'alias'
        yield record(
            'admission',
            disposition,
            shared={
                'kind': 'record' if binding.get('record_origin') else 'sync_v2',
                'priority': {0: 'fresh', 1: 'recent', 2: 'deep'}.get(
                    after.get('admitted_priority', after.get('priority'))
                ),
                'privacy_generation': after.get('privacy_generation'),
                'route': policy.get('stt_route'),
                'own_key': policy.get('provider_reason') == 'byok',
                'order_key': f"{binding.get('segment_ids', (key,)).index(key):04d}",
                'duration': seconds(after['duration_seconds']),
            },
            instant={'capture_at': instant(after['capture_at'])},
        )
    if state == 'leased' and after.get('token') != before.get('token'):
        yield record(
            'lease',
            'leased',
            shared={'attempt': after['attempt']},
            issued=_issued(lease=after['token']),
            duration={'lease_s': seconds(after['lease_until'] - now)},
            instant={'issued_at': instant(now), 'expires_at': instant(after['lease_until'])},
        )
    if state == 'result_ready' and previous != state:
        result = after.get('result') or {}
        yield record(
            'complete',
            'result_ready',
            shared={'outcome': result.get('outcome'), 'language_receipt_present': bool(result.get('language_receipt'))},
            issued=_issued(lease=after.get('token'), result=result.get('result_uri')),
        )
    allowance_expired = previous == 'allowance_held' and state == 'dead'
    if state in {'retry', 'quarantined', 'dead', 'dead_letter'} and previous != state and not allowance_expired:
        boundary = {'quarantined': 'quarantine', 'dead': 'dead_letter'}.get(state, state)
        available = after.get('available_at')
        yield record(
            boundary,
            {'retry': 'retry_scheduled', 'quarantine': 'held', 'dead_letter': 'dead_lettered'}[boundary],
            shared={
                'attempt': after.get('attempt'),
                'held': state != 'retry',
                'cause': after.get('dead_letter_reason') or after.get('quarantine_reason') or after.get('failure'),
            },
            issued=_issued(lease=before.get('token')),
            duration={'retry_delay_s': seconds(available - now)} if state == 'retry' and available is not None else {},
            instant=(
                {'issued_at': instant(now), 'due_at': instant(available)}
                if state == 'retry' and available is not None
                else {}
            ),
        )
    recovery_state = after.get('recovery_state')
    if recovery_state and recovery_state != before.get('recovery_state'):
        recovery = after.get('recovery') or {}
        disposition = {
            'held': 'observed',
            'cancelled': 'refused_stale',
        }.get(recovery_state, recovery_state)
        yield record(
            'recovery',
            disposition,
            shared={
                'intent_state': 'settled' if recovery_state == 'recovered' else recovery_state,
                'service': recovery.get('provider'),
            },
            issued=_issued(intent=recovery.get('token')),
        )
    if 'allowance_held' in (state, previous) and state != previous:
        if state == 'allowance_held':
            boundary, disposition = 'allowance_hold', 'held_unfunded'
        elif state == 'dead':
            boundary, disposition = 'expire', 'expired_unfunded'
        else:
            boundary, disposition = 'allowance_release', 'released'
        hold = after.get('allowance_hold') or before.get('allowance_hold') or {}
        yield record(
            boundary,
            disposition,
            shared={'generation': hold.get('generation'), 'release_index': hold.get('release_index')},
            issued=_issued(allowance=hold.get('token')),
        )


def _result(key, before, after):
    owner = after['owner_id']

    def record(boundary, disposition, **payload):
        return decision(boundary, 'unit', key, owner, disposition, **payload)

    if 'log_sequence' in after and before.get('log_sequence') != after['log_sequence']:
        yield record(
            'merge_commit',
            'committed',
            shared={
                'log_sequence': after['log_sequence'],
                'predecessor': after.get('previous_segment_id'),
                'late': bool(after.get('late_capture')),
            },
            instant={'capture_at': instant(after['capture_at'])},
        )
    state = after.get('projection_state')
    parts = after.get('projection_parts') or {}
    if state != before.get('projection_state') or parts != (before.get('projection_parts') or {}):
        boundary = {
            'persisted': 'projection_assign',
            'ready': 'projection_part',
            'completed': 'projection_part',
            'quarantine_held': 'projection_hold',
            'erased': 'purge',
        }.get(state)
        if boundary:
            projection = after.get('projection') or {}
            speech = projection.get('speech_seconds')
            yield record(
                boundary,
                {
                    'projection_assign': 'assigned',
                    'projection_part': 'appended',
                    'projection_hold': 'held',
                    'purge': 'purged',
                }[boundary],
                shared={'part_ids': sorted(parts), 'measured_s': seconds(speech) if speech is not None else None},
                issued=_issued(outbox=after.get('projection_outbox_token')),
            )


def extract(table, key, before, after, now) -> tuple[list[dict], bool]:
    """Return decisions and whether the write had a known attribution."""
    if before == after or table in BOOKKEEPING_TABLES:
        return [], True
    old, new = before or {}, after or {}
    changed = _changes(old, new)
    if after is None and table in {'jobs', 'results', 'artifacts', 'intakes', 'content'}:
        owner, _, content = key.partition('/')
        uid = old.get('owner_id', owner if content else '')
        if not uid:
            return [], False
        if table == 'artifacts':
            return [
                decision(
                    'retention_delete',
                    'unit',
                    old.get('segment_id', key),
                    uid,
                    'deleted',
                    shared={'object_class': old.get('kind')},
                )
            ], True
        kind = 'owner' if table in {'intakes', 'content'} else 'unit'
        return [
            decision(
                'purge',
                kind,
                uid if kind == 'owner' else key,
                uid,
                'purged',
                shared={'scope': table, 'generation': old.get('privacy_generation')},
            )
        ], True
    if table == 'jobs':
        if not new.get('owner_id'):
            return [], False
        events = list(_job(key, old, new, now))
        return events, bool(
            events
            or changed <= JOB_BOOKKEEPING
            or (new.get('state') == 'committed' and old.get('state') == 'result_ready')
            or (old.get('state') == 'retry' and new.get('state') == 'ready')
        )
    if table == 'results':
        if not new.get('owner_id'):
            return [], False
        events = list(_result(key, old, new))
        return events, bool(events or changed <= RESULT_BOOKKEEPING)
    if table == 'intakes' and 'accepted_at' in new and new.get('owner_id') and new.get('content_id'):
        if 'accepted_at' in old:
            return [], changed <= {'expires_at'}
        siblings = new.get('segment_ids') or []
        return [
            decision(
                'intake',
                'upload',
                new['content_id'],
                new['owner_id'],
                'accepted' if siblings else 'cache_hit',
                issued={'job': key},
                shared={'sibling_count': len(siblings), 'ledger_outcome': 'created' if siblings else 'reused'},
            )
        ], True
    if table == 'content':
        owner, _, content = key.partition('/')
        status = new.get('status')
        events = []
        if status != old.get('status') and status == 'completed':
            events.append(
                decision(
                    'upload_complete',
                    'upload',
                    content,
                    owner,
                    status,
                    shared={'completion_state': status, 'erased_siblings': 0},
                )
            )
        if 'usage_committed_seconds' in new and new.get('usage_committed_seconds') != old.get(
            'usage_committed_seconds'
        ):
            events.append(
                decision(
                    'usage_commit',
                    'upload',
                    content,
                    owner,
                    'committed',
                    shared={'charged_s': seconds(new['usage_committed_seconds'])},
                )
            )
        return events, bool(events or (status == 'processing' and 'job_id' in new))
    if table == 'conversations' and changed == {'record_lane_owner'}:
        # Intake records account for the route pin in the same transaction.
        return [], True
    return [], False
