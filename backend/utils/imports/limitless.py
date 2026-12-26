"""
Limitless data import utilities.

Parses Limitless lifelog exports and creates Omi conversations.
Uses "light import" mode - no AI processing, just stores the data directly.
"""

import asyncio
import logging
import os
import re
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple
from zipfile import BadZipFile, ZipFile

from google.cloud.exceptions import NotFound as BlobNotFound

import database.conversations as conversations_db
import database.import_jobs as import_jobs_db
from database.conversation_effect_fence import AccountUnavailable
from database.document_ids import document_id_from_seed
from models.conversation import AppResult, Conversation
from models.conversation_enums import CategoryEnum, ConversationSource, ConversationStatus
from models.import_job import ImportJob, ImportJobStatus, ImportSourceType
from models.structured import Structured
from models.transcript_segment import TranscriptSegment
from utils import cloud_tasks
from utils import deleted_time_counts
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.projection_payload import omit_null_processing_state
from utils.executors import db_executor, run_blocking, storage_executor, submit_with_context
from utils.observability.deleted_time import Site
from utils.notification_dispatch import (
    NotificationDispatchStatus,
    NotificationIntent,
    NotificationKind,
    dispatch_notification,
)
from utils.other import storage

logger = logging.getLogger(__name__)

TEMP_DIR = '_temp'
LIMITLESS_LEASE_SECONDS = 300
LIMITLESS_CHUNK_MAX_FILES = 200
LIMITLESS_CHUNK_MAX_SECONDS = 45.0
ARCHIVE_MISSING_ERROR = 'Import archive is no longer available. Please re-upload your export to continue.'


class LimitlessArchiveMissingError(Exception):
    """Non-retryable error when a staged import archive cannot be found or read."""


class LimitlessTransientError(Exception):
    """Retryable infrastructure error (e.g., GCS download or Cloud Tasks enqueue failure)."""


def _notify_import_job(uid: str, job_id: str, title: str, body: str, data: Dict[str, str]) -> None:
    """Push is best effort; delivery cannot change a committed import status."""
    try:
        outcome = dispatch_notification(
            NotificationIntent(
                user_id=uid,
                title=title,
                body=body,
                source='limitless_import',
                kind=NotificationKind.IMPORT_JOB,
                data=data,
            )
        )
    except Exception as exc:
        logger.error(
            'Limitless import notification failed job_id=%s uid=%s error_class=%s', job_id, uid, type(exc).__name__
        )
        return
    if outcome.status != NotificationDispatchStatus.DISPATCHED or outcome.delivered == 0:
        logger.warning(
            'Limitless import notification not delivered job_id=%s uid=%s status=%s delivered=%s',
            job_id,
            uid,
            outcome.status.value,
            outcome.delivered,
        )


def parse_lifelog_filename(filename: str) -> Tuple[Optional[datetime], Optional[str]]:
    """
    Extract datetime and title slug from a Limitless lifelog filename.

    Filename format: 2025-10-08_07h00m25s_Title-slug-here.md

    Returns:
        Tuple of (started_at datetime, title_slug) or (None, None) if parsing fails
    """
    basename = Path(filename).stem  # Remove .md extension

    # Pattern: YYYY-MM-DD_HHhMMmSSs_title-slug
    match = re.match(r'(\d{4}-\d{2}-\d{2})_(\d{2})h(\d{2})m(\d{2})s_(.+)', basename)
    if not match:
        return None, None

    date_str, hour, minute, second, title_slug = match.groups()

    try:
        started_at = datetime.strptime(f"{date_str} {hour}:{minute}:{second}", "%Y-%m-%d %H:%M:%S")
        started_at = started_at.replace(tzinfo=timezone.utc)
    except ValueError:
        return None, None

    return started_at, title_slug


