"""Translate committed logical row transitions into batch decision records."""

from .canonical import seconds
from .records import decision

# Scheduler, discovery and projection scheduling state has no durable effect of
# its own. Restrict exceptions to known tables or known bookkeeping fields.
BOOKKEEPING_TABLES = frozenset(
    {'owners', 'queues', 'control', 'pull_claims', 'gpus', 'allowance_owners', 'merge_holds', 'backlog_release'}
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
                'kind': after.get('unit_kind', 'conversation'),
                'priority': after.get('admitted_priority', after.get('priority')),
                'privacy_generation': after.get('privacy_generation'),
                'route': policy.get('stt_route'),
                'own_key': policy.get('provider_reason') == 'byok',
                'order_key': key,
            },
            issued=_issued(job=binding.get('job_id')),
            duration={'duration_s': seconds(after['duration_seconds'])},
            instant={'capture_at': after['capture_at']},
        )
    if state == 'leased' and after.get('token') != before.get('token'):
        yield record(
            'lease',
            'leased',
            shared={'attempt': after['attempt']},
            issued=_issued(lease=after['token']),
            duration={'lease_s': seconds(after['lease_until'] - now)},
            instant={'issued_at': now, 'lease_until': after['lease_until']},
        )
    if state == 'result_ready' and previous != state:
        result = after.get('result') or {}
        yield record(
            'complete',
            'result_ready',
            shared={'outcome': result.get('outcome'), 'language_receipt_present': bool(result.get('language_receipt'))},
            issued=_issued(lease=after.get('token'), result=result.get('result_uri')),
        )
    if state in {'retry', 'quarantined', 'dead_letter'} and previous != state:
        boundary = {'quarantined': 'quarantine'}.get(state, state)
        available = after.get('available_at')
        yield record(
            boundary,
            state,
            shared={'attempt': after.get('attempt'), 'held': state == 'quarantined'},
            issued=_issued(lease=before.get('token')),
            duration={'retry_delay_s': seconds(available - now)} if state == 'retry' and available is not None else {},
        )
    if after.get('recovery_state') != before.get('recovery_state'):
        recovery = after.get('recovery') or {}
        yield record(
            'recovery',
            after['recovery_state'],
            shared={'intent_state': after['recovery_state'], 'service': recovery.get('service')},
            issued=_issued(intent=recovery.get('token')),
        )
    if 'allowance_held' in (state, previous) and state != previous:
        boundary = 'allowance_hold' if state == 'allowance_held' else 'allowance_release'
        hold = after.get('allowance_hold') or before.get('allowance_hold') or {}
        yield record(
            boundary,
            state,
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
            instant={'capture_at': after['capture_at']},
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
                state,
                shared={'part_ids': sorted(parts)},
                issued=_issued(outbox=after.get('projection_outbox_token')),
                duration={'speech_s': seconds(speech)} if speech is not None else {},
            )


def extract(table, key, before, after, now) -> tuple[list[dict], bool]:
    """Return decisions and whether the write had a known attribution."""
    if before == after or table in BOOKKEEPING_TABLES:
        return [], True
    old, new = before or {}, after or {}
    changed = _changes(old, new)
    if after is None and table in {'jobs', 'results', 'artifacts', 'intakes', 'content'}:
        owner, _, content = key.partition('/')
        kind = 'upload' if table in {'intakes', 'content'} else 'unit'
        boundary = 'retention_delete' if table == 'artifacts' else 'purge'
        row = decision(
            boundary,
            kind,
            old.get('content_id', content or key),
            old.get('owner_id', owner if content else ''),
            'deleted',
            shared={'scope': table, 'generation': old.get('privacy_generation')},
        )
        return [row], bool(row['key']['owner'])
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
                shared={'sibling_count': len(siblings), 'ledger_outcome': 'processing' if siblings else 'completed'},
            )
        ], True
    if table == 'content':
        owner, _, content = key.partition('/')
        status = new.get('status')
        if status != old.get('status') and status == 'completed':
            return [
                decision('upload_complete', 'upload', content, owner, status, shared={'completion_state': status})
            ], True
        return [], status == 'processing' and 'job_id' in new
    if table == 'conversations' and changed == {'record_lane_owner'}:
        owner, _, conversation = key.partition('/')
        return [
            decision(
                'record_seal',
                'conversation',
                conversation,
                owner,
                'assigned',
                shared={'seal': new['record_lane_owner']},
            )
        ], True
    return [], False
