"""Answer a certain late-upload ``session_mismatch`` 409 before the upload is staged or hashed.

An upload over an hour old whose recording session is bound to another conversation is always refused
``record_capture_conflict``. The full route reaches that answer only after it stages the files, hashes them
and reads about two dozen documents. This check answers first, and only when one read-only snapshot proves the
full route could end nowhere else. Any other state, unknown state or error returns None and the full route decides.

Only an owner in Go custody qualifies, which production metrics suggest is most of these refusals. For that owner the
content hash can change the answer in these ways, and each is ruled out for every file at once instead of by the hash:

- the owner cancelled these bytes, or Go holds a receipt for them or for this recording (``has_deciding_receipt``);
- these bytes were settled as a duplicate of this recording, which marks its conversation in the same transaction;
- this file was already admitted under a repaired capture clock (any capture-clock anchor). That probe has its own
  ops kill, ``CAPTURE_CLOCK_PREFIX_PROBE_ENABLED``; while it is off every upload takes the full route.

The client's answer is the same. Two attribution labels are not: where the hash would find these bytes under an
ordinary Go receipt or settled for another recording, the full route labels the 409 ``content_receipt_conflict`` or
``receipt_status_missing``. This check never sees the bytes, so it labels it ``session_mismatch`` with a rollover outcome.

Nothing is remembered: there is no refusal cache, and every attempt reads the conversation, binding and receipts
again, so a changed or released conversation is never answered from an old refusal. An upload the full route may
accept, save or measure always goes there: a changed device id, and any account ``late_session_may_act`` names.

A Python-custody owner is answered from any earlier content receipt, which only the hash can find, so it always
takes the full route. ``SYNC_EARLY_SESSION_CONFLICT_ENABLED`` (ops kill, default on) turns this off.
"""

from collections.abc import Callable, Mapping, MutableMapping, Sequence
import logging
import re
from typing import Any

from fastapi.responses import JSONResponse
from prometheus_client import Counter

from config import mobile_late_upload, record_seal_rules, record_wal_rollover_shadow
from config.account_cloud_sync import account_cloud_sync_setting
from config.batch_pipeline_record_wal_handoff import late_session_may_act
from config.go_batch import byok_sync_route_contains, go_decision, session_log_configured, step0_session_cohort_contains
from config.go_routing import Decision
from config.policy import BatchUnitPolicy
from config.record_audio import record_identity
from config.record_wal_duplicate import MERGE_TARGET_FIELD, SETTLED_FIELD
from config.record_wal_packet_diff import selected_old_original_owner, selected_unsigned_owner
from config.refactor_modes import default_on
from database import sync_capture_clock
from database.batch_engine_pin import read_pin, requires_python_byok
from database.batch_pipeline_privacy import privacy_owner_key, read_batch_owner_snapshot
from database.batch_pipeline_store import FirestoreStore, FirestoreTransaction
from database.late_upload_receipts import has_deciding_receipt
from utils.batch_pipeline import go_session_intake, live_upload, record_wal_duplicate
from utils.executors import db_executor, run_blocking
from utils.observability.reasons import SyncCaptureTimeReason
from utils.rollout.runtime_percent import warm_go_intake
from utils.sync import upload_response_attribution
from utils.sync.capture_clock import is_early_capture_time
from utils.sync.clock_run import capture_clock_run_from_path
from utils.sync.files import get_timestamp_from_path
from utils.sync.input_limits import MAX_BACKFILL_FILES
from utils.sync.stage import current_stage
from utils.sync.upload_staging import _record_capture_time_admission  # pyright: ignore[reportPrivateUsage]
from utils.wal_source_positions import record_upload_claims

logger = logging.getLogger(__name__)

OUTCOMES = Counter(
    'omi_sync_early_session_conflict_total',
    'Uploads answered by the early session-mismatch check, or passed to the full route by the first reason',
    ['outcome', 'reason'],
)
_REASONS = (
    'disabled',
    'request',
    'owner',
    'binding',
    'record',
    'late_session',
    'receipt',
    'clock_anchor',
    'error',
)
OUTCOMES.labels('early_409_hit', 'session_mismatch')
for _reason in _REASONS:
    OUTCOMES.labels('fallthrough', _reason)

