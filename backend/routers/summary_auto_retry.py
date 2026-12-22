"""Internal Scheduler entrypoint for the automatic summary retry sweep (SCA-6950)."""

import concurrent.futures
import logging

from fastapi import APIRouter, Depends, Response
from google.api_core.exceptions import GoogleAPIError

from database.firestore_read_origin import read_origin
from routers.pending_work import run_claimed_retry
from utils.cloud_tasks import verify_cloud_tasks_oidc
from utils.conversations.summary_auto_retry import run_pass

router = APIRouter()


@router.post('/v2/summary-auto-retry/sweep', include_in_schema=False)
@read_origin('job:summary_auto_retry_sweep')
async def sweep_summary_auto_retry(response: Response, _retry_count: int = Depends(verify_cloud_tasks_oidc)):
    try:
        counts = await run_pass(run_claimed_retry)
    except (GoogleAPIError, concurrent.futures.TimeoutError, TimeoutError) as error:
        # A failed claim scan made no progress: report the dependency outage. Other defects stay 500.
        logging.getLogger(__name__).warning(
            'event=summary_auto_retry_sweep outcome=error exception_type=%s', type(error).__name__
        )
        response.status_code = 503
        return {'error': 1}
    if (counts.get('failed') or counts.get('error')) and not counts.get('succeeded'):
        response.status_code = 503
    return counts
