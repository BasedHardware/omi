"""Dedicated batch scheduler indexes, including admissible capacity counts."""

from database.firestore_query_types import FirestoreIndexField, FirestoreIndexRequirement


def _asc(field):
    return FirestoreIndexField(field, order='ASCENDING')


def _desc(field):
    return FirestoreIndexField(field, order='DESCENDING')


BATCH_PIPELINE_INDEX_REQUIREMENTS = (
    *(
        FirestoreIndexRequirement(
            f'batch_pipeline_{stage}_ready_age',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            tuple(_asc(field) for field in ('priority', 'state', 'enqueued_at', '__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_{name}', f'batch_pipeline_{stage}_jobs', 'COLLECTION', tuple(_asc(f) for f in fields)
        )
        for stage in ('prod', 'dev')
        for name, fields in (
            ('idle_ready_page', ('priority', 'state', '__name__')),
            ('idle_owner_processing', ('owner_key', 'priority', 'state', '__name__')),
            ('idle_ready_staged', ('priority', 'state', 'audio_staged_at', '__name__')),
            ('idle_legacy_capture_count', ('state', 'capture_at', '__name__')),
            ('idle_bad_clock', ('state', 'idle_clock_check_at', '__name__')),
            ('idle_bad_clock_ready', ('priority', 'state', 'idle_clock_check_at', '__name__')),
        )
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_projection_outbox_due',
            f'batch_pipeline_{stage}_results',
            'COLLECTION',
            tuple(_asc(field) for field in ('projection_outbox_kind', 'projection_outbox_due_at', '__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_protected_{"ready" if ready else "retry"}',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('compute_decision.outcome'))
            + ((_asc('owner_key'), _asc('priority')) if ready else ())
            + (_desc('capture_at'), _desc('segment_id'), _desc('__name__')),
        )
        for stage in ('prod', 'dev')
        for ready in (False, True)
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_projection_followup_due',
            f'batch_pipeline_{stage}_results',
            'COLLECTION',
            tuple(
                _asc(field) for field in ('projection_state', 'projection_followup_due_at', 'committed_at', '__name__')
            ),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_allowance_owners',
            f'batch_pipeline_{stage}_allowance_holds',
            'COLLECTION',
            (_asc('active'), _asc('check_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_allowance_{"owner" if owner else "all"}',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'),)
            + ((_asc('owner_key'),) if owner else ())
            + (_asc('capture_at'), _asc('segment_id'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
        for owner in (False, True)
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_allowance_migration',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('compute_decision.outcome'), _asc('compute_decision.reason'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_delivered_share_cohort',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('enqueued_at')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_ready_owners',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            tuple(_asc(field) for field in ('state', 'merge_pending', 'owner_key', '__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_ready_owners_ceiling',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('merge_pending'), _desc('owner_key'), _desc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_fresh_guard_{"pending" if pending else "total"}',
            f'batch_pipeline_{stage}_results',
            'COLLECTION',
            (_asc('fresh_capture'),)
            + ((_asc('projection_state'),) if pending else ())
            + (_asc('committed_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
        for pending in (False, True)
    ),
    # Repair keeps the existing ascending index for result-ready consumers and rollback.
    FirestoreIndexRequirement(
        'batch_pipeline_prod_record_repair_newest',
        'batch_pipeline_prod_jobs',
        'COLLECTION',
        (_asc('state'), _desc('enqueued_at'), _desc('__name__')),
    ),
    FirestoreIndexRequirement(
        'batch_pipeline_prod_record_repair_deadline',
        'batch_pipeline_prod_jobs',
        'COLLECTION',
        (_asc('state'), _asc('record_dead_letter_deadline_at'), _asc('__name__')),
    ),
    FirestoreIndexRequirement(
        'record_seal_repair_newest_completed',
        'conversations',
        'COLLECTION_GROUP',
        (_asc('record_lane_owner'), _asc('status'), _desc('finished_at'), _desc('__name__')),
    ),
    # Shared by result-ready draining and oldest-first record-pending repair.
    # Moved from sync_pipeline_indexes; retain its existing registry identity.
    *(
        FirestoreIndexRequirement(
            f'{namespace}_result_ready',
            f'{namespace}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('enqueued_at'), _asc('__name__')),
        )
        for namespace in ('batch_pipeline_prod', 'batch_pipeline_dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{namespace}_seal_pending_finished',
            f'{namespace}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('record_snapshot.finished_at'), _asc('__name__')),
        )
        for namespace in ('batch_pipeline_prod', 'batch_pipeline_dev')
    ),
    # Newest-first operator discovery for the reversible no-speech terminal.
    # Equality on owner/status, then the capture clock descending.
    FirestoreIndexRequirement(
        'record_no_speech_newest',
        'conversations',
        'COLLECTION_GROUP',
        (_asc('record_lane_owner'), _asc('status'), _desc('created_at'), _desc('__name__')),
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_ramp_owner_load',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('owner_id'), _asc('enqueued_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_ready_predecessor',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('owner_key'), _asc('priority'), _asc('state'), _asc('next'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_capacity_ready',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (
                _asc('priority'),
                _asc('state'),
                _asc('merge_pending'),
                _asc('compute_decision.outcome'),
                _asc('available_at'),
                _asc('__name__'),
            ),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_live_ready_{name}',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            tuple(
                _asc(field)
                for field in ('state', 'merge_pending', 'compute_decision.outcome', *query_fields, '__name__')
            ),
        )
        for stage in ('prod', 'dev')
        for name, query_fields in (
            ('due', ('available_at',)),
            ('capture', ('capture_at', 'duration_seconds', 'available_at')),
            ('capture_count', ('available_at', 'capture_at', 'duration_seconds')),
            ('untrusted_count', ('capture_time_trust', 'available_at', 'capture_at', 'duration_seconds')),
        )
    ),
    # 2-hour timeliness alarm: committed units whose projection receipt is quarantined (job recovery_state held).
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_timeliness_assignment_held',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('recovery_state'), _asc('enqueued_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    # The fresh recovery window starts when a worker refuses the unit, even after a long GPU wait.
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_fresh_worker_refusals',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('recovery_state'), _asc('quarantined_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    # Current replacement-object clock; legacy objects reuse the enqueue index.
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_staged_input_age',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('recovery_state'), _asc('audio_staged_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    # Additive expiry markers retain the legacy quarantine_held state.
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_projection_expired_age',
            f'batch_pipeline_{stage}_results',
            'COLLECTION',
            (_asc('held_expired_reason'), _asc('projection_state'), _asc('committed_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    # Its terminal_empty count: failed held, empty_asr, no measured held VAD speech.
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_timeliness_terminal_empty',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (
                _asc('state'),
                _asc('recovery_state'),
                _asc('recovery.failure.reason'),
                _asc('measured_held_vad_speech_seconds'),
                _asc('enqueued_at'),
                _asc('__name__'),
            ),
        )
        for stage in ('prod', 'dev')
    ),
    # W3 census (SCA-1921 / SCA-2119): production only.
    #
    # The exporter reads exactly one collection per stock, so census composites
    # are declared for the `prod` stage alone. Dev-stage rows are excluded from
    # production totals (their collections are served by the app's own
    # stage-paired declarations below/above, not by this census).
    FirestoreIndexRequirement(
        'prod_batch_census_settled_not_delivered',
        'batch_pipeline_prod_jobs',
        'COLLECTION',
        (_asc('state'), _asc('provider_intent.settled_at'), _asc('__name__')),
    ),
    # Fresh-capture wait gauge per state; fresh_capture is stamped at admission.
    FirestoreIndexRequirement(
        'prod_batch_census_fresh_oldest',
        'batch_pipeline_prod_jobs',
        'COLLECTION',
        (_asc('state'), _asc('fresh_capture'), _asc('enqueued_at'), _asc('__name__')),
    ),
    # Provider outbox census oldest age and the 31-day custody leg.
    FirestoreIndexRequirement(
        'prod_batch_census_provider_outbox_created',
        'batch_pipeline_prod_provider_stt_outbox',
        'COLLECTION',
        (_asc('state'), _asc('created_at'), _asc('__name__')),
    ),
    # Runnable-vs-parked provider stock; due_at is the wake clock.
    FirestoreIndexRequirement(
        'prod_batch_census_provider_outbox_due',
        'batch_pipeline_prod_provider_stt_outbox',
        'COLLECTION',
        (_asc('state'), _asc('due_at'), _asc('__name__')),
    ),
    # Census oldest-row reads order each production stock by its own clock, so
    # every (state, clock) pair the registry declares needs its own composite.
    # Declarative only: code never creates these in production.
    FirestoreIndexRequirement(
        'prod_batch_census_jobs_superseded',
        'batch_pipeline_prod_jobs',
        'COLLECTION',
        (_asc('state'), _asc('superseded_at'), _asc('__name__')),
    ),
    # Recovery-intent census: recovery_state equality ordered by acceptance.
    FirestoreIndexRequirement(
        'prod_batch_census_recovery_age',
        'batch_pipeline_prod_jobs',
        'COLLECTION',
        (_asc('recovery_state'), _asc('enqueued_at'), _asc('__name__')),
    ),
    # GPU-capacity overflow pump (SCA-5986): stamped, never-offered ready units, oldest first.
    # Only stamped units carry ``overflow_due_at``, so the index holds nothing else.
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_overflow_aged_ready',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('compute_decision.outcome'), _asc('overflow_due_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    # Ready split: runnable (unattempted/allowed) ordered by acceptance, and
    # parked holds ordered by the refusal clock. Two stocks, two composites,
    # because Firestore requires an inequality field to lead the ordering and a
    # split expressed as one filtered query would poison the oldest age.
    *(
        FirestoreIndexRequirement(
            f'prod_batch_census_ready_{name}',
            'batch_pipeline_prod_jobs',
            'COLLECTION',
            (_asc('state'), _asc('compute_decision.outcome'), _asc(field), _asc('__name__')),
        )
        for name, field in (('runnable', 'enqueued_at'), ('parked', 'compute_decision.at'))
    ),
    # Allowance/budget holds: equality on the decision outcome, a bounded
    # reason set, then the decision clock. The count and the oldest age use the
    # same composite; ``in`` on a leading field is served by this ordering.
    FirestoreIndexRequirement(
        'prod_batch_census_compute_hold',
        'batch_pipeline_prod_jobs',
        'COLLECTION',
        (
            _asc('compute_decision.outcome'),
            _asc('compute_decision.reason'),
            _asc('compute_decision.at'),
            _asc('__name__'),
        ),
    ),
    FirestoreIndexRequirement(
        'prod_batch_census_compute_hold_admission_age',
        'batch_pipeline_prod_jobs',
        'COLLECTION',
        (
            _asc('compute_decision.outcome'),
            _asc('compute_decision.reason'),
            _asc('enqueued_at'),
            _asc('__name__'),
        ),
    ),
    # Enrichment outbox: the whole collection is one stock (no filter), and the
    # two durable sub-stocks filter on a boolean before the acceptance clock.
    *(
        FirestoreIndexRequirement(
            f'enrichment_outbox_{name}',
            'sync_reprocess_outbox',
            'COLLECTION',
            (_asc(field), _asc('first_pending_at'), _asc('__name__')),
        )
        for name, field in (('parked', 'age_gate_parked'), ('sync_hold', 'sync_hold'))
    ),
    # Live admission and the later ledger stages, collection-group scoped.
    FirestoreIndexRequirement(
        'pipeline_ledger_group_stage_admitted_at',
        'pipeline_ledger',
        'COLLECTION_GROUP',
        (_asc('stage'), _asc('admitted_at'), _asc('__name__')),
    ),
    # Allowance-held and exhausted-allowance retry staging-input age streams.
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_staged_allowance_audio_age',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('audio_staged_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_staged_allowance_retry_{clock}',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (
                _asc('compute_decision.outcome'),
                _asc('compute_decision.reason'),
                _asc('state'),
                _asc(field),
                _asc('__name__'),
            ),
        )
        for stage in ('prod', 'dev')
        for clock, field in (('enqueue', 'enqueued_at'), ('audio', 'audio_staged_at'))
    ),
    FirestoreIndexRequirement(
        'prod_batch_staged_allowance_dead_enqueue',
        'batch_pipeline_prod_jobs',
        'COLLECTION',
        (
            _asc('dead_letter_reason'),
            _asc('input_expiring_leg'),
            _asc('state'),
            _asc('enqueued_at'),
            _asc('__name__'),
        ),
    ),
    # Age-deleted (session-staging/) held-input oldest age streams; sparse on input_age_deleted=True.
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_staged_input_deleted_age',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('recovery_state'), _asc('input_age_deleted'), _asc('enqueued_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_staged_allowance_deleted_age',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (_asc('state'), _asc('input_age_deleted'), _asc('enqueued_at'), _asc('__name__')),
        )
        for stage in ('prod', 'dev')
    ),
    *(
        FirestoreIndexRequirement(
            f'{stage}_batch_staged_allowance_retry_deleted_age',
            f'batch_pipeline_{stage}_jobs',
            'COLLECTION',
            (
                _asc('state'),
                _asc('compute_decision.outcome'),
                _asc('compute_decision.reason'),
                _asc('input_age_deleted'),
                _asc('enqueued_at'),
                _asc('__name__'),
            ),
        )
        for stage in ('prod', 'dev')
    ),
)

