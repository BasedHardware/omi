"""Projection boundary: a committed result must become text in its conversation.

``assignment_held`` is the product's own predicate: the receipt is quarantined
and nothing automatic will move it. ``stale_in_progress_orphan`` is a row the
product's stale-recovery page returns at the manifest's ``created`` time: it has
text, it is still ``in_progress`` past the cutoff, and no finalization job owns
it. Live transcription leaves that shape behind without any batch unit, so
``observe`` cases read the seeded row and run no unit.
"""

from datetime import datetime

from testing.replay_harness.report import StageResult
from testing.replay_harness.seed import seed_case
from testing.replay_harness.stages.batch_unit import batch_unit, token, validated_events
from testing.replay_harness.stages.worker import COMMIT

EVENTS = ('persist', 'followup')
RECEIPT_STATES = frozenset({'persisted', 'ready', 'quarantined'})


def stale_orphan(case, environment, row):
    from database.stale_conversation_recovery import get_stale_recovery_page
    from services.conversation_finalization import STALE_AFTER

    if row.get('finalization_job_id') or not row.get('transcript_segments'):
        return False
    now = datetime.fromisoformat(case.manifest.created.replace('Z', '+00:00'))
    page = get_stale_recovery_page(
        environment.replay_uid, cutoff=now - STALE_AFTER, now=now, firestore_client=environment.store.client
    )
    return any(candidate['id'] == environment.replay_cid for candidate in page)


class ProjectionDriver:
    async def run(self, case, environment):
        from utils.batch_pipeline.held_terminal import assignment_held_without_recovery
        from utils.batch_pipeline.projection_hold_observability import HOLD_REASONS

        seed = case.corpus.get('projection', {})
        ref = seed_case(case, environment)
        details, job, entry, error = {}, {}, {}, None
        if seed.get('observe') is not True:
            events = validated_events(seed, EVENTS, list(EVENTS))
            committed = hasattr(environment, 'batch_unit')
            unit = batch_unit(case, environment)
            # Without a selected worker stage, reach this boundary by the ordinary route.
            error = None if committed else await unit.run('projection', COMMIT)
            unit.receipts.clear()
            error = error or await unit.run('projection', events)
            job, entry = unit.job(), unit.entry()
            details = {'events': list(unit.receipts), 'enrichment_wakes': unit.wakes}
        receipt = entry.get('projection') or {}
        row = ref.get().to_dict()
        details.update(
            receipt_state=token(receipt.get('state'), RECEIPT_STATES), has_text=bool(row.get('transcript_segments'))
        )

        def stop(reason):
            return StageResult('projection', 'stopped', reason=f'projection:{reason}', details=details)

        if error:
            return StageResult('projection', 'stopped', **error, details=details)
        if assignment_held_without_recovery(job, entry):
            return stop('assignment_held:' + token(receipt.get('hold_reason'), HOLD_REASONS))
        if not details['has_text']:
            return stop('text_not_published')
        if stale_orphan(case, environment, row):
            return stop('stale_in_progress_orphan')
        return StageResult('projection', 'pass', details=details)
