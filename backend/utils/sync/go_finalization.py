"""Pin fresh ordinary sync and deliver its durable pending admission to workerd."""

from collections.abc import Callable
from functools import cache
import os
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import urlsplit

from google.auth.exceptions import GoogleAuthError
from google.cloud import firestore
import httpx

from database import users as users_db
from database._client import get_data_plane_firestore_client
from database.batch_account_authority_schema import PRIVACY_COLLECTION, data_protection_denies
from database.conversation_effect_fence import require_active_account
from models.finalization_owner import (
    CUSTODY_FIELD,
    ENGINE_FIELD,
    EPOCH_FIELD,
    PIN_AUTHORITY_FIELD,
    completed_go_handback,
    python_owns_finalization,
)
from utils.byok import has_byok_keys
from utils.rollout.go_finalization_admission import go_finalization_decision, record_admission
from utils.sync import processing_hold
from utils.sync.worker_client import identity_token


def notes_for_processing(uid: str, conversation_id: str, row: dict):
    custody = row.get(CUSTODY_FIELD)
    if isinstance(custody, dict) and 'interrupted_notes_receipt' in custody:
        from utils.conversations.interrupted_notes import resume_interrupted_notes

        return resume_interrupted_notes(uid, conversation_id, row)
    return nullcontext()


def _control_endpoint() -> tuple[str, str] | None:
    origin = os.getenv('WORKER_SYNC_FINALIZATION_CONTROL_ORIGIN', '').strip().rstrip('/')
    audience = os.getenv('WORKER_SYNC_FINALIZATION_CONTROL_AUDIENCE', '').strip()
    try:
        url = urlsplit(origin)
        if (
            url.scheme == 'https'
            and url.hostname
            and not (url.username or url.password or url.path or url.query or url.fragment)
            and audience
        ):
            return origin, audience
    except ValueError:
        pass
    return None


def select_new_source(uid: str) -> bool:
    return _control_endpoint() is not None and not has_byok_keys() and go_finalization_decision(uid)[0] == 'go'


def new_source_byok_check(uid: str) -> Callable[[], bool]:
    """Delay the lookup until an eligible pin, sharing it across transaction retries."""

    @cache
    def can_pin() -> bool:
        return not users_db.is_byok_active(uid)

    return can_pin


def allow_new_source(uid: str, *, user_snapshot: firestore.DocumentSnapshot | None = None) -> bool:
    if not select_new_source(uid):
        return False
    if user_snapshot is not None:
        user_ref = get_data_plane_firestore_client().collection('users').document(uid)
        if user_snapshot.reference == user_ref:
            return not users_db.is_byok_active(uid, user_data=user_snapshot.to_dict() or {})
    return not users_db.is_byok_active(uid)


def pin_authority(
    transaction: firestore.Transaction,
    client: firestore.Client,
    uid: str,
    *,
    user_snapshot: firestore.DocumentSnapshot | None = None,
    generation: int | None = None,
) -> dict | None:
    """Capture the protection choice and purge generation in the pin transaction."""
    from database.batch_pipeline_privacy import privacy_owner_key

    read_started_at = datetime.now(timezone.utc)
    if user_snapshot is None:
        user_snapshot = client.collection('users').document(uid).get(transaction=transaction)
    if user_snapshot is None:
        return None
    read_at = user_snapshot.read_time
    if isinstance(read_at, datetime):
        read_started_at = min(read_started_at, read_at)
    user = user_snapshot.to_dict() or {}
    if data_protection_denies(user):
        return None
    if generation is None:
        privacy_ref = client.collection(PRIVACY_COLLECTION).document(privacy_owner_key(uid))
        privacy = privacy_ref.get(transaction=transaction).to_dict() or {}
        if privacy.get('blocked', False) is not False or privacy.get('purging', False) is not False:
            return None
        generation = privacy.get('generation', 0)
    if type(generation) is not int or generation < 0:
        return None
    return {
        'generation': generation,
        'protection': user.get('data_protection_level', 'enhanced'),
        'expires_at': read_started_at + timedelta(minutes=5),
    }