# SCA-6847 (David approval 2026-12-19): single-field index exemptions for never-queried
# payload/metadata fields on batch_pipeline_*_jobs (>=25.6 GiB/d index weight). Exempting
# single-field indexes never affects any composite index declared above.
BATCH_PIPELINE_JOB_FIELD_EXEMPTIONS: tuple[tuple[str, str], ...] = (
    # Lease observations are projected from an existing owner index.
    ('batch_pipeline_prod_jobs', 'packing_observation'),
    ('batch_pipeline_dev_jobs', 'packing_observation'),
    # Read by document ID or projection only. Keep projection_binding indexed for
    # enrichment redrive's equality filter on projection_binding.target_conversation_id.
    ('batch_pipeline_prod_jobs', 'policy'),
    ('batch_pipeline_prod_jobs', 'policy_parts'),
    *(
        (collection_group, field_path)
        for collection_group in ('batch_pipeline_prod_jobs', 'batch_pipeline_dev_jobs')
        for field_path in (
            'audio_uri',
            'audio_lid',
            'capture_coverage_runs',
            'capture_source_conversation_id',
            'claim_token',
            'journal_generation',
            'language_receipt_enabled',
            'lease_token',
            'live_receipt_overlap_samples',
            'live_receipt_proof',
            'receipt_clock_group',
            'repair_lineage',
            'silence_disposition',
            'source_alias_of',
            'source_conversation_ids',
            'source_reuse_key',
            'terminal_disposition',
            'timing_store',
            'transcription_preferences',
            'unit_kind',
        )
    ),
)
