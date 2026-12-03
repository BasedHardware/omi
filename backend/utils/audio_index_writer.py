"""Publish audio metadata for completion and batch sync, then let each caller dispatch its artifacts."""

from config.playback_index import read_mode


def finalize_files(db, uid, cid, caller):
    if read_mode() == 'serve':
        from models.audio_file import AudioFile
        from utils.audio_index import warm

        payload = warm(uid, cid, caller)
        return [AudioFile(**part) for part in payload], payload

    files = db.create_audio_files_from_chunks(uid, cid)
    payload = [part.model_dump() for part in files]
    if payload:
        db.update_conversation(uid, cid, {'audio_files': payload})
    return files, payload