def eligible_new_source(row: dict) -> bool:
    return (
        row.get('source') in ('omi', 'phone')
        and row.get('data_protection_level') in ('standard', 'enhanced')
        and row.get('status') == 'completed'
        and not any(
            row.get(field)
            for field in (
                'recording',
                'v3_derived',
                'sync_live_target',
                'sync_bridge_pending',
                'sync_merged_into',
                'capture_group',
                'deleted',
                'discarded',
                'deferred',
                'is_locked',
                'is_call',
                'calendar_event',
                'calendar_event_id',
                'photos',
            )
        )
        and row.get('record_lane_owner') not in ('batch_live_v1', 'batch_sync_v1')
    )


def eligible_held_source(row: dict) -> bool:
    hold = row.get(processing_hold.FIELD)
    return (
        isinstance(hold, dict)
        and hold.get(processing_hold.GO_CANDIDATE) is True
        and hold.get('held') is True
        and not hold.get('full_snapshot')
        and all(key not in row for key in (ENGINE_FIELD, EPOCH_FIELD, CUSTODY_FIELD))
        and not any(
            row.get(key)
            for key in (
                'is_deleted',
                'finalization_job_id',
                'summary_completed_at',
                'summary_output_present',
                'summary_processing_owner',
                'smart_merge',
                'sync_merged_from',
            )
        )
        and eligible_new_source(row)
    )


def admit_ready_hold(uid: str, conversation_id: str, row: dict) -> None:
    """Handoff an eligible hold after the callback's existing readiness check."""
    from utils.conversations.summary_delivery import PROCESS_CONTEXT

    context = PROCESS_CONTEXT.get()
    if not eligible_held_source(row) or (context and context.get('held_go_pin') is False) or not allow_new_source(uid):
        return
    from database import conversations
    from utils.enrichment.retry_reason import FirstSummaryCallbackPending

    if not conversations.complete_sync_processing_hold(
        uid,
        conversation_id,
        row.get('sync_content_revision'),
        processing_hold.content_snapshot(row),
        go_hold=row[processing_hold.FIELD],
        go_source=row,
    ):
        raise FirstSummaryCallbackPending('Go hold completion snapshot changed')
    record_admission('go', 'admitted')
    release_for_python(uid, conversation_id, {**row, ENGINE_FIELD: 'pending', EPOCH_FIELD: 1})
    # A definitive refusal released the pin. Retry using the new Python epoch.
    raise FirstSummaryCallbackPending('Go hold admission declined')


def stage_ready_hold(
    transaction: firestore.Transaction,
    obligation: dict,
    source: firestore.DocumentSnapshot,
    *,
    now: float,
    client: firestore.Client,
    user_snapshot: firestore.DocumentSnapshot | None,
    generation: int | None = None,
) -> dict | Literal[False] | None:
    """Stage a fresh pin under the claim's live fences, then POST after commit."""
    from config.firestore_read_levers import lever_enabled
    from database import conversations

    uid, conversation_id = obligation['uid'], obligation['conversation_id']
    raw = source.to_dict() or {}
    revision = raw.get('sync_content_revision')
    if (
        not processing_hold.enabled_for(obligation)
        or raw.get('id') != conversation_id
        or raw.get('owner_uid', uid) != uid
        or raw.get('has_photos') is True
        or isinstance(raw.get('transcript_segments'), dict)
        or type(revision) is not int
        or revision <= 0
        # A pin needs the tombstone in this transaction's live conflict set.
        or lever_enabled('privacy_negative_lookup_cache', uid)
    ):
        return None
    row = conversations.get_conversation(
        uid, conversation_id, include_transcript_decode_status=True, source_snapshot=source, defer_home_title=True
    )
    if not row or row.get('_recovery_transcript_decoded') is not True or not eligible_held_source(row):
        return None
    outcome, due = processing_hold.admission(row, obligation, now=now)
    if due is not None or outcome not in ('ready', 'max_hold'):
        return None
    if not allow_new_source(uid, user_snapshot=user_snapshot):
        return False
    authority = pin_authority(transaction, client, uid, user_snapshot=user_snapshot, generation=generation)
    if authority is None:
        return False
    updates = processing_hold.settlement_patch(
        raw, processing_hold.content_snapshot(row), for_go=True, accepted=obligation['first_pending_at']
    )
    updates[PIN_AUTHORITY_FIELD] = authority
    transaction.update(source.reference, updates)
    return {ENGINE_FIELD: 'pending', EPOCH_FIELD: 1, 'sync_content_revision': revision, 'hold_outcome': outcome}


