"""Container entrypoint for the fs-migrate-cdc worker: shared logging first, then serve."""

import omi_logging

omi_logging.configure_logging('fs-migrate-cdc')

from cdc.worker import main  # noqa: E402 - logging must be configured before application imports

if __name__ == '__main__':
    raise SystemExit(main())
