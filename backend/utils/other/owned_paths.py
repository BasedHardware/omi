"""Contain temporary I/O within application scratch or the owned local harness."""

import os
import tempfile
from pathlib import Path
from typing import Iterable


def owned_scratch_path(value: str, *, include_harness: bool = False, extra_roots: Iterable[str] = ()) -> str:
    candidate = os.path.realpath(value)
    roots = [
        os.path.realpath('_temp'),
        os.path.realpath('syncing'),
        os.path.realpath(tempfile.gettempdir()),
    ]
    if include_harness:
        configured = os.environ.get('OMI_HARNESS_STATE_ROOT')
        if configured:
            roots.append(os.path.realpath(configured))
    for extra in extra_roots:
        if extra:
            roots.append(os.path.realpath(extra))
    for root in roots:
        # Separator-aware containment also rejects the root itself. Resolve
        # symlinks before checking so a scratch link cannot escape the boundary.
        if candidate.startswith(root + os.sep):
            return candidate
    raise ValueError('Path is outside owned scratch storage')


def is_sync_path_segment(value: str) -> bool:
    """A single directory or file name, independent of the host path syntax."""
    return value not in ('', '.', '..') and not any(char in value for char in ('/', '\\', '\x00'))


def cleanup_temp_voice_wavs(paths: list[str], uid: str) -> None:
    if not is_sync_path_segment(uid):
        return
    sync_dir = Path('syncing', uid).absolute()
    # A decode that failed halfway leaves the WAV beside its upload.
    decoded = [os.path.splitext(path)[0] + '.wav' for path in paths if path.endswith('.bin')]
    for path in dict.fromkeys([*paths, *decoded]):
        candidate = Path(path).absolute()
        # Direct uploads are named <uid>_<uuid>.<extension>. UIDs can contain underscores.
        in_tmp = candidate.parent == Path('/tmp') and candidate.name.rpartition('_')[0] == uid
        if in_tmp or (candidate.parent == sync_dir and not sync_dir.is_symlink()):
            try:
                candidate.unlink()
            except OSError:
                pass
