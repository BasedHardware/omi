"""Read-only candidate policy for the SCA-6168 provider-to-GPU replay."""

from utils.batch_pipeline import vendor_route_contracts as contracts
from utils.batch_pipeline.provider_stt import RUNNING, VENDOR_HELD, attempts_of
from utils.batch_pipeline.provider_stt_admission import PENDING
from utils.observability.reasons import VendorAttemptOutcome

DEADLINE_SECONDS = 120
UNAMBIGUOUS_REFUSALS = frozenset({VendorAttemptOutcome.RATE_LIMITED, VendorAttemptOutcome.CREDIT_REFUSAL})


def decision(job, *, intent_at, now, gpu_reservation_available):
    """A simulated GPU reservation is an input, never taken by shadow."""
    route = job.get('stt_route') or {}
    binding = job.get('projection_binding') or {}
    if (
        not job.get('native_finish_identity')
        or not binding.get('native_record')
        or binding.get('partial_record')
        or route.get('stt_route') != 'provider'
        or route.get('provider_reason') != 'none'
        or route.get('provider_service') != 'soniox'
        or not contracts.route_capable(contracts.GPU, route.get('language'))
    ):
        return 'ineligible'
    if intent_at is None or now < intent_at + DEADLINE_SECONDS:
        return 'before_deadline'
    attempts = attempts_of(job)
    if job.get('result') or any(attempt.outcome in contracts.SUCCESS_OUTCOMES for attempt in attempts):
        return 'result_won'
    if job['state'] == RUNNING or any(attempt.outcome not in UNAMBIGUOUS_REFUSALS for attempt in attempts):
        # No result artifact only proves we have no artifact. Timeout and
        # abandonment cannot certify that the vendor didn't accept the audio.
        if sum(attempt.billable for attempt in attempts) >= contracts.MAX_BILLABLE_ATTEMPTS:
            return 'attempts_exhausted'
        return 'reconcile_required'
    if len(attempts) >= contracts.MAX_ATTEMPT_RECORDS:
        return 'attempts_exhausted'
    if job['state'] not in {PENDING, VENDOR_HELD}:
        return 'owner_lost'
    return 'candidate' if gpu_reservation_available else 'gpu_budget_unavailable'


def attempt_key(segment_id, job):
    """One proposed GPU reservation per Finish revision and immutable unit."""
    intent = job['native_finish_identity']
    return (intent['job_id'], intent['revision'], segment_id, 'gpu')
