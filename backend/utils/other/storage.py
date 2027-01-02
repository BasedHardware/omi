"""GCS object storage: capture audio chunks with semaphored fan-out, speech
profile samples, playback artifacts, and the per-user deletion sweep.

The owner-scoped write gate is the one boundary that keeps every write under its
owning user's prefix, and the local dev harness swaps in a filesystem adapter,
so deployed code must not assume real bucket semantics
(backend/utils/other/ARCHITECTURE.md).
"""

from utils.other.private_sync_get_metrics import Reader, object_get_reader, observed_read
from config.refactor_modes import default_on
from utils.other.gcs_read_reuse import (
    ReadMemo,
    REPLACEMENT_CALLS,
    WAVE1_EVENTS,
    avoided,
    chunk_metadata,
)
from utils.observability.held_content import record_temporary_file
from utils.observability.reasons import TemporaryFileReason
from utils.observability.sync_phases import sync_phase
import base64
import datetime
import google_crc32c
from utils.other.record_wal_readback import verified_original
import hashlib
import io
import json
import os
import threading
import time
import wave
from contextlib import contextmanager, nullcontext, suppress
from uuid import uuid4
from dataclasses import dataclass, replace
from config import audio_archive
from config.record_wal_storage import canonical_regional_bucket, private_archive_bucket
from utils.other.audio_singleflight import coalesce_rebuild
from utils.other.playback_cache import write_once, cached_manifest
from utils.other.playback_identity import playback_manifest_recovery_enabled
from models.playback_spans import unpack_audio_file
from config.repeat_work import playback_on_demand
from utils.other.audio_archive_metrics import ARCHIVE_OBJECTS, ARCHIVE_BYTES
from utils.other.audio_raw_read_metrics import log_failure
from utils.other.pcm_frames import align_pcm16_frames
from utils.other.audio_framed_projection import upload_projection
from utils.other.audio_frame_table import has_frame_receipt
from utils.other.gcs_audio_discovery import list_chunk_inventory
from utils.other.audio_frame_playback import group_frame_jobs, read_frame_fragments
from utils.other.raw_audio_read import (
    list_packs,
    read_pack,
    pcm_for_span,
    pcm_for_projection,
    invalidate_pack_index,
    select_raw_pcm,
)
from utils.other.raw_audio import provenance, filename_provenance, packet_provenance
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple
from concurrent.futures import as_completed, wait, FIRST_COMPLETED

from utils.executors import postprocess_executor, storage_executor
from utils.other.account_purge_pool import account_purge_pool
from utils.other import audio_opus
from utils.other.audio_opus import decode_opus_to_pcm, encode_pcm_to_opus
from google.api_core.exceptions import Forbidden, PreconditionFailed
from google.cloud.exceptions import NotFound, NotFound as BlobNotFound
from google.cloud.storage.retry import DEFAULT_RETRY

from database.redis_db import (
    cache_signed_url,
    get_cached_signed_url,
    get_cached_signed_url_ttl,
    delete_cached_signed_url,
)
from database.legal_holds import delegated_audio_prefixes, external_write_fence, destructive_operation_gate
from database import audio_purge, kept_originals, legal_holds, live_privacy_lease
from utils.other import audio_packs
from database.account_deletion_operational_holds import StoragePrefixPurgeBlocked, delete_owner_bucket_prefix
from utils import encryption
from utils.cloud_tasks import enqueue_audio_merge_job, is_audio_merge_dispatch_enabled
from database.audio_chunk_metadata import PRIVATE_CLOUD_EXTENSIONS
from database.audio_timeline import (
    chunk_span,
    chunk_span_bounds,
    get_extension_for_path as _get_extension_for_path,
    parse_span_blob_metadata,
    span_blob_metadata,
    strip_extension as _strip_extension,
)
from utils.observability.fallback import record_fallback
from utils.other.audio_chunk_replay import (
    AudioChunkContentConflict,
    RECONCILE_MAX_ATTEMPTS,
    reconcile_committed_prefix,
    frame_overlap_verifier,
)
from utils.other import temporary_files
from utils.other.deferred_delete import DeferredDeleter
from utils.other.local_storage import create_storage_client, iam_signing_kwargs, local_public_url
from database import archive_links, users as users_db, conversation_tombstones, sync_bridges
import logging

logger = logging.getLogger(__name__)


# Per-request fan-out limits for storage_executor (#7387)
_STORAGE_CHUNK_SEM = threading.BoundedSemaphore(32)
# 4 → 2 in #7526 was load-shedding while the pool was full of sleeping
# per-file deletion timers; restored to 4 now that the janitor thread
# (deferred_delete.py) holds those instead of pool threads.
_PRECACHE_FILE_SEM = threading.BoundedSemaphore(4)
_CHUNK_WINDOW_SIZE = 8

_merge_tracker_lock = threading.Lock()
_active_merges: dict[str, float] = {}
_recent_merges: dict[str, tuple[float, str]] = {}
_RECENT_MERGE_WINDOW = 300
_MERGE_TRACKER_MAX = 2000

OPUS_SAMPLE_RATE = audio_opus.OPUS_SAMPLE_RATE
OPUS_CHANNELS = audio_opus.OPUS_CHANNELS
OPUS_FRAME_DURATION_MS = audio_opus.OPUS_FRAME_DURATION_MS
OPUS_FRAME_SIZE = audio_opus.OPUS_FRAME_SIZE

# Valid private cloud sync extensions (longest first for correct matching)

storage_client = None
_storage_client_lock = threading.Lock()
_worker_storage = threading.local()


def isolate_worker_storage():
    """Dedicated saver threads must never share an AuthorizedSession."""
    _worker_storage.isolated = True


def _get_storage_client() -> Any:
    """Return the GCS client lazily so importing this module never probes ADC/GCE metadata."""
    global storage_client
    if getattr(_worker_storage, 'isolated', False):
        if not hasattr(_worker_storage, 'client'):
            _worker_storage.client = create_storage_client()
        return _worker_storage.client
    if storage_client is None:
        with _storage_client_lock:
            if storage_client is None:
                storage_client = create_storage_client()
    return storage_client


speech_profiles_bucket = (os.getenv('BUCKET_SPEECH_PROFILES') or '').strip() or None
postprocessing_audio_bucket = os.getenv('BUCKET_POSTPROCESSING')
memories_recordings_bucket = (os.getenv('BUCKET_MEMORIES_RECORDINGS') or '').strip() or None
private_cloud_sync_bucket = private_archive_bucket()
syncing_local_bucket = os.getenv('BUCKET_TEMPORAL_SYNC_LOCAL')
omi_apps_bucket = os.getenv('BUCKET_PLUGINS_LOGOS')
app_thumbnails_bucket = os.getenv('BUCKET_APP_THUMBNAILS')
chat_files_bucket = os.getenv('BUCKET_CHAT_FILES')
desktop_updates_bucket = os.getenv('BUCKET_DESKTOP_UPDATES')
screen_frames_bucket = os.getenv('BUCKET_SCREEN_FRAMES')
omiglass_bucket = (os.getenv('BUCKET_OMIGLASS') or '').strip() or None


def get_private_cloud_sync_bucket() -> Any:
    return _get_storage_client().bucket(private_cloud_sync_bucket)


def get_storage_chunk_semaphore() -> threading.BoundedSemaphore:
    return _STORAGE_CHUNK_SEM


_did_warn_missing_speech_profiles_bucket = False


def _blob_public_url(blob: Any, bucket_name: Optional[str], path: str) -> str:
    """Return the active provider URL while keeping lightweight fakes usable."""

    if local_url := local_public_url(bucket_name, path):
        return local_url
    public_url = getattr(blob, 'public_url', None)
    if isinstance(public_url, str) and public_url:
        return public_url
    return f'https://storage.googleapis.com/{bucket_name}/{path}'


def uses_real_gcs_bucket(bucket: Any) -> bool:
    """Return whether ``bucket`` is a concrete GCS bucket, not a test double.

    Storage unit tests inject lightweight bucket fakes. They represent the
    local/offline provider and must not require Firestore authority. A real
    google-cloud-storage bucket always comes from the SDK module, so production
    writes still contend on the account gate even when no stage environment is
    set.
    """

    return type(bucket).__module__.startswith('google.cloud.storage')


@contextmanager
def owner_storage_write_gate(uid: str, bucket: Any = None):
    """Fence one owner-scoped GCS mutation against account deletion.

    The fence is checked after authorization/encoding but before the
    upload/copy call: a write is refused while the account is being deleted
    or a destructive operation owns the account gate. It takes no lock, so
    concurrent uploads for one account never contend with each other; the
    deletion side verifies its purges left nothing behind. Local/offline
    providers and injected test buckets remain hermetic and do not need
    Firestore authority.
    """

    if not uid:
        raise ValueError('owner storage writes require a uid')
    stage = os.getenv('OMI_ENV_STAGE', '').strip().lower()
    provider_mode = os.getenv('PROVIDER_MODE', '').strip().lower()
    if stage in {'local', 'offline'} or provider_mode == 'offline' or not uses_real_gcs_bucket(bucket):
        yield None
        return
    with external_write_fence(uid):
        yield None


def _owner_uid_from_sync_path(file_path: str) -> Optional[str]:
    """Extract the owner from either UID-scoped chat temporary-input layout."""

    parts = str(file_path).replace('\\', '/').split('/')
    if len(parts) >= 2 and parts[0] == 'syncing' and parts[1] and parts[1] not in {'.', '..'}:
        return parts[1]
    if len(parts) >= 3 and parts[:2] == ['', 'tmp']:
        # Chat generates /tmp/{uid}_{uuid}.{ext}; split after the UID, whose
        # authorized value may itself contain underscores.
        owner_uid, separator, filename = parts[2].rpartition('_')
        if separator and owner_uid and filename and owner_uid not in {'.', '..'}:
            return owner_uid
    return None


def _delete_owner_bucket_prefix(
    bucket: Any,
    prefix: str,
    *,
    account_deletion_uid: str | None = None,
    object_name_allowed: Callable[[str], bool] | None = None,
    before_page: Callable[[], None] | None = None,
) -> int:
    return delete_owner_bucket_prefix(
        bucket,
        prefix,
        real_gcs=uses_real_gcs_bucket(bucket),
        account_deletion_uid=account_deletion_uid,
        object_name_allowed=object_name_allowed,
        before_page=before_page,
        purge_submit=account_purge_pool(account_deletion_uid),
    )


def _delete_direct_chat_voice_objects(bucket: Any, uid: str, before_page: Callable[[], None]) -> int:
    """Erase exact-owner generations without re-expanding their names as prefixes."""

    return _delete_owner_bucket_prefix(
        bucket,
        f'/tmp/{uid}_',
        account_deletion_uid=uid,
        object_name_allowed=lambda name: _owner_uid_from_sync_path(name) == uid,
        before_page=before_page,
    )


def owner_storage_targets(uid: str) -> list[tuple[Optional[str], tuple[str, ...]]]:
    """Every (bucket, prefixes) pair the account wipe purges below; the post-deletion check reads the same list."""
    return [
        (speech_profiles_bucket, (f'{uid}/',)),
        (
            private_cloud_sync_bucket,
            tuple(
                f'{prefix}/{uid}/'
                for prefix in (
                    'chunks',
                    'audio',
                    'merged',
                    PLAYBACK_ARTIFACT_PREFIX,
                    'diagnostics',
                    'raw-mobile-batch',
                    'raw-live',
                    'audio-outbox',
                    'raw-sync',
                    'record-wal',
                )
            ),
        ),
        (
            os.getenv('BUCKET_CANONICAL_AUDIO'),
            tuple(
                audio_packs.owner_prefix(p, uid)
                for p in (audio_packs.SOURCE_PREFIX, audio_packs.PACK_PREFIX, audio_packs.INDEX_PREFIX)
            ),
        ),
        (
            canonical_regional_bucket(),
            tuple(f'{prefix}/{uid}/' for prefix in ('record-wal', 'raw-live', 'audio-outbox')),
        ),
        (
            syncing_local_bucket,
            (f'syncing/{uid}/', f'_incident-hold-1022/syncing/{uid}/', f'imports/{uid}/', f'/tmp/{uid}_'),
        ),
        (
            os.getenv('BUCKET_AUDIO_DERIVED'),
            (f'merged/{uid}/', f'playback/{uid}/', f'syncing/{uid}/', f'/tmp/{uid}_', f'chunks/{uid}/'),
        ),
        ((os.getenv('BUCKET_CHAT_FILES') or '').strip() or chat_files_bucket, (f'{uid}/',)),
        (configured_screen_frames_bucket(), (f'{uid}/',)),
        ((os.getenv('BUCKET_OMIGLASS') or '').strip() or omiglass_bucket, (f'{uid}/',)),
    ]


def conversation_recordings_bucket() -> Optional[str]:
    """This environment's recordings bucket; ``None`` when a deployment cannot have stored any."""
    return (os.getenv('BUCKET_MEMORIES_RECORDINGS') or '').strip() or memories_recordings_bucket or None


def delete_all_user_storage_objects(uid: str, *, before_page: Callable[[], None]) -> int:
    """Purge every non-recordings configured GCS prefix owned by ``uid``.

    ``before_page`` runs ahead of every page of deletes and raises when the wipe
    may not continue: a hold, a lost run lock or a gate somebody else took.

    The account deletion worker calls this while it owns the account-wide
    destructive-operation gate. Prefix enumeration is intentionally broader
    than Firestore's current ID inventories so playback, merge caches, stale
    markers, and uploads from an in-flight request cannot survive the wipe.
    ``delete_all_conversation_recordings`` handles its dedicated bucket in the
    same account-deletion phase, preserving its existing operational metric.
    """

    if not uid:
        return 0
    stage = os.getenv('OMI_ENV_STAGE', '').strip().lower()
    if stage in {'local', 'offline'} or os.getenv('PROVIDER_MODE', '').strip().lower() == 'offline':
        return 0

    deleted = 0
    seen_buckets: set[tuple[str, str]] = set()
    for bucket_name, prefixes in owner_storage_targets(uid):
        if not bucket_name:
            continue
        bucket = (
            get_canonical_audio_bucket()
            if bucket_name == os.getenv('BUCKET_CANONICAL_AUDIO')
            else _get_storage_client().bucket(bucket_name)
        )
        for prefix in prefixes:
            key = (bucket_name, prefix)
            if key in seen_buckets:
                continue
            seen_buckets.add(key)
            if prefix == f'/tmp/{uid}_':
                deleted += _delete_direct_chat_voice_objects(bucket, uid, before_page)
                continue
            if bucket_name == private_cloud_sync_bucket and prefix == f'diagnostics/{uid}/':
                # Remove ticket lookups alongside their owner-scoped bundles.
                bundles = list(bucket.list_blobs(prefix=prefix))
                if bundles:
                    before_page()
                for blob in bundles:
                    ticket = blob.name.rsplit('/', 1)[-1].removesuffix('.json')
                    if len(ticket) == 12 and all(c in '0123456789ABCDEF' for c in ticket):
                        lookup = bucket.blob(f'diagnostics/tickets/{ticket}.json')
                        if lookup.exists():
                            lookup.delete()
                            deleted += 1
            deleted += _delete_owner_bucket_prefix(bucket, prefix, account_deletion_uid=uid, before_page=before_page)
    return deleted


def _get_speech_profiles_bucket(required: bool = False) -> Optional[Any]:
    global _did_warn_missing_speech_profiles_bucket

    if speech_profiles_bucket:
        return _get_storage_client().bucket(speech_profiles_bucket)

    if not _did_warn_missing_speech_profiles_bucket:
        logger.warning('BUCKET_SPEECH_PROFILES is not configured; speech profile storage is disabled')
        _did_warn_missing_speech_profiles_bucket = True

    if required:
        raise RuntimeError('BUCKET_SPEECH_PROFILES is not configured')

    return None


# *******************************************
# ************* SPEECH PROFILE **************
# *******************************************
def upload_profile_audio(file_path: str, uid: str) -> str:
    bucket = _get_speech_profiles_bucket(required=True)
    assert bucket is not None  # required=True raises if missing
    path = f'{uid}/speech_profile.wav'
    blob = bucket.blob(path)
    with owner_storage_write_gate(uid, bucket):
        blob.upload_from_filename(file_path)
    return _blob_public_url(blob, speech_profiles_bucket, path)


def get_user_has_speech_profile(uid: str) -> bool:
    # No age cutoff: the listen pipeline (routers/transcribe.py) uses the profile
    # regardless of age, so reporting an old profile as absent only causes the app
    # to re-prompt users whose profile is still in active use (#5128).
    bucket = _get_speech_profiles_bucket()
    if bucket is None:
        return False

    return bucket.blob(f'{uid}/speech_profile.wav').exists()


def get_profile_audio_if_exists(uid: str, download: bool = True) -> Optional[str]:
    bucket = _get_speech_profiles_bucket()
    if bucket is None:
        return None

    path = f'{uid}/speech_profile.wav'
    blob = bucket.blob(path)
    if blob.exists():
        if download:
            file_path = f'_temp/{uid}_speech_profile.wav'
            blob.download_to_filename(file_path)
            return file_path
        return _get_signed_url(blob, 60)

    return None