# A subset of the names staging accepts; anything unusual keeps the route's own validation.
SWITCH_ENV = 'SYNC_EARLY_SESSION_CONFLICT_ENABLED'
_NAME = re.compile(r'[A-Za-z0-9.-]+_[A-Za-z0-9_.-]{1,200}\.bin')


def _plain_id(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value.encode()) <= 256 and value == value.strip() and '/' not in value


def route_skip(
    repair_identity: object,
    manifest_claims: object,
    coverage_recovery: object,
    recovery_hint: bool,
    end_id: object,
    byok_enabled: bool,
) -> str | None:
    """First route-level reason the full upload handler must decide."""
    if repair_identity is not None:
        return 'repair'
    if manifest_claims is not None:
        return 'manifest'
    if coverage_recovery is not None:
        return 'coverage_recovery'
    if recovery_hint:
        return 'recovery_hint'
    if end_id:
        return 'end_checkpoint'
    if byok_enabled:
        return 'byok'
    return None


def _file_skip(names: Sequence[str], trailing_slack: float) -> str | None:
    if not 0 < len(names) <= MAX_BACKFILL_FILES:
        return 'file_count'
    if len(set(names)) != len(names):
        return 'duplicate_name'
    if not all(_NAME.fullmatch(name) for name in names):
        return 'filename'
    if len({name.rsplit('_', 1)[0] for name in names}) != 1:
        return 'mixed_recordings'
    if any(capture_clock_run_from_path(name) for name in names):
        return 'clock_run'
    stamps = [get_timestamp_from_path(name) for name in names]
    # The route clips a claimed end to the latest start plus this slack, so no claim can make the upload recent.
    if any(is_early_capture_time(stamp) for stamp in stamps):
        return 'early_capture'
    if not live_upload.record_wait_expired(max(stamps) + trailing_slack):
        return 'not_expired'
    return None


def _request_skip(
    uid: str,
    conversation_id: object,
    recording_session_id: object,
    names: Sequence[str],
    evidence_header: str | None,
    capture_claims: Mapping[str, Any],
    resolve_policy: Callable[[str], BatchUnitPolicy],
    trailing_slack: float,
) -> str | None:
    if not _plain_id(conversation_id):
        return 'conversation_id'
    if not _plain_id(recording_session_id):
        return 'session_id'
    if conversation_id == '-':
        return 'conversation_placeholder'
    file_skip = _file_skip(names, trailing_slack)
    if file_skip:
        return file_skip
    if evidence_header is not None:
        if selected_unsigned_owner(uid):
            return 'unsigned_owner'
        if selected_old_original_owner(uid):
            return 'old_original_owner'
    # These need the staged bytes, or can answer before the session check.
    if record_wal_duplicate.has_positions(record_upload_claims(evidence_header, names, capture_claims)):
        return 'wal_positions'
    if record_seal_rules.token_lease_serving(uid):
        return 'token_lease'
    if mobile_late_upload.guard_active():
        return 'mobile_late_guard'
    if record_wal_rollover_shadow.sampling():
        return 'rollover_sampling'
    if step0_session_cohort_contains(uid):
        return 'step0_cohort'
    if not session_log_configured():
        return 'session_log_unconfigured'
    if not go_session_intake.external_record_enabled(uid, resolve_policy(uid), established=True):
        return 'go_intake_disabled'
    return None


