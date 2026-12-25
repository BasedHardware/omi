"""Independent Cloud Run Job entrypoint for frame-request retention."""

from __future__ import annotations

import json
import logging
import os

import firebase_admin

from database.firestore_read_origin import read_origin
from services.frame_request_retention import run_frame_request_retention_maintenance
from utils.env_loader import firebase_admin_options
from utils.logging_config import quiet_http_client_loggers

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def _init_firebase() -> None:
    service_account_json = os.getenv("SERVICE_ACCOUNT_JSON")
    if service_account_json:
        credentials = firebase_admin.credentials.Certificate(json.loads(service_account_json))
        firebase_admin.initialize_app(credentials, options=firebase_admin_options())  # type: ignore[reportUnknownMemberType]
    else:
        firebase_admin.initialize_app(options=firebase_admin_options())  # type: ignore[reportUnknownMemberType]


@read_origin('job:frame_request_retention')
def main() -> None:
    quiet_http_client_loggers()
    _init_firebase()
    logger.info("Starting frame-request-retention-job...")
    result = run_frame_request_retention_maintenance()
    if result["accounts_with_errors"]:
        raise RuntimeError(
            "frame-request-retention-job completed with "
            f"{result['accounts_with_errors']} account error(s); retry queue persisted"
        )


if __name__ == "__main__":
    main()
