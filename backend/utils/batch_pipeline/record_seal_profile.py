"""Counts-only telemetry for the isolated repair child and exact-job diagnostics."""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
import time
from typing import TypedDict

from utils.batch_pipeline.record_seal_reasons import PROOF_REASONS

STAGES = ('startup', 'clients', 'proof', 'list', 'walk', 'apply')
READ_OPERATIONS = ('authorize', 'list_audio_chunks', 'key_for_owner', 'decode_source')
DECODE_STATES = ('not_reached', 'returned', 'failed')
# Listing verifies receipt metadata before any media is decoded. Keep these
# exact matches separate from the proof reasons that can permit partial finish.
_DETAILS = {
    'list_audio_chunks': {
        'regional raw-live inventory scope mismatch': 'regional_scope_mismatch',
        'regional raw-live media digest mismatch': 'regional_metadata_mismatch',
        'raw-live receipt bucket is outside configured storage': 'receipt_bucket_mismatch',
    },
    'decode_source': {
        'retained capture checksum mismatch': 'checksum_mismatch',
        'retained decoded PCM length mismatch': 'pcm_length_mismatch',
        'invalid encrypted audio frame': 'invalid_encrypted_frame',
        'truncated encrypted audio length': 'invalid_encrypted_frame',
    },
}
READ_ERRORS = (
    'ValueError',
    'KeyError',
    'TypeError',
    'AttributeError',
    'InvalidTag',
    'BatchPrivacyBlocked',
    'inventory_limit',
    'TimeoutError',
    'DeadlineExceeded',
    'ServiceUnavailable',
    'TooManyRequests',
    'ResourceExhausted',
    'Forbidden',
    'PermissionDenied',
    'PermissionError',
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


class RowProfileSnapshot(TypedDict):
    stage: str
    stage_ms: dict[str, int]
    chunks: int
    bytes: int
    metadata_reloads: int


class RowProfile:
    def __init__(self, started, progress=lambda _: None, clock=time.monotonic):
        self.clock, self.progress = clock, progress
        self.stage, self.since = 'startup', started
        self.timings: dict[str, float] = dict.fromkeys(STAGES, 0)
        self.read_failure = {}
        self.decode_status = 'not_reached'
        self.chunks = self.bytes = self.metadata_reloads = 0

    def snapshot(self) -> RowProfileSnapshot:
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
    profile = _current.get()
    try:
        yield
    except Exception as error:
        if profile is not None:
            if operation == 'decode_source':
                profile.decode_status = 'failed'
            name = type(error).__name__
            kind = name if name in READ_ERRORS else 'other'
            if type(error) is ValueError and len(error.args) == 1 and type(error.args[0]) is str:
                kind = _DETAILS.get(operation, {}).get(error.args[0], kind)
            if isinstance(error, TimeoutError) and error.args in (
                ('speaker audio listing budget exhausted',),
                ('raw capture index budget exhausted',),
                ('regional raw-live index budget exhausted',),
                ('raw capture manifest index budget exhausted',),
            ):
                kind = 'inventory_limit'
            profile.read_failure = read_failure_fields({'read_operation': operation, 'read_error_class': kind})
        raise
    else:
        if profile is not None and operation == 'decode_source':
            profile.decode_status = 'returned'


def read_failure_fields(result):
    """Allow only closed labels across the child process boundary."""
    operation, kind = result.get('read_operation'), result.get('read_error_class')
    fields = {}
    if operation in READ_OPERATIONS and (kind in READ_ERRORS or kind in _DETAILS.get(operation, {}).values()):
        fields.update(read_operation=operation, read_error_class=kind)
    if result.get('decode_status') in DECODE_STATES:
        fields['decode_status'] = result['decode_status']
    return fields


class ProofCounts:
    """One observation per attempted proof, kept entirely outside the approval plan."""

    def __init__(self):
        self.failures_by_entry = {}
        self.decode = Counter()

    @contextmanager
    def observe(self, entry_index):
        with RowProfile(time.monotonic()).install() as profile:
            try:
                yield
            finally:
                self.decode[profile.decode_status] += 1
                if profile.read_failure:
                    # Join only by position in this plan, including any earlier skipped rows.
                    self.failures_by_entry[entry_index] = profile.read_failure

    def summary(self, plan):
        entries = plan['entries']
        failures = Counter((f['read_operation'], f['read_error_class']) for f in self.failures_by_entry.values())
        reasons = Counter(entry['proof_reason'] for entry in entries if entry.get('proof_reason') in PROOF_REASONS)
        decode = dict.fromkeys(DECODE_STATES, 0)
        decode.update(self.decode)
        # Rows refused before retained_tail_proof never got a profile.
        decode['not_reached'] += len(entries) - self.decode.total()
        return {
            'proof_reasons': dict(reasons),
            'decode': decode,
            'read_failures': [
                {'read_operation': op, 'read_error_class': kind, 'count': count}
                for (op, kind), count in sorted(failures.items())
            ],
        }


def received(size):
    profile = _current.get()
    if profile is not None:
        profile.chunks += 1
        profile.bytes += size


def metadata_reload():
    profile = _current.get()
    if profile is not None:
        profile.metadata_reloads += 1
