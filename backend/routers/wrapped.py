"""
Generate a yearly recap.
"""

from utils.generated_compute import require_generated_compute


from utils.executors import llm_executor

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import database.wrapped as wrapped_db
from database.wrapped import WrappedStatus
from utils.other import endpoints as auth
from utils.wrapped.generate_2025 import generate_wrapped_2025
import logging

logger = logging.getLogger(__name__)

router = APIRouter()


class GenerateWrappedResponse(BaseModel):
    status: str
    message: str


def _run_wrapped_generation(uid: str, year: int):
    """Run wrapped generation in background executor."""
    try:
        generate_wrapped_2025(uid, year)
    except Exception as e:
        logger.error(f"Error in wrapped generation for user {uid}: {type(e).__name__}")
        wrapped_db.update_wrapped_status(
            uid, year, WrappedStatus.ERROR, error="Failed to generate Wrapped. Please try again later."
        )


@router.post('/v1/wrapped/{year}/generate', response_model=GenerateWrappedResponse, tags=['wrapped'])
def generate_wrapped(
    year: int, uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "wrapped:generate"))
):
    """
    Start wrapped generation for a given year.

    This is idempotent:
    - If already done: returns done status (no regeneration in v1)
    - If already processing: returns processing status
    - If error or not generated: starts generation
    - If processing but stuck (no heartbeat for 15 min): restarts generation
    """
    # For now, only support 2025
    if year != 2025:
        raise HTTPException(status_code=400, detail="Only year 2025 is currently supported")

    wrapped = wrapped_db.get_wrapped(uid, year)

    # Already done - no regeneration in v1
    if wrapped and wrapped.get('status') == WrappedStatus.DONE:
        return GenerateWrappedResponse(
            status=WrappedStatus.DONE,
            message="Your Wrapped 2025 is already generated",
        )

    # Already processing - check if stuck
    if wrapped and wrapped.get('status') == WrappedStatus.PROCESSING:
        if wrapped_db.is_wrapped_stuck(wrapped):
            require_generated_compute(uid, 'wrapped_analysis', allow_byok=False)
            # Restart stuck job
            wrapped_db.reset_wrapped_for_regeneration(uid, year)
            llm_executor.submit(_run_wrapped_generation, uid, year)
            return GenerateWrappedResponse(
                status=WrappedStatus.PROCESSING,
                message="Restarting stuck generation...",
            )
        else:
            return GenerateWrappedResponse(
                status=WrappedStatus.PROCESSING,
                message="Generation is already in progress",
            )

    require_generated_compute(uid, 'wrapped_analysis', allow_byok=False)
    # Error or not generated - start fresh
    if wrapped and wrapped.get('status') == WrappedStatus.ERROR:
        wrapped_db.reset_wrapped_for_regeneration(uid, year)
    else:
        wrapped_db.create_wrapped(uid, year)

    # Start generation in background
    llm_executor.submit(_run_wrapped_generation, uid, year)

    return GenerateWrappedResponse(
        status=WrappedStatus.PROCESSING,
        message="Starting Wrapped 2025 generation...",
    )
