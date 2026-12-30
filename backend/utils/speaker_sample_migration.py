"""
Speaker sample migration utility.

Provides functions for migrating speaker samples across versions:
- v1 → v2: Add transcripts to samples
- v2 → v3: Regenerate embeddings using /v2/embedding API
- v1 → v3: Full migration (transcripts + new embeddings)

Uses in-process locking to prevent concurrent migrations.
"""

from typing import Any, Dict, List

import asyncio

from google.cloud.exceptions import NotFound

from database import users as users_db
from utils.speaker_sample import (
    delete_sample_from_storage,
    download_sample_audio,
    verify_and_transcribe_sample,
)
from utils.executors import db_executor, storage_executor, sync_executor, run_blocking
from utils.stt import server_text_send
from utils.stt.speaker_embedding import extract_embedding_from_bytes
import logging

logger = logging.getLogger(__name__)

# In-process locks to prevent concurrent migration for same person
_migration_locks: dict[tuple[str, str], asyncio.Lock] = {}
_migration_lock_holders: dict[tuple[str, str], int] = {}
_locks_lock = asyncio.Lock()


async def _get_migration_lock(uid: str, person_id: str) -> asyncio.Lock:
    """Get or create a lock for the given uid/person_id pair.

    Registers the caller as a holder so the entry is only evicted once every
    caller that observed this lock object has finished. Callers must pair this
    with _release_migration_lock in a finally block.
    """
    key = (uid, person_id)
    async with _locks_lock:
        lock = _migration_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _migration_locks[key] = lock
        _migration_lock_holders[key] = _migration_lock_holders.get(key, 0) + 1
        return lock


async def _release_migration_lock(uid: str, person_id: str, lock: asyncio.Lock) -> None:
    key = (uid, person_id)
    async with _locks_lock:
        if _migration_locks.get(key) is not lock:
            return
        remaining = _migration_lock_holders.get(key, 1) - 1
        if remaining > 0:
            _migration_lock_holders[key] = remaining
            return
        _migration_locks.pop(key, None)
        _migration_lock_holders.pop(key, None)


