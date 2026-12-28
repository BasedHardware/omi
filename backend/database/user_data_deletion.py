"""Account-data erasure across top-level batch stores and recursive user data."""

from collections.abc import Callable, Collection
from contextlib import nullcontext
from itertools import islice

from config.refactor_modes import default_on
from config.selfheal_pilot import PILOT_ID
from database.speaker_evidence_verification import record_checked_sweep
from database.action_item_fence import fenced_action_item_commit
from database.home_feed_writer import suppress_during_account_erasure
import logging
import os
from typing import Any
from uuid import uuid4

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database.conversation_finalization_schema import FINALIZATION_JOBS_COLLECTION
from database.enrichment_outbox_schema import (
    ENRICHMENT_OUTBOX_COLLECTION,
    RECEIPT_OWNER_FIELD,
    key as enrichment_key,
    receipt_owner_key,
)
from database._client import get_data_plane_firestore_client, run_transactional
from database import account_wipe_budget
from database.account_deletion_creator_apps import creator_owned_app_ids as creator_owned_app_ids, creator_owned_apps
from database.account_deletion_plugin_holdback import (
    PluginHoldbackReadError,
    log_plugin_holdback_unavailable,
    read_global_preserved_plugin_app_ids,
    read_preserved_plugin_app_ids,
    validate_preserved_plugin_app_ids,
)
from database.batch_account_authority import account_authority_writer_enabled, mutate_account_authority
from database.batch_pipeline_privacy import privacy_owner_key
from database.llm_gateway_accounting import ATTEMPTS_COLLECTION
from database.memory_collections import RELEASED_MEMORY_CHANGE_HEAD
from database.people_generation import generation_ref
from database.plugin_user_state import purge_plugin_user_state
from database.owner_data_registry import erase_owner_records
from database import transcript_multipart
from database.staged_promote_cache import invalidate_around_write
from database.apps import (
    apps_collection,
    invalidate_popular_apps_cache_db,
    invalidate_public_approved_apps_cache,
    PUBLIC_APPROVED_APPS_CACHE_KEY,
    delete_reviews_by_uid,
    reviewed_app_ids_by_uid,
)
from database.redis_db import delete_app_cache_by_id, delete_generic_cache, remove_app_review_uid
from utils.observability import speaker_evidence_erasure as metrics

SPEAKER_EVIDENCE_ERASURE_CHECK_ENV = 'SPEAKER_EVIDENCE_ERASURE_CHECK_ENABLED'

logger = logging.getLogger(__name__)


def purge_selfheal_pilot_rows(uid: str, client: Any) -> None:
    """Leave a discoverable parent until all events are gone, even after a partial wipe."""
    state = client.collection('selfheal_pilot_runs').document(PILOT_ID)
    rows = state.collection('rows').where(filter=FieldFilter('uid', '==', uid)).limit(100)
    while page := list(rows.stream()):
        for snapshot in page:
            account_wipe_budget.check_remaining()
            ref = snapshot.reference
            # Fence charging before enumerating children. An interrupted sweep
            # can find this row on retry even when the user root is gone.
            ref.set({'uid': uid})
            for event in ref.collection('cost_events').list_documents():
                account_wipe_budget.check_remaining()
                event.delete()
                account_wipe_budget.note_deletion()
            ref.delete()
            account_wipe_budget.note_deletion()


def purge_finalization_jobs(uid: str, client: Any) -> None:
    """Delete every job owned by uid, including on a retry with no user root."""
    query = (
        client.collection(FINALIZATION_JOBS_COLLECTION)
        .where(filter=FieldFilter('uid', '==', uid))
        .select([])
        .limit(450)
    )
    deleted = 0
    while True:
        page = list(query.stream())
        if not page:
            logger.info(
                'account_erasure_finalization_jobs_purged deleted=%d remaining=%d revision=%s',
                deleted,
                len(page),
                os.getenv('K_REVISION') or 'unknown',
            )
            return
        batch = client.batch()
        for job in page:
            batch.delete(job.reference)
        account_wipe_budget.check_remaining()
        batch.commit()
        account_wipe_budget.note_deletion()
        deleted += len(page)


def _purge_outbox_matches(
    collection, client: Any, field: str, value: str, check_budget: Callable[[], None] | None = None
) -> None:
    query = collection.where(filter=FieldFilter(field, '==', value)).select([]).limit(450)
    while page := list(query.stream()):
        if check_budget:
            check_budget()
        batch = client.batch()
        for row in page:
            batch.delete(row.reference)
        batch.commit()
        account_wipe_budget.note_deletion()