def parse_lifelog_md(
    content: str, filename: str
) -> Tuple[Optional[datetime], List[TranscriptSegment], Optional[str], Optional[str], Optional[str]]:
    """
    Parse a Limitless lifelog markdown file into transcript segments.

    Args:
        content: The markdown file content
        filename: The filename (used to extract started_at timestamp)

    Returns:
        Tuple of (started_at, list of TranscriptSegment, title, plain_summary, formatted_summary)
        - plain_summary: unformatted text dump of H2/H3 headers (for overview)
        - formatted_summary: markdown formatted H2 headers + H3 as bullet points (for apps_results)
    """
    started_at, title_slug = parse_lifelog_filename(filename)

    # Extract title from first H1 header
    title_match = re.search(r'^#\s+(.+)$', content, re.MULTILINE)
    title = (
        title_match.group(1).strip()
        if title_match
        else title_slug.replace('-', ' ') if title_slug else 'Imported Conversation'
    )

    # Extract H2 and H3 headers (these are Limitless AI-generated topic summaries)
    # Create two versions:
    # 1. formatted_summary: H2 as markdown headers, H3 as bullet points (for apps_results)
    #    - If all headers are H2 (no H3s), convert H2s to bullet points instead
    # 2. plain_summary: unformatted text dump (for overview)
    plain_parts: List[str] = []
    header_data: List[Tuple[str, str]] = []  # List of (hashes, text) tuples

    # First pass: collect all headers and check for H3s
    has_h3 = False
    for match in re.finditer(r'^(#{2,3})\s+(.+)$', content, re.MULTILINE):
        hashes, text = match.groups()
        text = text.strip()
        plain_parts.append(text)
        header_data.append((hashes, text))
        if hashes == '###':
            has_h3 = True

    # Second pass: format based on whether H3s exist
    formatted_parts: List[str] = []
    for hashes, text in header_data:
        if hashes == '##':
            if has_h3:
                # Keep H2 as markdown header when H3s are present
                formatted_parts.append(f'## {text}')
            else:
                # Convert H2 to bullet point when no H3s exist
                formatted_parts.append(f'- {text}')
        else:
            # Convert H3 to markdown bullet point
            formatted_parts.append(f'- {text}')

    formatted_summary = '\n\n'.join(formatted_parts) if formatted_parts else None
    plain_summary = '\n'.join(plain_parts) if plain_parts else None

    # Parse quotes: > [SpeakerID](#startMs=xxx&endMs=yyy): Text
    # The format is: > [N](#startMs=TIMESTAMP&endMs=TIMESTAMP): TEXT
    quote_pattern = r'>\s*\[(\d+)\]\(#startMs=(\d+)&endMs=(\d+)\):\s*(.+)'

    segments: List[Dict[str, Any]] = []
    min_timestamp_ms = None

    for match in re.finditer(quote_pattern, content):
        speaker_id_str, start_ms_str, end_ms_str, text = match.groups()

        speaker_id = int(speaker_id_str)
        start_ms = int(start_ms_str)
        end_ms = int(end_ms_str)

        # Track minimum timestamp to calculate relative times
        if min_timestamp_ms is None or start_ms < min_timestamp_ms:
            min_timestamp_ms = start_ms

        segments.append(
            {
                'speaker_id': speaker_id,
                'start_ms': start_ms,
                'end_ms': end_ms,
                'text': text.strip(),
            }
        )

    # Convert to TranscriptSegment objects with relative timestamps in seconds
    transcript_segments: List[TranscriptSegment] = []

    for seg in segments:
        # Calculate relative time from start of conversation (in seconds)
        if min_timestamp_ms:
            start_seconds = (seg['start_ms'] - min_timestamp_ms) / 1000.0
            end_seconds = (seg['end_ms'] - min_timestamp_ms) / 1000.0
        else:
            start_seconds = 0.0
            end_seconds = 0.0

        # Speaker 1 is typically the user in Limitless
        is_user = seg['speaker_id'] == 1

        transcript_segment = TranscriptSegment(
            text=seg['text'],
            speaker=f"SPEAKER_{seg['speaker_id']:02d}",
            speaker_id=seg['speaker_id'],
            is_user=is_user,
            start=start_seconds,
            end=end_seconds,
        )
        transcript_segments.append(transcript_segment)

    # If we found timestamps in the content, use the first one as started_at
    if min_timestamp_ms and not started_at:
        started_at = datetime.fromtimestamp(min_timestamp_ms / 1000.0, tz=timezone.utc)

    return started_at, transcript_segments, title, plain_summary, formatted_summary


def _create_overview_from_transcript(segments: List[TranscriptSegment], max_chars: int = 500) -> str:
    """
    Fallback: Create a simple overview from transcript segments.
    Takes the first few segments up to max_chars.
    Only used if no H2/H3 headers are found.
    """
    if not segments:
        return "Imported from Limitless"

    texts: List[str] = []
    total_chars = 0

    for seg in segments:
        if total_chars + len(seg.text) > max_chars:
            break
        texts.append(seg.text)
        total_chars += len(seg.text) + 1  # +1 for space

    overview = ' '.join(texts)
    if len(overview) > max_chars:
        overview = overview[: max_chars - 3] + '...'

    return overview if overview else "Imported from Limitless"


# Namespace prefix for deterministic Limitless conversation IDs. NEVER CHANGE this
# string: it is baked into the ID of every already-imported conversation, so a new
# value would orphan them and re-create duplicates on the next import.
LIMITLESS_IMPORT_ID_NAMESPACE = "limitless"


def conversation_id_for_lifelog(uid: str, lifelog_path: str, *, started_at: Optional[datetime] = None) -> str:
    """Deterministic conversation ID for a Limitless lifelog file.

    Keyed on (uid, stable lifelog identity) via the shared ``document_id_from_seed``
    primitive, so re-importing the same export resolves to the same ID and the
    importer can skip lifelogs it has already stored (idempotent import).

    The identity is the lifelog's start timestamp parsed from the filename
    (e.g. ``2025-10-08_07h00m25s_Title-slug.md`` -> ``2025-10-08T07:00:25+00:00``).
    The mutable title slug is deliberately excluded so that if Limitless
    regenerates a lifelog's title between exports, the re-import still maps to the
    same conversation instead of creating a near-duplicate. A single pendant cannot
    start two lifelogs in the same second, so the timestamp alone identifies a
    lifelog. If the filename carries no parseable timestamp, a recovered
    ``started_at`` from the lifelog body (``startMs``) is used before falling
    back to the archive path, so the same record packaged as
    ``export/lifelogs/note.md`` vs ``lifelogs/note.md`` does not duplicate.
    """
    filename_started_at, _title_slug = parse_lifelog_filename(Path(lifelog_path).name)
    identity_dt = filename_started_at or started_at
    identity = identity_dt.isoformat() if identity_dt else lifelog_path
    return document_id_from_seed(f"{LIMITLESS_IMPORT_ID_NAMESPACE}:{uid}:{identity}")