async def migrate_person_samples_v1_to_v2(uid: str, person: Dict[str, Any]) -> Dict[str, Any]:
    """
    Migrate person's speech samples from v1 to v2.

    v1: Only speech_samples (paths), no transcripts
    v2: speech_samples + speech_sample_transcripts (parallel arrays)

    Samples that fail quality checks are DROPPED along with speaker_embedding.

    Uses in-process lock to prevent concurrent migration for same person.

    Args:
        uid: User ID
        person: Person dict with 'id', 'speech_samples', 'speech_samples_version', etc.

    Returns:
        Updated person dict with migrated fields
    """
    version = person.get('speech_samples_version', 1)
    if version >= 2:
        return person

    person_id = person['id']
    lock = await _get_migration_lock(uid, person_id)

    try:
        async with lock:
            # Re-check version inside lock (another call may have migrated)
            fresh_person = await run_blocking(db_executor, users_db.get_person, uid, person_id)
            if fresh_person is None:
                return person
            fresh_version = fresh_person.get('speech_samples_version')
            if fresh_version is None:
                fresh_version = 1
            if fresh_version >= 2:
                return fresh_person

            samples = list(fresh_person.get('speech_samples') or [])
            expected_updated_at = fresh_person.get('updated_at')
            expected_samples = list(samples)
            expected_speaker_embedding = fresh_person.get('speaker_embedding')
            if not samples:
                updated = await run_blocking(
                    db_executor,
                    users_db.update_person_speech_samples_after_migration,
                    uid,
                    person_id,
                    samples=[],
                    transcripts=[],
                    version=2,
                    speaker_embedding=None,
                    expected_updated_at=expected_updated_at,
                    expected_samples=expected_samples,
                    expected_version=fresh_version,
                    expected_speaker_embedding=expected_speaker_embedding,
                )
                if updated is False:
                    logger.warning(f"v1→v2 migration CAS conflict, skipping stale update {uid} {person_id}")
                    return fresh_person
                if expected_speaker_embedding:
                    logger.info(
                        f"v1→v2 migration: cleared stale embedding for person with no samples {uid} {person_id}"
                    )
                fresh_person['speech_samples'] = []
                fresh_person['speech_samples_version'] = 2
                fresh_person['speech_sample_transcripts'] = []
                fresh_person['speaker_embedding'] = None
                return fresh_person

            valid_samples: List[Any] = []
            valid_transcripts: List[Any] = []
            samples_to_delete: List[Any] = []
            has_transient_failures = False

            for sample_path in samples:
                try:
                    audio_bytes = await run_blocking(storage_executor, download_sample_audio, sample_path)
                except NotFound:
                    logger.warning(f"Sample not found in storage, skipping: {sample_path} {uid} {person_id}")
                    # Mark for removal from Firestore (blob already gone)
                    samples_to_delete.append(sample_path)
                    continue
                except Exception as e:
                    logger.error(f"Error downloading sample {sample_path}: {e} {uid} {person_id}")
                    # Transient download failure - keep sample, skip migration for now
                    has_transient_failures = True
                    continue

                with server_text_send.sound_of(uid):
                    transcript, is_valid, reason = await verify_and_transcribe_sample(audio_bytes, 16000)

                if is_valid:
                    valid_samples.append(sample_path)
                    valid_transcripts.append(transcript)
                elif reason.startswith("transcription_failed"):
                    # Transient API failure - keep sample, don't migrate yet
                    logger.error(f"Transcription failed for {sample_path}, keeping sample: {reason} {uid} {person_id}")
                    has_transient_failures = True
                else:
                    # Quality issue - mark for deletion (defer actual delete)
                    logger.info(f"Marking sample for deletion {sample_path}: {reason} {uid} {person_id}")
                    samples_to_delete.append(sample_path)

            # Don't commit changes if there were transient failures - retry next time
            if has_transient_failures:
                logger.warning(f"Migration incomplete due to transient failures, will retry later {uid} {person_id}")
                return fresh_person

            new_embedding = None
            if valid_samples:
                try:
                    first_sample_audio = await run_blocking(storage_executor, download_sample_audio, valid_samples[0])
                    embedding = await run_blocking(
                        sync_executor, extract_embedding_from_bytes, first_sample_audio, "sample.wav"
                    )
                    new_embedding = embedding.flatten().tolist()
                except Exception as e:
                    logger.error(f"Error extracting speaker embedding: {e} {uid} {person_id}")

            updated = await run_blocking(
                db_executor,
                users_db.update_person_speech_samples_after_migration,
                uid,
                person_id,
                samples=valid_samples,
                transcripts=valid_transcripts,
                version=2,
                speaker_embedding=new_embedding,
                expected_updated_at=expected_updated_at,
                expected_samples=expected_samples,
                expected_version=fresh_version,
                expected_speaker_embedding=expected_speaker_embedding,
            )
            if updated is False:
                logger.warning(f"v1→v2 migration CAS conflict, skipping stale update {uid} {person_id}")
                return fresh_person

            # Now safe to delete blobs - no transient failures and DB CAS succeeded
            for sample_path in samples_to_delete:
                try:
                    await run_blocking(storage_executor, delete_sample_from_storage, sample_path)
                except Exception as e:
                    logger.error(f"Failed to delete sample {sample_path}: {e} {uid} {person_id}")

            fresh_person['speech_samples'] = valid_samples
            fresh_person['speech_sample_transcripts'] = valid_transcripts
            fresh_person['speech_samples_version'] = 2
            if new_embedding is not None:
                fresh_person['speaker_embedding'] = new_embedding
            elif not valid_samples:
                fresh_person['speaker_embedding'] = None

            return fresh_person
    finally:
        await _release_migration_lock(uid, person_id, lock)