def _purge_legacy_enrichment_receipts(owner, collection, client: Any, check_budget: Callable[[], None] | None) -> None:
    # Older receipts have no owner field. Commit their removal before deleting
    # the conversation IDs, so an interrupted wipe never loses its lookup keys.
    for name in ('conversations', 'deleted_conversations'):
        refs = owner.collection(name).list_documents()
        while page := list(islice(refs, 225)):
            if check_budget:
                check_budget()
            candidates = [
                collection.document(enrichment_key(owner.id, ref.id + suffix))
                for ref in page
                for suffix in ('', '\0effects')
            ]
            existing = [row.reference for row in client.get_all(candidates, field_paths=[]) if row.exists]
            if existing:
                batch = client.batch()
                for ref in existing:
                    batch.delete(ref)
                batch.commit()
                account_wipe_budget.note_deletion()


def purge_keyed_notes_attempts(uid: str, firestore_client: Any) -> None:
    """Erase root-level v2 receipts and claims, including on a retry after root deletion."""
    query = (
        firestore_client.collection(ATTEMPTS_COLLECTION)
        .where(filter=FieldFilter('keyed_notes_owner', '==', uid))
        .select([])
        .limit(450)
    )
    while page := list(query.stream()):
        batch = firestore_client.batch()
        for row in page:
            batch.delete(row.reference)
        account_wipe_budget.check_remaining()
        batch.commit()
        account_wipe_budget.note_deletion()


def _creator_drafts(uid: str, client: Any):
    return client.collection('marketplace_drafts').where(filter=FieldFilter('uid', '==', uid)).stream()


def _creator_owned_apps(uid: str, client: Any) -> list[tuple[str, dict[str, Any]]]:
    """Enumerate creator-owned marketplace apps on ``client`` with authoritative document IDs."""
    return creator_owned_apps(uid, client)


def _resolve_subtree_preserved_ids(
    uid: str,
    *,
    creator_apps: list[tuple[str, dict[str, Any]]],
    data_plane: Any,
    require_marker: bool,
) -> frozenset[str]:
    """Union per-marker and global holdback IDs, emitting the outage alert log on fail-closed errors."""
    try:
        marker_ids = read_preserved_plugin_app_ids(
            uid,
            firestore_client=data_plane,
            require_marker=require_marker,
        )
        candidate_ids = [doc_id for doc_id, _ in creator_apps]
        global_ids = (
            read_global_preserved_plugin_app_ids(candidate_ids, firestore_client=data_plane)
            if candidate_ids
            else frozenset()
        )
        return marker_ids | global_ids
    except PluginHoldbackReadError as exc:
        log_plugin_holdback_unavailable(
            reason=exc.reason,
            source='wipe',
            uid=uid,
            error_type=type(exc).__name__,
        )
        raise


