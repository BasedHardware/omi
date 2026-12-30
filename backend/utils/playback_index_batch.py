"""Serve-mode batch projection through the fenced read-time derive."""

from utils.audio_index import refresh


def serve_project_sync_playback(uid: str, cid: str, *, recording: bool) -> str:
    outcome, _ = refresh(uid, cid, 'serve', 'batch', rearm=recording)
    return {
        'filled': 'applied',
        'grew': 'applied',
        'match': 'unchanged',
        'unstamped': 'unchanged',
        'no_objects': 'no_chunks',
        'held': 'held',
        'gone': 'gone',
    }.get(outcome, 'deferred')
