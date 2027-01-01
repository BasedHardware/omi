"""Save rebuilt playback lists only over the list they were built from."""

from typing import Literal


class AudioFilesChanged(RuntimeError):
    """The stored playback list changed during a rebuild."""


def rebuild_playback_list(
    uid: str, conversation_id: str, *, caller: Literal['process_conversation', 'smart_merge', 'sync_finalize']
) -> list[dict]:
    """Save rebuilt playback lists only over the list they were built from."""
    from database import conversations as db, record_projection_rebuild as jobs

    for attempt in range(3):
        row = db.get_conversation_raw_snapshot(
            uid, conversation_id, field_paths=['audio_files', 'deleted', 'v3_audio_erased']
        )
        if row is None or row.get('deleted') or row.get('v3_audio_erased'):
            return []
        # Missing and [] both mean no files. None would disable the first-save check.
        expected = row.get('audio_files') or []
        files = db.create_audio_files_from_chunks(uid, conversation_id)
        if not files:
            return []
        saved = []
        try:
            if not db.update_conversation(
                uid,
                conversation_id,
                {'audio_files': [file.model_dump() for file in files]},
                expected_audio_files=expected,
                saved_audio_files_out=saved,
            ):
                return []
        except AudioFilesChanged:
            if attempt < 2:
                jobs.PLAYBACK_LIST_SAVES.labels(caller, 'retried').inc()
            continue
        jobs.PLAYBACK_LIST_SAVES.labels(caller, 'saved').inc()
        return saved
    final = db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=['deleted', 'v3_audio_erased'])
    if final is None or final.get('deleted') or final.get('v3_audio_erased'):
        return []
    jobs.PLAYBACK_LIST_SAVES.labels(caller, 'gave_up').inc()
    jobs.mark_due(uid, conversation_id)
    return []


def audio_files_revision(files: list[dict]) -> list[tuple]:
    return [(af.get('id'), af.get('source_fingerprint')) for af in files]


def prepare_rebuilt_list(uid, conversation_id, current, expected, files):
    """Check the snapshot the write is fenced on, including older files without fingerprints."""
    from database import record_projection_rebuild as jobs
    from utils.other.playback_identity import retain_aliases

    if current.get('deleted') or current.get('v3_audio_erased'):
        return None
    stored = current.get('audio_files') or []
    if stored != expected:
        raise AudioFilesChanged('playback list changed')
    packed = jobs.pack_for_save(current, retain_aliases(files, stored))
    if packed is None:
        jobs.mark_due(uid, conversation_id)
    return packed
