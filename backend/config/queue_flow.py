"""Logical queue vocabulary. Holds have a release owner and a review date or ruling."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Queue:
    owner: str = 'goal-pipeline'
    window_hours: int = 6
    growth_floor: int = 100
    # Existing census stock. Use its observation clock to reject stale replicas.
    stock: str | None = None


@dataclass(frozen=True)
class Hold:
    name: str
    owner: str
    release_path: str
    review_by: date | None = None
    kept_by_ruling: str | None = None


EVENTS = frozenset({'in', 'done', 'noop', 'parked', 'released'})
DRAIN_DISPOSITIONS = frozenset({'done', 'retired', 'deleted', 'released', 'dead_letter'})
DRAIN_AGE_BUCKETS = (
    1,
    10,
    60,
    300,
    900,
    3600,
    10800,
    21600,
    43200,
    86400,
    172800,
    345600,
    604800,
    1209600,
    2592000,
    5184000,
    7776000,
)
QUEUES = {
    'record_wal_handoff': Queue(),
    'record_seal': Queue(),
    'cap_hold': Queue(),
    'processing_backlog': Queue(),
    'processing_backlog_choices': Queue(),
    'sync_redrive_required': Queue(),
    'sync_backfill_pending': Queue(),
    'sync_dead_letters': Queue(),
    'batch_jobs': Queue(growth_floor=20_000, stock='batch:ready_runnable'),
    'batch_result_ready': Queue(growth_floor=20_000),
    'batch_backlog_release': Queue(window_hours=1, growth_floor=5_000),
    'batch_quarantine': Queue(growth_floor=20_000),
    'batch_recovery': Queue(growth_floor=20_000),
    'batch_allowance': Queue(),
    'batch_projection': Queue(growth_floor=20_000, stock='batch_projection:ready'),
    'provider_stt_outbox': Queue(growth_floor=20_000),
    'speaker_final_pass': Queue(stock='speaker_outbox:open'),
    'pipeline_ledger': Queue(stock='pipeline_ledger:capturing'),
    'privacy_late_erasure': Queue(),
    'conversation_finalization': Queue(),
    'finalization_dead_letters': Queue(window_hours=1, growth_floor=10),
    'record_projection_rebuild': Queue(growth_floor=5_000, stock='record_projection_rebuild:pending'),
    'demand': Queue(),
    'conversations_v3': Queue(),
    'enrichment_outbox': Queue(growth_floor=5_000, stock='enrichment_outbox:pending'),
    'summary_debt': Queue(),
    'memory_outbox': Queue(window_hours=3, growth_floor=5_000, stock='memory_outbox:pending'),
    'vector_repair_outbox': Queue(stock='vector_repair_outbox:active'),
    'dream_due': Queue(stock='dream_due:ready'),
    'dream_dirty': Queue(),
    'candidate_integration_outbox': Queue(),
    'task_recurrence_inbox': Queue(),
    'transcript_part_retirement': Queue(),
    'frame_deletion_outbox': Queue(stock='frame_deletion_outbox:pending'),
    'conversation_batch_purge': Queue(stock='conversation_batch_purge:ready'),
    'conversation_erasure': Queue(),
}

# Native Cloud Tasks queue IDs in the production project; no per-task instrumentation.
TASK_QUEUES = (
    'account-deletion',
    'audio-merge',
    'batch-quarantine-recovery',
    'conversation-erasure',
    'conversation-finalization',
    'conversations-v3',
    'conversations-v3-backfill',
    'conversations-v3-memory',
    'conversations-v3-summary',
    'conversations-v3-user',
    'enrichment',
    'enrichment-first-week',
    'enrichment-fresh',
    'import-jobs',
    'provider-stt',
    'superwall-first-report',
    'sync-backfill',
    'sync-jobs',
    'sync-backfill-fresh',
    'sync-jobs-fresh',
)
for task_queue in TASK_QUEUES:
    QUEUES['tasks-' + task_queue] = Queue(growth_floor=500)

# These parked stocks have no runnable obligation until the destination queue admits one.
HOLD_ONLY = frozenset({'cap_hold', 'batch_allowance', 'processing_backlog', 'finalization_dead_letters'})
HOLDS = (
    Hold(
        'free_cap',
        'goal-pipeline',
        'backend/database/cap_hold_redrive.py',
        kept_by_ruling='David 2026-12-03 keep free cap holds',
    ),
    Hold('paid_cap', 'goal-pipeline', 'backend/utils/sync/cap_hold_redrive.py', date(2026, 12, 10)),
    Hold('allowance', 'goal-pipeline', 'backend/docs/runbooks/batch-allowance-parking.md', date(2026, 12, 10)),
    Hold('provider_policy', 'goal-pipeline', 'backend/database/outbox_provider_stt.py', date(2026, 12, 10)),
    Hold('staged_transcript', 'goal-pipeline', 'backend/utils/batch_pipeline/backlog_release.py', date(2026, 12, 7)),
    Hold('quarantine', 'goal-pipeline', 'backend/utils/batch_pipeline/CONTRACT.md', date(2026, 12, 10)),
    Hold('enrichment_age_gate', 'goal-pipeline', 'backend/scripts/unpark_enrichment_age_gate.py', date(2026, 12, 10)),
)
