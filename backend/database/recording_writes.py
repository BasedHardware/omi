"""Recording authority for conversation updates."""

import logging
from contextvars import ContextVar
from typing import Literal

logger = logging.getLogger(__name__)
admission: ContextVar[tuple[str, str] | None] = ContextVar('reprocess_admission', default=None)


class SourceChanged(Exception):
    """Finish the claim without publishing a result."""


def recording_refused(
    row: dict[str, object], reason: Literal['claim', 'before_model', 'processing', 'upsert', 'patch']
) -> bool:
    if not row.get('recording'):
        return False
    logger.info('event=recording_write_refused reason=%s', reason)
    return True
