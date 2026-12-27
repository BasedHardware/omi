"""Direct-document transactions for explicit, retained vector-only voice learning."""

from datetime import datetime, timezone
import logging
from typing import Any
from uuid import uuid4

from google.api_core.exceptions import InvalidArgument
from google.cloud import firestore

from database.batch_account_authority import account_authority_writer_enabled, mutate_account_authority
from database.batch_go_privacy import (
    in_privacy_scope,
    legacy_projection_enabled,
    project_legacy_authority,
    push_owner_privacy,
)
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.batch_account_authority_schema import ACCOUNT_FIELD_GROUPS, SPEAKER_PRIVACY_VERSION, USER_COLLECTION
from database.people_generation import bump_people_generation
from database._client import get_firestore_client
from database import (
    _client,
    recurring_voice_privacy,
    recurring_voices,
    rpc_deadline,
    speaker_profile_authority,
    transcript_pointer,
)
from database.legal_holds import DestructiveOperationInProgress, external_write_fence, wait_out_running_erase
from utils.observability.fallback import record_fallback
from utils.speakers import auto_enroll as policy
from utils.stt.voiceprints import usable_person_voiceprint

OWNER_INDEX = 'speaker_auto_enroll_people'
PRIVACY_VERSION = SPEAKER_PRIVACY_VERSION
MAX_PEOPLE = policy.MAX_PEOPLE
MAX_SOURCE_PEOPLE = 32
# Kept back from the wait for a running erase, for the commit.
PRIVACY_COMMIT_RESERVE_SECONDS = 5
logger = logging.getLogger(__name__)


class NewerPrivacyChoiceSaved(RuntimeError):
    """A later privacy choice was saved while this one waited for an erase. The later one stands."""


def audio_guard(uid: str, *, firestore_client: Any = None) -> dict:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid).get().to_dict() or {}
    return {
        'private_cloud_sync_enabled': user.get('private_cloud_sync_enabled', True) if user else False,
        'save_other_voice_profiles': user.get('save_other_voice_profiles', True) if user else False,
        'speaker_embedding': user.get('speaker_embedding'),
        PRIVACY_VERSION: user.get(PRIVACY_VERSION, 0),
        policy.AUTHORITY_FIELD: user.get(policy.AUTHORITY_FIELD) or {},
    }


def authorize_audio(
    transaction, user_ref, user_doc, person_id, source, embedding, privacy_version, *, firestore_client
) -> bool:
    uid, cid = source[:2]
    with external_write_fence(uid, transaction=transaction, firestore_client=firestore_client):
        row = user_ref.collection('conversations').document(cid).get(transaction=transaction).to_dict() or {}
        deleted = user_ref.collection('deleted_conversations').document(cid).get(transaction=transaction).exists
        current = speaker_profile_authority.current_source(transaction, user_ref, uid, cid, source[3])
        if current is None:
            return False
        segments, receipt = current
        explicit = policy.explicit_segments(
            {'transcript_segments': segments, 'manual_speaker_assignments': receipt}, person_id
        )
        return (
            not deleted
            and bool(source[2])
            and set(source[2]).issubset({s.get('id') for s in explicit})
            and row.get('private_cloud_sync_enabled') is True
            and policy.audio_allowed(
                user_doc,
                embedding,
                privacy_version,
            )
        )


def context(uid: str, *, firestore_client: Any = None) -> dict:
    try:
        return audio_guard(uid, firestore_client=firestore_client) if policy.enabled() else {}
    except Exception as error:
        logger.warning('speaker_auto_enroll consent unavailable exception_type=%s', type(error).__name__)
        return {}


