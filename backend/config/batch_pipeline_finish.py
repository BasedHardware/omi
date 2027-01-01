"""Process settings for priority dispatch at native Finish admission."""

import os

from config.refactor_modes import default_on


def priority_finish_enabled() -> bool:
    return default_on('OMI_PRIORITY_FINISH_ENABLED')


def finish_socket_path() -> str:
    """Local apid transport for the first attempt only. The admitted route survives its absence."""
    return os.getenv('OMI_FINISH_SOCKET', '').strip()