async def migrate_person_samples_v2_to_v3(uid: str, person: Dict[str, Any]) -> Dict[str, Any]:
    """
    Migrate person's speech samples from v2 to v3.

    v2: speech_samples + transcripts with v1 embeddings
    v3: speech_samples + transcripts with v2 embeddings (regenerated)

    Uses in-process lock to prevent concurrent migration for same person.

    Args:
        uid: User ID
        person: Person dict with 'id', 'speech_samples', 'speech_samples_version', etc.

    Returns:
        Updated person dict with migrated fields
    """
    version = person.get('speech_samples_version', 1)
    if version >= 3:
        return person
    if version < 2:
        # Need v1→v2 first
        return person

    person_id = person['id']
    lock = await _get_migration_lock(uid, person_id)

    try:
        async with lock:
            # Re-check version inside lock (another call may have migrated)
            fresh_person = await run_blocking(db_executor, users_db.get_person, uid, person_id)
            if fresh_person is None:
                return person
            fresh_version = fresh_person.get('speech_samples_version')
            if fresh_version is None:
                fresh_version = 1
            if fresh_version >= 3 or fresh_version < 2:
                return fresh_person

            samples = list(fresh_person.get('speech_samples') or [])
            transcripts = fresh_person.get('speech_sample_transcripts', [])
            expected_updated_at = fresh_person.get('updated_at')
            expected_samples = list(samples)
            expected_speaker_embedding = fresh_person.get('speaker_embedding')
            if not samples:
                # Atomically clear stale embedding and bump version inside a CAS-guarded
                # transaction so concurrent sample uploads are never overwritten or stripped.
                updated = await run_blocking(
                    db_executor,
                    users_db.update_person_speech_samples_after_migration,
                    uid,
                    person_id,
                    samples=[],
                    transcripts=[],
                    version=3,
                    speaker_embedding=None,
                    expected_updated_at=expected_updated_at,
                    expected_samples=expected_samples,
                    expected_version=fresh_version,
                    expected_speaker_embedding=expected_speaker_embedding,
                )
                if updated is False:
                    logger.warning(f"v2→v3 migration CAS conflict, skipping stale update {uid} {person_id}")
                    return fresh_person
                if expected_speaker_embedding:
                    logger.info(
                        f"v2→v3 migration: cleared stale embedding for person with no samples {uid} {person_id}"
                    )
                fresh_person['speech_samples'] = []
                fresh_person['speech_sample_transcripts'] = []
                fresh_person['speech_samples_version'] = 3
                fresh_person['speaker_embedding'] = None
                return fresh_person

            # Regenerate embedding from the first (latest) sample using v2/embedding API
            new_embedding = None
            try:
                first_sample_audio = await run_blocking(storage_executor, download_sample_audio, samples[0])
                embedding = await run_blocking(
                    sync_executor, extract_embedding_from_bytes, first_sample_audio, "sample.wav"
                )
                new_embedding = embedding.flatten().tolist()
            except NotFound:
                # Sample missing - don't advance to v3 to avoid caching stale v1 embedding
                logger.warning(
                    f"First sample not found during v2→v3 migration, skipping: {samples[0]} {uid} {person_id}"
                )
                return fresh_person
            except Exception as e:
                logger.error(f"Error extracting speaker embedding during v2→v3 migration: {e} {uid} {person_id}")
                # Transient error, don't migrate yet
                return fresh_person

            # Update version and embedding
            updated = await run_blocking(
                db_executor,
                users_db.update_person_speech_samples_after_migration,
                uid,
                person_id,
                samples=samples,
                transcripts=transcripts,
                version=3,
                speaker_embedding=new_embedding,
                expected_updated_at=expected_updated_at,
                expected_samples=expected_samples,
                expected_version=fresh_version,
                expected_speaker_embedding=expected_speaker_embedding,
            )
            if updated is False:
                logger.warning(f"v2→v3 migration CAS conflict, skipping stale update {uid} {person_id}")
                return fresh_person

            fresh_person['speech_samples_version'] = 3
            fresh_person['speaker_embedding'] = new_embedding

            return fresh_person
    finally:
        await _release_migration_lock(uid, person_id, lock)


async def migrate_person_samples_v1_to_v3(uid: str, person: Dict[str, Any]) -> Dict[str, Any]:
    """
    Migrate person's speech samples from v1 to v3.

    This is a composite migration: v1 → v2 → v3.

    v1: Only speech_samples (paths), no transcripts, v1 embeddings
    v3: speech_samples + transcripts with v2 embeddings

    Args:
        uid: User ID
        person: Person dict with 'id', 'speech_samples', 'speech_samples_version', etc.

    Returns:
        Updated person dict with migrated fields
    """
    version = person.get('speech_samples_version', 1)
    if version >= 3:
        return person

    # First do v1→v2 if needed
    if version < 2:
        person = await migrate_person_samples_v1_to_v2(uid, person)
        # Check if v1→v2 succeeded
        if person.get('speech_samples_version', 1) < 2:
            return person  # Transient failure, retry later

    # Now do v2→v3
    return await migrate_person_samples_v2_to_v3(uid, person)


async def maybe_migrate_person_samples(uid: str, person: Dict[str, Any]) -> Dict[str, Any]:
    """
    Migrate person's speech samples to v3 if needed.

    Checks speech_samples_version and triggers appropriate migration:
    - v1 → v3 (composite through v2)
    - v2 → v3

    Args:
        uid: User ID
        person: Person dict

    Returns:
        Updated person dict (may be unchanged if already v3 or migration fails)
    """
    version = person.get('speech_samples_version', 1)
    if version >= 3:
        return person

    if version == 1:
        return await migrate_person_samples_v1_to_v3(uid, person)
    elif version == 2:
        return await migrate_person_samples_v2_to_v3(uid, person)

    return person
