"""One bounded attribution per final POST answer on the sync upload routes (SCA-3376 PR-0).

``POST /v2/sync-local-files`` answered about 2.25M HTTP 503s on 2026-12-09, and
only about 9-11% of them carried a ``sync_upload_refused`` designed-refusal
record (ro-prod request logs vs stdout, 2026-12-10T03:00-03:02Z: 2,666 503s,
243 records). The remaining 503s carry no reason, so neither the refusal loop
nor its Firestore cost can be attributed. SCA-7276 already names every final
503 on ``/v2/capture-receipts/upload`` with a stdout line. Reuse that record
and emit one ``sync_upload_decision`` for other final HTTP refusals.

``utils.multipart.MultipartMaxPartSizeRoute`` wraps each POST on these routes
(multipart parsing, dependencies, decorators and handler) and calls
:meth:`Observation.finish` once with the object that became the answer, returned or
raised. The counters include:

- ``omi_sync_upload_responses_total{route,status,reason,branch,memo}``: every
  application-handled answer exactly once. ``reason`` comes from, in order, the
  bounded marker that ``capture_receipt_telemetry.mark`` put on the answer, the
  JSON body's bounded ``code`` field, and otherwise ``unknown``. A
  ``sync_batch_privacy_blocked`` 409 built from a caught ``BatchPrivacyBlocked``
  is marked, so its ``branch`` is the privacy reason (``conversation_deleted``,
  ``recording_privacy_changed``, ...) rather than ``body_code`` (#28256).
- ``omi_record_wal_handoff_rollover_total{route,outcome}``: only expired
  session mismatches, including a proven replay of a completed job. A strict
  legacy envelope prefixes the signed outcome with ``s1_`` on both routes.
  Selected unsigned requests with strict S1 evidence use ``unsigned_``.
- ``omi_sync_upload_firestore_reads_total{route,status,reason}``: the billed
  Firestore reads the request made before answering, from the request-scoped
  read trace (``utils.observability.firestore_request_reads``). Reads by
  background work after the answer are not included.

Reconcile the response counter against unsampled Cloud Run ``request_count``
for the same route and window; a gap is an answer produced outside the app
(platform, proxy). Only bounded tokens reach a label: no uid, id, header, body
text or audio. ``SYNC_UPLOAD_RESPONSE_ATTRIBUTION_ENABLED`` (ops kill, default
on) disables new decision records, counters and read tracing when off.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from prometheus_client import Counter

from utils.observability.firestore_request_reads import (
    RequestReadTrace,
    bind_request_read_trace,
    reset_request_read_trace,
)
from utils.sync import capture_receipt_telemetry as receipt
from utils.sync.capture_receipt_telemetry import MARKER_ATTR, UNKNOWN, bounded

SWITCH = 'SYNC_UPLOAD_RESPONSE_ATTRIBUTION_ENABLED'
ROUTES = frozenset({'/v2/sync-local-files', '/v2/capture-receipts/upload'})
_OFF = frozenset({'false', '0', 'off', 'no'})
# Exact statuses the upload routes answer by design; anything else folds to its class.
_STATUSES = frozenset({200, 202, 204, 400, 401, 403, 404, 409, 410, 413, 415, 422, 429, 500, 502, 503, 504})
# A JSON body larger than this is never a refusal; do not parse it for a code.
_MAX_CODE_BODY = 4096
# Fixed label set for body codes: the typed answers these routes produce today. Any other
# code is counted as ``unknown`` on branch ``body_code_unlisted`` so it can be added here.
BODY_CODES = frozenset(
    {
        'allowance_unavailable',
        'audio_decode_failed',
        'cloud_admission_refused',
        'backfill_capacity',
        'backfill_lookback_exceeded',
        'capture_clock_identity_required',
        'capture_manifest_mismatch',
        'capture_source_deleted',
        'dispatch_hold',
        'end_checkpoint_owner_mismatch',
        'fair_use_restricted',
        'invalid_capture_time',
        'invalid_file',
        'malformed_multipart',
        'record_capture_byok_conflict',
        'record_capture_conflict',
        'record_capture_pending',
        'record_capture_privacy_blocked',
        'sync_batch_privacy_blocked',
        'sync_batch_unavailable',
        'sync_content_in_progress',
        'sync_content_retry_later',
        'sync_dispatch_unavailable',
        'sync_job_cancel_disabled',
        'sync_ledger_fence_cutover',
        'sync_repair_bundle_changed',
        'sync_v1_retired',
        'too_large',
        'too_many_parts',
    }
)

# The whole reason label vocabulary: typed body codes, the live record-wait reasons
# (``live_upload.RecordUploadWait``, pinned by a test), the marked limiter and custody
# exits, and the fallbacks. ``bounded_reason`` folds anything else to ``unknown``.
REASONS = BODY_CODES | frozenset(
    {
        'accepted',
        'alias_conflict',
        'alias_write_failed',
        'artifact_lookup_failed',
        'audio_coverage_unproven',
        'content_receipt_conflict',
        'coverage_check_failed',
        'coverage_limiter_unavailable',
        'custody_begin_unavailable',
        'custody_finish_unavailable',
        'custody_not_durable',
        'owner_claim_raced',
        'owner_context_mismatch',
        'receipt_status_missing',
        'receipt_status_read_failed',
        'record_jobs_missing',
        'reservation_pending',
        'target_unresolved',
        UNKNOWN,
    }
)


def bounded_reason(token: object) -> str:
    """Closed reason vocabulary: a member of ``REASONS``, else ``unknown``."""
    return token if isinstance(token, str) and token in REASONS else UNKNOWN


RESPONSES = Counter(
    'omi_sync_upload_responses_total',
    'Final answers on the sync upload POST routes, one per request, by bounded reason (SCA-3376)',
    ('route', 'status', 'reason', 'branch', 'memo'),
)
FIRESTORE_READS = Counter(
    'omi_sync_upload_firestore_reads_total',
    'Billed Firestore reads made before the final answer on the sync upload POST routes (SCA-3376)',
    ('route', 'status', 'reason'),
)


ROLLOVER = Counter(
    'omi_record_wal_handoff_rollover_total',
    'Final answers to expired recording session mismatches by first exclusion or closed proof outcome',
    ('route', 'outcome'),
)
_ROLLOVER_REFUSALS = frozenset(
    {
        'skip_target',
        'skip_pin_or_checkpoint',
        'skip_recovery',
        'skip_routing',
        'skip_lease',
        'skip_capture_evidence',
        'skip_multipart',
        'skip_missing_binding',
        'skip_prior',
        'skip_no_jobs',
        'skip_coalesced',
        'skip_source_or_device',
        'skip_not_selected',
        'invalid_identity',
        'authority_refused',
        'inexact_match',
        'not_attested',
        'no_live_packets',
        'unsupported',
        'unmatched',
        'partial',
        'skipped_busy',
        'timed_out',
        'over_limit',
        'check_failed',
    }
)


def mark_rollover(answer: object, outcome: str, *, s1: bool = False, unsigned: bool = False) -> None:
    # A replacement response drops the marker. Keep the existing attribution untouched.
    setattr(answer, '_closed_rollover', (outcome, s1, unsigned))


def mark_capture_skip(answer: object, *, supplied: bool, verified: bool, bound: bool, parsed: bool) -> None:
    # Keep only outcomes of checks already performed. Never retain claims or a manifest.
    if bound:
        manifest = 'bound'
    elif verified:
        manifest = 'unbound'
    else:
        manifest = 'unverified' if supplied else 'absent'
    setattr(answer, '_capture_manifest_state', manifest)
    setattr(answer, '_capture_claims_state', 'parsed' if parsed else 'invalid')


def _observe_rollover(route: str, answer: Any, status: str, branch: str) -> str | None:
    marker = getattr(answer, '_closed_rollover', None)
    if marker is None:
        return None
    outcome, s1, unsigned = marker
    if status == '409' and branch == 'session_mismatch':
        if not isinstance(outcome, str) or outcome not in _ROLLOVER_REFUSALS:
            outcome = UNKNOWN
    elif (
        status != '202'
        or (
            outcome != 'replayed'
            and not (outcome == 'stored' and s1 and (not unsigned or route == '/v2/sync-local-files'))
        )
        or json.loads(answer.body).get('status') != 'completed'
    ):
        return None
    if unsigned:
        outcome = f'unsigned_{outcome}'
    elif s1:
        outcome = f's1_{outcome}'
    ROLLOVER.labels('sync' if route == '/v2/sync-local-files' else 'receipt', outcome).inc()
    return outcome


def enabled() -> bool:
    """Ops kill switch, on unless explicitly off. Read per request."""
    return os.getenv(SWITCH, 'true').strip().lower() not in _OFF


def _status(answer: Any) -> str:
    status = getattr(answer, 'status_code', None)
    if not isinstance(status, int):
        return 'exception'  # not an HTTP answer: the server turns it into a 500
    if status in _STATUSES:
        return str(status)
    return f'{status // 100}xx' if 100 <= status < 600 else 'other'


def _body_code(answer: Any) -> str | None:
    body = getattr(answer, 'body', None)
    if not isinstance(body, (bytes, bytearray)) or not body or len(body) > _MAX_CODE_BODY:
        return None
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    code = payload.get('code') if isinstance(payload, dict) else None
    token = bounded(code)
    return None if token == UNKNOWN else token


def attribute(answer: Any) -> tuple[str, str, str, str]:
    """``(status, reason, branch, memo)`` for the final answer; never raises."""
    try:
        status = _status(answer)
        marker = getattr(answer, MARKER_ATTR, None)
        if isinstance(marker, tuple) and len(marker) == 3:
            return (status, *(bounded(token) for token in marker))  # type: ignore[return-value]
        if status.startswith('2'):
            return status, 'accepted', '-', '-'
        code = _body_code(answer)
        if code is not None:
            return (
                (status, code, 'body_code', '-') if code in BODY_CODES else (status, UNKNOWN, 'body_code_unlisted', '-')
            )
        branch = 'http_exception' if hasattr(answer, 'detail') else 'unmarked'
        return status, UNKNOWN, branch, '-'
    except Exception:  # noqa: BLE001 - attribution must never change the answer
        return 'other', UNKNOWN, 'attribution_error', '-'


# Markers are shape-checked for counters. Per-request logs require a closed vocabulary
# even for plausible-looking tokens such as a lowercase account name.
_LOG_BRANCHES = (REASONS - BODY_CODES) | frozenset("""
    - body_code body_code_unlisted http_exception unmarked attribution_error
    session_invalid session_mismatch recovery_invalid recovery_not_ready handoff_conflict replay_not_ready
    deleted_time deleted_time_too_old
    conversation coverage settle capacity privacy wal_invalid exact_original_write limiter custody_lease coalescing_wait
    caller_owner caller_target caller_byok pin_not_external pin_changed user_byok lane_owner deleted merged source device
    attestation_stale bind_raced proof_raced privacy_blocked
    account_deleted account_missing data_protection_changed privacy_generation_changed conversation_redirect_cycle
    conversation_fence_budget conversation_deleted recording_privacy_changed conversation_redirect_missing
    result_lease_lost owner_cancelled privacy_epoch_frozen privacy_epoch_unavailable recording_policy_changed
    shadow_artifact_owner shadow_artifact_state pending_open pending_closed go_v3_closed
    intake_error go_router_ineligible go_status_missing repaired_clock_batch_declined go_intake_ineligible go_byok
    go_missing_target backfill_capacity go_pin_changed python_intake_refused go_epoch_draining go_receipt_page
    go_handback_unavailable go_pin_unavailable go_record_target go_unsupported_target go_session_closed
    go_cohort_closed go_content_missing go_submit_not_sent go_record_snapshot go_intake_paused python_prior_content
    go_receipt_unfinished
    """.split())


_S1_PROOF_REASONS = frozenset(
    {
        'ineligible_jobs',
        'missing_raw_slices',
        'chunks_only',
        'attestation_mismatch',
        'missing_placements',
        'not_covered',
        'source_mismatch',
        'nonunique_source',
        'packet_mismatch',
        'timing_gap',
        'ambiguous_session',
    }
)


# First failed early gate, paired with the actual full-route 409 only. Never label from request data.
EARLY_MISSES = Counter(
    'omi_sync_early_session_conflict_misses_total',
    'Full-route upload 409s by first failed early gate and final conflict branch',
    ['reason', 'branch'],
)
_EARLY_SKIPS = frozenset("""
    repair manifest coverage_recovery recovery_hint end_checkpoint byok
    conversation_id session_id conversation_placeholder file_count duplicate_name filename mixed_recordings
    clock_run early_capture not_expired unsigned_owner old_original_owner wal_positions token_lease
    mobile_late_guard rollover_sampling step0_cohort session_log_unconfigured go_intake_disabled
    disabled owner binding record late_session receipt clock_anchor error
    """.split())


ROLLOVER_PROBE = Counter(
    'omi_record_wal_handoff_rollover_probe_total',
    'Sampled session refusals by read-only exact proof outcome',
    ['outcome'],
)
_PROBE_RESULTS = frozenset(
    {
        'exact_packets',
        'exact_pcm',
        'audio_bytes_differ',
        'wal_audio_outside_record',
        'record_unit_exhausted',
        'wal_audio_past_record',
        'unproven',
        'excluded',
        'unsupported',
        'authority_refused',
        'over_limit',
        'busy',
        'timeout',
        'unknown',
    }
)


def _record_refusal(
    route: str,
    answer: Any,
    reason: str,
    branch: str,
    memo: str,
    rollover: str | None,
    headers: Iterable[tuple[bytes, bytes]],
) -> None:
    status = getattr(answer, 'status_code', None)
    if not isinstance(status, int) or not 400 <= status < 600 or route not in ROUTES:
        return
    legacy = route == receipt.ROUTE and status == 503
    event: dict[str, Any] = {
        'event': receipt.EVENT if legacy else 'sync_upload_decision',
        'severity': 'INFO',
        'route': receipt.ROUTE if legacy else ('receipt' if route == receipt.ROUTE else 'sync'),
        'status_code': int(status),
        'reason': bounded_reason(reason),
        'branch': branch if branch in _LOG_BRANCHES else UNKNOWN,
    }
    if status == 409 and branch == 'session_mismatch':
        probe = getattr(answer, 'rollover_probe', None)
        if type(probe) is str and probe in _PROBE_RESULTS:
            event['rollover_probe'] = probe
            ROLLOVER_PROBE.labels(probe).inc()
    if rollover == 's1_not_attested':
        proof = getattr(answer, 's1_proof', None)
        if type(proof) is str and proof in _S1_PROOF_REASONS:
            event['s1_proof'] = proof
    if legacy:
        # Preserve SCA-7276's route, reason and memo dimensions, including unmarked exits.
        event.update(message=receipt.EVENT, memo=memo if memo in ('hit', 'miss', 'off', '-') else UNKNOWN)
        if not hasattr(answer, MARKER_ATTR):
            if reason in BODY_CODES:
                event['body_code'] = reason
            event.update(reason=UNKNOWN, branch='-')
    if rollover is not None:
        event['rollover'] = rollover
    if rollover == 'skip_capture_evidence':
        manifest = getattr(answer, '_capture_manifest_state', None)
        claims = getattr(answer, '_capture_claims_state', None)
        if manifest in ('absent', 'unverified', 'unbound', 'bound') and claims in ('parsed', 'invalid'):
            event.update(capture_manifest=manifest, capture_claims=claims)
    receipt.emit(event, headers)


def record_legacy_receipt(answer: Any) -> None:
    """Keep SCA-7276 on its own when upload attribution is disabled."""
    try:
        if getattr(answer, 'status_code', None) == 503:
            reason, branch, memo = getattr(answer, MARKER_ATTR, (UNKNOWN, '-', '-'))
            _record_refusal(receipt.ROUTE, answer, reason, branch, memo, None, ())
    except Exception:  # noqa: BLE001
        pass


@dataclass
class Observation:
    route: str
    trace: RequestReadTrace
    token: Any
    done: bool = False

    def finish(
        self, answer: Any, *, headers: Iterable[tuple[bytes, bytes]] = (), early_skip: str | None = None
    ) -> None:
        """Count ``answer`` once and close the read trace. Never raises."""
        if self.done:
            return
        self.done = True
        try:
            with self.trace.lock:
                self.trace.closed = True
                reads = self.trace.reads
        except Exception:  # noqa: BLE001
            reads = 0
        try:
            reset_request_read_trace(self.token)
        except Exception:  # noqa: BLE001 - a different context (task switch) keeps the trace closed
            pass
        status, reason, branch, memo = attribute(answer)
        try:
            RESPONSES.labels(
                route=self.route, status=status, reason=bounded_reason(reason), branch=branch, memo=memo
            ).inc()
            if reads:
                FIRESTORE_READS.labels(route=self.route, status=status, reason=bounded_reason(reason)).inc(reads)
            if status == '409' and early_skip in _EARLY_SKIPS:
                EARLY_MISSES.labels(early_skip, 'session_mismatch' if branch == 'session_mismatch' else 'other').inc()
        except Exception:  # noqa: BLE001
            pass
        try:
            rollover = _observe_rollover(self.route, answer, status, branch)
        except Exception:  # noqa: BLE001
            rollover = None
        try:
            _record_refusal(self.route, answer, reason, branch, memo, rollover, headers)
        except Exception:  # noqa: BLE001
            pass


def begin(route: str) -> Observation:
    """Bind a fresh request read trace for this answer."""
    trace = RequestReadTrace()
    return Observation(route=route, trace=trace, token=bind_request_read_trace(trace))
