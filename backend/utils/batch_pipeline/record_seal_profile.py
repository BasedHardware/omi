"""Row-local, counts-only telemetry. Inactive outside the isolated repair child."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import time

STAGES = ('startup', 'clients', 'proof', 'list', 'walk', 'apply')
READ_OPERATIONS = ('authorize', 'list_audio_chunks', 'key_for_owner')
READ_ERRORS = (
    'inventory_limit',
    'TimeoutError',
    'DeadlineExceeded',
    'ServiceUnavailable',
    'TooManyRequests',
    'ResourceExhausted',
    'Forbidden',
    'PermissionDenied',
    'NotFound',
    'PreconditionFailed',
    'Aborted',
    'RetryError',
    'ConnectionError',
    'ReadTimeout',
    'OSError',
    'other',
)
_current: ContextVar[RowProfile | None] = ContextVar('record_seal_profile', default=None)


class RowProfile:
    def __init__(self, started, progress=lambda _: None, clock=time.monotonic):
        self.clock, self.progress = clock, progress
        self.stage, self.since = 'startup', started
        self.timings: dict[str, float] = dict.fromkeys(STAGES, 0)
        self.read_failure = {}
        self.chunks = self.bytes = self.metadata_reloads = 0

    def snapshot(self):
        timings = dict(self.timings)
        timings[self.stage] += max(0, self.clock() - self.since)
        return {
            'stage': self.stage,
            'stage_ms': {key: min(3600000, round(value * 1000)) for key, value in timings.items()},
            'chunks': self.chunks,
            'bytes': self.bytes,
            'metadata_reloads': self.metadata_reloads,
        }

    def enter(self, stage):
        now = self.clock()
        self.timings[self.stage] += max(0, now - self.since)
        self.stage, self.since = stage, now
        self.progress(self.snapshot())

    @contextmanager
    def install(self):
        token = _current.set(self)
        try:
            yield self
        finally:
            _current.reset(token)


def enter(stage):
    profile = _current.get()
    if profile is not None:
        profile.enter(stage)


@contextmanager
def inventory_read(operation):
    """Keep the original exception and disposition. Never export provider text or row identifiers."""
    try:
        yield
    except Exception as error:
        profile = _current.get()
        if profile is not None:
            kind = type(error).__name__
            if isinstance(error, TimeoutError) and error.args in (
                ('speaker audio listing budget exhausted',),
                ('raw capture index budget exhausted',),
                ('regional raw-live index budget exhausted',),
                ('raw capture manifest index budget exhausted',),
            ):
                kind = 'inventory_limit'
            profile.read_failure = {
                'read_operation': operation,
                'read_error_class': kind if kind in READ_ERRORS else 'other',
            }
        raise


def read_failure_fields(result):
    """Allow only closed labels across the child process boundary."""
    operation, kind = result.get('read_operation'), result.get('read_error_class')
    if operation in READ_OPERATIONS and kind in READ_ERRORS:
        return {'read_operation': operation, 'read_error_class': kind}
    return {}


def received(size):
    profile = _current.get()
    if profile is not None:
        profile.chunks += 1
        profile.bytes += size


def metadata_reload():
    profile = _current.get()
    if profile is not None:
        profile.metadata_reloads += 1