def find_legacy_limitless_conversation_id(uid: str, started_at: datetime) -> Optional[str]:
    """Return a pre-deterministic Limitless conversation id at this started_at.

    Imports from before deterministic IDs used random UUIDs. A re-upload after
    the upgrade must skip those rows instead of inserting a second document.
    """
    rows = conversations_db.get_conversations(
        uid,
        limit=20,
        include_discarded=True,
        start_date=started_at,
        end_date=started_at,
        date_field='started_at',
    )
    for row in rows:
        if row.get('source') in (ConversationSource.limitless, ConversationSource.limitless.value):
            return row.get('id')
    return None


def _is_macos_archive_metadata(name: str) -> bool:
    """Finder's ``__MACOSX/`` tree and ``._<name>`` AppleDouble entries: resource forks, not export files."""
    return any(part == '__MACOSX' or part.startswith('._') for part in PurePosixPath(name).parts)


def _job_cancelled(job_id: str) -> bool:
    current = import_jobs_db.get_import_job(job_id)
    return current is None or current.get('status') == ImportJobStatus.cancelled.value


def _chunk_max_files() -> int:
    raw = os.getenv('LIMITLESS_CHUNK_MAX_FILES', '').strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return LIMITLESS_CHUNK_MAX_FILES


def _chunk_max_seconds() -> float:
    raw = os.getenv('LIMITLESS_CHUNK_MAX_SECONDS', '').strip()
    if raw:
        try:
            return max(0.01, float(raw))
        except ValueError:
            pass
    return LIMITLESS_CHUNK_MAX_SECONDS


def _open_limitless_archive(zip_path: str) -> Tuple[ZipFile, int, int, List[str]]:
    """Open ZIP archive and return (zf, all_files_count, md_files_count, sorted_lifelog_files)."""
    zf = ZipFile(zip_path, 'r')
    try:
        all_files = [name for name in zf.namelist() if not _is_macos_archive_metadata(name)]
        lifelog_files = sorted(
            name
            for name in all_files
            if ('lifelogs/' in name or name.startswith('lifelogs'))
            and name.endswith('.md')
            and '__MACOSX' not in name
            and not Path(name).name.startswith('.')
        )
        md_files = [name for name in all_files if name.endswith('.md')]
        return zf, len(all_files), len(md_files), lifelog_files
    except Exception:
        zf.close()
        raise


def _import_single_lifelog(zf: ZipFile, lifelog_path: str, uid: str, language_code: str) -> str:
    """Read, parse, and persist one lifelog entry; returns 'created', 'skipped', or 'empty'."""
    content = zf.read(lifelog_path).decode('utf-8')
    filename = Path(lifelog_path).name

    started_at, segments, title, plain_summary, formatted_summary = parse_lifelog_md(content, filename)
    if not segments:
        return 'empty'

    if started_at is not None:
        deleted_time_counts.count(uid, started_at, None, site=Site.TEXT)
    conversation_id = conversation_id_for_lifelog(uid, lifelog_path, started_at=started_at)

    if segments and started_at:
        last_segment_end = max(seg.end for seg in segments)
        finished_at = datetime.fromtimestamp(started_at.timestamp() + last_segment_end, tz=timezone.utc)
    else:
        finished_at = started_at or datetime.now(timezone.utc)

    source_started_at = started_at
    if not started_at:
        started_at = datetime.now(timezone.utc)

    overview = plain_summary if plain_summary else _create_overview_from_transcript(segments)

    apps_results: List[AppResult] = []
    if formatted_summary:
        apps_results.append(AppResult(app_id='01KBTYQAZSQFRZ809BQ46HW76M', content=formatted_summary))

    structured = Structured(
        title=title or 'Imported Conversation',
        overview=overview,
        emoji='💬',
        category=CategoryEnum.other,
        action_items=[],
        events=[],
    )

    conversation = Conversation(
        id=conversation_id,
        created_at=started_at,
        started_at=started_at,
        finished_at=finished_at,
        source=ConversationSource.limitless,
        language=language_code,
        structured=structured,
        transcript_segments=segments,
        apps_results=apps_results,
        status=ConversationStatus.completed,
        discarded=False,
        imported=True,
    )

    legacy_id = find_legacy_limitless_conversation_id(uid, source_started_at) if source_started_at else None
    if legacy_id and legacy_id != conversation_id:
        logger.info("[Limitless Import] Skipped already-imported lifelog")
        return 'skipped'
    if lifecycle_service.persist_imported_conversation(uid, omit_null_processing_state(conversation.model_dump())):
        return 'created'
    logger.info("[Limitless Import] Skipped already-imported lifelog")
    return 'skipped'