def _snapshot_verdict(
    view: FirestoreTransaction, uid: str, cid: str, session: str, source: str, device: str | None
) -> tuple[str | None, bool]:
    """(first reason the full route must decide, or None when the refusal is certain; whether a binding exists)."""
    # Cheapest first: most uploads stop at the binding.
    session_ref = view.client.collection('users').document(uid).collection('recording_sessions').document(session)
    assert view.read_budget is not None
    snapshot = session_ref.get(transaction=view.transaction, timeout=view.read_budget.timeout(2), retry=None)
    binding = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if snapshot.exists and (
        binding.get('uid') != uid
        or binding.get('recording_session_id') != session
        or not _plain_id(binding.get('conversation_id'))
        or binding['conversation_id'] == cid
    ):
        return 'binding', True

    pin = read_pin(view.get('owners', privacy_owner_key(uid)))
    if go_decision(uid, pin.engine) is not Decision.CONTINUE_IN_GO:
        return 'owner', snapshot.exists

    # Raises for a deleted account or conversation and for any privacy refusal: the full route names those.
    rows: dict[str, Any] = {}
    read_batch_owner_snapshot(
        view.client,
        view.transaction,
        uid,
        conversation_ids=(cid,),
        expected_generation=None,
        snapshots=rows,
        read_budget=view.read_budget,
    )
    user, row = rows['user'], rows['conversations'][cid]
    if not account_cloud_sync_setting(user) or (requires_python_byok(user) and not byok_sync_route_contains(uid)):
        return 'owner', snapshot.exists
    # A changed device id must reach the full route: ``RECORD_WAL_DEVICE_SHADOW_ENABLED`` measures those uploads there
    # and #29935 saves their audio. Both depend on the device check below, even though the answer is still a 409.
    if (
        row.get('record_lane_owner') != live_upload.OWNER
        or row.get('source') != source
        or row.get('client_device_id') != device
        or any(row.get(field) for field in ('deleted', 'sync_merged_into', MERGE_TARGET_FIELD, SETTLED_FIELD))
    ):
        return 'record', snapshot.exists

    record, _ = record_identity(uid, cid)
    if has_deciding_receipt(view.client, uid, record, transaction=view.transaction):
        return 'receipt', snapshot.exists
    return None, snapshot.exists


async def _decide(
    *,
    uid: str,
    conversation_id: str | None,
    recording_session_id: str | None,
    source: str,
    client_device_id: str | None,
    names: Sequence[str],
    evidence_header: str | None,
    capture_claims: Mapping[str, Any],
    resolve_policy: Callable[[str], BatchUnitPolicy],
    trailing_slack: float,
) -> tuple[str | None, bool]:
    request_skip = _request_skip(
        uid,
        conversation_id,
        recording_session_id,
        names,
        evidence_header,
        capture_claims,
        resolve_policy,
        trailing_slack,
    )
    if request_skip:
        return request_skip, False
    if await run_blocking(db_executor, late_session_may_act, uid):
        return 'late_session', False
    assert conversation_id is not None and recording_session_id is not None
    await warm_go_intake()

    def read() -> tuple[str | None, bool]:
        if not sync_capture_clock.prefix_probe_enabled():
            return 'clock_anchor', False  # without that query a repaired clock cannot be ruled out
        store = FirestoreStore(f'batch_pipeline_{current_stage()}')
        reason, bound = store.run_read_only(
            lambda view: _snapshot_verdict(view, uid, conversation_id, recording_session_id, source, client_device_id)
        )
        if reason is None and sync_capture_clock.has_anchor(uid):
            reason = 'clock_anchor'
        return reason, bound

    return await run_blocking(db_executor, read)


async def refusal(
    *, request_skip: str | None, scope: MutableMapping[str, Any] | None, names: Sequence[str], **request: Any
) -> JSONResponse | None:
    """The ``session_mismatch`` 409 when the full route could only answer the same 409, else None. Never raises."""
    reason: str | None
    bound = False
    if not default_on(SWITCH_ENV):
        reason = 'disabled'
    elif request_skip is not None:
        reason = request_skip
    else:
        try:
            reason, bound = await _decide(names=names, **request)
        except Exception as error:
            # Includes every privacy refusal. The full route reads the same state and gives its own answer.
            logger.info('event=sync_early_session_conflict outcome=fallthrough exception_type=%s', type(error).__name__)
            reason = 'error'
    if reason is not None:
        # Keep the all-upload series stable. Only the final HTTP answer can identify a refused upload.
        if scope is not None:
            scope['omi.early_session_skip'] = reason
        OUTCOMES.labels('fallthrough', reason if reason in _REASONS else 'request').inc()
        return None
    OUTCOMES.labels('early_409_hit', 'session_mismatch').inc()
    for _ in names:
        _record_capture_time_admission(SyncCaptureTimeReason.ACCEPTED)  # staging counts each file it accepts
    response = live_upload._custody_conflict(  # pyright: ignore[reportPrivateUsage]
        live_upload._ConflictBranch.SESSION_MISMATCH  # pyright: ignore[reportPrivateUsage]
    )
    upload_response_attribution.mark_rollover(response, 'skip_target' if bound else 'skip_missing_binding')
    return response