def _post(origin: str, audience: str, body: dict) -> int:
    return httpx.post(
        origin + '/internal/finalization/sync-admission',
        headers={'Authorization': f'Bearer {identity_token(audience)}'},
        json=body,
        timeout=5,
        follow_redirects=False,
    ).status_code


def completed_revision(row: dict) -> bool:
    custody = row.get(CUSTODY_FIELD)
    revision = row.get('sync_content_revision')
    return (
        row.get(ENGINE_FIELD) == 'go'
        and not row.get('deleted')
        and type(revision) is int
        and revision > 0
        and isinstance(custody, dict)
        and custody.get('status') == 'completed'
        and custody.get('fanout_status') == 'completed'
        and custody.get('go_fanout_sync_revision') == revision
    )


def callback_source(
    uid: str, conversation_id: str, *, force: bool, defer_home_title: bool = False
) -> tuple[dict[str, Any] | None, bool]:
    """Return the current callback source and whether Go completed its revision."""
    from database import conversations
    from utils.conversations.summary_delivery import PROCESS_CONTEXT, REPAIR_CONTEXT

    context = PROCESS_CONTEXT.get()
    snapshot = context.pop('held_source_snapshot', None) if context is not None else None
    if snapshot is not None:
        try:
            engine = snapshot.get(ENGINE_FIELD)
        except KeyError:
            engine = None
        if engine == 'pending':
            # The claim already verified privacy for this source. Workerd
            # uses the stored pin and checks live erasure before taking custody.
            # A definitive refusal still needs a fresh read before Python runs.
            release_for_python(uid, conversation_id, snapshot.to_dict())
            snapshot = None
    kwargs: dict[str, Any] = {'source_snapshot': snapshot} if snapshot is not None else {}
    if defer_home_title:
        kwargs['defer_home_title'] = True
    row = conversations.get_conversation(uid, conversation_id, include_transcript_decode_status=True, **kwargs)
    if row is None or python_owns_finalization(row):
        return row, False
    if completed_revision(row):
        if context is not None and not force and REPAIR_CONTEXT.get() is None:
            context['completed_go_revision'] = True
        return row, True
    release_for_python(uid, conversation_id, row)
    kwargs.pop('source_snapshot', None)
    row = conversations.get_conversation(uid, conversation_id, include_transcript_decode_status=True, **kwargs)
    if row is not None and not python_owns_finalization(row):
        raise processing_hold.finalization_owner_deferral()
    return row, False


def hold_source(
    uid: str, conversation_id: str, *, force: bool
) -> tuple[dict[str, Any] | None, bool, Callable[[dict[str, Any]], dict[str, Any]]]:
    """Read the callback source and defer its display title during scheduling."""
    from utils.conversations.home_titles import neutralize_minimum_title, user_zone_provider
    from utils.conversations.summary_delivery import PROCESS_CONTEXT

    context = PROCESS_CONTEXT.get()
    defer_title = not force and bool(context and context.get('sync_hold'))
    row, completed = callback_source(uid, conversation_id, force=force, defer_home_title=defer_title)

    def render_title(current: dict[str, Any]) -> dict[str, Any]:
        # A redirected or bridged source is hydrated by its own reader.
        if defer_title and current is row and not current.get('has_transcript_corrections'):
            return neutralize_minimum_title(current, tz_name_provider=user_zone_provider(uid))
        return current

    return row, completed, render_title