def _notify_completion_or_failure(
    uid: str,
    job_id: str,
    final_status: str,
    conversations_created: int,
    conversations_skipped: int,
    error_count: int,
    error_msg: Optional[str],
) -> None:
    if final_status == ImportJobStatus.completed.value:
        complete_body = f"Successfully imported {conversations_created} conversations from your Limitless data."
        if conversations_skipped:
            complete_body = (
                f"Imported {conversations_created} new conversations "
                f"({conversations_skipped} already imported) from your Limitless data."
            )
        if error_count:
            complete_body += f" {error_count} file(s) could not be processed."
        _notify_import_job(
            uid,
            job_id,
            "Limitless Import Complete! 🎉",
            complete_body,
            {
                'type': 'import_complete',
                'job_id': job_id,
                'conversations_created': str(conversations_created),
                'conversations_skipped': str(conversations_skipped),
            },
        )
    else:
        _notify_import_job(
            uid,
            job_id,
            "Limitless Import Failed",
            error_msg or "There was an error importing your data. Please try again.",
            {'type': 'import_failed', 'job_id': job_id},
        )


def _fail_limitless_job(
    uid: str,
    job_id: str,
    message: str,
    *,
    worker_id: Optional[str] = None,
    notify: bool = True,
) -> bool:
    now_iso = datetime.now(timezone.utc).isoformat()
    applied = import_jobs_db.update_import_job_unless_cancelled(
        job_id,
        {
            'status': ImportJobStatus.failed.value,
            'error': message,
            'completed_at': now_iso,
            'heartbeat_at': now_iso,
        },
        worker_id=worker_id,
    )
    if applied and notify:
        _notify_import_job(
            uid,
            job_id,
            "Limitless Import Failed",
            message or "There was an error importing your data. Please try again.",
            {'type': 'import_failed', 'job_id': job_id},
        )
    return applied


