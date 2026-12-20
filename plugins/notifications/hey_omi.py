"""Notifications plugin status routes.

The "Hey Omi" question webhook (POST /notifications/webhook) was retired after
14 days of production logs showed no traffic. The routes below remain because
plugins/main.py serves this module's health check at /health.
"""

import logging
import os
import time

from fastapi import APIRouter, HTTPException

logger = logging.getLogger(__name__)

start_time = time.time()

router = APIRouter(prefix="/notifications", tags=["notifications"])


def get_openai_api_key() -> str:
    return os.getenv('OPENAI_API_KEY', '').strip()


def get_omi_credentials() -> tuple:
    """Return the OMI app credentials as (app_id, app_secret)."""
    return os.getenv('HEY_OMI_APP_ID', '').strip(), os.getenv('HEY_OMI_APP_SECRET', '').strip()


@router.get('/health')
async def health():
    app_id, _ = get_omi_credentials()
    return {
        "status": "healthy",
        "service": "notifications",
        "configured": bool(app_id and get_openai_api_key()),
    }


@router.get('/webhook/setup-status')
async def setup_status():
    try:
        app_id, app_secret = get_omi_credentials()
        is_configured = bool(app_id and app_secret and get_openai_api_key())
        return {"is_setup_completed": True, "configured": is_configured}
    except Exception as e:
        logger.error(f"Error checking setup status: {type(e).__name__}")
        raise HTTPException(status_code=500, detail="Internal setup error")


@router.get('/status')
async def status():
    app_id, _ = get_omi_credentials()
    return {
        "uptime": time.time() - start_time,
        "configured": bool(app_id and get_openai_api_key()),
    }