def completed_notes_for_current_revision(uid: str, conversation_id: str, row: dict, *, force: bool = False) -> bool:
    """Recognize a settled Go notes write after Python has taken custody."""
    from utils.conversations.summary_delivery import REPAIR_CONTEXT, present

    if force or REPAIR_CONTEXT.get() is not None:
        return False
    custody = completed_go_handback(uid, conversation_id, row)
    revision = row.get('sync_content_revision')
    hold = row.get(processing_hold.FIELD)
    return (
        custody is not None
        and custody.get('terminal_outcome') == 'success'
        and type(revision) is int
        and revision == custody.get('handed_back_sync_revision')
        and row.get('status') == 'completed'
        and not row.get('deleted')
        and not row.get('is_deleted')
        and not row.get('sync_merged_into')
        and not row.get('discarded')
        and not row.get('has_transcript_corrections')
        and row.get('transcript_correction_overlay') is None
        and (not isinstance(hold, dict) or hold.get('held') is False)
        and row.get('summary_output_present') is True
        and present(row.get('structured'))
    )


def release_for_python(uid: str, conversation_id: str, row: dict) -> None:
    """Continue processing only after the current pending source is released."""
    if row.get(ENGINE_FIELD) != 'pending':
        from utils.sync.processing_hold import finalization_owner_deferral

        raise finalization_owner_deferral()
    if not admit_pending(uid, conversation_id, row):
        from utils.enrichment.retry_reason import FirstSummaryCallbackPending

        # A lost response can leave either a pending pin or a Go job.
        # Keep a durable retry so the next delivery reads the owner again.
        raise FirstSummaryCallbackPending('go finalization admission unresolved')


def admit_pending(uid: str, conversation_id: str, row: dict) -> bool:
    """Return true only if the same pending pin was released back to Python."""
    endpoint = _control_endpoint()
    epoch, revision = row.get(EPOCH_FIELD), row.get('sync_content_revision')
    if endpoint is None or type(epoch) is not int or epoch <= 0 or type(revision) is not int or revision <= 0:
        return False
    body = dict(owner=uid, conversation=conversation_id, pending_epoch=epoch, source_revision=revision)
    wake = row.get('outbox_wake')
    snapshot = row.get('outbox_snapshot')
    try:
        wake_body = dict(body, outbox_wake=wake) if wake else body
        status = _post(*endpoint, dict(wake_body, outbox_snapshot=snapshot) if snapshot else wake_body)
        if snapshot and status == 400:
            status = _post(*endpoint, wake_body)
        if wake and status == 400:
            # Older Workerd versions reject the optional field before binding.
            status = _post(*endpoint, body)
    except (httpx.HTTPError, GoogleAuthError, RuntimeError):
        return False  # An ambiguous response never transfers custody.
    if status not in (204, 422):
        return False

    client = get_data_plane_firestore_client()
    user = client.collection('users').document(uid)
    ref = user.collection('conversations').document(conversation_id)

    @firestore.transactional
    def release(tx: firestore.Transaction) -> bool:
        require_active_account(tx, client, uid)
        if user.collection('deleted_conversations').document(conversation_id).get(transaction=tx).exists:
            return False
        current = ref.get(transaction=tx).to_dict() or {}
        if (current.get(ENGINE_FIELD), current.get(EPOCH_FIELD), current.get('sync_content_revision')) != (
            'pending',
            epoch,
            revision,
        ) or current.get(CUSTODY_FIELD) is not None:
            return False
        tx.update(ref, {ENGINE_FIELD: 'python', EPOCH_FIELD: epoch + 1, PIN_AUTHORITY_FIELD: firestore.DELETE_FIELD})
        return True

    return release(client.transaction())
