"""``omi-support-api``: the internal, IAM-only support operator service.

A separate FastAPI app in the backend image, so operator reads and writes (holds,
credits, DSAR exports, consented conversation reads) are never mounted on the
public ``main.py`` backend. It runs as its own Cloud Run service with
``--no-allow-unauthenticated``; ``ENCRYPTION_SECRET`` stays in Secret Manager and
the service, and callers get structured results only.

    python -m uvicorn support_api:app --host 0.0.0.0 --port 8080

Runbook: ``backend/docs/runbooks/support-api-cloud-run.md``.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

import firebase_admin
from fastapi import FastAPI

from database.google_credentials import prepare_google_credentials
from omi_logging import configure_logging
from routers import support_ops
from utils.env_loader import firebase_admin_options

logger = logging.getLogger(__name__)


def _initialize_firebase() -> None:
    """Firebase Admin (account resolve by email) on the runtime identity; idempotent."""

    if firebase_admin._apps:  # noqa: SLF001 - the SDK's own registry of initialized apps
        return
    prepare_google_credentials()
    firebase_admin.initialize_app(options=firebase_admin_options())


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging(os.getenv('K_SERVICE') or support_ops.SERVICE_NAME, default_format='text')
    _initialize_firebase()
    logger.info(
        'support_api started service=%s release_sha=%s',
        support_ops.SERVICE_NAME,
        os.getenv('OMI_BACKEND_RELEASE_SHA', 'unknown'),
    )
    yield


def create_app() -> FastAPI:
    # No OpenAPI or docs pages: the route list is not published even to authenticated callers.
    application = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    application.include_router(support_ops.router)
    return application


app = create_app()
