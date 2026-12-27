"""Count silent list and search omissions only on the public read that made them."""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

from database import transcript_multipart
from utils.metrics import OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL

Site = Literal['home', 'folder', 'developer', 'chat', 'mcp_search', 'mcp_rest_search']
_site: ContextVar[Site | None] = ContextVar('transcript_omission_site', default=None)


@contextmanager
def reader(site: Site):
    """Carry the site through the shared list and batch decryption decorators."""
    token = _site.set(site)
    try:
        yield
    finally:
        _site.reset(token)


def record(error: Exception) -> None:
    site = _site.get()
    if site is None:
        return
    cause = error.__cause__
    OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL.labels(
        site=site,
        reason=(
            'missing'
            if isinstance(cause, transcript_multipart.MissingTranscriptPart)
            else 'mismatch' if isinstance(cause, transcript_multipart.TranscriptPartMismatch) else 'undecodable'
        ),
    ).inc()
