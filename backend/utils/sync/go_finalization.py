"""Readers and release for durable Go finalization fence state.

Ordinary-sync admission was retired in Wave B2 (SCA-3883 pause 2026-12-09T03:19Z).
"""

from collections.abc import Callable
import os
from contextlib import nullcontext
from typing import Any
from urllib.parse import urlsplit

from google.auth.exceptions import GoogleAuthError
from google.cloud import firestore
import httpx

from database.firestore_workload import classify_python_sync_workload
from database._client import get_data_plane_firestore_client
from database.conversation_effect_fence import require_active_account
from models.finalization_owner import (
    CUSTODY_FIELD,
    ENGINE_FIELD,
    EPOCH_FIELD,
    PIN_AUTHORITY_FIELD,
    completed_go_handback,
    python_owns_finalization,
)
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
    from database import conversations
    from utils.conversations.home_titles import neutralize_minimum_title, user_zone_provider
    from utils.conversations.summary_delivery import PROCESS_CONTEXT, python_ordinary_sync_source
    from utils.observability import enrichment_route

    context = PROCESS_CONTEXT.get()
    defer_title = not force and bool(context and context.get('sync_hold'))
    row, completed = callback_source(uid, conversation_id, force=force, defer_home_title=defer_title)
    enrichment_route.source_profile(row)
    if not force and not completed and row and python_ordinary_sync_source(row, status='completed'):
        classify_python_sync_workload()

    def render_title(current: dict[str, Any]) -> dict[str, Any]:
        # A redirected or bridged source is hydrated by its own reader.
        if defer_title and current is row and not current.get('has_transcript_corrections'):
            titled = neutralize_minimum_title(current, tz_name_provider=user_zone_provider(uid))
            return conversations.SnapshotRow.projected(current, titled)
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