def get_profile_audio_bytes(uid: str) -> Optional[bytes]:
    try:
        return download_speech_profile_bytes(f'{uid}/speech_profile.wav')
    except BlobNotFound:
        return None


def delete_additional_profile_audio(uid: str, file_name: str) -> None:
    bucket = _get_speech_profiles_bucket()
    if bucket is None:
        return

    blob = bucket.blob(f'{uid}/additional_profile_recordings/{file_name}')
    if blob.exists():
        logger.info(f'delete_additional_profile_audio deleting {file_name}')
        blob.delete()


def get_additional_profile_recordings(uid: str, download: bool = False) -> List[str]:
    bucket = _get_speech_profiles_bucket()
    if bucket is None:
        return []

    blobs = bucket.list_blobs(prefix=f'{uid}/additional_profile_recordings/')
    if download:
        paths: List[str] = []
        for blob in blobs:
            file_path = f'_temp/{uid}_{blob.name.split("/")[-1]}'
            blob.download_to_filename(file_path)
            paths.append(file_path)
        return paths

    return [_get_signed_url(blob, 60) for blob in blobs]


# ********************************************
# ************* PEOPLE PROFILES **************
# ********************************************


class VoiceSampleHeld(RuntimeError):
    """A storage hold keeps the file."""


def names_a_hold(exc: Forbidden) -> bool:
    """Storage says why it refused. A refusal by Firestore carries other objects here, and it is not a hold."""
    return any(isinstance(error, dict) and error.get('reason') == 'objectUnderActiveHold' for error in exc.errors)


def _delete_voice_sample(blob: Any) -> bool:
    """Delete a person's sample, waiting out a short storage outage."""
    try:
        blob.delete(timeout=10, retry=DEFAULT_RETRY.with_timeout(30))  # The client does not retry deletes itself.
    except NotFound:
        return False
    except Exception as error:
        if isinstance(error, Forbidden) and names_a_hold(error):
            logger.warning('event=voice_sample_delete outcome=held')
            raise VoiceSampleHeld('voice sample is held') from None
        logger.error('event=voice_sample_delete outcome=failed exception_type=%s', type(error).__name__)
        raise RuntimeError('voice sample delete failed') from None  # The storage error text names the path.
    return True


def delete_user_person_speech_sample(uid: str, person_id: str, file_name: str) -> None:
    bucket = _get_speech_profiles_bucket()
    if bucket is None:
        return

    _delete_voice_sample(bucket.blob(f'{uid}/people_profiles/{person_id}/{file_name}'))


def delete_user_person_speech_samples(uid: str, person_id: str) -> None:
    bucket = _get_speech_profiles_bucket()
    if bucket is None:
        return

    blobs = bucket.list_blobs(prefix=f'{uid}/people_profiles/{person_id}/')
    for blob in blobs:
        _delete_voice_sample(blob)


def upload_person_speech_sample_from_bytes(
    audio_bytes: bytes,
    uid: str,
    person_id: str,
    sample_rate: int = 16000,
) -> str:
    """Upload PCM audio bytes as WAV speech sample. Returns GCS path."""
    import uuid as uuid_module

    wav_buffer = io.BytesIO()
    with wave.open(wav_buffer, 'wb') as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)  # 16-bit audio
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(audio_bytes)

    bucket = _get_speech_profiles_bucket(required=True)
    assert bucket is not None  # required=True raises if missing
    filename = f"{uuid_module.uuid4()}.wav"
    path = f'{uid}/people_profiles/{person_id}/{filename}'
    blob = bucket.blob(path)
    with owner_storage_write_gate(uid, bucket):
        blob.upload_from_string(wav_buffer.getvalue(), content_type='audio/wav')

    return path


def get_user_people_ids(uid: str) -> List[str]:
    bucket = _get_speech_profiles_bucket()
    if bucket is None:
        return []

    blobs = bucket.list_blobs(prefix=f'{uid}/people_profiles/')
    return [blob.name.split("/")[-2] for blob in blobs]


def get_speech_sample_signed_urls(paths: List[str]) -> List[str]:
    """
    Generate signed URLs for speech samples given their GCS paths.
    Uses the paths stored in Firestore instead of listing GCS blobs.

    Args:
        paths: List of GCS paths (e.g., '{uid}/people_profiles/{person_id}/{filename}')

    Returns:
        List of signed URLs
    """
    if not paths:
        return []
    bucket = _get_speech_profiles_bucket()
    if bucket is None:
        return []

    signed_urls: List[str] = []
    for path in paths:
        blob = bucket.blob(path)
        signed_urls.append(_get_signed_url(blob, 60))
    return signed_urls


# ********************************************
# ************* POST PROCESSING **************
# ********************************************
def upload_postprocessing_audio(file_path: str) -> str:
    bucket = _get_storage_client().bucket(postprocessing_audio_bucket)
    blob = bucket.blob(file_path)
    blob.upload_from_filename(file_path)
    return blob.public_url


def delete_postprocessing_audio(file_path: str) -> None:
    bucket = _get_storage_client().bucket(postprocessing_audio_bucket)
    blob = bucket.blob(file_path)
    blob.delete()


# ***********************************
# ************* SDCARD **************
# ***********************************


def upload_sdcard_audio(file_path: str) -> str:
    bucket = _get_storage_client().bucket(postprocessing_audio_bucket)
    blob = bucket.blob(f'sdcard/{file_path}')
    blob.upload_from_filename(file_path)
    return blob.public_url


def download_postprocessing_audio(file_path: str, destination_file_path: str) -> None:
    bucket = _get_storage_client().bucket(postprocessing_audio_bucket)
    blob = bucket.blob(file_path)
    blob.download_to_filename(destination_file_path)


# ************************************************
# *********** CONVERSATIONS RECORDINGS ***********
# ************************************************


def conversation_recording_exists(uid: str, memory_id: str) -> bool:
    name = conversation_recordings_bucket()
    if not name or any(not part or '/' in part or part in ('.', '..') for part in (uid, memory_id)):
        return False
    return _get_storage_client().bucket(name).blob(f'{uid}/{memory_id}.wav').exists(timeout=10)


def delete_all_conversation_recordings(uid: str) -> int:
    if not uid:
        return 0
    stage = os.getenv('OMI_ENV_STAGE', '').strip().lower()
    if stage in {'local', 'offline'} or os.getenv('PROVIDER_MODE', '').strip().lower() == 'offline':
        return 0
    recordings_bucket = conversation_recordings_bucket()
    if not recordings_bucket:
        # A required purge failure blocks the irreversible Firestore wipe (see
        # services/users/account_deletion.py), so an unconfigured bucket must not raise here:
        # uploads resolve the same name, so a deployment without it cannot have stored recordings.
        logger.warning('BUCKET_MEMORIES_RECORDINGS is not configured; skipping conversation recordings purge')
        return 0
    bucket = _get_storage_client().bucket(recordings_bucket)
    # Trailing slash so a uid is not a prefix of another uid's folder (e.g. "abc" matching "abcd/").
    blobs = bucket.list_blobs(prefix=f"{uid}/")
    deleted = 0
    for blob in blobs:
        blob.delete()
        deleted += 1
    # Concrete GCS has strong list consistency. Lightweight custom fakes also
    # support this proof; only the legacy MagicMock fixture is exempt because
    # it intentionally returns the same static blob on every listing.
    if type(bucket).__module__ != 'unittest.mock' and list(bucket.list_blobs(prefix=f'{uid}/')):
        raise RuntimeError(f'owner storage purge left objects under {uid}/')
    return deleted


# ********************************************
# ************* SYNCING FILES **************
# ********************************************
def get_syncing_file_temporal_url(file_path: str):
    bucket = _get_storage_client().bucket(
        audio_archive.regional_bucket(_owner_uid_from_sync_path(file_path) or '', syncing_local_bucket)
    )
    blob = bucket.blob(file_path)
    owner_uid = _owner_uid_from_sync_path(file_path)
    if owner_uid:
        with owner_storage_write_gate(owner_uid, bucket):
            blob.upload_from_filename(file_path)
    else:
        blob.upload_from_filename(file_path)
    return _blob_public_url(blob, getattr(bucket, 'name', syncing_local_bucket), file_path)


@dataclass(frozen=True)
class SyncingTemporalFileReceipt:
    """The exact staged generation admitted for one signed-URL consumer."""

    file_path: str
    owner_uid: str
    bucket_name: Optional[str]
    generation: Optional[int]
    retries_left: int = 5


@sync_phase('gcs')
def get_syncing_file_temporal_signed_url(file_path: str):
    bucket = _get_storage_client().bucket(
        audio_archive.regional_bucket(_owner_uid_from_sync_path(file_path) or '', syncing_local_bucket)
    )
    blob = bucket.blob(file_path)
    owner_uid = _owner_uid_from_sync_path(file_path)
    if owner_uid:
        with owner_storage_write_gate(owner_uid, bucket):
            blob.upload_from_filename(file_path)
    else:
        blob.upload_from_filename(file_path)
    return _get_signed_url(blob, 15)


@sync_phase('gcs')
def get_syncing_file_temporal_signed_url_with_receipt(
    file_path: str,
    owner_uid: str,
) -> tuple[str, SyncingTemporalFileReceipt]:
    """Stage and sign one chat input, returning its generation-bound cleanup receipt."""

    if not owner_uid:
        raise ValueError('staged chat input requires an authorized uid')
    # Chat scratch stays in the legacy temporary bucket for every cohort. GCS
    # lifecycle deletes only objects carrying this per-upload Custom-Time;
    # accepted sync/capture objects without it cannot age out through this rule.
    bucket_name = syncing_local_bucket
    bucket = _get_storage_client().bucket(bucket_name)
    blob_name = file_path
    if file_path.startswith('syncing/'):
        # The client names these files and can send one twice. A file under a hold cannot be replaced.
        folder, _, name = file_path.rpartition('/')
        blob_name = f'{folder}/{uuid4().hex}/{name}'
    blob = bucket.blob(blob_name)
    blob.custom_time = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)
    with owner_storage_write_gate(owner_uid, bucket):
        blob.upload_from_filename(file_path)
    temporary_files.protect_if_held(owner_uid, blob)
    raw_generation = getattr(blob, 'generation', None)
    generation = int(raw_generation) if raw_generation is not None else None
    receipt = SyncingTemporalFileReceipt(blob_name, owner_uid, bucket_name, generation)
    try:
        return _get_signed_url(blob, 15), receipt
    except BaseException:
        # The upload already owned a concrete generation. Signing failure ends
        # this consumer before a URL escapes, so it is safe to schedule cleanup.
        schedule_syncing_temporal_file_deletion(receipt)
        raise


@sync_phase('gcs')
def delete_syncing_temporal_file(file: SyncingTemporalFileReceipt):
    """Also erases import archives. Their name is a job id, which no newer upload can take, so they need no generation."""
    bucket = _get_storage_client().bucket(file.bucket_name)
    if uses_real_gcs_bucket(bucket):
        if not file.owner_uid:
            return record_temporary_file(TemporaryFileReason.NO_OWNER)
        if file.generation is None and not file.file_path.startswith('imports/'):
            return record_temporary_file(TemporaryFileReason.NO_GENERATION)
    kept = temporary_files.delete_temporary_file(bucket, file.file_path, file.owner_uid, file.generation)
    if kept in temporary_files.RETRYABLE and file.retries_left:
        # The bucket rule is the last resort, a day or more later.
        schedule_syncing_temporal_file_deletion(replace(file, retries_left=file.retries_left - 1))


# Post-consumption grace only: callers must schedule after their consumer has
# actually terminated, never when its signed URL is created.
SYNCING_TEMPORAL_DELETE_DELAY_SECONDS = 480

_syncing_temporal_deleter = DeferredDeleter(delete_syncing_temporal_file, name='syncing-blob-janitor')


def schedule_syncing_temporal_file_deletion(
    file: SyncingTemporalFileReceipt, delay_seconds: float = SYNCING_TEMPORAL_DELETE_DELAY_SECONDS
):
    """Delete a temporal input after its signed-URL consumer has terminated.

    One janitor thread + a due-time heap, instead of the previous per-file
    time.sleep(480) that parked a storage_executor thread per blob (#7531).
    """
    _syncing_temporal_deleter.schedule(file, delay_seconds)


def _resolve_import_staging_bucket() -> Optional[str]:
    stage = os.getenv('OMI_ENV_STAGE', '').strip().lower()
    provider_mode = os.getenv('PROVIDER_MODE', '').strip().lower()
    if stage in {'local', 'offline'} or provider_mode == 'offline':
        return None
    return (syncing_local_bucket or os.getenv('BUCKET_TEMPORAL_SYNC_LOCAL') or '').strip() or None


def upload_import_archive(uid: str, job_id: str, local_path: str) -> Optional[Tuple[str, str]]:
    """Stage an import archive in GCS with a 24h custom_time TTL; returns (bucket, blob) or None."""
    bucket_name = _resolve_import_staging_bucket()
    if not bucket_name:
        return None
    blob_name = f'imports/{uid}/{job_id}.zip'
    bucket = _get_storage_client().bucket(bucket_name)
    blob = bucket.blob(blob_name)
    blob.custom_time = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)
    with owner_storage_write_gate(uid, bucket):
        blob.upload_from_filename(local_path)
    temporary_files.protect_if_held(uid, blob)
    return bucket_name, blob_name