@invalidate_around_write
@suppress_during_account_erasure
def purge_user_subtree(
    uid: str,
    client: Any,
    delete_collection: Callable,
    *,
    preserved_plugin_app_ids: Collection[str] | None = None,
    require_holdback_marker: bool = False,
    check_budget: Callable[[], None] | None = None,
) -> dict:
    # Read and validate held-back creator app IDs before any deletion (including
    # top-level batch stores) so an unreadable or malformed preserve list fails closed.
    data_plane = get_data_plane_firestore_client()
    initial_preserved = (
        validate_preserved_plugin_app_ids(preserved_plugin_app_ids)
        if preserved_plugin_app_ids is not None
        else frozenset()
    )
    require_marker = require_holdback_marker or preserved_plugin_app_ids is not None
    try:
        entry_creator_apps = _creator_owned_apps(uid, client)
    except Exception as exc:
        log_plugin_holdback_unavailable(
            reason='creator_apps_read_failed',
            source='wipe',
            uid=uid,
            error_type=type(exc).__name__,
        )
        raise PluginHoldbackReadError(
            f'failed to list creator-owned apps: {type(exc).__name__}',
            reason='creator_apps_read_failed',
        ) from exc
    fresh_preserved = _resolve_subtree_preserved_ids(
        uid,
        creator_apps=entry_creator_apps,
        data_plane=data_plane,
        require_marker=require_marker,
    )
    preserved_ids = initial_preserved | fresh_preserved
    # ``session_audio_purge_jobs`` is left on purpose, plain uid included: a write can land after this wipe,
    # and those rows erase it. Their runner drains them (config/storage_retention_registry.yaml).
    # Top-level batch stores are outside users/{uid}; fence and purge them
    # before deleting the last references needed for retryable object erasure.
    from database.batch_pipeline_purge import purge_batch_owner

    if check_budget:
        purge_batch_owner(uid, check_budget=check_budget)
    else:
        purge_batch_owner(uid)
    # Membership is user data outside the recursive users/{uid} subtree, and it
    # lives in the customer data plane (which can differ from this compute
    # client's project). A failed delete must propagate so the account wipe
    # retries it.
    user_ref = client.collection('users').document(uid)
    enrichment_outbox = data_plane.collection(ENRICHMENT_OUTBOX_COLLECTION)
    _purge_outbox_matches(enrichment_outbox, data_plane, 'uid', uid, check_budget)
    _purge_legacy_enrichment_receipts(user_ref, enrichment_outbox, data_plane, check_budget)

    cohort_ref = data_plane.collection('rollout_cohorts').document(uid)
    # Child audit rows (go_finalization_audit) survive a parent delete, so erase them first.
    for sub in cohort_ref.collections():
        delete_collection(sub, client=data_plane)
    cohort_ref.delete()
    # Plugins-service credentials (Notion CRM, Zapier, Multion) live outside users/{uid}.
    purge_plugin_user_state(uid, data_plane)
    # Re-read creator-owned apps and both holdback sources right before deleting so a
    # holdback written while batch/outbox erasure ran is still honored.
    try:
        creator_apps = _creator_owned_apps(uid, client)
    except Exception as exc:
        log_plugin_holdback_unavailable(
            reason='creator_apps_read_failed',
            source='wipe',
            uid=uid,
            error_type=type(exc).__name__,
        )
        raise PluginHoldbackReadError(
            f'failed to list creator-owned apps: {type(exc).__name__}',
            reason='creator_apps_read_failed',
        ) from exc
    preserved_ids |= _resolve_subtree_preserved_ids(
        uid,
        creator_apps=creator_apps,
        data_plane=data_plane,
        require_marker=require_marker,
    )
    # Creator-owned marketplace apps live outside users/{uid}; remove their
    # nested API keys/reviews too so final and immediate erasure share parity.
    preserved_creator_app_ids: set[str] = set()
    deleted_popular = False
    for doc_id, app in creator_apps:
        if check_budget:
            check_budget()
        if not doc_id:
            raise ValueError('creator-owned app missing id during account deletion')
        if app.get('is_popular'):
            deleted_popular = True
        if doc_id in preserved_ids:
            preserved_creator_app_ids.add(doc_id)
            # Drop the volatile Redis serving projection so no cached copy lingers after
            # account deletion, while keeping Firestore plugins_data/{doc_id} and all of its
            # subcollections untouched as immutable evidence.
            delete_app_cache_by_id(doc_id)
            logger.info(
                'Skipping preserved creator-owned app during account deletion owner_hash=%s',
                privacy_owner_key(uid)[:12],
            )
            continue
        app_ref = client.collection(apps_collection).document(doc_id)
        for subcollection in app_ref.collections():
            delete_collection(subcollection, client=client)
        client.collection('marketplace_drafts').document(doc_id).delete()
        app_ref.delete()
        delete_app_cache_by_id(doc_id)
    # Retry orphan cleanup independently of parent existence. Only a held creator app keeps its draft.
    for draft in _creator_drafts(uid, client):
        if draft.id not in preserved_creator_app_ids:
            draft.reference.delete()
    # This user's reviews of other creators' apps (plugins_data/{app_id}/reviews/{uid}) and their
    # entry in each app's cached review set. Redis goes first so a failure (which fails the wipe)
    # retries while Firestore still lists the apps; it goes again after, for a reader that
    # refilled the cache from Firestore in between.
    reviewed_app_ids = [
        reviewed_app_id
        for reviewed_app_id in reviewed_app_ids_by_uid(uid, client)
        if reviewed_app_id not in preserved_creator_app_ids
    ]
    for reviewed_app_id in reviewed_app_ids:
        remove_app_review_uid(reviewed_app_id, uid)
    delete_reviews_by_uid(uid, reviewed_app_ids, client)
    for reviewed_app_id in reviewed_app_ids:
        remove_app_review_uid(reviewed_app_id, uid)
    # After the deletes, so a concurrent reader cannot refill a catalog that still lists these apps.
    # The shared invalidator also drops process copies here and on every other instance; the legacy
    # key is for revisions that predate the compressed copy. Cache trouble never fails the wipe:
    # the copies expire on their own TTL.
    delete_generic_cache(PUBLIC_APPROVED_APPS_CACHE_KEY)
    try:
        invalidate_public_approved_apps_cache()
        if deleted_popular:
            invalidate_popular_apps_cache_db()
    except Exception as e:
        logger.warning(f"Public app catalog invalidation failed during account deletion: {e}")
    atomic_root = account_authority_writer_enabled()
    root_exists = user_ref.get().exists

    # Enumerate subcollections live even when the root document is missing.
    # Firestore permits immediate children to survive a parent deletion; an
    # early "User not found" return would falsely mark the deletion complete.
    # This picks up
    # everything the user has written (conversations, deleted_conversations, memories, action_items,
    # folders, goals, integrations, task_integrations, fcm_tokens, fair_use_*,
    # hourly_usage, meetings, screen_activity, files, people, chat_sessions,
    # messages, pipeline_ledger, and any future additions).
    for sub in user_ref.collections():
        logger.info("delete_account step=firestore_collection")
        with fenced_action_item_commit(uid) if sub.id == 'action_items' else nullcontext():
            delete_collection(sub, client=client)
    # A historical-source-index bump or build (database/memories.py) can land
    # after memory_state was walked; the doc holds only hashes, but drop it too.
    user_ref.collection('memory_state').document('historical_source_index').delete()
    # Atomic source deletes also maintain this derived head. Erase it after
    # every source collection, including when memory_state was visited first.
    user_ref.collection('memory_state').document(RELEASED_MEMORY_CHANGE_HEAD).delete()
    # Explicitly erase historical heads as part of account deletion, including
    # a retry whose root user document is already absent.
    for family in ('conversations', 'action_items'):
        user_ref.collection('list_serving_versions').document(family).delete()

    # People deletes can recreate their content-free generation head after
    # people_meta was enumerated. Missing metadata never authorizes memo reuse.
    generation_ref(user_ref).delete()

    if check_budget:
        check_budget()
    if root_exists and atomic_root:
        operation_id = uuid4().hex

        @firestore.transactional
        def delete_root(transaction):
            snapshot = user_ref.get(transaction=transaction)
            if snapshot.exists:
                mutate_account_authority(transaction, user_ref, operation_id, None, client=client, preimage=snapshot)

        run_transactional(client, delete_root, transient=True)
    elif root_exists:
        logger.info("delete_account step=firestore_root")
        user_ref.delete()
    _sweep_speaker_evidence(uid, data_plane, delete_collection)
    purge_selfheal_pilot_rows(uid, data_plane)
    purge_finalization_jobs(uid, client)
    # Sweep again after the subtree. A receipt settled after the first UID
    # scan is still findable by its owner handle, even on a rootless retry.
    _purge_outbox_matches(enrichment_outbox, data_plane, 'uid', uid, check_budget)
    _purge_outbox_matches(enrichment_outbox, data_plane, RECEIPT_OWNER_FIELD, receipt_owner_key(uid), check_budget)
    purge_keyed_notes_attempts(uid, data_plane)
    # Everything else the storage registry declares outside users/{uid}. Both planes: they can
    # be different projects, and these stores are reached through either.
    for plane in (client,) if data_plane is client else (client, data_plane):
        if check_budget:
            check_budget()
        erase_owner_records(uid, plane, delete_collection)
    if check_budget:
        from database.batch_pipeline_purge import assert_owner_queue_empty
        from database.owner_data_registry import remaining_owner_records

        check_budget()
        assert_owner_queue_empty(data_plane, uid)
        if user_ref.get().exists or any(
            next(iter(sub.list_documents(page_size=1)), None) is not None for sub in user_ref.collections()
        ):
            raise RuntimeError('owner subtree still contains rows')
        for plane in (client,) if data_plane is client else (client, data_plane):
            if remaining_owner_records(uid, plane):
                raise RuntimeError('registered owner rows remain')
    return {'status': 'ok', 'message': 'Account deleted successfully'}