def publish(
    uid: str,
    person_id: str,
    conversation_id: str,
    requested: list,
    evidence: dict,
    expected_updated_at: Any,
    generation: int | None,
    *,
    expected_privacy_version: int = 0,
    firestore_client: Any = None,
) -> bool:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    person = user.collection('people').document(person_id)
    source = user.collection('conversations').document(conversation_id)

    binding_events = []

    @firestore.transactional
    def commit(transaction):
        binding_events.clear()
        if not policy.enabled():
            return False
        with external_write_fence(uid, transaction=transaction, firestore_client=client):
            owner = user.get(transaction=transaction).to_dict() or {}
            current = person.get(transaction=transaction).to_dict() or {}
            raw_source = source.get(transaction=transaction).to_dict() or {}
            tombstone = user.collection('deleted_conversations').document(conversation_id).get(transaction=transaction)
            if (
                tombstone.exists
                or not policy.retained(owner)
                or not current
                or current.get('is_dismissed')
                or current.get(policy.REVOKED_FIELD)
            ):
                return False
            if owner.get(PRIVACY_VERSION, 0) != expected_privacy_version:
                return False
            if (
                current.get('updated_at') != expected_updated_at
                or raw_source.get('private_cloud_sync_enabled') is not True
            ):
                return False
            authorized = speaker_profile_authority.current_source(transaction, user, uid, conversation_id, generation)
            if authorized is None:
                return False
            segments, receipt = authorized
            contribution = policy.candidate(
                {'transcript_segments': segments, 'manual_speaker_assignments': receipt},
                person_id,
                requested,
                evidence,
                owner.get('speaker_embedding'),
            )
            if contribution is None:
                return False
            legacy = usable_person_voiceprint(current)
            if legacy is not None:
                legacy_vector = policy.unit(legacy)
                if (
                    legacy_vector is None
                    or 1 - legacy_vector @ policy.unit(contribution['vector']) > policy.MAX_DISTANCE
                ):
                    return False
            index = list(owner.get(OWNER_INDEX) or [])
            source_index = list(raw_source.get(OWNER_INDEX) or [])
            if (person_id not in index and len(index) >= MAX_PEOPLE) or (
                person_id not in source_index and len(source_index) >= MAX_SOURCE_PEOPLE
            ):
                return False
            now = datetime.now(timezone.utc)
            contribution.update(conversation_id=conversation_id, generation=receipt.get('generation'))
            entries = policy.refresh(
                policy.open_pool(uid, person_id, current.get(policy.POOL_FIELD)),
                contribution,
                now.timestamp(),
            )
            if entries is None or policy.vector(entries, now.timestamp(), owner.get('speaker_embedding')) is None:
                return False
            from database import recurring_voice_assignments

            blob = policy.seal(uid, person_id, entries)
            projected_person = {**current, 'id': person_id, policy.POOL_FIELD: blob}
            projected_owner = {**owner, **policy.authority_after(owner, {person_id: blob})}
            recurring, events = recurring_voice_assignments.prepare(
                transaction,
                user,
                projected_owner,
                conversation_id,
                segments,
                segments,
                receipt,
                contribution['segment_ids'],
                person_id=person_id,
                person=projected_person,
            )
            binding_events.extend(events)
            authority_update = policy.authority_after(owner, {person_id: blob})
            # All reads precede writes. A retry sees corrections, consent and deletion
            # atomically; never resurrect a profile from a stale audio snapshot.
            if recurring is not None:
                recurring_voices.write_profiles(transaction, user, owner, recurring)
            transaction.update(
                person,
                {
                    policy.POOL_FIELD: blob,
                    'updated_at': now,
                    'voice_learning_state': 'learned',
                    'voice_learning_outcome': 'stored',
                    'voice_speech_seconds': contribution['seconds'],
                    'voice_needed_seconds': 0,
                },
            )
            bump_people_generation(transaction, person)
            transaction.update(source, {OWNER_INDEX: sorted(set([*source_index, person_id]))})
            transaction.update(user, {OWNER_INDEX: sorted(set([*index, person_id])), **authority_update})
            return True

    stored = transcript_pointer.run_preloaded_transactional(client, commit)
    if stored:
        for event in binding_events:
            recurring_voices.profile_event(event)
    return stored