class _Settlement:
    """Ensure only one terminal settlement write runs on a job (normal finish vs shutdown cancel)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._claimed = False

    def run(self, write: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            if self._claimed:
                return None
            self._claimed = True
        try:
            return write(*args, **kwargs)
        except BaseException:
            with self._lock:
                self._claimed = False
            raise


def _cleanup_archive_files(
    zf: Optional[ZipFile],
    local_zip_path: Optional[str],
    upload_bucket: Optional[str],
    upload_blob: Optional[str],
    *,
    delete_local: bool,
    delete_remote: bool,
) -> None:
    try:
        if zf is not None:
            zf.close()
    except Exception:
        pass
    if delete_local and local_zip_path:
        try:
            if os.path.exists(local_zip_path):
                os.remove(local_zip_path)
        except OSError as exc:
            logger.error("Failed to clean up ZIP file %s: %s", local_zip_path, type(exc).__name__)
    if delete_remote and upload_bucket and upload_blob:
        storage.delete_import_archive(upload_bucket, upload_blob)


def _download_staged_archive(upload_bucket: str, upload_blob: str, local_path: str) -> None:
    try:
        storage.download_import_archive(upload_bucket, upload_blob, local_path)
    except BlobNotFound as exc:
        raise LimitlessArchiveMissingError(ARCHIVE_MISSING_ERROR) from exc
    except Exception as exc:
        raise LimitlessTransientError(f'Failed to download import archive: {type(exc).__name__}') from exc


def _release_chunk_lease_safe(job_id: str, worker_id: str, *, firestore_client: Any = None) -> None:
    try:
        import_jobs_db.release_import_job_lease(job_id, worker_id, firestore_client=firestore_client)
    except Exception as exc:
        logger.warning('Limitless lease release failed job_id=%s error_class=%s', job_id, type(exc).__name__)


def _settle_cancelled_counts(
    job_id: str,
    worker_id: str,
    processed_files: int,
    cursor_index: int,
    conversations_created: int,
    conversations_skipped: int,
    error_count: int,
    first_error: Optional[str],
) -> bool:
    try:
        return bool(
            import_jobs_db.settle_import_job_cancellation(
                job_id,
                worker_id,
                {
                    'processed_files': processed_files,
                    'cursor_index': cursor_index,
                    'conversations_created': conversations_created,
                    'conversations_skipped': conversations_skipped,
                    'error_count': error_count,
                    'first_error': first_error,
                    'heartbeat_at': datetime.now(timezone.utc).isoformat(),
                },
            )
        )
    except Exception as exc:
        logger.warning(
            'Limitless cancellation acknowledgement failed job_id=%s error_class=%s', job_id, type(exc).__name__
        )
        return False


async def _run_limitless_job(
    job_id: str,
    *,
    mode: Literal['chunk', 'inline'],
    local_zip_path: Optional[str] = None,
    allow_lease_takeover: bool = True,
    max_files: Optional[int] = None,
    max_seconds: Optional[float] = None,
    firestore_client: Any = None,
) -> Dict[str, Any]:
    """Shared resumable coordinator for Cloud Tasks chunked mode and inline async mode."""
    worker_id = str(uuid.uuid4())
    zf: Optional[ZipFile] = None
    claimed_job: Optional[Dict[str, Any]] = None
    uid = ''
    upload_bucket: Optional[str] = None
    upload_blob: Optional[str] = None
    resolved_zip_path = local_zip_path
    downloaded_for_chunk = False
    chunk_handed_off = False
    interrupted = False
    terminal_reached = False
    cursor_index = 0
    processed_files = 0
    conversations_created = 0
    conversations_skipped = 0
    error_count = 0
    first_error: Optional[str] = None
    settlement = _Settlement()

    chunk_file_limit = max_files if max_files is not None else _chunk_max_files()
    chunk_time_limit = max_seconds if max_seconds is not None else _chunk_max_seconds()

    try:
        claimed_job = await run_blocking(
            db_executor,
            import_jobs_db.claim_import_job_for_processing,
            job_id,
            worker_id,
            lease_seconds=LIMITLESS_LEASE_SECONDS,
            allow_lease_takeover=allow_lease_takeover,
            firestore_client=firestore_client,
        )
        if claimed_job is None:
            if mode == 'chunk' or allow_lease_takeover:
                settled_cancelled = await run_blocking(
                    db_executor,
                    import_jobs_db.settle_expired_cancelled_import_job,
                    job_id,
                    firestore_client=firestore_client,
                )
                if settled_cancelled is not None:
                    upload_bucket = settled_cancelled.get('upload_bucket')
                    upload_blob = settled_cancelled.get('upload_blob')
                    terminal_reached = True
                    return {'status': 'cancelled'}
            return {'status': 'skipped'}

        uid = str(claimed_job.get('uid') or '')
        language_code = str(claimed_job.get('language_code') or 'en')
        upload_bucket = claimed_job.get('upload_bucket')
        upload_blob = claimed_job.get('upload_blob')
        cursor_index = int(claimed_job.get('cursor_index') or 0)
        processed_files = int(claimed_job.get('processed_files') or 0)
        conversations_created = int(claimed_job.get('conversations_created') or 0)
        conversations_skipped = int(claimed_job.get('conversations_skipped') or 0)
        error_count = int(claimed_job.get('error_count') or 0)
        first_error = claimed_job.get('first_error')

        if not resolved_zip_path or not os.path.exists(resolved_zip_path):
            if not upload_bucket or not upload_blob:
                raise LimitlessArchiveMissingError(ARCHIVE_MISSING_ERROR)
            os.makedirs(TEMP_DIR, exist_ok=True)
            resolved_zip_path = os.path.join(TEMP_DIR, f'{job_id}_{worker_id}.zip')
            await run_blocking(
                storage_executor, _download_staged_archive, upload_bucket, upload_blob, resolved_zip_path
            )
            downloaded_for_chunk = True

        try:
            zf, all_files_count, md_files_count, lifelog_files = await run_blocking(
                storage_executor, _open_limitless_archive, resolved_zip_path
            )
        except BadZipFile as exc:
            raise LimitlessArchiveMissingError('The uploaded file is not a valid ZIP archive.') from exc

        total_files = len(lifelog_files)
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        lease_expires_iso = (now_dt + timedelta(seconds=LIMITLESS_LEASE_SECONDS)).isoformat()

        if claimed_job.get('total_files') != total_files:
            if not await run_blocking(
                db_executor,
                import_jobs_db.update_import_job_unless_cancelled,
                job_id,
                {'total_files': total_files, 'heartbeat_at': now_iso, 'lease_expires_at': lease_expires_iso},
                worker_id=worker_id,
            ):
                return {'status': 'cancelled'}

        if total_files == 0:
            err = (
                f'No lifelog files found in ZIP. Found {all_files_count} total entries, '
                f'{md_files_count} .md files. Expected files in lifelogs/ folder.'
            )
            terminal_reached = bool(
                await run_blocking(
                    db_executor,
                    settlement.run,
                    _fail_limitless_job,
                    uid,
                    job_id,
                    err,
                    worker_id=worker_id,
                    notify=False,
                )
            )
            return {'status': 'failed'}

        while cursor_index < total_files:
            chunk_start = time.monotonic()
            files_in_chunk = 0
            while cursor_index < total_files:
                if files_in_chunk >= chunk_file_limit or (
                    files_in_chunk > 0 and (time.monotonic() - chunk_start) >= chunk_time_limit
                ):
                    break

                if files_in_chunk % 10 == 0:
                    if await run_blocking(db_executor, _job_cancelled, job_id):
                        return {'status': 'cancelled'}

                lifelog_path = lifelog_files[cursor_index]
                try:
                    outcome = await run_blocking(
                        storage_executor, _import_single_lifelog, zf, lifelog_path, uid, language_code
                    )
                    if outcome == 'created':
                        conversations_created += 1
                    elif outcome == 'skipped':
                        conversations_skipped += 1
                except AccountUnavailable:
                    logger.info('Limitless import job %s stopped: the account is being erased', job_id)
                    terminal_reached = True  # Nothing resumes this job, so its staged archive goes too.
                    return {'status': 'cancelled'}
                except Exception as exc:
                    error_msg = f"Error processing {lifelog_path}: {str(exc)}"
                    logger.info(error_msg)
                    error_count += 1
                    if first_error is None:
                        first_error = error_msg

                cursor_index += 1
                processed_files += 1
                files_in_chunk += 1

                if processed_files % 10 == 0 and cursor_index < total_files:
                    now_dt = datetime.now(timezone.utc)
                    progress_updates = {
                        'processed_files': processed_files,
                        'cursor_index': cursor_index,
                        'conversations_created': conversations_created,
                        'conversations_skipped': conversations_skipped,
                        'error_count': error_count,
                        'first_error': first_error,
                        'heartbeat_at': now_dt.isoformat(),
                        'lease_expires_at': (now_dt + timedelta(seconds=LIMITLESS_LEASE_SECONDS)).isoformat(),
                    }
                    if not await run_blocking(
                        db_executor,
                        import_jobs_db.update_import_job_unless_cancelled,
                        job_id,
                        progress_updates,
                        worker_id=worker_id,
                    ):
                        return {'status': 'cancelled'}

            if cursor_index < total_files:
                now_dt = datetime.now(timezone.utc)
                now_iso = now_dt.isoformat()
                next_lease = (
                    now_iso if mode == 'chunk' else (now_dt + timedelta(seconds=LIMITLESS_LEASE_SECONDS)).isoformat()
                )
                boundary_updates = {
                    'processed_files': processed_files,
                    'cursor_index': cursor_index,
                    'conversations_created': conversations_created,
                    'conversations_skipped': conversations_skipped,
                    'error_count': error_count,
                    'first_error': first_error,
                    'heartbeat_at': now_iso,
                    'lease_expires_at': next_lease,
                }
                if not await run_blocking(
                    db_executor,
                    import_jobs_db.update_import_job_unless_cancelled,
                    job_id,
                    boundary_updates,
                    worker_id=worker_id,
                ):
                    return {'status': 'cancelled'}
                if mode == 'chunk':
                    try:
                        await run_blocking(db_executor, cloud_tasks.enqueue_limitless_import_task, job_id, cursor_index)
                    except Exception as exc:
                        raise LimitlessTransientError(
                            f'Failed to enqueue continuation task: {type(exc).__name__}'
                        ) from exc
                    chunk_handed_off = True
                    return {
                        'status': 'chunk_enqueued',
                        'cursor_index': cursor_index,
                        'processed_files': processed_files,
                        'conversations_created': conversations_created,
                        'conversations_skipped': conversations_skipped,
                    }
                await asyncio.sleep(0)

        if await run_blocking(db_executor, _job_cancelled, job_id):
            return {'status': 'cancelled'}

        final_status = ImportJobStatus.completed.value
        error_msg: Optional[str] = None
        if error_count > 0:
            if conversations_created == 0 and conversations_skipped == 0:
                final_status = ImportJobStatus.failed.value
                error_msg = f"All files failed to process. First error: {first_error}"
            else:
                error_msg = f"{error_count} files failed to process"

        now_iso = datetime.now(timezone.utc).isoformat()
        completed_updates = {
            'status': final_status,
            'completed_at': now_iso,
            'heartbeat_at': now_iso,
            'error': error_msg,
            'processed_files': processed_files,
            'cursor_index': cursor_index,
            'conversations_created': conversations_created,
            'conversations_skipped': conversations_skipped,
            'error_count': error_count,
            'first_error': first_error,
        }
        if not await run_blocking(
            db_executor,
            settlement.run,
            import_jobs_db.update_import_job_unless_cancelled,
            job_id,
            completed_updates,
            worker_id=worker_id,
        ):
            return {'status': 'cancelled'}

        terminal_reached = True
        await run_blocking(
            db_executor,
            _notify_completion_or_failure,
            uid,
            job_id,
            final_status,
            conversations_created,
            conversations_skipped,
            error_count,
            error_msg,
        )
        return {
            'status': final_status,
            'cursor_index': cursor_index,
            'processed_files': processed_files,
            'conversations_created': conversations_created,
            'conversations_skipped': conversations_skipped,
        }

    except asyncio.CancelledError:
        interrupted = True
        if claimed_job is not None and mode == 'inline':
            try:
                terminal_reached = bool(
                    await run_blocking(
                        db_executor,
                        settlement.run,
                        _fail_limitless_job,
                        uid,
                        job_id,
                        import_jobs_db.STALE_IMPORT_JOB_ERROR,
                        worker_id=worker_id,
                        notify=False,
                    )
                )
            except asyncio.CancelledError:
                terminal_reached = bool(
                    await run_blocking(
                        db_executor,
                        settlement.run,
                        _fail_limitless_job,
                        uid,
                        job_id,
                        import_jobs_db.STALE_IMPORT_JOB_ERROR,
                        worker_id=worker_id,
                        notify=False,
                    )
                )
        elif claimed_job is not None and mode == 'chunk' and not chunk_handed_off:
            try:
                await run_blocking(
                    db_executor,
                    _release_chunk_lease_safe,
                    job_id,
                    worker_id,
                    firestore_client=firestore_client,
                )
            except asyncio.CancelledError:
                submit_with_context(
                    db_executor,
                    _release_chunk_lease_safe,
                    job_id,
                    worker_id,
                    firestore_client=firestore_client,
                )
        raise
    except LimitlessArchiveMissingError as exc:
        if claimed_job is not None:
            terminal_reached = bool(
                await run_blocking(
                    db_executor, settlement.run, _fail_limitless_job, uid, job_id, str(exc), worker_id=worker_id
                )
            )
        return {'status': 'failed', 'error': str(exc)}
    except LimitlessTransientError:
        if claimed_job is not None and not chunk_handed_off:
            await run_blocking(
                db_executor,
                _release_chunk_lease_safe,
                job_id,
                worker_id,
                firestore_client=firestore_client,
            )
        raise
    except Exception as exc:
        logger.error("Import job %s failed: %s", job_id, str(exc))
        traceback.print_exc()
        if claimed_job is not None:
            terminal_reached = bool(
                await run_blocking(
                    db_executor, settlement.run, _fail_limitless_job, uid, job_id, str(exc), worker_id=worker_id
                )
            )
        return {'status': 'failed', 'error': str(exc)}
    finally:
        if claimed_job is not None and not interrupted and not chunk_handed_off:
            cancelled_settled = bool(
                await run_blocking(
                    db_executor,
                    _settle_cancelled_counts,
                    job_id,
                    worker_id,
                    processed_files,
                    cursor_index,
                    conversations_created,
                    conversations_skipped,
                    error_count,
                    first_error,
                )
            )
            if cancelled_settled:
                terminal_reached = True
        delete_local = bool(
            downloaded_for_chunk
            or claimed_job is not None
            or await run_blocking(db_executor, import_jobs_db.unclaimed_import_upload_can_be_released, job_id)
        )
        delete_remote = bool(terminal_reached and not chunk_handed_off)
        await run_blocking(
            storage_executor,
            _cleanup_archive_files,
            zf,
            resolved_zip_path,
            upload_bucket,
            upload_blob,
            delete_local=delete_local,
            delete_remote=delete_remote,
        )


async def run_limitless_import_chunk(
    job_id: str,
    *,
    local_zip_path: Optional[str] = None,
    allow_lease_takeover: bool = True,
    max_files: Optional[int] = None,
    max_seconds: Optional[float] = None,
    firestore_client: Any = None,
) -> Dict[str, Any]:
    """Process one resumable chunk of a Limitless import job (Cloud Tasks worker)."""
    return await _run_limitless_job(
        job_id,
        mode='chunk',
        local_zip_path=local_zip_path,
        allow_lease_takeover=allow_lease_takeover,
        max_files=max_files,
        max_seconds=max_seconds,
        firestore_client=firestore_client,
    )


async def run_limitless_import_background(
    job_id: str,
    uid: str,
    zip_path: str,
    language_code: str = 'en',
    *,
    max_files: Optional[int] = None,
    max_seconds: Optional[float] = None,
    firestore_client: Any = None,
) -> Dict[str, Any]:
    """Async coordinator for inline background Limitless import when Cloud Tasks is disabled."""
    return await _run_limitless_job(
        job_id,
        mode='inline',
        local_zip_path=zip_path,
        allow_lease_takeover=False,
        max_files=max_files,
        max_seconds=max_seconds,
        firestore_client=firestore_client,
    )


def process_limitless_import(job_id: str, uid: str, zip_path: str, language_code: str = 'en') -> None:
    """
    Synchronous Limitless ZIP export processor (light import mode).

    Preserved for direct synchronous callers and unit tests. Stamps ``heartbeat_at``
    and sorts lifelog entries deterministically.
    """
    worker_id = str(uuid.uuid4())
    processed_files = conversations_created = conversations_skipped = 0
    claimed = False
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        if not import_jobs_db.update_import_job_unless_cancelled(
            job_id,
            {
                'status': ImportJobStatus.processing.value,
                'started_at': now_iso,
                'heartbeat_at': now_iso,
                'worker_id': worker_id,
            },
        ):
            return
        claimed = True

        with ZipFile(zip_path, 'r') as zf:
            all_files = [name for name in zf.namelist() if not _is_macos_archive_metadata(name)]
            logger.info(f"[Limitless Import] ZIP contains {len(all_files)} entries")
            logger.info(f"[Limitless Import] First 20 entries: {all_files[:20]}")

            lifelog_files = sorted(
                name
                for name in all_files
                if ('lifelogs/' in name or name.startswith('lifelogs'))
                and name.endswith('.md')
                and '__MACOSX' not in name
                and not Path(name).name.startswith('.')
            )

            logger.info(f"[Limitless Import] Found {len(lifelog_files)} lifelog files")
            if lifelog_files:
                logger.info(f"[Limitless Import] First 5 lifelog files: {lifelog_files[:5]}")

            total_files = len(lifelog_files)
            if not import_jobs_db.update_import_job_unless_cancelled(job_id, {'total_files': total_files}):
                return

            if total_files == 0:
                md_files = [name for name in all_files if name.endswith('.md')]
                logger.info(f"[Limitless Import] Total .md files found: {len(md_files)}")
                if md_files:
                    logger.info(f"[Limitless Import] Sample .md files: {md_files[:10]}")

                import_jobs_db.update_import_job_unless_cancelled(
                    job_id,
                    {
                        'status': ImportJobStatus.failed.value,
                        'error': f'No lifelog files found in ZIP. Found {len(all_files)} total entries, {len(md_files)} .md files. Expected files in lifelogs/ folder.',
                        'completed_at': datetime.now(timezone.utc).isoformat(),
                    },
                )
                return

            processed_files = 0
            conversations_created = 0
            conversations_skipped = 0
            errors: List[str] = []

            for lifelog_path in lifelog_files:
                if _job_cancelled(job_id):
                    return
                try:
                    outcome = _import_single_lifelog(zf, lifelog_path, uid, language_code)
                    if outcome == 'empty':
                        processed_files += 1
                        import_jobs_db.update_import_job_unless_cancelled(
                            job_id,
                            {
                                'processed_files': processed_files,
                                'cursor_index': processed_files,
                                'heartbeat_at': datetime.now(timezone.utc).isoformat(),
                            },
                        )
                        continue
                    if outcome == 'created':
                        conversations_created += 1
                    elif outcome == 'skipped':
                        conversations_skipped += 1
                except Exception as e:
                    error_msg = f"Error processing {lifelog_path}: {str(e)}"
                    logger.info(error_msg)
                    errors.append(error_msg)

                processed_files += 1

                if processed_files % 10 == 0 or processed_files == total_files:
                    import_jobs_db.update_import_job_unless_cancelled(
                        job_id,
                        {
                            'processed_files': processed_files,
                            'cursor_index': processed_files,
                            'conversations_created': conversations_created,
                            'conversations_skipped': conversations_skipped,
                            'error_count': len(errors),
                            'first_error': errors[0] if errors else None,
                            'heartbeat_at': datetime.now(timezone.utc).isoformat(),
                        },
                    )
                    if processed_files != total_files and _job_cancelled(job_id):
                        logger.info(
                            f"Import job {job_id} was cancelled; stopped after {processed_files} of {total_files} files"
                        )
                        return

            logger.info(
                f"[Limitless Import] Done: {conversations_created} created, "
                f"{conversations_skipped} skipped (already imported), {len(errors)} errors"
            )

            final_status = ImportJobStatus.completed.value
            error_msg = None

            if errors:
                if conversations_created == 0 and conversations_skipped == 0:
                    final_status = ImportJobStatus.failed.value
                    error_msg = f"All files failed to process. First error: {errors[0]}"
                else:
                    error_msg = f"{len(errors)} files failed to process"

            if _job_cancelled(job_id):
                logger.info(f"Import job {job_id} was cancelled; skipping final status write")
                return

            now_iso = datetime.now(timezone.utc).isoformat()
            if not import_jobs_db.update_import_job_unless_cancelled(
                job_id,
                {
                    'status': final_status,
                    'completed_at': now_iso,
                    'heartbeat_at': now_iso,
                    'error': error_msg,
                    'conversations_created': conversations_created,
                    'conversations_skipped': conversations_skipped,
                },
            ):
                return

            _notify_completion_or_failure(
                uid,
                job_id,
                final_status,
                conversations_created,
                conversations_skipped,
                len(errors),
                error_msg,
            )

    except Exception as e:
        logger.error(f"Import job {job_id} failed: {str(e)}")
        traceback.print_exc()
        if not import_jobs_db.update_import_job_unless_cancelled(
            job_id,
            {
                'status': ImportJobStatus.failed.value,
                'error': str(e),
                'completed_at': datetime.now(timezone.utc).isoformat(),
            },
            worker_id=worker_id,
        ):
            return

        _notify_import_job(
            uid,
            job_id,
            "Limitless Import Failed",
            "There was an error importing your data. Please try again.",
            {'type': 'import_failed', 'job_id': job_id},
        )

    finally:
        try:
            if claimed:
                import_jobs_db.settle_import_job_cancellation(
                    job_id,
                    worker_id,
                    {
                        'processed_files': processed_files,
                        'conversations_created': conversations_created,
                        'conversations_skipped': conversations_skipped,
                    },
                )
        except Exception as exc:
            logger.warning(
                'Limitless cancellation acknowledgement failed job_id=%s error_class=%s', job_id, type(exc).__name__
            )
        try:
            if (claimed or import_jobs_db.unclaimed_import_upload_can_be_released(job_id)) and os.path.exists(zip_path):
                os.remove(zip_path)
        except Exception as e:
            logger.error(f"Failed to clean up ZIP file {zip_path}: {e}")


def create_import_job(
    uid: str,
    source_type: ImportSourceType = ImportSourceType.limitless,
    *,
    language_code: str = 'en',
    upload_bucket: Optional[str] = None,
    upload_blob: Optional[str] = None,
) -> ImportJob:
    """Create a new import job record."""
    now = datetime.now(timezone.utc)
    job = ImportJob(
        id=str(uuid.uuid4()),
        uid=uid,
        status=ImportJobStatus.pending,
        source_type=source_type,
        language_code=language_code,
        upload_bucket=upload_bucket,
        upload_blob=upload_blob,
        cursor_index=0,
        error_count=0,
        first_error=None,
        created_at=now,
        heartbeat_at=now,
    )
    import_jobs_db.create_import_job(job.model_dump())
    return job