def _sweep_speaker_evidence(uid: str, data_plane: Any, delete_collection: Callable) -> None:
    # A child can arrive between the first sweep and parent deletion.
    # list_documents includes missing parents with surviving descendants.
    metrics.SWEEP_STARTED.inc()
    verify = default_on(SPEAKER_EVIDENCE_ERASURE_CHECK_ENV)
    swept = []
    found_survivor = False
    try:
        owner = data_plane.collection('users').document(uid)
        for conversation in owner.collection('conversations').list_documents():
            parts = conversation.collection(transcript_multipart.COLLECTION)
            delete_collection(parts, client=data_plane)
            if next(iter(parts.list_documents()), None) is not None:
                raise RuntimeError('transcript parts survived account erasure')
            evidence = conversation.collection('speaker_evidence')
            delete_collection(evidence, client=data_plane)
            if verify:
                swept.append(evidence)

        for evidence in swept:
            # Firestore lists names only and fetches subsequent pages on iteration.
            for _ in evidence.list_documents():
                metrics.REMAINING.inc()
                found_survivor = True
    except Exception:
        metrics.SWEEP_FAILED.inc()
        raise

    if verify:
        metrics.SWEEP_CHECKED.inc()
        if found_survivor:
            raise RuntimeError('speaker evidence survived account erasure')
        record_checked_sweep(uid)
    else:
        metrics.SWEEP_DISABLED.inc()