def update_privacy(
    uid: str,
    updates: dict,
    *,
    firestore_client: Any = None,
    operation_id: str | None = None,
    request_deadline: float | None = None,
    trace_id: str = '-',
) -> None:
    """Commit consent and revoke indexed profiles before scrubbing stored links."""
    started = rpc_deadline.now()
    recurring_voice_privacy.log_phase('start', started, trace_id)
    budget = recurring_voice_privacy.scrub_budget_seconds() if request_deadline is not None else 0
    enabled = account_authority_writer_enabled()
    if firestore_client is not None:
        client = firestore_client
    else:
        client = (
            _client.get_data_plane_firestore_client()
            if request_deadline is not None or enabled
            else get_firestore_client()
        )
    stable_id = operation_id or uuid4().hex
    user = client.collection('users').document(uid)
    changes_cloud_sync = 'private_cloud_sync_enabled' in updates
    refused_at: int | None = None  # the privacy version when an erase first refused this choice

    @firestore.transactional
    def commit(transaction):
        with external_write_fence(uid, transaction=transaction, firestore_client=client):
            snapshot = user.get(transaction=transaction)
            owner = snapshot.to_dict() or {}
            following = {**owner, **updates}
            withdrawn = not policy.retained(following)
            people = []
            if withdrawn:
                for pid in owner.get(OWNER_INDEX) or []:
                    ref = user.collection('people').document(pid)
                    if ref.get(transaction=transaction).exists:
                        people.append(ref)
            recurring = recurring_voices.prepare_retraction(transaction, user, owner, clear=True) if withdrawn else None
            version = owner.get(PRIVACY_VERSION, 0)
            if type(version) is not int:
                raise ValueError('Invalid speaker enrollment privacy version')
            if refused_at not in (None, version):
                raise NewerPrivacyChoiceSaved
            patch = {
                **updates,
                PRIVACY_VERSION: version + 1,
                **({OWNER_INDEX: [], policy.AUTHORITY_FIELD: {}} if withdrawn else {}),
            }
            if changes_cloud_sync:
                # The same commit records the start of the latest explicit refusal.
                # Bind it to the privacy revision so an old writer cannot reuse it.
                disabled = updates['private_cloud_sync_enabled'] is False
                patch['private_cloud_sync_disabled_at'] = firestore.SERVER_TIMESTAMP if disabled else None
                patch['private_cloud_sync_disabled_version'] = version + 1 if disabled else None
            elif (
                owner.get('private_cloud_sync_enabled') is False
                and type(owner.get('private_cloud_sync_disabled_version')) is int
                and owner['private_cloud_sync_disabled_version'] == version
            ):
                patch['private_cloud_sync_disabled_version'] = version + 1
            pending = owner.get(recurring_voice_privacy.SCRUB_FIELD)
            revoked_links = owner.get(recurring_voices.REVOKED_LINKS) is True
            needs_scrub = withdrawn and (bool(owner.get(recurring_voices.INDEX)) or revoked_links)
            if needs_scrub:
                if revoked_links:
                    patch[recurring_voices.REVOKED_LINKS] = firestore.DELETE_FIELD
                pending = recurring_voice_privacy.new_scrub(version + 1, trace_id)
                patch[recurring_voice_privacy.SCRUB_FIELD] = pending
            certify = enabled and (not owner or bool(ACCOUNT_FIELD_GROUPS[USER_COLLECTION].keys() & updates.keys()))
            if certify:
                result = mutate_account_authority(
                    transaction,
                    user,
                    stable_id,
                    patch,
                    client=client,
                    preimage=snapshot,
                    merge=None if owner else False,
                )
                if not result.applied:
                    return False, owner.get(recurring_voice_privacy.SCRUB_FIELD)
            elif (
                changes_cloud_sync
                and legacy_projection_enabled()
                and in_privacy_scope(uid, client=client, transaction=transaction)
            ):
                project_legacy_authority(transaction, client, user, owner, patch, None if owner else False)
            if recurring is not None and owner:
                recurring_voices.write_profiles(transaction, user, owner, recurring, scrub_queued=needs_scrub)
            for ref in people:
                transaction.update(
                    ref, {policy.POOL_FIELD: firestore.DELETE_FIELD, 'updated_at': datetime.now(timezone.utc)}
                )
                bump_people_generation(transaction, ref)
            if not certify:
                if owner:
                    transaction.update(user, patch)
                else:
                    transaction.set(user, patch)
            return needs_scrub, pending

    if request_deadline is None:
        needs_scrub, pending = _client.run_transactional(client, commit)
    else:
        with rpc_deadline.rpc_deadline(request_deadline):
            rpc_deadline.bind_firestore_client(client)
            while True:
                try:
                    needs_scrub, pending = _client.run_transactional(client, commit)
                    break
                except DestructiveOperationInProgress:
                    # Nothing was saved. A short erase on the account ends in seconds; the choice must not be lost.
                    if refused_at is None:
                        refused_at = (user.get(field_paths=[PRIVACY_VERSION]).to_dict() or {}).get(PRIVACY_VERSION, 0)
                    until = request_deadline - PRIVACY_COMMIT_RESERVE_SECONDS
                    if not wait_out_running_erase(uid, until=until, firestore_client=client):
                        raise
    recurring_voice_privacy.log_phase('committed', started, trace_id)
    if changes_cloud_sync:
        push_owner_privacy(client, uid)
    scrub_started = rpc_deadline.now()
    if request_deadline is not None and pending and budget:
        recurring_voice_privacy.log_phase(
            'scrub_exhausted', scrub_started, trace_id, reason='deferred' if needs_scrub else 'pending'
        )
        return

    progress = recurring_voice_privacy.ScrubProgress()
    if pending:
        progress.cursor = pending['cursor']
        recurring_voice_privacy.scrub_transcripts(uid, firestore_client=client, progress=progress, expected_job=pending)
        recurring_voice_privacy.checkpoint(client, user, pending, progress)
    recurring_voice_privacy.log_phase(
        'scrub_done',
        scrub_started,
        trace_id,
        pages=progress.pages,
        documents=progress.documents,
        reason='complete' if progress.done else 'skipped',
    )


