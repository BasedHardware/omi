"""Playback identity from an ordered immutable source manifest, never encoded size alone."""

import hashlib
import json
import os
from typing import Any

from database.audio_timeline import group_chunks_by_coverage


def playback_manifest_recovery_enabled() -> bool:
    """Kill switch for failed-merge retries; unset enables bounded recovery."""
    return os.getenv('PLAYBACK_MANIFEST_RECOVERY_ENABLED', 'true').strip().lower() == 'true'


class PlaybackSourceChanged(RuntimeError):
    """No immutable source manifest can justify bytes under this artifact key."""


# A stamped manifest pins object generations and decoded content. These
# failures will reproduce on every retry and re-enqueue of the same key; they
# are permanent until the source manifest itself changes (a new fingerprint).
PERMANENT_SOURCE_FAILURES = frozenset(
    {
        'missing_blob',
        'decrypt_error',
        'decode_error',
        'fragment_incomplete',
        'raw_pack_unreadable',
    }
)


class PlaybackSourceUnreadable(RuntimeError):
    """A stamped source object exists in the manifest but could not be read."""

    def __init__(self, reasons: list[str] | tuple[str, ...] | set[str]):
        self.reasons = tuple(sorted({str(reason) for reason in reasons})) or ('unknown',)
        self.permanent = all(reason.split(':', 1)[0] in PERMANENT_SOURCE_FAILURES for reason in self.reasons)
        super().__init__('stamped playback source could not be read: ' + ','.join(self.reasons))


def source_fingerprint(chunks: list[dict[str, Any]]) -> str | None:
    # GCS list supplies generation + checksums without another object read.
    # Legacy/packed entries without immutable evidence keep their random IDs.
    if not chunks or any(not c.get('path') or not c.get('generation') for c in chunks):
        return None
    manifest = [
        {
            **{
                key: c.get(key)
                for key in ('bucket', 'path', 'generation', 'md5_hash', 'crc32c', 'timestamp', 'size', 'span')
            },
            **({'raw_source_start': c['raw_source_start']} if 'raw_source_start' in c else {}),
        }
        for c in chunks
    ]
    payload = {'format': 'mp3-48k-16khz-gapfill-v1', 'chunks': manifest}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()


_RAW_FRAGMENT_MARKERS = ('raw_source_start', 'pcm_sha256', 'raw_end')


def resolve_sources(audio_file: dict[str, Any], chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve current entries only when the complete immutable manifest matches."""
    expected = audio_file.get('source_fingerprint')
    timestamps = set(audio_file['chunk_timestamps'])
    selected = [chunk for chunk in chunks if chunk['timestamp'] in timestamps]
    if not expected or source_fingerprint(selected) == expected:
        return selected
    # Listings are chronological, but equal-timestamp siblings can be separate
    # coverage groups. Resolve only the group whose complete hash was stamped,
    # never all siblings sharing a lookup key. Sorting also tolerates list order
    # changes without accepting a generation/checksum change.
    ordered = sorted(selected, key=lambda chunk: (chunk['timestamp'], chunk['path']))
    candidates = [ordered, *group_chunks_by_coverage(ordered, gap_threshold=90)]
    for candidate in candidates:
        if source_fingerprint(candidate) == expected:
            return candidate
    aliases = {
        chunk['legacy_timestamp']
        for chunk in chunks
        if chunk.get('legacy_timestamp') in timestamps and chunk['timestamp'] not in timestamps
    }
    compatible = []
    for chunk in chunks:
        if chunk.get('legacy_timestamp') in aliases:
            compatible.append(({**chunk, 'timestamp': chunk['legacy_timestamp']}, chunk))
        elif chunk['timestamp'] in timestamps and chunk['timestamp'] not in aliases:
            compatible.append((chunk, chunk))
    compatible.sort(key=lambda pair: (pair[0]['timestamp'], pair[0]['path']))
    # Only the lookup clock changes in this compatibility view. Generations,
    # checksums, paths, spans and raw selectors must still match the old hash.
    if source_fingerprint([view for view, _ in compatible]) == expected:
        return [current for _, current in compatible]
    # Stamps created before raw-fragment projection hash the encoded manifest
    # alone, under filename keys; raw pack fragments only add coverage and carry
    # no md5/crc identity, so they are not part of those stamps. Re-hash the
    # encoded-only view before refusing, or every pre-fragment audio_file fails
    # validation forever once one raw fragment appears in the listing.
    legacy = []
    for chunk in chunks:
        if any(marker in chunk for marker in _RAW_FRAGMENT_MARKERS):
            continue
        view = dict(chunk)
        if 'legacy_timestamp' in view:
            view['timestamp'] = view.pop('legacy_timestamp')
        if view['timestamp'] in timestamps:
            legacy.append((view, chunk))
    legacy.sort(key=lambda pair: (pair[0]['timestamp'], pair[0]['path']))
    if source_fingerprint([view for view, _ in legacy]) == expected:
        return [current for _, current in legacy]
    raise PlaybackSourceChanged('playback source manifest changed')


def validate_sources(audio_files: list[dict[str, Any]], chunks: list[dict[str, Any]]) -> None:
    """Refuse changed sources under a stamped identity, including mid-build overwrite."""
    for af in audio_files:
        if af.get('source_fingerprint'):
            resolve_sources(af, chunks)


def retain_aliases(audio_files: list[dict[str, Any]], previous: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep recent client handles while rebuilding groups, without trusting old artifacts.

    Aliases resolve to the *current* group/identity, never the old cached bytes.
    A bounded history avoids growing the conversation document on every append.
    Splits only retain an alias when one new group covers its entire old source.
    """
    result = [dict(af) for af in audio_files]
    for old in previous:
        timestamps = set(old.get('chunk_timestamps') or [])

        def covers(af: dict[str, Any]) -> bool:
            current = set(af.get('chunk_timestamps') or [])
            if not timestamps or not current:
                return False
            if timestamps <= current:
                return True
            if not timestamps <= current | {round(stamp, 3) for stamp in current}:
                return False
            # A rounded handle must cover the entire old part, not merely a
            # nearby tiny raw fragment. Ambiguous/split groups retain no alias.
            if old.get('duration') is None or af.get('duration') is None:
                return False
            return min(current) <= min(timestamps) + 0.001 and (
                min(current) + af['duration'] >= min(timestamps) + old['duration'] - 0.001
            )

        matches = [af for af in result if covers(af)]
        if len(matches) != 1:
            continue
        target = matches[0]
        aliases = [*(target.get('legacy_ids') or []), *(old.get('legacy_ids') or []), old.get('id')]
        target['legacy_ids'] = list(dict.fromkeys(a for a in aliases if isinstance(a, str) and a != target.get('id')))[
            -128:
        ]
    return result
