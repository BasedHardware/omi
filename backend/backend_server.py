"""Image entrypoint for the shared backend and backend-sync."""

import os

from config.backend_sync_workers import STAGING_SYNC_SERVICE
from omi_logging import configure_logging

configure_logging(os.environ.get('K_SERVICE') or 'backend', default_format='text', access_policy='platform')


def main() -> None:
    if os.environ.get('K_SERVICE') == STAGING_SYNC_SERVICE:
        from utils.staging_fence import StagingFenceError, assert_staging_isolation, is_staging

        if not is_staging():
            raise StagingFenceError([('deployment', 'OMI_DEPLOYMENT')])
        assert_staging_isolation()
    # Exec keeps uvicorn as PID 1, so it receives the platform's signals directly.
    os.execvp(
        'uvicorn',
        [
            'uvicorn',
            'main:app',
            '--host',
            '0.0.0.0',
            '--port',
            '8080',
            '--loop',
            'uvloop',
            '--timeout-graceful-shutdown',
            '60',
        ],
    )


if __name__ == '__main__':
    main()