def download_import_archive(bucket_name: str, blob_name: str, local_path: str) -> None:
    """Download a staged import archive from GCS to ``local_path``."""
    directory = os.path.dirname(local_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    bucket = _get_storage_client().bucket(bucket_name)
    blob = bucket.blob(blob_name)
    blob.download_to_filename(local_path)


def delete_import_archive(bucket_name: str, blob_name: str) -> None:
    """Best-effort delete of a staged import archive from GCS. It stays while its owner is under a legal hold."""
    if not bucket_name or not blob_name:
        return
    try:
        owner_uid = blob_name.split('/')[1] if blob_name.startswith('imports/') else ''
        delete_syncing_temporal_file(SyncingTemporalFileReceipt(blob_name, owner_uid, bucket_name, None))
    except Exception as exc:
        logger.warning('import archive cleanup failed error_class=%s', type(exc).__name__)


@sync_phase('gcs')
def upload_syncing_temporal_file(file_path: str):
    """Stage a local file in the syncing bucket (blob name = local relative path)."""
    bucket = _get_storage_client().bucket(
        audio_archive.regional_bucket(_owner_uid_from_sync_path(file_path) or '', syncing_local_bucket)
    )
    blob = bucket.blob(file_path)
    owner_uid = _owner_uid_from_sync_path(file_path)
    if owner_uid:
        with owner_storage_write_gate(owner_uid, bucket):
            blob.upload_from_filename(file_path)
    else:
        blob.upload_from_filename(file_path)


@sync_phase('gcs')
def download_syncing_temporal_file(file_path: str, *, max_bytes: int | None = None) -> bool:
    """Download a staged blob back to its local relative path.

    Returns False when the blob no longer exists, for example after explicit
    cleanup. Lifecycle policies are operator-managed; no expiry is assumed.
    """
    directory = os.path.dirname(file_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    for name in dict.fromkeys(filter(None, (os.getenv('BUCKET_AUDIO_DERIVED'), syncing_local_bucket))):
        try:
            blob = _get_storage_client().bucket(name).blob(file_path)
            if max_bytes is None:
                blob.download_to_filename(file_path)
            else:
                _download_blob_bounded(blob, file_path, max_bytes)
            return True
        except BlobNotFound:
            continue
    return False


def _download_blob_bounded(blob, file_path: str, max_bytes: int) -> None:
    from utils.sync.input_limits import BackfillInputLimitExceeded, raise_sync_storage_pressure

    # Metadata rejects obviously large legacy blobs without downloading;
    # the streaming bound also protects against a changed generation.
    blob.reload()
    # Unknown size is not proof of excess; the capped read below enforces the bound.
    if blob.size is not None and blob.size > max_bytes:
        raise BackfillInputLimitExceeded('backfill staged bytes exceeded')
    written = 0
    try:
        with blob.open('rb', chunk_size=256 * 1024) as source, open(file_path, 'wb') as target:
            while chunk := source.read(min(256 * 1024, max_bytes - written + 1)):
                written += len(chunk)
                if written > max_bytes:
                    raise BackfillInputLimitExceeded('backfill staged bytes exceeded')
                target.write(chunk)
    except Exception as error:
        if os.path.exists(file_path):
            os.remove(file_path)
        raise_sync_storage_pressure(error)
        raise


# ************************************************
# *********** PRIVATE CLOUD SYNC *****************
# ************************************************


def sync_audio_writer(uid, cid, bucket, *, bridge=False):
    return sync_bridges.audio_writer(uid, cid, bridge=bridge) if uses_real_gcs_bucket(bucket) else nullcontext()


@sync_phase('gcs')
def upload_audio_chunk(
    chunk_data: bytes,
    uid: str,
    conversation_id: str,
    timestamp: float,
    data_protection_level: Optional[str] = None,
    playback_start: Optional[float] = None,
    strict: bool = False,
) -> str:
    """Upload one PCM16 chunk (opus, optionally encrypted) keyed by its raw capture-clock ``timestamp``; returns the path.

    A cached ``data_protection_level`` skips the per-chunk Firestore read. ``playback_start`` is the
    server-clock (skew-normalized) start persisted beside the span metadata for playback wall math.
    ``strict`` (batch playback): differing bytes under the key raise ``StoredChunkConflict`` instead of
    overwriting, and a failed verification read propagates for the caller's bounded retry.
    """
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    protection_level = (
        data_protection_level if data_protection_level is not None else users_db.get_data_protection_level(uid)
    )

    # Format timestamp to 3 decimal places for cleaner filenames
    formatted_timestamp = f'{timestamp:.3f}'

    upload_data = encode_pcm_to_opus(chunk_data)
    plain_sha256 = hashlib.sha256(upload_data).hexdigest()

    with owner_storage_write_gate(uid, bucket):
        if encryption.uses_at_rest_encryption(protection_level):
            payload = encryption.encrypt_audio_chunk(upload_data, uid)
            path = f'chunks/{uid}/{conversation_id}/{formatted_timestamp}.opus.enc'
        else:
            payload = upload_data
            path = f'chunks/{uid}/{conversation_id}/{formatted_timestamp}.opus'
        blob = bucket.blob(path)
        # The playback writer always knows the exact input sample extent.
        # Speaker evidence needs that clock even when archive routing is off.
        wanted_metadata = {
            **span_blob_metadata({'start': timestamp, 'samples': len(chunk_data) // 2, 'sample_rate': 16000}),
            **({'v2_playback_start': repr(playback_start)} if playback_start is not None else {}),
            'canonical': 'false',
            'codec': 'opus',
            'rendition': 'sync-pcm-reencode',
            'sha256': plain_sha256,
        }
        blob.metadata = wanted_metadata
        with sync_audio_writer(uid, conversation_id, bucket):
            try:
                blob.upload_from_string(payload, content_type='application/octet-stream', if_generation_match=0)
            except PreconditionFailed:
                # Clear the uncommitted upload metadata before reloading the stored object so a
                # legacy object (or fake reload) can never masquerade as matching wanted_metadata.
                blob.metadata = None
            else:
                return path
        verified_generation = _stored_chunk_generation(blob, uid, protection_level, upload_data, strict=strict)
        if verified_generation is not None:
            # The committed generation already holds these exact bytes; an
            # object written before SYNC admission may still lack the span
            # metadata this session wanted, so repair it in place instead
            # of leaving a legacy-marked rendition behind a no-op.
            _backfill_chunk_metadata(blob, verified_generation, wanted_metadata)
            del upload_data
            return path
        if strict:  # A confirmed conflict: never overwrite the committed object.
            raise StoredChunkConflict('stored chunk holds different bytes')
        # Genuinely different bytes: keep the historical update-in-place semantics for legacy writers.
        blob.metadata = wanted_metadata
        with sync_audio_writer(uid, conversation_id, bucket):
            blob.upload_from_string(payload, content_type='application/octet-stream')

    del upload_data
    return path


def _backfill_chunk_metadata(blob, generation: int, wanted: Optional[dict]) -> None:
    """Patch this writer's metadata onto the verified generation of a chunk.

    The patch is pinned to the generation whose bytes were proven identical:
    a concurrent divergent overwrite fails the precondition instead of
    receiving metadata describing bytes it does not hold. Best-effort by
    design — a failed patch leaves the object exactly as this change's
    baseline would have.
    """
    if not wanted:
        return
    try:
        blob.reload(timeout=10, retry=None)
        current = blob.metadata or {}
        missing = {key: value for key, value in wanted.items() if current.get(key) != value}
        if missing:
            blob.metadata = {**current, **missing}
            blob.patch(if_generation_match=generation, retry=None, timeout=10)
    except Exception:
        return


class StoredChunkConflict(RuntimeError):
    """A strict chunk upload found different bytes already committed under its key."""


def _stored_chunk_generation(
    blob, uid: str, protection_level: str, plain_payload: bytes, *, strict: bool = False
) -> Optional[int]:
    """Match the plaintext digest, reading pinned bytes only for legacy objects.

    Return the matching generation or None. Strict callers also receive read errors.
    """
    try:
        blob.reload(timeout=10, retry=None)
        generation = int(blob.generation)
        expected = hashlib.sha256(plain_payload).hexdigest()
        digest = (blob.metadata or {}).get('sha256')
        if digest is None:
            stored = blob.download_as_bytes(if_generation_match=generation)
            if encryption.uses_at_rest_encryption(protection_level):
                stored = encryption.decrypt_audio_chunk(stored, uid)[0]
            digest = hashlib.sha256(stored).hexdigest()
        return generation if digest == expected else None
    except Exception:
        if strict:
            raise
        return None


def reconcile_audio_chunk_prefix(
    uid: str,
    conversation_id: str,
    timestamp: float,
    data: bytes,
    sample_rate: int,
    *,
    require_spans: bool = False,
) -> Tuple[int, List[str]]:
    """Compose the live storage I/O seams for ``reconcile_committed_prefix``.

    Only span-bearing uploads reconcile; a spanless payload returns
    ``(0, [])`` before any bucket or listing I/O so the caller streams it
    verbatim like the literal main uploader.
    """
    if not require_spans:
        return 0, []
    return reconcile_committed_prefix(
        uid,
        conversation_id,
        timestamp,
        data,
        sample_rate,
        require_spans=require_spans,
        bucket=get_private_cloud_sync_bucket(),
        list_chunks=list_audio_chunks,
        bucket_for=chunk_source_bucket,
    )


def chunk_source_bucket(name: Optional[str]) -> Any:
    """Bucket holding a listed chunk: entries without a ``bucket`` key live in the private bucket."""
    return _get_storage_client().bucket(name or private_cloud_sync_bucket)


def _chunk_bucket_names(primary: str) -> List[str]:
    """``primary`` first, then every other bucket a chunk path can live in."""
    others = (private_cloud_sync_bucket, audio_archive.derived_chunk_bucket())
    return [primary, *dict.fromkeys(name for name in others if name and name != primary)]


def upload_audio_chunks_batch(
    chunks: List[Dict[str, Any]],
    uid: str,
    conversation_id: str,
    data_protection_level: Optional[str] = None,
    *,
    sample_rate: Optional[int] = None,
    reconcile_prefix: bool = True,
) -> List[str]:
    """
    Upload multiple audio chunks to GCS in a single streaming write.

    Concatenates all chunk data into one GCS object (1 write op instead of N).

    Args:
        chunks: List of dicts with 'data' (bytes) and 'timestamp' (float).
            A v2 chunk may also carry 'span' ({'start', 'samples',
            'sample_rate'}): the authoritative start plus PCM sample count,
            persisted as blob metadata so coverage never has to be inferred
            from encoded blob size.
        uid: User ID.
        conversation_id: Conversation ID.
        data_protection_level: Optional cached protection level. When provided,
            skips the Firestore read. Falls back to DB read when None.
        sample_rate: PCM sample rate supplied by the caller (pusher). Kept as a
            caller/testing seam; the rate used for reconciliation is derived
            only from a chunk's own span, so spanless uploads never infer
            replay against legacy objects and are streamed verbatim —
            including an overwrite at the same filename key — exactly like
            main. It is never persisted.
        reconcile_prefix: When False, a span upload skips the replay-reconcile
            listing and writes create-only under its generation precondition.
            The caller may only pass False while it holds session-local proof
            that no replay can be pending (pusher's flushed-run ledger). The
            create-only write plus identical-content no-op still rejects
            divergent bytes, and a PreconditionFailed retry reconciles on the
            next loop iteration regardless of this flag.

    Returns:
        List of GCS paths now holding the payload: already-committed prefix
        objects first, then the newly written tail object.

    Raises:
        ValueError: a v2 upload collides with an existing blob whose content
            differs. The 3-decimal filename key must never overwrite differing
            bytes; an identical retry (same plaintext content) is an
            idempotent no-op. Identity is compared as a SHA-256 of the
            plaintext payload: the stored object for enhanced protection is
            ciphertext with a random nonce, so its bytes — and their length —
            can never prove or disprove a retry.
    """
    if not chunks:
        return []

    # Sort by timestamp for consistent ordering
    sorted_chunks = sorted(chunks, key=lambda c: c['timestamp'])

    # Resolve protection level once for the entire batch
    protection_level = (
        data_protection_level if data_protection_level is not None else users_db.get_data_protection_level(uid)
    )

    private_bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    bucket_name = audio_archive.regional_chunk_bucket(uid, private_cloud_sync_bucket)
    bucket = private_bucket if bucket_name == private_cloud_sync_bucket else _get_storage_client().bucket(bucket_name)

    if all(chunk.get('custody_receipt') for chunk in sorted_chunks):
        return upload_projection(
            bucket,
            private_bucket,
            uid,
            conversation_id,
            sorted_chunks,
            protection_level,
            sample_rate,
            owner_storage_write_gate,
            archive_capture=None,
            verify_overlap=(
                frame_overlap_verifier(
                    uid, conversation_id, sample_rate, private_bucket, list_audio_chunks, _get_storage_client().bucket
                )
                if reconcile_prefix
                else None
            ),
        )

    span = chunk_span(sorted_chunks[0])
    if span is not None and len(sorted_chunks) > 1:
        # A batch of v2 chunks is one contiguous run; the aggregate span is
        # the first chunk's start plus the summed sample count.
        total_samples = sum(int(c.get('span', {}).get('samples', 0)) for c in sorted_chunks)
        if total_samples > 0:
            span = {**span, 'samples': total_samples}

    rate = int(span['sample_rate']) if span is not None else None

    committed_paths: List[str] = []
    attempts = 0
    while True:
        if rate is not None and (reconcile_prefix or attempts > 0):
            payload = b''.join(chunk['data'] for chunk in sorted_chunks)
            first_ts = float(sorted_chunks[0]['timestamp'])
            verified, proven = reconcile_audio_chunk_prefix(
                uid, conversation_id, first_ts, payload, rate, require_spans=True
            )
            if verified >= len(payload):
                return committed_paths + proven
            if verified > 0:
                committed_paths += proven
                tail_ts = first_ts + verified / (rate * 2)
                sorted_chunks: List[Dict[str, Any]] = [{'data': payload[verified:], 'timestamp': tail_ts}]
                if span is not None:
                    span = {'start': tail_ts, 'samples': len(sorted_chunks[0]['data']) // 2, 'sample_rate': rate}

        # Build batch filename from first and last timestamps
        first_ts = f'{sorted_chunks[0]["timestamp"]:.3f}'
        last_ts = f'{sorted_chunks[-1]["timestamp"]:.3f}'
        batch_name = f'{first_ts}-{last_ts}' if len(sorted_chunks) > 1 else first_ts

        if encryption.uses_at_rest_encryption(protection_level):
            path = f'chunks/{uid}/{conversation_id}/{batch_name}.batch.enc'
        else:
            path = f'chunks/{uid}/{conversation_id}/{batch_name}.batch.bin'

        try:
            with owner_storage_write_gate(uid, bucket):
                blob = bucket.blob(path)
                if sample_rate is not None:
                    blob.metadata = {'record_sample_rate': str(sample_rate)}
                if span is not None:
                    payload = b''.join(chunk['data'] for chunk in sorted_chunks)
                    payload_digest = hashlib.sha256(payload).hexdigest()
                    # The same key may already be committed in the other chunk
                    # bucket (a replay across a regional ramp step): readers
                    # resolve one object per path, so check every bucket.
                    committed = False
                    for candidate in _chunk_bucket_names(bucket_name):
                        probe = blob if candidate == bucket_name else _get_storage_client().bucket(candidate).blob(path)
                        try:
                            probe.reload()
                        except NotFound:
                            continue
                        except Exception as error:
                            # A probe that errors cannot prove the object absent; treat it
                            # exactly like an existing blob we cannot read — fail closed
                            # rather than open the blob for write over unknown bytes.
                            raise ValueError(f'v2 audio blob existence check failed at {path}') from error
                        try:
                            digest = (probe.metadata or {}).get('pcm_sha256')
                            if digest is None:
                                existing_bytes = probe.download_as_bytes()
                                existing_plain = (
                                    encryption.decrypt_audio_file(existing_bytes, uid)
                                    if encryption.uses_at_rest_encryption(protection_level)
                                    else existing_bytes
                                )
                                digest = hashlib.sha256(existing_plain).hexdigest()
                                del existing_bytes, existing_plain
                            identical = digest == payload_digest
                        except NotFound:
                            identical = False
                        except Exception as error:
                            # An existing blob we cannot read cannot be proven
                            # identical; fail closed rather than overwrite it.
                            raise ValueError(f'v2 audio blob collision at {path}: existing blob unreadable') from error
                        if not identical:
                            raise AudioChunkContentConflict(f'v2 audio blob content conflict at {path}')
                        # Keep scanning: a divergent copy in another bucket must still conflict.
                        committed = True
                    if committed:
                        # Identical retry: never overwrite or double-write.
                        # Exit the playback gate before the optional archive.
                        break
                    blob.metadata = {
                        **(blob.metadata or {}),
                        **span_blob_metadata(span),
                        'pcm_sha256': payload_digest,
                    }
                create_only = {'if_generation_match': 0} if span is not None else {}
                if encryption.uses_at_rest_encryption(protection_level):
                    # Encrypt each chunk individually (length-prefixed), stream to GCS
                    with blob.open('wb', content_type='application/octet-stream', **create_only) as f:
                        for chunk in sorted_chunks:
                            encrypted_chunk = encryption.encrypt_audio_chunk(chunk['data'], uid)
                            f.write(encrypted_chunk)
                            del encrypted_chunk
                else:
                    # Standard — stream raw PCM data to GCS
                    with blob.open('wb', content_type='application/octet-stream', **create_only) as f:
                        for chunk in sorted_chunks:
                            f.write(chunk['data'])
        except PreconditionFailed:
            attempts += 1
            if attempts >= RECONCILE_MAX_ATTEMPTS:
                raise
            continue
        break
    return committed_paths + [path]


def delete_audio_chunks(uid: str, conversation_id: str, timestamps: List[float]) -> None:
    """Delete audio chunks after they've been merged.

    Handles both single-chunk blobs (per-timestamp lookup) and batch blobs
    (listed and matched by start timestamp). Sweeps every chunk bucket: a
    regional-cohort owner's batches live in BUCKET_AUDIO_DERIVED.
    """
    for name in dict.fromkeys(filter(None, (private_cloud_sync_bucket, audio_archive.derived_audio_bucket()))):
        _delete_audio_chunks_in(_get_storage_client().bucket(name), uid, conversation_id, timestamps)


def _delete_audio_chunks_in(bucket: Any, uid: str, conversation_id: str, timestamps: List[float]) -> None:
    deleted_batch_paths: set[str] = set()

    for timestamp in timestamps:
        # Format timestamp to match upload format (3 decimal places)
        formatted_timestamp = f'{timestamp:.3f}'

        # Try single-chunk extensions first
        for extension in PRIVATE_CLOUD_EXTENSIONS:
            if extension in ('.batch.enc', '.batch.bin'):
                continue  # batch blobs handled separately below
            chunk_path = f'chunks/{uid}/{conversation_id}/{formatted_timestamp}{extension}'
            blob = bucket.blob(chunk_path)
            if blob.exists():
                blob.delete()

        # Try batch blobs: exact single-timestamp batch (e.g. "1000.000.batch.bin")
        for batch_ext in ('.batch.enc', '.batch.bin'):
            batch_path = f'chunks/{uid}/{conversation_id}/{formatted_timestamp}{batch_ext}'
            if batch_path not in deleted_batch_paths:
                blob = bucket.blob(batch_path)
                if blob.exists():
                    blob.delete()
                    deleted_batch_paths.add(batch_path)

    # Scan for range-named batch blobs whose start timestamp matches any requested timestamp
    ts_set = {f'{ts:.3f}' for ts in timestamps}
    prefix = f'chunks/{uid}/{conversation_id}/'
    for blob in bucket.list_blobs(prefix=prefix):
        if blob.name in deleted_batch_paths:
            continue
        filename = blob.name.split('/')[-1]
        if '.batch.' not in filename:
            continue
        timestamp_str = _strip_extension(filename)
        if '-' in timestamp_str:
            start_ts = timestamp_str.split('-', 1)[0]
            if start_ts in ts_set:
                blob.delete()
                deleted_batch_paths.add(blob.name)


@object_get_reader(Reader.PLAYBACK_INVENTORY)
def list_audio_chunks(
    uid: str,
    conversation_id: str,
    *,
    timeout: Optional[float] = None,
    retry: Any = None,
    deadline: Optional[float] = None,
    max_count: Optional[int] = None,
    source_identity: bool = False,
    require_archive: bool = False,
    include_raw: bool = False,
    include_archive: bool = True,
    client: Any = None,
    source_metadata: bool = False,
    raw_memo: ReadMemo | None = None,
    strict_refresh: bool = False,
    playback_sources: list[dict[str, Any]] | None = None,
    listing_memo: ReadMemo | None = None,
    strict_raw: bool = False,
    skipped: list[dict[str, Any]] | None = None,
    raw_gaps: list[dict[str, Any]] | None = None,
) -> List[Dict[str, Any]]:
    """
    List conversation chunks; ``include_archive=False`` selects encoded inventory only.
    ``require_archive``: a failed raw-archive listing raises.
    ``strict_raw``: a raw pack without a unique custody manifest raises instead of being skipped
    (admission only: a skipped middle pack would otherwise leave a silent hole in the units).
    ``raw_gaps`` (with ``strict_raw``) receives the pack instead when its frames cannot be placed.
    ``skipped`` (with ``require_archive``): receives every stored object the listing left out, for a
    caller that deletes the originals next. It also lists raw packs while archive reads are off.

    Returns:
        List of dicts with chunk info: {'timestamp': float, 'path': str, 'size': int}
    """
    return list_chunk_inventory(
        _get_storage_client() if client is None else client,
        private_cloud_sync_bucket,
        audio_archive.derived_chunk_bucket(),
        uid,
        conversation_id,
        timeout=timeout,
        retry=retry,
        deadline=deadline,
        max_count=max_count,
        source_identity=source_identity,
        require_archive=require_archive,
        include_raw=include_raw,
        include_archive=include_archive,
        source_metadata=source_metadata,
        raw_memo=raw_memo,
        listing_memo=listing_memo,
        strict_refresh=strict_refresh,
        playback_sources=playback_sources,
        list_raw=list_packs,
        strict_raw=strict_raw,
        skipped=skipped,
        raw_gaps=raw_gaps,
    )


def count_retained_raw_conversation_objects(uid: str, conversation_id: str) -> int:
    """Count raw object versions under this conversation's three storage prefixes."""
    bucket_names = {private_cloud_sync_bucket, os.getenv('BUCKET_AUDIO_DERIVED', '').strip()}
    count = 0
    for bucket_name in filter(None, bucket_names):
        bucket = _get_storage_client().bucket(bucket_name)
        listing_kwargs = {'versions': True} if uses_real_gcs_bucket(bucket) else {}
        for prefix in ('chunks', 'audio', 'raw-live'):
            count += sum(1 for _ in bucket.list_blobs(prefix=f'{prefix}/{uid}/{conversation_id}/', **listing_kwargs))
    if regional := canonical_regional_bucket():
        bucket = _get_storage_client().bucket(regional)
        listing_kwargs = {'versions': True} if uses_real_gcs_bucket(bucket) else {}
        count += sum(1 for _ in bucket.list_blobs(prefix=f'raw-live/{uid}/{conversation_id}/', **listing_kwargs))
    return count


def delete_conversation_audio_files(
    uid: str,
    conversation_id: str,
    *,
    merged_into: str | None = None,
    keep_shared_originals: bool = False,
    owner_delete: bool = False,
    source_of: str | None = None,
    merge_claim=None,
) -> None:
    if merged_into:
        kept_originals.leave(get_private_cloud_sync_bucket(), uid, conversation_id, merged_into)
        with audio_purge_gate(uid):
            kept_originals.check_cleanup(uid, conversation_id, merged_into, merge_claim, source_of)
            _purge_files(uid, conversation_id, merged_into, True, False, None)
    else:
        _purge_files(uid, conversation_id, None, keep_shared_originals, owner_delete, source_of)


_AUDIO_PREFIXES = ('chunks', 'audio', 'merged', 'playback', 'raw-live', 'audio-outbox')
_REGIONAL_PREFIXES = ('record-wal', 'raw-live', 'audio-outbox')


def bridge_audio_absent(uid: str, donors: set[str]) -> bool:
    """Probe all generations cleanup could erase, including files no playback reader lists."""
    if not private_cloud_sync_bucket or os.getenv('BUCKET_CANONICAL_AUDIO'):
        return False  # The separate canonical pack store has no per-donor prefix proof.
    client = _get_storage_client()
    private = client.bucket(private_cloud_sync_bucket)
    layout: dict[str, tuple[str, ...]] = {private_cloud_sync_bucket: (*_AUDIO_PREFIXES, 'record-wal')}
    if derived := os.getenv('BUCKET_AUDIO_DERIVED', '').strip():
        layout[derived] = layout[private_cloud_sync_bucket]
    if regional := canonical_regional_bucket():
        layout[regional] = _REGIONAL_PREFIXES
    for name, prefixes in layout.items():
        bucket = client.bucket(name)
        for cid in donors:
            for kind in prefixes:
                files = bucket.list_blobs(
                    prefix=f'{kind}/{uid}/{cid}/', versions=True, max_results=1, timeout=3, retry=None
                )
                if next(iter(files), None) is not None:
                    return False
    # Owner-linked originals can be keyed by a different recording. Bound the
    # metadata read once per request and decline any incomplete inventory.
    for kind in ('raw-sync', 'raw-mobile-batch'):
        files = private.list_blobs(prefix=f'{kind}/{uid}/', versions=True, max_results=1001, timeout=3, retry=None)
        for index, blob in enumerate(files):
            names = audio_purge.original_names(blob.metadata or {})
            if (
                index >= 1000
                or not names
                or donors.intersection(names)
                or (blob.metadata or {}).get(archive_links.UNCERTAIN)
            ):
                return False
    return True


def _purge_files(uid, conversation_id, merged_into, keep_shared_originals, owner_delete, source_of):
    """Purge canonical and derived conversation objects, including old generations."""
    if os.getenv('BUCKET_CANONICAL_AUDIO') and merged_into:
        with destructive_operation_gate(uid, kind='audio_conversation_deletion'):
            canonical = get_canonical_audio_bucket()
            audio_packs.link_conversations(canonical, uid, [conversation_id], merged_into)

    bucket_names = {private_cloud_sync_bucket, os.getenv('BUCKET_AUDIO_DERIVED', '').strip()}
    blocked: dict[tuple[str, str, int], str] = {}
    unverified = 0
    for bucket_name in filter(None, bucket_names):
        bucket = _get_storage_client().bucket(bucket_name)
        real_gcs = uses_real_gcs_bucket(bucket)
        for prefix in _AUDIO_PREFIXES:
            try:
                _delete_owner_bucket_prefix(bucket, f'{prefix}/{uid}/{conversation_id}/')
            except StoragePrefixPurgeBlocked as error:
                blocked.update(error.objects)
                unverified += error.unverified
        if not blocked:
            # Keep the existing fail-fast sweep for original-custody WAL objects.
            delete_owner_bucket_prefix(
                bucket,
                f'record-wal/{uid}/{conversation_id}/',
                real_gcs=real_gcs,
                tolerate_object_races=False,
            )
        if bucket_name == private_cloud_sync_bucket and not merged_into:
            audio_purge.delete_linked_originals(
                bucket,
                uid,
                conversation_id,
                real_gcs=real_gcs,
                keep_shared=keep_shared_originals,
                owner_delete=owner_delete,
                source_of=source_of,
            )
        invalidate_pack_index(bucket, uid, conversation_id)
    if blocked:
        raise StoragePrefixPurgeBlocked(blocked, unverified=unverified)
    regional = canonical_regional_bucket()
    if regional and regional not in bucket_names:
        bucket = _get_storage_client().bucket(regional)
        for prefix in _REGIONAL_PREFIXES:
            delete_owner_bucket_prefix(
                bucket,
                f'{prefix}/{uid}/{conversation_id}/',
                real_gcs=uses_real_gcs_bucket(bucket),
                tolerate_object_races=False,
            )
        from database.raw_live_route_writes import delete_conversation_routes

        delete_conversation_routes(uid, conversation_id)
        invalidate_pack_index(get_private_cloud_sync_bucket(), uid, conversation_id)


def delete_conversation_chunks(uid: str, conversation_id: str) -> None:
    """Erase the audio chunks stored under one conversation and nothing else. The caller holds the account gate."""
    _delete_owner_bucket_prefix(get_private_cloud_sync_bucket(), f'chunks/{uid}/{conversation_id}/')


@object_get_reader(Reader.PLAYBACK_MEDIA)
def download_and_decode_chunk_blob(
    bucket: Any,
    path: str,
    uid: str,
    sample_rate: int,
    *,
    download_kwargs: Optional[Dict[str, Any]] = None,
    on_failure: Optional[Callable[[str], None]] = None,
    raw_memo: ReadMemo | None = None,
    observed_generation: int | None = None,
    _metadata_fallback: bool = False,
) -> bytes | None:
    """Download one stored chunk blob (single or batch) and decode/decrypt it by extension to PCM16."""
    if path.startswith(f'raw-live/{uid}/'):
        if not audio_archive.admitted(uid, 'READ'):
            return None
        try:
            return read_pack(bucket, path, uid, download_kwargs, sample_rate, memo=raw_memo)
        except Exception:
            if on_failure:
                on_failure('decode_failed')
            return None
    projection_read = audio_archive.admitted(uid, 'READ') and path.startswith(f'chunks/{uid}/') and sample_rate == 16000
    metageneration = (
        chunk_metadata(raw_memo, getattr(bucket, 'name', None), uid, path, observed_generation)
        if projection_read
        else None
    )
    original = download_kwargs or {}
    if metageneration is not None and (
        original.get('if_generation_match', observed_generation) != observed_generation
        or original.get('if_metageneration_match', metageneration) != metageneration
    ):
        metageneration = None
    if projection_read and metageneration is None:
        try:
            blob = bucket.blob(path)
            if _metadata_fallback:
                REPLACEMENT_CALLS.labels('private_sync_metadata', 'metadata').inc()
                observed_read(blob.reload, state=[], **original)
            else:
                blob.reload(**original)
            span = parse_span_blob_metadata(blob.metadata)
            raw_pcm = (
                pcm_for_projection(
                    _get_storage_client().bucket(private_cloud_sync_bucket),
                    uid,
                    blob.metadata,
                    sample_rate,
                    memo=raw_memo,
                )
                if has_frame_receipt(blob)
                else pcm_for_span(
                    _get_storage_client().bucket(private_cloud_sync_bucket),
                    uid,
                    path.split('/')[2],
                    span,
                    expected_sha256=(blob.metadata or {}).get('pcm_sha256'),
                    memo=raw_memo,
                )
            )
            if raw_pcm is not None:
                return raw_pcm
        except Exception:
            record_fallback(
                component='pusher',
                from_mode='raw_audio',
                to_mode='private_cloud_sync',
                reason='decode_failed',
                outcome='recovered',
            )
    ext = _get_extension_for_path(path)
    encrypted = ext in ('opus.enc', 'enc', 'batch.enc')
    is_opus = ext in ('opus.enc', 'opus')

    try:
        if metageneration is None:
            download = bucket.blob(path).download_as_bytes
            if _metadata_fallback:
                REPLACEMENT_CALLS.labels('private_sync_metadata', 'payload').inc()
                chunk_data = observed_read(download, state=[], **original)
            else:
                chunk_data = download(**original)
        else:
            try:
                chunk_data = observed_read(
                    bucket.blob(path).download_as_bytes,
                    state=[],
                    **{
                        **original,
                        'if_generation_match': observed_generation,
                        'if_metageneration_match': metageneration,
                    },
                )
            except (NotFound, PreconditionFailed):
                WAVE1_EVENTS.labels('private_sync_metadata', 'retry').inc()
                WAVE1_EVENTS.labels('private_sync_metadata', 'fallback').inc()
                return download_and_decode_chunk_blob(
                    bucket,
                    path,
                    uid,
                    sample_rate,
                    download_kwargs=download_kwargs,
                    on_failure=on_failure,
                    raw_memo=raw_memo,
                    _metadata_fallback=True,
                )
            avoided('private_sync_metadata', 'metadata')
    except NotFound:
        regional = audio_archive.derived_chunk_bucket()
        if (
            regional
            and not (download_kwargs or {}).get('if_generation_match')
            and path.startswith(f'chunks/{uid}/')
            and getattr(bucket, 'name', None) != regional
        ):
            return download_and_decode_chunk_blob(
                _get_storage_client().bucket(regional),
                path,
                uid,
                sample_rate,
                download_kwargs=download_kwargs,
                on_failure=on_failure,
                _metadata_fallback=_metadata_fallback,
            )
        if on_failure:
            on_failure('missing_blob')
        return None

    failure_result = 'decrypt_error' if encrypted else 'decode_error'
    try:
        raw_data = encryption.decrypt_audio_file(chunk_data, uid) if encrypted else chunk_data
        failure_result = 'decode_error'
        pcm_data = decode_opus_to_pcm(raw_data, sample_rate=sample_rate) if is_opus else raw_data
        del raw_data
        return align_pcm16_frames(pcm_data, path)
    except Exception:
        if on_failure:
            on_failure('decode_failed')
        log_failure(failure_result, 'opus' if is_opus else 'pcm16')
        return None


def download_audio_chunk_pcm(uid: str, path: str, sample_rate: int = 16000) -> bytes | None:
    """Bounded read of a single stored chunk for server coverage probes."""
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    return download_and_decode_chunk_blob(bucket, path, uid, sample_rate, download_kwargs={'timeout': 5, 'retry': None})


@object_get_reader(Reader.PLAYBACK_MEDIA)
def download_audio_chunks_and_merge(
    uid: str,
    conversation_id: str,
    timestamps: List[float],
    fill_gaps: bool = True,
    sample_rate: int = 16000,
    *,
    listed_chunks: Optional[List[Dict[str, Any]]] = None,
    chunk_loader: Optional[Callable[[str], bytes | None]] = None,
    strict_sources: bool = False,
    raw_memo: ReadMemo | None = None,
) -> bytes:
    """Merge selected timestamps with main's format priority and gap semantics.

    Batch ranges resolve selected timestamps. A supplied listing avoids repeated
    I/O; a supplied loader owns the shared semaphore and invocation budget.
    """

    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)

    raw_memo = ReadMemo() if raw_memo is None and chunk_loader is None else raw_memo
    actual_chunks = (
        list_audio_chunks(uid, conversation_id, raw_memo=raw_memo) if listed_chunks is None else listed_chunks
    )
    if strict_sources and (
        listed_chunks is None or chunk_loader is not None or any(not c.get('generation') for c in actual_chunks)
    ):
        raise ValueError('strict playback requires generation-stamped sources')

    requested = set(timestamps)
    aliases = {
        chunk['legacy_timestamp']: chunk['timestamp']
        for chunk in actual_chunks
        if 'legacy_timestamp' in chunk and chunk['timestamp'] not in requested
    }
    timestamps = [aliases.get(timestamp, timestamp) for timestamp in timestamps]
    raw_by_timestamp = {
        chunk['timestamp']: chunk
        for chunk in actual_chunks
        if chunk['path'].startswith(f'raw-live/{uid}/') or 'raw_offset_samples' in chunk
    }

    batch_paths: Dict[str, Dict[str, Any]] = {}
    ts_to_batch_path: Dict[float, str] = {}

    for chunk in actual_chunks:
        if chunk.get('is_batch'):
            path = chunk['path']
            batch_paths[path] = chunk

            # Parse batch range to determine covered timestamps
            filename = path.split('/')[-1]
            ts_str = _strip_extension(filename)
            if '-' in ts_str:
                start_str, end_str = ts_str.split('-', 1)
                batch_start = float(start_str)
                batch_end = float(end_str)
            else:
                batch_start = batch_end = float(ts_str)

            # Map requested timestamps that fall within this batch's range
            for ts in timestamps:
                if ts in raw_by_timestamp:
                    continue  # A raw fragment is never a rounded batch alias.
                if batch_start <= round(ts, 3) <= batch_end:
                    ts_to_batch_path[round(ts, 3)] = path

    def _download_and_decode_blob(path: str) -> bytes | None:
        if chunk_loader is not None:
            return chunk_loader(path)
        entry = next((item for item in actual_chunks if item['path'] == path), {})
        source = _get_storage_client().bucket(entry['bucket']) if entry.get('bucket') else bucket
        return download_and_decode_chunk_blob(
            source,
            path,
            uid,
            sample_rate,
            download_kwargs=(
                {'if_generation_match': entry['generation']}
                if strict_sources or (entry.get('bucket') and path.startswith(f'raw-live/{uid}/'))
                else None
            ),
            raw_memo=raw_memo,
            **(
                {'observed_generation': entry['generation']}
                if entry.get('generation') and default_on('PRIVATE_SYNC_VERIFIED_METADATA_REUSE_ENABLED')
                else {}
            ),
        )

    def download_single_chunk(timestamp: float) -> tuple[float, bytes | None]:
        """Download a single-chunk blob by trying extensions in priority order."""
        raw = raw_by_timestamp.get(timestamp)
        if raw is not None:
            pcm = _download_and_decode_blob(raw['path'])
            return timestamp, select_raw_pcm(pcm, raw, sample_rate) if pcm is not None else None
        formatted_timestamp = f'{timestamp:.3f}'

        for ext in ('opus.enc', 'enc', 'opus', 'bin'):
            chunk_path = f'chunks/{uid}/{conversation_id}/{formatted_timestamp}.{ext}'
            entry = next((item for item in actual_chunks if item['path'] == chunk_path), {})
            if strict_sources and entry and entry['timestamp'] != timestamp:
                entry = {}
            # A stamped or gap-fill (.6f) path need not round-trip through the sample clock.
            entry = entry or next(
                (
                    item
                    for item in actual_chunks
                    if item['timestamp'] == timestamp
                    and not item.get('is_batch')
                    and _get_extension_for_path(item['path']) == ext
                ),
                {},
            )
            if not entry:
                continue
            pcm_data = _download_and_decode_blob(entry['path'])
            if pcm_data is not None:
                return timestamp, pcm_data

        logger.warning(f"Warning: Chunk not found for timestamp {formatted_timestamp}")
        return (timestamp, None)

    chunk_results: Dict[float, bytes] = {}

    individual_timestamps = [ts for ts in timestamps if ts in raw_by_timestamp or round(ts, 3) not in ts_to_batch_path]
    individual_timestamps, frame_groups = group_frame_jobs(individual_timestamps, raw_by_timestamp)
    unique_batch_paths = list(set(ts_to_batch_path.values()))

    # Build unified job list: ('individual', ts) or ('batch', path)
    jobs = (
        [('individual', ts) for ts in individual_timestamps]
        + [('batch', p) for p in unique_batch_paths]
        + [('framed', p) for p in frame_groups]
    )

    def download_stored_chunk(path):
        if path in frame_groups:
            return read_frame_fragments(path, frame_groups[path], sample_rate, _download_and_decode_blob)
        return _download_and_decode_blob(path)

    def _submit_job(job: Tuple[str, Any]) -> Tuple[Any, str, Any]:
        kind, key = job
        # A supplied loader owns its shared download semaphore and invocation
        # budget. Do not acquire the same semaphore twice around its leaf I/O.
        if chunk_loader is None:
            _STORAGE_CHUNK_SEM.acquire()
        try:
            if kind == 'individual':
                f = storage_executor.submit(download_single_chunk, key)
            else:
                f = storage_executor.submit(download_stored_chunk, key)
            if chunk_loader is None:
                f.add_done_callback(lambda _: _STORAGE_CHUNK_SEM.release())
            return (f, kind, key)
        except Exception:
            if chunk_loader is None:
                _STORAGE_CHUNK_SEM.release()
            raise

    # Sliding window: at most _CHUNK_WINDOW_SIZE in-flight per call
    pending: Dict[Any, Tuple[Any, str, Any]] = {}
    failed_download = False
    job_iter = iter(jobs)
    for job in job_iter:
        finfo = _submit_job(job)
        pending[finfo[0]] = finfo
        if len(pending) >= _CHUNK_WINDOW_SIZE:
            break

    while pending:
        done, _ = wait(pending.keys(), return_when=FIRST_COMPLETED)
        for future in done:
            _, kind, key = pending.pop(future)
            try:
                if kind == 'framed':
                    fragments = future.result()
                    if fragments is None:
                        failed_download = True
                    else:
                        chunk_results.update(fragments)
                elif kind == 'individual':
                    timestamp, pcm_data = future.result()
                    if pcm_data is not None:
                        chunk_results[timestamp] = pcm_data
                    else:
                        failed_download = True
                else:
                    pcm_data = future.result()
                    if pcm_data is not None:
                        batch_info = batch_paths[key]
                        chunk_results[batch_info['timestamp']] = pcm_data
                    else:
                        failed_download = True
            except Exception as e:
                failed_download = True
                if kind == 'framed':
                    log_failure('other')
                else:
                    logger.warning(f"Chunk download failed ({kind}={key}): {e}")

        for job in job_iter:
            finfo = _submit_job(job)
            pending[finfo[0]] = finfo
            if len(pending) >= _CHUNK_WINDOW_SIZE:
                break

    if strict_sources and failed_download:
        raise RuntimeError('stamped playback source could not be read')

    # Merge chunks
    merged_data = bytearray()

    spans_by_timestamp = {chunk['timestamp']: chunk['span'] for chunk in actual_chunks if chunk.get('span') is not None}
    if spans_by_timestamp and set(chunk_results) <= set(spans_by_timestamp):
        # Audio-timeline v2: every chunk carries authoritative span metadata.
        # Trim overlaps exactly and insert silence only for real positive
        # gaps — never trust encoded blob size as coverage.
        cursor: Optional[float] = None
        for timestamp in sorted(chunk_results):
            pcm_data = chunk_results[timestamp]
            start = spans_by_timestamp[timestamp]['start']
            if cursor is not None:
                if start + 0.001 <= cursor:
                    trim_bytes = int((cursor - start) * sample_rate * 2)
                    trim_bytes -= trim_bytes % 2
                    if trim_bytes >= len(pcm_data):
                        continue
                    pcm_data = pcm_data[trim_bytes:]
                    start = cursor
                elif fill_gaps and start > cursor + 0.001:
                    gap_samples = int((start - cursor) * sample_rate)
                    merged_data.extend(bytes(gap_samples * 2))
            merged_data.extend(pcm_data)
            cursor = start + len(pcm_data) / (sample_rate * 2)
    elif fill_gaps and timestamps and chunk_results:
        # Sort timestamps to ensure proper ordering
        sorted_timestamps = sorted(timestamps)
        first_timestamp = sorted_timestamps[0]
        current_time = first_timestamp  # Track current audio end time in seconds

        for timestamp in sorted_timestamps:
            if timestamp not in chunk_results:
                continue

            pcm_data = chunk_results[timestamp]

            # Calculate gap from current position to this chunk's start
            gap_seconds = timestamp - current_time
            if gap_seconds > 0:
                # Insert silence: 16-bit mono = 2 bytes per sample
                gap_samples = int(gap_seconds * sample_rate)
                silence_bytes = bytes(gap_samples * 2)  # Zero bytes for silence
                merged_data.extend(silence_bytes)
                logger.debug(f"Filled {gap_seconds:.3f}s gap ({len(silence_bytes)} bytes) before chunk at {timestamp}")

            merged_data.extend(pcm_data)

            # Update current time based on chunk duration
            # PCM16 mono: 2 bytes per sample. A nested chunk must not rewind it.
            chunk_duration = len(pcm_data) / (sample_rate * 2)
            current_time = max(current_time, timestamp + chunk_duration)
    else:
        # Original behavior - just concatenate without gap filling
        for timestamp in timestamps:
            if timestamp in chunk_results:
                merged_data.extend(chunk_results[timestamp])

    # Free memory from chunk results immediately after merging
    chunk_results.clear()

    if not merged_data:
        raise FileNotFoundError(f"No chunks found for conversation {conversation_id}")

    return bytes(merged_data)


def get_cached_merged_audio_path(uid: str, conversation_id: str, audio_file_id: str) -> str:
    """Get the GCS path for a cached merged audio file."""
    return f'merged/{uid}/{conversation_id}/{audio_file_id}.wav'


@coalesce_rebuild
@object_get_reader(Reader.PLAYBACK_MEDIA)
def get_or_create_merged_audio(
    uid: str,
    conversation_id: str,
    audio_file_id: str,
    timestamps: List[float],
    pcm_to_wav_func: Callable[[bytes], bytes],
    fill_gaps: bool = True,
    sample_rate: int = 16000,
    caller: str = 'unknown',
) -> tuple[bytes, bool]:
    """Return (WAV bytes, cache hit), rebuilding missing or expired three-day entries."""
    bucket = _get_storage_client().bucket(audio_archive.regional_bucket(uid, private_cloud_sync_bucket))
    cache_path = get_cached_merged_audio_path(uid, conversation_id, audio_file_id)
    cache_blob = bucket.blob(cache_path)

    n_chunks = len(timestamps)
    log_ctx = f'uid={uid} convo={conversation_id} file={audio_file_id} caller={caller} chunks={n_chunks}'

    try:
        cache_blob.reload()
    except NotFound:
        pass
    else:
        metadata: Dict[str, Any] = cache_blob.metadata or {}
        expires_at_str = metadata.get('expires_at')

        if expires_at_str:
            try:
                expires_at = datetime.datetime.fromisoformat(expires_at_str)
                if datetime.datetime.now(datetime.timezone.utc) < expires_at:
                    logger.debug(f'audio_merge cache_hit {log_ctx}')
                    return cache_blob.download_as_bytes(), True
                logger.debug(f'audio_merge cache_expired {log_ctx}')
                if cache_blob.generation is not None:
                    try:
                        cache_blob.delete(if_generation_match=cache_blob.generation)
                    except (NotFound, PreconditionFailed):
                        pass
                    except Exception:
                        logger.warning(f'audio_merge cache_delete_failed {log_ctx}', exc_info=True)
            except (ValueError, TypeError):
                pass

    now = time.monotonic()
    with _merge_tracker_lock:
        if cache_path in _active_merges:
            elapsed = now - _active_merges[cache_path]
            logger.warning(f'audio_merge duplicate_concurrent {log_ctx} running_for={elapsed:.1f}s')
        if cache_path in _recent_merges:
            prev_time, prev_caller = _recent_merges[cache_path]
            age = now - prev_time
            if age < _RECENT_MERGE_WINDOW:
                logger.warning(f'audio_merge duplicate_recent {log_ctx} prev_caller={prev_caller} age={age:.0f}s')
        _active_merges[cache_path] = now
        if len(_active_merges) > _MERGE_TRACKER_MAX:
            _active_merges.clear()

    logger.info(f'audio_merge cache_miss {log_ctx}')

    merge_start = time.monotonic()
    try:
        pcm_data = download_audio_chunks_and_merge(
            uid, conversation_id, timestamps, fill_gaps=fill_gaps, sample_rate=sample_rate
        )
    finally:
        merge_duration = time.monotonic() - merge_start
        with _merge_tracker_lock:
            _active_merges.pop(cache_path, None)
            _recent_merges[cache_path] = (time.monotonic(), caller)
            if len(_recent_merges) > _MERGE_TRACKER_MAX:
                cutoff = time.monotonic() - _RECENT_MERGE_WINDOW
                stale = [k for k, (t, _) in _recent_merges.items() if t < cutoff]
                for k in stale:
                    del _recent_merges[k]

    wav_data = pcm_to_wav_func(pcm_data)
    del pcm_data

    wav_kb = len(wav_data) // 1024
    logger.info(f'audio_merge complete {log_ctx} duration={merge_duration:.1f}s size={wav_kb}KB')

    def _upload_to_cache():
        try:
            expires_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=3)
            cache_blob.custom_time = expires_at
            cache_blob.metadata = {
                'expires_at': expires_at.isoformat(),
                'audio_file_id': audio_file_id,
            }
            with owner_storage_write_gate(uid, getattr(cache_blob, 'bucket', None)):
                cache_blob.upload_from_string(wav_data, content_type='audio/wav')
            logger.info(f'audio_merge cached {log_ctx}')
        except Exception as e:
            logger.error(f'audio_merge cache_upload_failed {log_ctx}: {e}')

    if audio_archive.admitted(uid, 'COALESCE'):
        _upload_to_cache()
    else:
        storage_executor.submit(_upload_to_cache)

    return wav_data, False


@object_get_reader(Reader.PLAYBACK_MEDIA)
def get_merged_audio_signed_url(uid: str, conversation_id: str, audio_file_id: str) -> str | None:
    """Return a one-hour signed URL, or None for a missing or expired cached WAV."""
    bucket = _get_storage_client().bucket(audio_archive.regional_bucket(uid, private_cloud_sync_bucket))
    cache_path = get_cached_merged_audio_path(uid, conversation_id, audio_file_id)
    cache_blob = bucket.blob(cache_path)

    try:
        cache_blob.reload()
    except NotFound:
        return None

    metadata: Dict[str, Any] = cache_blob.metadata or {}
    expires_at_str = metadata.get('expires_at')

    if expires_at_str:
        try:
            expires_at = datetime.datetime.fromisoformat(expires_at_str)
            if datetime.datetime.now(datetime.timezone.utc) >= expires_at:
                return None  # Expired
        except (ValueError, TypeError):
            pass

    # Generate signed URL valid for 1 hour
    return _get_signed_url(cache_blob, 60)


def delete_cached_merged_audio(uid: str, conversation_id: str) -> None:
    """Delete all cached merged audio for a conversation."""
    bucket = _get_storage_client().bucket(audio_archive.regional_bucket(uid, private_cloud_sync_bucket))
    prefix = f'merged/{uid}/{conversation_id}/'
    for blob in bucket.list_blobs(prefix=prefix):
        blob.delete()


def _pcm_to_wav(pcm_data: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Convert PCM16 data to WAV format."""
    wav_buffer = io.BytesIO()
    with wave.open(wav_buffer, 'wb') as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)  # 16-bit audio
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm_data)
    return wav_buffer.getvalue()


# ----------------------------------------------------------------------------
# Speaker-embedding cache: per-segment voice embeddings derived from a
# conversation's stored audio, encrypted with the owner's key. It lives under
# audio/{uid}/{conversation_id}/ so conversation deletion and account deletion
# already purge it with the audio it was derived from.
# ----------------------------------------------------------------------------

SPEAKER_EMBEDDING_CACHE_NAME = 'speaker-embeddings.v1.enc'


def _speaker_embedding_cache_blob(uid: str, conversation_id: str):
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    return bucket.blob(f'audio/{uid}/{conversation_id}/{SPEAKER_EMBEDDING_CACHE_NAME}')


@object_get_reader(Reader.SPEAKER_EVIDENCE)
def download_speaker_embedding_cache(uid: str, conversation_id: str) -> Optional[bytes]:
    try:
        encrypted = _speaker_embedding_cache_blob(uid, conversation_id).download_as_bytes()
    except BlobNotFound:
        return None
    return encryption.decrypt_audio_file(encrypted, uid)


def upload_speaker_embedding_cache(uid: str, conversation_id: str, data: bytes) -> None:
    blob = _speaker_embedding_cache_blob(uid, conversation_id)
    with owner_storage_write_gate(uid, getattr(blob, 'bucket', None)):
        blob.upload_from_string(encryption.encrypt_audio_chunk(data, uid), content_type='application/octet-stream')


# The v1 framing stays readable. Evidence-policy results use a separate object:
# old pusher ignores actual evidence seconds and must never consume these vectors.
# Keep legacy objects untouched/readable; account/conversation audio deletion
# purges both names under the same owner-encrypted audio prefix.
OWNER_EVIDENCE_CACHE_NAME = 'speaker-embeddings.owner-evidence.v1.enc'


def _owner_evidence_cache_blob(uid: str, conversation_id: str):
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    return bucket.blob(f'audio/{uid}/{conversation_id}/{OWNER_EVIDENCE_CACHE_NAME}')


@object_get_reader(Reader.SPEAKER_EVIDENCE)
def download_owner_evidence_cache(uid: str, conversation_id: str) -> Optional[bytes]:
    try:
        encrypted = _owner_evidence_cache_blob(uid, conversation_id).download_as_bytes()
    except BlobNotFound:
        # No mass v1 invalidation: new consumers can still group legacy vectors,
        # with zero identity evidence when physical duration is absent.
        return download_speaker_embedding_cache(uid, conversation_id)
    return encryption.decrypt_audio_file(encrypted, uid)


def upload_owner_evidence_cache(uid: str, conversation_id: str, data: bytes) -> None:
    """Store the vectors unless the conversation is deleted, checked before and after the write."""
    if conversation_tombstones.is_deleted(uid, conversation_id):
        return
    blob = _owner_evidence_cache_blob(uid, conversation_id)
    with owner_storage_write_gate(uid, getattr(blob, 'bucket', None)):
        blob.upload_from_string(encryption.encrypt_audio_chunk(data, uid), content_type='application/octet-stream')
    try:
        deleted = conversation_tombstones.is_deleted(uid, conversation_id)
    except Exception:
        # An unconfirmed check after the write cannot retain derived voice data.
        _delete_owner_evidence_cache(uid, blob)
        raise
    if deleted:
        _delete_owner_evidence_cache(uid, blob)


def _delete_owner_evidence_cache(uid: str, blob) -> None:
    """Erase the exact version this upload wrote: the bucket keeps older ones."""
    try:
        legal_holds.assert_account_deletion_permitted(uid)
    except legal_holds.LegalHoldActive:
        return  # A held account's delete keeps the conversation's objects and erases them on release.
    try:
        audio_purge.delete_generation(blob)
    except BlobNotFound:
        pass  # The conversation's own purge removed it first.


def _owner_prompt_embedding_cache_blob(uid: str, conversation_id: str):
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    return bucket.blob(f'audio/{uid}/{conversation_id}/owner-prompt-embeddings.v1.enc')


@object_get_reader(Reader.SPEAKER_EVIDENCE)
def download_owner_prompt_embedding_cache(uid: str, conversation_id: str) -> Optional[bytes]:
    try:
        encrypted = _owner_prompt_embedding_cache_blob(uid, conversation_id).download_as_bytes()
    except BlobNotFound:
        return None
    return encryption.decrypt_audio_file(encrypted, uid)


def upload_owner_prompt_embedding_cache(uid: str, conversation_id: str, data: bytes) -> None:
    blob = _owner_prompt_embedding_cache_blob(uid, conversation_id)
    with owner_storage_write_gate(uid, getattr(blob, 'bucket', None)):
        blob.upload_from_string(encryption.encrypt_audio_chunk(data, uid), content_type='application/octet-stream')


def delete_owner_prompt_embedding_cache(uid: str, conversation_id: str) -> None:
    if not private_cloud_sync_bucket:
        return  # No private store was provisioned, so no prompt object exists.
    try:
        _owner_prompt_embedding_cache_blob(uid, conversation_id).delete()
    except BlobNotFound:
        pass


# ----------------------------------------------------------------------------
# Playback artifacts: merged MP3 under playback/, expiry via the bucket's
# 30-day lifecycle rule on the prefix (existence == validity, no metadata).
# ----------------------------------------------------------------------------

PLAYBACK_ARTIFACT_PREFIX = 'playback'


def _playback_artifact_blob(uid: str, conversation_id: str, audio_file_id: str):
    bucket = _get_storage_client().bucket(audio_archive.regional_bucket(uid, private_cloud_sync_bucket))
    return bucket.blob(f'{PLAYBACK_ARTIFACT_PREFIX}/{uid}/{conversation_id}/{audio_file_id}.mp3')


@object_get_reader(Reader.PLAYBACK_MEDIA)
def get_playback_artifact_signed_url(uid: str, conversation_id: str, audio_file_id: str):
    blob = _playback_artifact_blob(uid, conversation_id, audio_file_id)
    if not blob.exists():
        return None
    return _get_signed_url(blob, 60)


@object_get_reader(Reader.PLAYBACK_MEDIA)
def download_playback_artifact(uid: str, conversation_id: str, audio_file_id: str):
    blob = _playback_artifact_blob(uid, conversation_id, audio_file_id)
    try:
        return blob.download_as_bytes()
    except BlobNotFound:
        return None


@object_get_reader(Reader.PLAYBACK_MEDIA)
def upload_playback_artifact(uid: str, conversation_id: str, audio_file_id: str, mp3_data: bytes) -> None:
    blob = _playback_artifact_blob(uid, conversation_id, audio_file_id)
    with owner_storage_write_gate(uid, getattr(blob, 'bucket', None)):
        write_once(blob, mp3_data)


def _playback_unavailable_blob(uid: str, conversation_id: str, audio_file_id: str):
    bucket = _get_storage_client().bucket(audio_archive.regional_bucket(uid, private_cloud_sync_bucket))
    return bucket.blob(f'{PLAYBACK_ARTIFACT_PREFIX}/{uid}/{conversation_id}/{audio_file_id}.unavailable')


def mark_playback_unavailable(uid: str, conversation_id: str, audio_file_id: str, reason: str) -> None:
    """Mark an audio file as unbuildable (e.g. source chunks gone).

    Without this, /urls would report the file as pending forever and clients
    would poll to exhaustion. The marker lives under playback/ so the 30-day
    lifecycle rule grants even these a retry eventually.
    """
    blob = _playback_unavailable_blob(uid, conversation_id, audio_file_id)
    with owner_storage_write_gate(uid, getattr(blob, 'bucket', None)):
        blob.upload_from_string(reason, content_type='text/plain')


@object_get_reader(Reader.PLAYBACK_MEDIA)
def is_playback_unavailable(uid: str, conversation_id: str, audio_file_id: str) -> bool:
    return _playback_unavailable_blob(uid, conversation_id, audio_file_id).exists()


@object_get_reader(Reader.PLAYBACK_MEDIA)
def get_playback_failure_retry_epoch(
    uid: str, conversation_id: str, audio_file_id: str | None = None, *, fingerprint: str | None = None
) -> str | None:
    """Allow an accessed failed merge one new task per marker generation.

    Merge failures and conversation piece-readiness expiry (pieces may land late)
    retry; missing/empty/source-changed verdicts stay terminal. A failed retry
    writes a fresh marker and waits another 15 minutes, rather than creating a
    task on every client poll or waiting for the 30-day lifecycle. No marker or
    audio object is deleted. Marker generation escapes the task-name tombstone.
    """
    if not playback_manifest_recovery_enabled():
        return None
    blob = (
        _playback_unavailable_blob(uid, conversation_id, audio_file_id)
        if audio_file_id is not None
        else _conversation_playback_unavailable_blob(uid, conversation_id)
    )
    try:
        blob.reload()
        updated = blob.updated
        if not isinstance(updated, datetime.datetime) or time.time() - updated.timestamp() < 900 or not blob.generation:
            return None
        content = blob.download_as_bytes(if_generation_match=blob.generation).decode()
    except (BlobNotFound, PreconditionFailed, UnicodeDecodeError):
        return None
    expected = {f'{fingerprint}:merge_failed', f'{fingerprint}:piece_readiness_expired'}
    return f'mf{blob.generation}' if content in (expected if audio_file_id is None else {'merge_failed'}) else None


def enqueue_conversation_audio_merge(
    uid: str, conversation_id: str, audio_files: List[Dict[str, Any]], caller: str, *, playback_epoch: str | None = None
) -> None:
    """Enqueue one audio-merge Cloud Task per audio file (named-task deduped).

    Enqueue failures are swallowed: the file stays pending and the next /urls
    poll re-enqueues it.
    """
    if playback_on_demand() and caller not in {'precache_endpoint', 'sync_urls', 'sync_download'}:
        return
    for af in audio_files:
        audio_file_id = af.get('id')
        timestamps = af.get('chunk_timestamps')
        if not audio_file_id or not timestamps:
            continue
        try:
            enqueue_audio_merge_job(
                {
                    'schema_version': 1,
                    'uid': uid,
                    'conversation_id': conversation_id,
                    'audio_file_id': audio_file_id,
                    'timestamps': timestamps,
                    **({'source_fingerprint': af['source_fingerprint']} if af.get('source_fingerprint') else {}),
                    'caller': caller,
                    **({'recovery_epoch': af['_playback_retry_epoch']} if af.get('_playback_retry_epoch') else {}),
                    **({'playback_epoch': playback_epoch} if playback_epoch and not playback_on_demand() else {}),
                    **({'on_demand': True, 'requested_at': time.time()} if playback_on_demand() else {}),
                }
            )
        except Exception as e:
            logger.error(f'audio_merge: enqueue failed conv={conversation_id} file={audio_file_id}: {e}')


# ----------------------------------------------------------------------------
# Conversation playback uses an immutable fingerprint key; legacy keys remain readable.
# ----------------------------------------------------------------------------

CONVERSATION_ARTIFACT_NAME = 'conversation'
# Bump whenever gap collapse, span projection, or MP3 export settings change.
CONVERSATION_BUILD_FORMAT = 'dense-gap-collapse-spans-mp3-48k-16khz-v1'


def compute_audio_files_fingerprint(
    audio_files: List[Dict[str, Any]], *, origin: Any = None, source_identity: bool = False
) -> str:
    """Order-independent artifact and Cloud Tasks dedup key for the logical playback manifest.
    Eager keys include each file id, count, last timestamp and validated span layout. A changed
    span or late chunk must invalidate the saved artifact even when file ids are stable.
    Storage encoding is never part of the identity.
    """
    logical_files = [unpack_audio_file(f) for f in audio_files]
    if source_identity or playback_on_demand():
        # Keep the logical IDs in the manifest for old client aliases. New IDs
        # already derive from every ordered source object generation/checksum.
        manifest = [
            {
                key: af.get(key)
                for key in ('id', 'source_fingerprint', 'chunk_timestamps', 'chunk_spans', 'started_at', 'duration')
            }
            for af in logical_files
        ]
        return hashlib.sha256(
            json.dumps(
                {
                    'format': CONVERSATION_BUILD_FORMAT,
                    'files': sorted(manifest, key=lambda part: json.dumps(part, sort_keys=True, default=str)),
                    'origin': origin,
                },
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
    parts = []
    for af in logical_files:
        if not (af.get('id') and af.get('chunk_timestamps')):
            continue
        entry = [af['id'], len(af['chunk_timestamps']), round(sorted(af['chunk_timestamps'])[-1], 3)]
        spans = af.get('chunk_spans')
        if spans:
            bounds = [chunk_span_bounds(span) for span in spans]
            entry.append([[round(b[0], 3), round(b[1], 3)] if b else None for b in bounds])
        parts.append(entry)
    parts.sort(key=lambda p: p[0])
    return hashlib.sha1(json.dumps(parts).encode()).hexdigest()[:12]


def _conversation_playback_blob(uid: str, conversation_id: str, fingerprint: str | None = None):
    bucket = _get_storage_client().bucket(audio_archive.regional_bucket(uid, private_cloud_sync_bucket))
    name = f'conversation-{fingerprint}' if fingerprint else CONVERSATION_ARTIFACT_NAME
    return bucket.blob(f'{PLAYBACK_ARTIFACT_PREFIX}/{uid}/{conversation_id}/{name}.mp3')


@object_get_reader(Reader.PLAYBACK_MEDIA)
def get_conversation_playback_signed_url(uid: str, conversation_id: str, fingerprint: str | None = None):
    blob = _conversation_playback_blob(uid, conversation_id, fingerprint)
    if not blob.exists():
        return None
    return _get_signed_url(blob, 60)


@object_get_reader(Reader.PLAYBACK_MEDIA)
def upload_conversation_playback_artifact(
    uid: str, conversation_id: str, mp3_data: bytes, fingerprint: str | None = None, *, spans=None
) -> None:
    blob = _conversation_playback_blob(uid, conversation_id, fingerprint)
    with owner_storage_write_gate(uid, getattr(blob, 'bucket', None)):
        write_once(blob, mp3_data, spans=spans)


@object_get_reader(Reader.PLAYBACK_MEDIA)
def get_conversation_playback_manifest(uid: str, conversation_id: str, fingerprint: str):
    blob = _conversation_playback_blob(uid, conversation_id, fingerprint)
    with owner_storage_write_gate(uid, getattr(blob, 'bucket', None)):
        return cached_manifest(blob)


def _conversation_playback_unavailable_blob(uid: str, conversation_id: str):
    bucket = _get_storage_client().bucket(audio_archive.regional_bucket(uid, private_cloud_sync_bucket))
    return bucket.blob(f'{PLAYBACK_ARTIFACT_PREFIX}/{uid}/{conversation_id}/{CONVERSATION_ARTIFACT_NAME}.unavailable')


def mark_conversation_playback_unavailable(uid: str, conversation_id: str, fingerprint: str, reason: str) -> None:
    """Marker content carries the fingerprint it was written for: a marker for a
    stale fingerprint is ignored on read (late chunks may fix a chunks_missing verdict)."""
    blob = _conversation_playback_unavailable_blob(uid, conversation_id)
    with owner_storage_write_gate(uid, getattr(blob, 'bucket', None)):
        blob.upload_from_string(f'{fingerprint}:{reason}', content_type='text/plain')


@object_get_reader(Reader.PLAYBACK_MEDIA)
def get_conversation_playback_unavailable_fingerprint(uid: str, conversation_id: str) -> Optional[str]:
    blob = _conversation_playback_unavailable_blob(uid, conversation_id)
    try:
        content = blob.download_as_bytes().decode()
    except BlobNotFound:
        return None
    return content.split(':', 1)[0] if content else None


def enqueue_conversation_artifact_build(
    uid: str,
    conversation_id: str,
    fingerprint: str,
    caller: str,
    *,
    playback_epoch: str | None = None,
    recovery_epoch: str | None = None,
) -> None:
    """Enqueue the conversation-level artifact build (named-task deduped on the
    fingerprint). Failures are swallowed: the next /urls poll re-enqueues."""
    if playback_on_demand() and caller not in {'precache_endpoint', 'sync_urls', 'sync_download'}:
        return
    try:
        enqueue_audio_merge_job(
            {
                'schema_version': 2,
                'uid': uid,
                'conversation_id': conversation_id,
                'fingerprint': fingerprint,
                'caller': caller,
                **({'recovery_epoch': recovery_epoch} if recovery_epoch else {}),
                **({'playback_epoch': playback_epoch} if playback_epoch and not playback_on_demand() else {}),
                **({'on_demand': True, 'requested_at': time.time()} if playback_on_demand() else {}),
            }
        )
    except Exception as e:
        logger.error(f'audio_merge: conversation enqueue failed conv={conversation_id}: {e}')


@object_get_reader(Reader.PLAYBACK_MEDIA)
def download_legacy_merged_wav(uid: str, conversation_id: str, audio_file_id: str):
    """Download a legacy merged WAV cache blob directly — never merges.

    Used by the artifact-backed download path so a cached blob missing
    expires_at metadata can't fall through get_or_create_merged_audio into
    the inline merge pipeline (Greptile P1 on #7872).
    """
    bucket = _get_storage_client().bucket(audio_archive.regional_bucket(uid, private_cloud_sync_bucket))
    blob = bucket.blob(get_cached_merged_audio_path(uid, conversation_id, audio_file_id))
    try:
        return blob.download_as_bytes()
    except BlobNotFound:
        return None


@coalesce_rebuild
def precache_conversation_audio(
    uid: str, conversation_id: str, audio_files: List[Dict[str, Any]], fill_gaps: bool = True, sample_rate: int = 16000
) -> None:
    """
    Pre-cache all audio files for a conversation in a background thread.

    Args:
        uid: User ID
        conversation_id: Conversation ID
        audio_files: List of audio file dicts with 'id' and 'chunk_timestamps'
        fill_gaps: If True, insert silence between chunks to maintain time alignment. Default True.
        sample_rate: Audio sample rate in Hz (default 16000)
    """
    if not audio_files or playback_on_demand():
        return

    if is_audio_merge_dispatch_enabled():
        # Eager build at conversation completion, off-process via Cloud Tasks
        enqueue_conversation_audio_merge(uid, conversation_id, audio_files, caller='process_conversation')
        return

    def _precache_all():
        def _cache_single(af: Dict[str, Any]) -> None:
            try:
                audio_file_id = af.get('id')
                timestamps = af.get('chunk_timestamps')
                if not audio_file_id or not timestamps:
                    return
                get_or_create_merged_audio(
                    uid=uid,
                    conversation_id=conversation_id,
                    audio_file_id=audio_file_id,
                    timestamps=timestamps,
                    pcm_to_wav_func=_pcm_to_wav,
                    fill_gaps=fill_gaps,
                    sample_rate=sample_rate,
                    caller='process_conversation',
                )
            except Exception as e:
                logger.error(f"[PRECACHE] Error caching audio file {af.get('id')}: {e}")

        futures: List[Any] = []
        for af in audio_files:
            _PRECACHE_FILE_SEM.acquire()
            try:
                f = storage_executor.submit(_cache_single, af)
                f.add_done_callback(lambda _: _PRECACHE_FILE_SEM.release())
                futures.append(f)
            except Exception:
                _PRECACHE_FILE_SEM.release()
                raise
        for future in as_completed(futures):
            try:
                future.result()
            except Exception:
                pass

    postprocess_executor.submit(_precache_all)


# **********************************
# ************* UTILS **************
# **********************************


def download_blob_bytes(bucket_name: str, path: str) -> bytes:
    """
    Download blob content as bytes from GCS.

    Args:
        bucket_name: Name of the GCS bucket
        path: Path to the blob within the bucket

    Returns:
        Blob content as bytes

    Raises:
        NotFound: If the blob doesn't exist
    """
    bucket = _get_storage_client().bucket(bucket_name)
    blob = bucket.blob(path)
    return blob.download_as_bytes()


def delete_blob(bucket_name: str, path: str) -> bool:
    """
    Delete a blob from GCS.

    Args:
        bucket_name: Name of the GCS bucket
        path: Path to the blob within the bucket

    Returns:
        True if deleted, False if not found
    """
    bucket = _get_storage_client().bucket(bucket_name)
    blob = bucket.blob(path)
    try:
        blob.delete()
        return True
    except NotFound:
        return False


def download_speech_profile_bytes(path: str) -> bytes:
    """
    Download speech profile/sample audio from GCS.

    Args:
        path: GCS path to the sample (e.g., '{uid}/people_profiles/{person_id}/{filename}.wav')

    Returns:
        Audio bytes (WAV format)

    Raises:
        NotFound: If the sample doesn't exist
    """
    if not speech_profiles_bucket:
        raise BlobNotFound('Speech profile storage is not configured')
    return download_blob_bytes(speech_profiles_bucket, path)


def delete_speech_profile_blob(path: str) -> bool:
    """
    Delete speech profile/sample from GCS.

    Args:
        path: GCS path to the sample

    Returns:
        True if deleted, False if not found
    """
    if not speech_profiles_bucket:
        return False
    return _delete_voice_sample(_get_storage_client().bucket(speech_profiles_bucket).blob(path))


def _get_signed_url(blob: Any, minutes: int) -> str:
    bucket_name = getattr(getattr(blob, 'bucket', None), 'name', '')
    cache_key = (
        f'{bucket_name}/{blob.name}' if bucket_name and bucket_name == os.getenv('BUCKET_AUDIO_DERIVED') else blob.name
    )
    # A link with little life left would stop in the middle of playback, so sign a new one.
    if (cached := get_cached_signed_url(cache_key)) and get_cached_signed_url_ttl(cache_key) >= minutes * 60 // 4:
        return cached

    signer = iam_signing_kwargs(getattr(blob, "client", None))
    signed_url: str = blob.generate_signed_url(
        version="v4", expiration=datetime.timedelta(minutes=minutes), method="GET", **signer
    )
    cache_signed_url(cache_key, signed_url, minutes * 60)
    return signed_url


def upload_app_logo(file_path: str, app_id: str):
    bucket = _get_storage_client().bucket(omi_apps_bucket)
    path = f'{app_id}.png'
    blob = bucket.blob(path)
    blob.cache_control = 'public, no-cache'
    blob.upload_from_filename(file_path)
    return blob.public_url


def delete_app_logo(img_url: str):
    prefix = f'https://storage.googleapis.com/{omi_apps_bucket}/'
    # Require the URL to START WITH the app-logo prefix, not merely contain it: a foreign-bucket URL
    # embedding the prefix later could otherwise delete an unrelated object (this is a deletion path).
    if not img_url.startswith(prefix):
        logger.warning(f'delete_app_logo: url not in {omi_apps_bucket}, skipping')
        return
    bucket = _get_storage_client().bucket(omi_apps_bucket)
    path = img_url[len(prefix) :]
    logger.info(f'delete_app_logo {path}')
    blob = bucket.blob(path)
    blob.delete()


def upload_app_thumbnail(file_path: str, thumbnail_id: str) -> str:
    bucket = _get_storage_client().bucket(app_thumbnails_bucket)
    path = f'{thumbnail_id}.jpg'
    blob = bucket.blob(path)
    blob.cache_control = 'public, no-cache'
    blob.upload_from_filename(file_path)
    return blob.public_url


def get_app_thumbnail_url(thumbnail_id: str) -> str:
    path = f'{thumbnail_id}.jpg'
    return (
        local_public_url(app_thumbnails_bucket, path)
        or f'https://storage.googleapis.com/{app_thumbnails_bucket}/{path}'
    )


# **********************************
# ************* CHAT FILES **************
# **********************************
CHAT_FILES_CACHE_PREFIX = 'chat_files'


def get_chat_files_bucket(bucket_name: Optional[str] = None) -> Any:
    return _get_storage_client().bucket(bucket_name or chat_files_bucket)


def upload_multi_chat_files(files_name: List[str], uid: str) -> Dict[str, str]:
    """Upload chat file thumbnails to private GCS storage, returning `{source_path: '{uid}/{name}'}`."""
    bucket = _get_storage_client().bucket(chat_files_bucket)
    dictFiles: Dict[str, str] = {}
    with owner_storage_write_gate(uid, bucket):
        for name in files_name:
            try:
                source_path = Path(name)
                blob_path = f'{uid}/{source_path.name}'
                blob = bucket.blob(blob_path)
                blob.cache_control = 'private, max-age=3600'
                blob.upload_from_filename(str(source_path))
                if chat_files_bucket:
                    try:
                        delete_cached_signed_url(f'{CHAT_FILES_CACHE_PREFIX}/{chat_files_bucket}/{blob_path}')
                    except Exception as e:
                        logger.warning('chat_files signed URL cache eviction failed: %s', type(e).__name__)
                dictFiles[name] = blob_path
            except Exception as e:
                logger.error("Failed to upload {} due to exception: {}".format(name, e))
    return dictFiles


# **************************************************
# ************* DESKTOP UPDATES ********************
# **************************************************


def get_desktop_update_signed_url(blob_path: str, expiration_hours: int = 1) -> str:
    """
    Generate a signed URL for a desktop update file (ZIP).

    Args:
        blob_path: Path to the blob in GCS (e.g., "1.0.78+474-macos/1.0.78+474-macos.zip")
        expiration_hours: Hours until the URL expires (default: 1 hour)

    Returns:
        Signed URL valid for the specified duration
    """
    bucket = _get_storage_client().bucket(desktop_updates_bucket)
    blob = bucket.blob(blob_path)

    # Use existing _get_signed_url helper with caching
    return _get_signed_url(blob, expiration_hours * 60)


# **************************************************
# ****** SCREEN FRAMES (meeting-note screenshots) ***
# **************************************************
#
# Path convention: {uid}/{conversation_id}/{frame_id}.jpg and
# {uid}/{conversation_id}/{frame_id}_thumb.jpg (contract §8).
#
# upload_screen_frame_blobs is called from exactly one place in the codebase:
# utils/screen_frames/writer.py — the writer described in contract §5 that is
# the only code path allowed to write BUCKET_SCREEN_FRAMES. Nothing else
# should call it. In production this bucket-writing call runs under a
# separate service account scoped to BUCKET_SCREEN_FRAMES only (contract §5
# deploy prerequisite; not something this change provisions).

SCREEN_FRAME_SIGNED_URL_MINUTES = 60
# A cached URL is reused only with this much life left, so a client that renews
# at the reported expiry never holds a URL that is about to die.
SCREEN_FRAME_MIN_REUSE_SECONDS = 15 * 60


def _screen_frame_signed_url(blob: Any) -> Tuple[str, datetime.datetime]:
    """A signed URL and its TRUE expiry: a cache hit reports the cached signature's remaining life."""
    now = datetime.datetime.now(datetime.timezone.utc)
    cached = get_cached_signed_url(blob.name)
    remaining = get_cached_signed_url_ttl(blob.name) if cached else 0
    if cached and remaining >= SCREEN_FRAME_MIN_REUSE_SECONDS:
        return cached, now + datetime.timedelta(seconds=remaining)
    signer = iam_signing_kwargs(getattr(blob, "client", None))
    lifetime = datetime.timedelta(minutes=SCREEN_FRAME_SIGNED_URL_MINUTES)
    signed_url: str = blob.generate_signed_url(version="v4", expiration=lifetime, method="GET", **signer)
    cache_signed_url(blob.name, signed_url, SCREEN_FRAME_SIGNED_URL_MINUTES * 60)
    return signed_url, now + lifetime


def _screen_frame_blob_path(uid: str, conversation_id: str, frame_id: str) -> str:
    return f'{uid}/{conversation_id}/{frame_id}.jpg'


def _screen_frame_thumbnail_blob_path(uid: str, conversation_id: str, frame_id: str) -> str:
    return f'{uid}/{conversation_id}/{frame_id}_thumb.jpg'


def configured_screen_frames_bucket() -> Optional[str]:
    """This environment's frame bucket; frame docs in the shared Firestore record theirs."""
    return (os.getenv('BUCKET_SCREEN_FRAMES') or '').strip() or screen_frames_bucket or None


def _require_screen_frames_bucket() -> str:
    bucket = configured_screen_frames_bucket()
    if not bucket:
        raise RuntimeError('BUCKET_SCREEN_FRAMES is not configured')
    return bucket


def upload_screen_frame_blobs(
    uid: str,
    conversation_id: str,
    frame_id: str,
    jpeg_bytes: bytes,
    thumbnail_jpeg_bytes: bytes,
) -> None:
    """Write the canonical frame and its thumbnail. Writer-only — see module note above."""
    bucket = _get_storage_client().bucket(_require_screen_frames_bucket())
    content_blob = bucket.blob(_screen_frame_blob_path(uid, conversation_id, frame_id))
    content_blob.upload_from_string(jpeg_bytes, content_type='image/jpeg')
    thumb_blob = bucket.blob(_screen_frame_thumbnail_blob_path(uid, conversation_id, frame_id))
    thumb_blob.upload_from_string(thumbnail_jpeg_bytes, content_type='image/jpeg')


def get_screen_frame_signed_url(uid: str, conversation_id: str, frame_id: str) -> Tuple[str, datetime.datetime]:
    bucket = _get_storage_client().bucket(_require_screen_frames_bucket())
    return _screen_frame_signed_url(bucket.blob(_screen_frame_blob_path(uid, conversation_id, frame_id)))


def get_screen_frame_thumbnail_signed_url(
    uid: str, conversation_id: str, frame_id: str
) -> Tuple[str, datetime.datetime]:
    bucket = _get_storage_client().bucket(_require_screen_frames_bucket())
    return _screen_frame_signed_url(bucket.blob(_screen_frame_thumbnail_blob_path(uid, conversation_id, frame_id)))


def download_screen_frame_bytes(uid: str, conversation_id: str, frame_id: str, *, timeout: float) -> bytes:
    """Read one canonical frame from this environment's bucket, bounded by ``timeout`` seconds."""
    bucket = _get_storage_client().bucket(_require_screen_frames_bucket())
    blob = bucket.blob(_screen_frame_blob_path(uid, conversation_id, frame_id))
    # retry=None: the library's default retry runs to a 120 s deadline, far past the caller's budget.
    return blob.download_as_bytes(timeout=timeout, retry=None)


def delete_screen_frame_blobs(uid: str, conversation_id: str, frame_id: str, *, bucket: Optional[str] = None) -> None:
    """Delete both GCS objects for a frame and their cached signed URLs.

    A delete that leaves bytes in the bucket, or a still-live cached signed
    URL, is a bug, not a partial success (contract §8) — so both object
    deletes and both cache evictions happen here unconditionally, even if
    one of the blobs was already missing.
    """
    content_path = _screen_frame_blob_path(uid, conversation_id, frame_id)
    thumb_path = _screen_frame_thumbnail_blob_path(uid, conversation_id, frame_id)
    try:
        bucket_name = bucket or _require_screen_frames_bucket()
        delete_blob(bucket_name, content_path)
        delete_blob(bucket_name, thumb_path)
    finally:
        # A signed URL must stop being handed out even when the object delete failed.
        delete_cached_signed_url(content_path)
        delete_cached_signed_url(thumb_path)


def screen_frame_object_paths(uid: str, conversation_id: str, frame_id: str) -> List[str]:
    return [
        _screen_frame_blob_path(uid, conversation_id, frame_id),
        _screen_frame_thumbnail_blob_path(uid, conversation_id, frame_id),
    ]


def _capture_only_names(metadata: Dict[str, str], conversation_id: str) -> bool:
    """A retry can undo an earlier write only for the same, unshared conversation."""
    if conversation_id in ('unknown', 'multiple') or metadata.get('conversation_id') != conversation_id:
        return False
    if archive_links.UNCERTAIN in metadata:
        return False
    try:
        linked = json.loads(metadata.get('conversation_ids', '[]'))
        return (
            isinstance(linked, list)
            and all(cid == conversation_id for cid in linked)
            and archive_links.final_ids(metadata).issubset({conversation_id})
        )
    except (TypeError, ValueError):
        return False


def archive_capture_bytes(
    uid: str,
    raw: bytes,
    prefix: str,
    name: str,
    metadata: Dict[str, Any],
    *,
    data_protection_level: Optional[str] = None,
    manifest_identity: Optional[str] = None,
    bucket: Any = None,
    created_objects: Any = None,
) -> str:
    """Shared canonical writer: plaintext identity, owner fencing, unchanged payload.

    ``created_objects`` is a list that receives the path and generation if this call created the object. With it, a
    deletion during the write leaves an object that existed before: that one may belong to a conversation that stays.
    """
    if bucket is None:
        bucket = get_private_cloud_sync_bucket()
    protection = data_protection_level or users_db.get_data_protection_level(uid)
    digest = hashlib.sha256(raw).hexdigest()
    encrypted = encryption.uses_at_rest_encryption(protection)
    payload = encryption.encrypt_audio_chunk(raw, uid) if encrypted else raw
    suffix = '.enc' if encrypted else ''
    if manifest_identity is not None and (prefix != 'audio-outbox' or len(manifest_identity) != 64):
        raise ValueError('invalid deterministic manifest identity')
    path = f'{prefix}/{uid}/{name}/{manifest_identity or digest}.bin{suffix}'
    blob = bucket.blob(path)
    metadata = dict(metadata)
    content = metadata.pop('_archive_content', None)
    hint = metadata.pop('_archive_hint', None)
    blob.metadata = provenance(raw, {**metadata, 'encrypted': str(encrypted).lower()})
    custody_conversation = (
        metadata.get('conversation_id') if metadata.get('custody_schema') == 'audio_custody_v1' else None
    )
    created = True
    with owner_storage_write_gate(uid, bucket):
        if content and prefix == 'raw-mobile-batch' and uses_real_gcs_bucket(bucket):
            archive_links.register(uid, content, path, hint)
        # Before the write only: a live operation's socket lease may answer (SCA-3508 L1).
        with live_privacy_lease.before_write():
            deleted = bool(custody_conversation) and conversation_tombstones.is_deleted(uid, str(custody_conversation))
        if deleted:
            raise audio_packs.CaptureDeleted('audio custody refused by conversation deletion intent')
        try:
            blob.upload_from_string(
                payload, content_type='application/octet-stream', if_generation_match=0, timeout=10, retry=None
            )
            if created_objects is not None:
                created_objects.append((path, int(blob.generation)))
        except PreconditionFailed:
            # A successful earlier upload is immutable. Do not rotate encrypted
            # ciphertext or add a billable generation on an acceptance retry.
            blob.reload()
            if (blob.metadata or {}).get('sha256') != digest:
                raise ValueError('capture identity collision')
            created = False
        # A purge may have missed an in-flight write. A matching digest alone
        # does not tie an existing object to the conversation being deleted.
        if custody_conversation and conversation_tombstones.is_deleted(uid, str(custody_conversation)):
            if not created and (
                created_objects is not None or not _capture_only_names(blob.metadata or {}, str(custody_conversation))
            ):
                raise audio_packs.CaptureDeleted('audio custody deleted during archive upload')
            generation = blob.generation
            # The initial GCS metageneration is 1. Never reload a missing version by name.
            metageneration = 1 if created else getattr(blob, 'metageneration', None)
            if not generation or not metageneration:
                raise audio_packs.CaptureDeleted('deleted capture cleanup requires both versions')
            try:
                blob.delete(
                    if_generation_match=int(generation),
                    if_metageneration_match=int(metageneration),
                    timeout=10,
                    retry=None,
                )
            except (NotFound, PreconditionFailed):
                pass  # Already gone, replaced, or linked elsewhere. Never retry against a newer version.
            invalidate_pack_index(bucket, uid, str(custody_conversation))
            raise audio_packs.CaptureDeleted('audio custody deleted during archive upload')
    if not created:
        return path
    if prefix == 'raw-live' and metadata.get('conversation_id'):
        invalidate_pack_index(bucket, uid, str(metadata['conversation_id']))
    source = {'raw-live': 'live', 'raw-sync': 'sync', 'raw-mobile-batch': 'mobile'}.get(prefix, 'other')
    codec = metadata.get('codec', 'unknown')
    codec = codec if codec in {'opus', 'flac', 'pcm16', 'pcm8', 'aac', 'lc3'} else 'unknown'
    ARCHIVE_OBJECTS.labels(source=source, codec=codec).inc()
    ARCHIVE_BYTES.labels(source=source, codec=codec).inc(len(raw))
    return path


@object_get_reader(Reader.SYNC_RECOVERY)
def archive_record_wal_bytes(uid, conversation_id, raw, entry, protection):
    """Create-only original plus a verified generation-bound custody receipt.

    A nonce generated on a retry is irrelevant: verify the stored ciphertext,
    its checksum, and its decrypted plaintext, never the new encryption output.
    This dedicated prefix is not a live PCM/frame manifest or provider input.
    """
    expected = {
        'custody_schema': 'audio_custody_v1',
        'conversation_id': conversation_id,
        'format': 'record-wal-original-v1',
        'wal_file_id': entry['file_id'],
        'wal_name': entry['name'],
        'wal_size': str(entry['size']),
        'codec': entry['codec'],
        'encrypted': str(encryption.uses_at_rest_encryption(protection)).lower(),
    }
    destination = entry.get('archive_bucket')
    if destination and destination not in (private_cloud_sync_bucket, canonical_regional_bucket()):
        raise ValueError('WAL route is no longer configured')
    bucket = _get_storage_client().bucket(destination or private_cloud_sync_bucket)
    path = archive_capture_bytes(
        uid,
        raw,
        'record-wal',
        f"{conversation_id}/{entry['file_id']}",
        expected,
        data_protection_level=protection,
        bucket=bucket,
    )
    return verified_original(bucket, path, uid, entry, expected, protection, None)


def delete_record_wal_original(uid, receipt):
    bucket_name, _, address = receipt['uri'].removeprefix('gs://').partition('/')
    path, _, generation = address.partition('#')
    if (
        not receipt['uri'].startswith('gs://')
        or not bucket_name
        or bucket_name not in (private_cloud_sync_bucket, canonical_regional_bucket())
        or not path.startswith(f'record-wal/{uid}/')
        or any(part in {'', '.', '..'} for part in path.split('/'))
        or generation != str(receipt['generation'])
        or int(generation) <= 0
    ):
        raise ValueError('WAL erasure owner or generation mismatch')
    blob = _get_storage_client().bucket(bucket_name).blob(path, generation=int(generation))
    try:
        blob.delete(if_generation_match=int(generation), timeout=10, retry=None)
    except NotFound:
        pass


def archive_mobile_batch_raw_files(uid: str, paths: List[str], metadata: Optional[Dict[str, Any]] = None) -> List[str]:
    """Archive every mobile batch original before decode; preserve mobile prefix/format."""
    selected = [p for p in paths if Path(p).name.startswith('audio_omimobilebatch')]
    if not selected:
        return []
    consent_enabled = users_db.get_user_private_cloud_sync_enabled(uid)
    if not consent_enabled:
        return []
    protection = users_db.get_data_protection_level(uid) if consent_enabled else None
    archived = []
    for path in selected:
        if not consent_enabled:
            continue
        raw = Path(path).read_bytes()
        details = {
            **filename_provenance(path),
            'consent_state': 'private_cloud_sync_enabled',
            'consent_version': 'unknown',
            'consent_scope': 'cloud_audio_storage',
            'training_consent_state': 'unknown',
            **{key: value for key, value in (metadata or {}).items() if value is not None},
        }
        details = packet_provenance(raw, details)
        archived.append(
            archive_capture_bytes(
                uid,
                raw,
                'raw-mobile-batch',
                Path(path).name,
                details,
                data_protection_level=protection,
            )
        )
    return archived


# On a stored original: the pieces that a late upload with this file sent to Go. They have no hole that Go could
# list as heard, unlike a piece of an ordinary upload.
LATE_PIECES = 'late_rollover_pieces'


def _original_prefix(name: str) -> str:
    return 'raw-mobile-batch' if name.startswith('audio_omimobilebatch') else 'raw-sync'


def _stored_originals(uid: str, paths: List[str]) -> Iterator[Tuple[bytes, bool, Any]]:
    """The bytes of each file, whether it is stored encrypted, and its stored object, or None if there is none."""
    bucket, level = get_private_cloud_sync_bucket(), users_db.get_data_protection_level(uid)
    # 'e2ee' originals stored before they were encrypted at rest keep the plain name.
    forms = (True, False) if level == 'e2ee' else (encryption.uses_at_rest_encryption(level),)
    for path in paths:
        raw, name, encrypted, blob = Path(path).read_bytes(), Path(path).name, forms[0], None
        digest = hashlib.sha256(raw).hexdigest()
        for encrypted in forms:
            suffix = '.enc' if encrypted else ''
            blob = bucket.blob(f'{_original_prefix(name)}/{uid}/{name}/{digest}.bin{suffix}')
            try:
                blob.reload(timeout=10, retry=None)
                break
            except NotFound:
                blob = None
        yield raw, encrypted, blob


def _is_original(blob: Any, uid: str, raw: bytes, encrypted: bool) -> bool:
    """Whether a stored object, just read back, is exactly what arrived."""
    size = len(encryption.encrypt_audio_chunk(raw, uid)) if encrypted else len(raw)
    checksum = base64.b64encode(google_crc32c.value(raw).to_bytes(4, 'big')).decode()
    return (
        blob.size == size
        and (blob.metadata or {}).get('sha256') == hashlib.sha256(raw).hexdigest()
        and (encrypted or blob.crc32c in (None, checksum))
    )


def late_pieces(uid: str, paths: List[str]) -> set[str]:
    """The pieces that earlier late uploads with any of these exact files sent to Go."""
    found = [blob for _, _, blob in _stored_originals(uid, paths) if blob]
    return {piece for blob in found for piece in json.loads((blob.metadata or {}).get(LATE_PIECES, '[]'))}


def linked_conversations(uid: str, paths: List[str]) -> set[str] | None:
    """The conversations whose deletion erases these files. None unless every file is stored exactly as it arrived."""
    links = set()
    for raw, encrypted, blob in _stored_originals(uid, paths):
        if not blob or not _is_original(blob, uid, raw, encrypted):
            return None
        links.update(json.loads(blob.metadata.get('conversation_ids', '[]')))
    return links


def erase_created_originals(uid: str, created: List[Tuple[str, int]]) -> None:
    """Erase the exact objects that one refused upload created. The phone still has its files.

    One failure stops neither the other files nor two more tries. An object that anybody linked after it was stored
    has another metageneration and stays: that upload may have been accepted.
    """
    bucket, left, failure = get_private_cloud_sync_bucket(), list(created), None
    with owner_storage_write_gate(uid, bucket):
        for _ in range(3):
            for path, generation in tuple(left):
                try:
                    with suppress(NotFound, PreconditionFailed):
                        bucket.blob(path).delete(
                            if_generation_match=generation, if_metageneration_match=1, timeout=10, retry=None
                        )
                    left.remove((path, generation))
                except Exception as error:
                    failure = error
    if left and failure:
        raise failure


def erase_deleted_originals(uid: str, paths: List[str]) -> None:
    """Erase what refused uploads of these exact files left behind of a conversation that was deleted meanwhile.

    The deletion had listed the originals before this one was stored, and the upload could not erase it: the deletion
    still held the gate, storage failed, or the request ended. No later purge looks for it. Only an object linked to
    that conversation since it was stored counts, as for the deletion itself (database/audio_purge.py).
    """
    left = [
        (blob.name, int(blob.generation))
        for _, _, blob in _stored_originals(uid, paths)
        if blob
        and blob.metageneration == 1
        and any(
            conversation_tombstones.is_deleted(uid, conversation_id)
            for conversation_id in json.loads((blob.metadata or {}).get('conversation_ids', '[]'))
        )
    ]
    if left:
        legal_holds.assert_account_deletion_permitted(uid)  # under a legal hold a deletion only hides
        erase_created_originals(uid, left)


def archive_upload_originals(
    uid: str,
    conversation_id: str,
    content_id: str,
    paths: List[str],
    conversation_ids: Sequence[str] = (),
    pieces: Sequence[str] = (),
    created: Optional[List[Tuple[str, int]]] = None,
    before_each: Callable[[], None] = lambda: None,
) -> bool:
    """Store every file of one upload exactly as it arrived. True only once each one was read back and matches.

    The phone may delete its copy on that answer, so a file of any name counts and none is skipped. False when cloud
    sync is off or a stored object is not what arrived; other failures raise. Deleting ``conversation_id`` or one of
    ``conversation_ids`` erases the files too (database/audio_purge.py). ``pieces`` are what goes to Go from these
    files (``late_pieces``), and ``created`` receives each object that did not exist before. ``before_each`` may raise
    to stop before the next file.
    """
    if not paths or not users_db.get_user_private_cloud_sync_enabled(uid):
        return False
    protection = users_db.get_data_protection_level(uid)
    bucket = get_private_cloud_sync_bucket()
    links = sorted({conversation_id, *conversation_ids})
    created = [] if created is None else created
    for path in paths:
        before_each()
        raw = Path(path).read_bytes()
        name = Path(path).name
        details = {
            **filename_provenance(path),
            'consent_state': 'private_cloud_sync_enabled',
            'consent_scope': 'cloud_audio_storage',
            'custody_schema': 'audio_custody_v1',
            'conversation_id': conversation_id,
            'conversation_ids': json.dumps(links),
            'sync_content_id': content_id,
            **({LATE_PIECES: json.dumps(sorted(pieces))} if pieces else {}),
        }
        stored = archive_capture_bytes(
            uid,
            raw,
            _original_prefix(name),
            name,
            packet_provenance(raw, details),
            data_protection_level=protection,
            bucket=bucket,
            created_objects=created,
        )
        # An earlier try may have stored this file already, before these conversations and pieces were known.
        link_archive_captures(uid, [stored], links, pieces)
        blob = bucket.blob(stored)
        blob.reload(timeout=10, retry=None)
        if not _is_original(blob, uid, raw, encryption.uses_at_rest_encryption(protection)):
            return False
    return True


def link_archive_captures(uid: str, paths: List[str], conversation_ids: List[str], pieces: Sequence[str] = ()) -> None:
    """Append completed sync-job linkage without rewriting canonical bytes."""
    if not paths or not conversation_ids:
        return
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    for path in paths:
        if not path.startswith((f'raw-sync/{uid}/', f'raw-mobile-batch/{uid}/')):
            raise ValueError('capture link crosses owner boundary')
        blob = bucket.blob(path)
        for attempt in range(3):
            blob.reload(timeout=10, retry=None)
            metadata = dict(blob.metadata or {})
            previous = json.loads(metadata.get('conversation_ids', '[]'))
            linked = sorted(set(previous) | set(conversation_ids))
            sent = set(json.loads(metadata.get(LATE_PIECES, '[]')))
            if previous == linked and sent.issuperset(pieces):
                break
            metadata.update(
                conversation_ids=json.dumps(linked),
                conversation_link_scope='sync_job',
                conversation_id=linked[0] if len(linked) == 1 else 'multiple',
                **({LATE_PIECES: json.dumps(sorted(sent.union(pieces)))} if pieces else {}),
            )
            blob.metadata = metadata
            try:
                with owner_storage_write_gate(uid, bucket):
                    blob.patch(if_metageneration_match=getattr(blob, 'metageneration', None), timeout=10, retry=None)
                break
            except PreconditionFailed:
                if attempt == 2:
                    raise


def _archive_linked(metadata: Dict[str, Any]) -> bool | None:
    try:
        if archive_links.final_ids(metadata):
            return True
    except (ValueError, TypeError):
        return None
    if metadata.get('conversation_id') not in (None, '', 'unknown'):
        return True
    try:
        links = json.loads(metadata.get('conversation_ids', '[]'))
    except (TypeError, ValueError):
        return None  # Unreadable linkage cannot authorize erasure.
    return bool(links) if isinstance(links, list) else None


class ArchiveReceiptIncomplete(RuntimeError):
    """The receipt cannot prove all of its original audio was erased."""


def delete_unlinked_upload_archives(uid: str, sync_job_id: str, archive_paths: tuple[str, ...] = ()) -> int:
    """Erase the private-cloud originals archived for one owner-cancelled upload.

    Delete unlinked generations named by the durable receipt. Only when paths
    are absent, scan for this job id. A create-only retry can reuse a path tagged
    by an earlier attempt. An original that a conversation already references
    stays with it and is erased when that conversation is deleted.
    Without exact archive paths, an unlinked object tagged to another attempt
    could belong to this upload. Preserve it and keep erasure pending.
    The caller holds the account destructive-operation gate.
    """
    if not sync_job_id or '/' in sync_job_id:
        raise ValueError('bounded sync job identity required')
    owner_prefixes = (f'raw-sync/{uid}/', f'raw-mobile-batch/{uid}/')
    paths = set(archive_paths)
    if any(not path.startswith(owner_prefixes) or {'.', '..'}.intersection(path.split('/')) for path in paths):
        raise ValueError('archive path crosses owner boundary')
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)

    def scan():
        unlinked = []
        unresolved = False
        for prefix in paths or owner_prefixes:
            for blob in bucket.list_blobs(prefix=prefix, versions=True):
                if paths and blob.name != prefix:
                    continue
                metadata = blob.metadata or {}
                linked = _archive_linked(metadata)
                if linked is True:
                    continue
                belongs_to_upload = blob.name in paths or metadata.get('sync_job_id') == sync_job_id
                if linked is False and belongs_to_upload:
                    unlinked.append(blob)
                elif belongs_to_upload or metadata.get('reason') != 'before_account_created':  # Kept without a job.
                    unresolved |= not paths or belongs_to_upload
        return unlinked, unresolved

    first, _ = scan()
    deleted = sum(_delete_archive_generation(blob) for blob in first)
    # Sweep again for writers that passed the write gate before the cancel fence.
    try:
        late, unresolved = scan()
        deleted += sum(_delete_archive_generation(blob) for blob in late)
        if late:
            remaining, unresolved = scan()
            if remaining:
                raise ArchiveReceiptIncomplete('unlinked archives remain after the second delete pass')
    except ArchiveReceiptIncomplete:
        raise
    except Exception as error:
        raise ArchiveReceiptIncomplete('archive erasure could not be verified') from error
    if unresolved:
        raise ArchiveReceiptIncomplete('unlinked archive ownership cannot be resolved')
    return deleted


def _delete_archive_generation(blob) -> bool:
    try:
        blob.delete(if_generation_match=blob.generation, if_metageneration_match=blob.metageneration, timeout=10)
    except NotFound:
        return False
    return True


def delete_rejected_upload_archives(uid: str, sync_job_id: str, archive_paths: list[str]) -> None:
    """Remove this request's writes when admission discovers a cancellation fence."""
    owner_prefixes = (f'raw-sync/{uid}/', f'raw-mobile-batch/{uid}/')
    if any(not path.startswith(owner_prefixes) or {'.', '..'}.intersection(path.split('/')) for path in archive_paths):
        raise ValueError('archive path crosses owner boundary')
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    for path in set(archive_paths):
        for blob in list(bucket.list_blobs(prefix=path, versions=True)):
            metadata = blob.metadata or {}
            if blob.name == path and metadata.get('sync_job_id') == sync_job_id and _archive_linked(metadata) is False:
                _delete_archive_generation(blob)


_canonical_bucket_cache: tuple[Any, str, float, Any] | None = None
_canonical_bucket_lock = threading.Lock()


def get_canonical_audio_bucket() -> Any:
    global _canonical_bucket_cache
    name = (os.getenv('BUCKET_CANONICAL_AUDIO') or '').strip()
    if not name:
        raise RuntimeError('packing requires a new BUCKET_CANONICAL_AUDIO bucket')
    if name == private_cloud_sync_bucket:
        raise RuntimeError('canonical archive must not use an existing bucket')
    client = _get_storage_client()
    with _canonical_bucket_lock:
        cached = _canonical_bucket_cache
        if cached and cached[0] is client and cached[1] == name and time.monotonic() < cached[2]:
            return cached[3]
        bucket = client.bucket(name)
        bucket.reload()
        if bucket.location.lower() != 'us-central1' or bucket.versioning_enabled:
            raise RuntimeError('canonical archive requires regional location and versioning off')
        if bucket.soft_delete_policy.retention_duration_seconds not in (None, 0):
            raise RuntimeError('canonical archive requires soft delete off')
        _canonical_bucket_cache = (client, name, time.monotonic() + 300, bucket)
        return bucket


def reconcile_audio_purges():
    buckets = {private_cloud_sync_bucket, os.getenv('BUCKET_AUDIO_DERIVED', '').strip(), canonical_regional_bucket()}
    audio_purge.reconcile(_get_storage_client, buckets - {None, ''})


def recording_purge_bucket(name: str) -> Any:
    """Reuse the same storage transport for inventory and conditional erasure."""
    return _get_storage_client().bucket(name)


def audio_purge_gate(uid: str, *, controlled=False):
    return destructive_operation_gate(
        uid, kind='audio_conversation_deletion', recoverable_audio=not controlled and audio_purge.recoverable()
    )


def sweep_originals(uid, cid, allowed):
    with audio_purge_gate(uid):
        if not allowed():
            return 'unowned'
        bucket = get_private_cloud_sync_bucket()
        return audio_purge.delete_linked_originals(bucket, uid, cid, real_gcs=uses_real_gcs_bucket(bucket), replay=True)


def delete_privacy_conversation_audio(
    uid: str,
    conversation_id: str,
    *,
    source_ids: List[str] | None = None,
    keep_shared_originals: bool = False,
    owner_delete: bool = False,
    recording_purge: bool = False,
) -> None:
    """Keep the account fenced across pack rewrites and replayable prefix deletes."""
    with audio_purge_gate(uid):
        if os.getenv('BUCKET_CANONICAL_AUDIO'):
            canonical = get_canonical_audio_bucket()
            from database import merged_sources

            # The caller's list can be older than a source's move to another conversation.
            for cid in {conversation_id, *merged_sources.claim(uid, conversation_id, source_ids or [])}:
                audio_packs.delete_conversation(canonical, uid, cid)
        with delegated_audio_prefixes(uid) if not os.getenv('OMI_LOCAL_STORAGE_ROOT') else nullcontext():
            delete_conversation_audio_files(
                uid,
                conversation_id,
                keep_shared_originals=keep_shared_originals,
                owner_delete=owner_delete,
                **({'source_of': conversation_id} if recording_purge else {}),
            )
