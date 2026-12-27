"""Count silent list and search omissions only on the public read that made them."""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal, get_args

from pydantic import ValidationError

from database import transcript_multipart
from utils.metrics import OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL

Site = Literal[
    'home',
    'folder',
    'developer',
    'chat',
    'search',
    'export',
    'mcp_batch',
    'mcp_list',
    'mcp_rest_list',
    'mcp_search',
    'mcp_rest_search',
]
_site: ContextVar[Site | None] = ContextVar('transcript_omission_site', default=None)

# The alert compares a counter with its own past, so each series starts at zero.
for _each_site in get_args(Site):
    OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL.labels(site=_each_site, reason='missing')
    OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL.labels(site=_each_site, reason='mismatch')
    OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL.labels(site=_each_site, reason='undecodable')
    OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL.labels(site=_each_site, reason='invalid_row')


@contextmanager
def reader(site: Site):
    """Carry the site through the shared list and batch decryption decorators."""
    token = _site.set(site)
    try:
        yield
    finally:
        _site.reset(token)


def record_undecodable(site: Site | None) -> None:
    site = site or _site.get()
    if site is None:
        return
    OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL.labels(site=site, reason='undecodable').inc()


def record_invalid_row(site: Site, error: Exception) -> None:
    """Classify validation failures without exporting inputs, identifiers or field names."""
    transcript = isinstance(error, ValidationError) and any(
        item['loc'][:1] == ('transcript_segments',) for item in error.errors(include_input=False)
    )
    OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL.labels(
        site=site, reason='undecodable' if transcript else 'invalid_row'
    ).inc()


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