def retract_conversation(uid: str, conversation_id: str, *, firestore_client: Any = None) -> None:
    """Fence further publication and retract every indexed contribution before deletion."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    source = user.collection('conversations').document(conversation_id)

    @firestore.transactional
    def commit(transaction, *, use_tombstone: bool = False) -> bool:
        with external_write_fence(uid, transaction=transaction, firestore_client=client):
            row = source.get(transaction=transaction).to_dict()
            if not row:
                return True
            if use_tombstone:
                tombstone = user.collection('deleted_conversations').document(conversation_id)
                if not tombstone.get(transaction=transaction).exists:
                    return False
            owner_snapshot = user.get(transaction=transaction)
            owner = owner_snapshot.to_dict() or {}
            source_ids = {conversation_id, *(row.get('sync_merged_from') or [])}
            people = set(row.get(OWNER_INDEX) or [])
            if len(source_ids) > 1:
                # Donor cleanup is best-effort upstream. Revoke every immutable
                # source even if a donor row/index was already removed by an old writer.
                people.update(owner.get(OWNER_INDEX) or [])
            changes = []
            for pid in sorted(people):
                ref = user.collection('people').document(pid)
                person = ref.get(transaction=transaction).to_dict() or {}
                change = policy.retract(uid, pid, person.get(policy.POOL_FIELD), source_ids)
                if change:
                    changes.append((ref, change))
            recurring = recurring_voices.prepare_retraction(transaction, user, owner, conversations=source_ids)
            if owner_snapshot.exists:
                recurring_voices.write_profiles(transaction, user, owner, recurring)
            for ref, change in changes:
                transaction.update(ref, change)
                bump_people_generation(transaction, ref)
            if changes and owner_snapshot.exists:
                transaction.update(
                    user, policy.authority_after(owner, {ref.id: change[policy.POOL_FIELD] for ref, change in changes})
                )
            # Publication also reads the tombstone in its transaction. When that
            # fence already exists, the size recovery can leave the source for
            # the hard-delete cascade without rewriting it here.
            if not use_tombstone:
                transaction.update(source, {'deleted': True, OWNER_INDEX: []})
            return True

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.USER_DELETE):
        try:
            _client.run_transactional(client, commit)
        except InvalidArgument as error:
            if not _client.is_document_size_limit_error(error):
                raise
            if not _client.run_transactional(client, commit, use_tombstone=True):
                raise
            record_fallback(
                component='speaker_learning',
                from_mode='source_update',
                to_mode='deletion_tombstone',
                reason='document_size_limit',
                outcome='recovered',
                log=logger,
            )


def revoke_person(uid: str, person_id: str, *, firestore_client: Any = None) -> None:
    """Revoke cached authority and fence new publication before a person is hard-deleted."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    person = user.collection('people').document(person_id)

    @firestore.transactional
    def commit(transaction):
        with external_write_fence(uid, transaction=transaction, firestore_client=client):
            owner_snapshot = user.get(transaction=transaction)
            owner = owner_snapshot.to_dict() or {}
            snapshot = person.get(transaction=transaction)
            authority_update = policy.authority_after(owner, {person_id: None})
            recurring = recurring_voices.prepare_retraction(transaction, user, owner, person_id=person_id)
            if owner_snapshot.exists:
                recurring_voices.write_profiles(transaction, user, owner, recurring)
            if snapshot.exists:
                transaction.update(
                    person,
                    {
                        policy.POOL_FIELD: firestore.DELETE_FIELD,
                        policy.REVOKED_FIELD: True,
                        'updated_at': datetime.now(timezone.utc),
                    },
                )
                bump_people_generation(transaction, person)
            if owner_snapshot.exists:
                transaction.update(
                    user,
                    {
                        **authority_update,
                        OWNER_INDEX: [pid for pid in owner.get(OWNER_INDEX) or [] if pid != person_id],
                    },
                )

    _client.run_transactional(client, commit)
