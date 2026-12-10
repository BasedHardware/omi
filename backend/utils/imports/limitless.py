"""
Limitless data import utilities.

Parses Limitless lifelog exports and creates Omi conversations.
Uses "light import" mode - no AI processing, just stores the data directly.
"""

import os
import re
import uuid
import traceback
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Tuple, Optional
from zipfile import ZipFile

import database.conversations as conversations_db
import database.import_jobs as import_jobs_db
from database.document_ids import document_id_from_seed
from models.conversation import AppResult, Conversation
from models.conversation_enums import CategoryEnum, ConversationSource, ConversationStatus
from models.structured import Structured
from models.import_job import ImportJob, ImportJobStatus, ImportSourceType
from models.transcript_segment import TranscriptSegment
from utils.notification_dispatch import (
    NotificationDispatchStatus,
    NotificationIntent,
    NotificationKind,
    dispatch_notification,
)
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.projection_payload import omit_null_processing_state
import logging

logger = logging.getLogger(__name__)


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


def process_limitless_import(job_id: str, uid: str, zip_path: str, language_code: str = 'en') -> None:
    """
    Background worker to process a Limitless ZIP export using LIGHT IMPORT mode.

    Light import mode:
    - Uses the title directly from the Limitless markdown
    - Creates a simple overview from the transcript (no AI)
    - Skips AI processing (no memories, trends, action items, apps)
    - Just stores the conversation with transcript

    This makes imports almost instant (~0.1 sec per file instead of ~7 sec).

    Args:
        job_id: The import job ID
        uid: User ID
        zip_path: Path to the uploaded ZIP file
        language_code: Language code for conversation processing
    """
    worker_id = str(uuid.uuid4())
    processed_files = conversations_created = conversations_skipped = 0
    claimed = False
    try:
        # Atomically claim a pending job; cancellation and duplicate starts are final.
        if not import_jobs_db.update_import_job_unless_cancelled(
            job_id,
            {
                'status': ImportJobStatus.processing.value,
                'started_at': datetime.now(timezone.utc).isoformat(),
                'worker_id': worker_id,
            },
        ):
            return
        claimed = True

        # Open and scan the ZIP file
        with ZipFile(zip_path, 'r') as zf:
            all_files = [name for name in zf.namelist() if not _is_macos_archive_metadata(name)]
            logger.info(f"[Limitless Import] ZIP contains {len(all_files)} entries")
            logger.info(f"[Limitless Import] First 20 entries: {all_files[:20]}")

            # Find all lifelog markdown files
            # Handle both "lifelogs/..." and "something/lifelogs/..." structures.
            # Skip macOS archive metadata (__MACOSX/ tree and AppleDouble "._name" files)
            # that Finder's "Compress" adds alongside every real entry.
            lifelog_files = [
                name
                for name in all_files
                if ('lifelogs/' in name or name.startswith('lifelogs'))
                and name.endswith('.md')
                and '__MACOSX' not in name
                and not Path(name).name.startswith('.')
            ]

            logger.info(f"[Limitless Import] Found {len(lifelog_files)} lifelog files")
            if lifelog_files:
                logger.info(f"[Limitless Import] First 5 lifelog files: {lifelog_files[:5]}")

            total_files = len(lifelog_files)
            if not import_jobs_db.update_import_job_unless_cancelled(job_id, {'total_files': total_files}):
                return

            if total_files == 0:
                # Log more details about what we found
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
                    # Read and parse the lifelog
                    content = zf.read(lifelog_path).decode('utf-8')
                    filename = Path(lifelog_path).name

                    started_at, segments, title, plain_summary, formatted_summary = parse_lifelog_md(content, filename)

                    # Skip empty files
                    if not segments:
                        processed_files += 1
                        import_jobs_db.update_import_job_unless_cancelled(job_id, {'processed_files': processed_files})
                        continue

                    conversation_id = conversation_id_for_lifelog(uid, lifelog_path, started_at=started_at)

                    # Calculate finished_at from last segment
                    if segments and started_at:
                        last_segment_end = max(seg.end for seg in segments)
                        finished_at = datetime.fromtimestamp(started_at.timestamp() + last_segment_end, tz=timezone.utc)
                    else:
                        finished_at = started_at or datetime.now(timezone.utc)

                    source_started_at = started_at
                    if not started_at:
                        started_at = datetime.now(timezone.utc)

                    # Use plain summary (unformatted H2/H3 headers) for overview,
                    # fall back to transcript excerpt if no headers found
                    overview = plain_summary if plain_summary else _create_overview_from_transcript(segments)

                    # Create apps_results with formatted markdown summary
                    apps_results: List[AppResult] = []
                    if formatted_summary:
                        apps_results.append(AppResult(app_id='01KBTYQAZSQFRZ809BQ46HW76M', content=formatted_summary))

                    # Create structured data directly (no AI)
                    structured = Structured(
                        title=title or 'Imported Conversation',
                        overview=overview,
                        emoji='💬',
                        category=CategoryEnum.other,
                        action_items=[],
                        events=[],
                    )

                    # Create conversation object directly (no AI processing).
                    conversation = Conversation(
                        id=conversation_id,
                        created_at=started_at,  # Use started_at as created_at for proper ordering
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

                    # Create-if-absent so re-importing the same export skips lifelogs already
                    # stored instead of overwriting them. This is atomic (Firestore create()),
                    # so it never duplicates and never clobbers edits a user may have made to a
                    # previously-imported conversation ("first import wins").
                    # Before create, skip when a legacy random-UUID Limitless row already
                    # exists at this started_at so the first post-upgrade re-import does
                    # not insert a deterministic duplicate.
                    legacy_id = (
                        find_legacy_limitless_conversation_id(uid, source_started_at) if source_started_at else None
                    )
                    if legacy_id and legacy_id != conversation_id:
                        conversations_skipped += 1
                        logger.info("[Limitless Import] Skipped already-imported lifelog")
                    elif lifecycle_service.persist_imported_conversation(
                        uid, omit_null_processing_state(conversation.model_dump())
                    ):
                        conversations_created += 1
                    else:
                        conversations_skipped += 1
                        logger.info("[Limitless Import] Skipped already-imported lifelog")

                except Exception as e:
                    error_msg = f"Error processing {lifelog_path}: {str(e)}"
                    logger.info(error_msg)
                    errors.append(error_msg)

                processed_files += 1

                # Update progress every 10 files to reduce database writes
                if processed_files % 10 == 0 or processed_files == total_files:
                    import_jobs_db.update_import_job_unless_cancelled(
                        job_id,
                        {
                            'processed_files': processed_files,
                            'conversations_created': conversations_created,
                            'conversations_skipped': conversations_skipped,
                        },
                    )
                    # A cancel has to stop the work, not just the final status write, or
                    # conversations keep appearing after the user cancelled the import.
                    if processed_files != total_files and _job_cancelled(job_id):
                        logger.info(
                            f"Import job {job_id} was cancelled; stopped after {processed_files} of {total_files} files"
                        )
                        return

            logger.info(
                f"[Limitless Import] Done: {conversations_created} created, "
                f"{conversations_skipped} skipped (already imported), {len(errors)} errors"
            )

            # Mark as completed
            final_status = ImportJobStatus.completed.value
            error_msg = None

            if errors:
                # Only a hard failure if nothing was created and nothing was skipped
                # (a re-import that skips everything is a success, not a failure).
                if conversations_created == 0 and conversations_skipped == 0:
                    final_status = ImportJobStatus.failed.value
                    error_msg = f"All files failed to process. First error: {errors[0]}"
                else:
                    # Partial success
                    error_msg = f"{len(errors)} files failed to process"

            # A user cancel during processing must stick: don't overwrite a cancelled job with the
            # final completed/failed status.
            if _job_cancelled(job_id):
                logger.info(f"Import job {job_id} was cancelled; skipping final status write")
                return

            if not import_jobs_db.update_import_job_unless_cancelled(
                job_id,
                {
                    'status': final_status,
                    'completed_at': datetime.now(timezone.utc).isoformat(),
                    'error': error_msg,
                    'conversations_created': conversations_created,
                    'conversations_skipped': conversations_skipped,
                },
            ):
                return

            # Send push notification
            if final_status == ImportJobStatus.completed.value:
                complete_body = f"Successfully imported {conversations_created} conversations from your Limitless data."
                if conversations_skipped:
                    complete_body = (
                        f"Imported {conversations_created} new conversations "
                        f"({conversations_skipped} already imported) from your Limitless data."
                    )
                if errors:
                    complete_body += f" {len(errors)} file(s) could not be processed."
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

        # Send failure notification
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
        # Clean up the ZIP file
        try:
            if (claimed or import_jobs_db.unclaimed_import_upload_can_be_released(job_id)) and os.path.exists(zip_path):
                os.remove(zip_path)
        except Exception as e:
            logger.error(f"Failed to clean up ZIP file {zip_path}: {e}")


def create_import_job(uid: str, source_type: ImportSourceType = ImportSourceType.limitless) -> ImportJob:
    """Create a new import job record."""
    job = ImportJob(
        id=str(uuid.uuid4()),
        uid=uid,
        status=ImportJobStatus.pending,
        source_type=source_type,
    )
    import_jobs_db.create_import_job(job.model_dump())
    return job
