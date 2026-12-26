"""Private inputs for the re-transcription preview: snapshot selection, WAV coverage, key file, rate card.

Nothing here prints a value. Errors name the policy and the path, never a transcript, id or key.
"""

from __future__ import annotations

import json
import os
import stat
import wave
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from testing.pipeline_lab.store import StoreRefused, read_jsonl, safe_segment

SAMPLE_RATE = 16000
KEY_NAME = 'SONIOX_API_KEY'
RATE_CARD = Path(__file__).resolve().parents[3] / 'config' / 'rate_card_v2.json'


def parse_instant(value: Any) -> Optional[datetime]:
    """An ISO-8601 instant; a naive value is read as UTC. ``None`` when absent or unparsable."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def load_recordings(snapshot: Path) -> list[dict[str, Any]]:
    path = Path(snapshot) / 'v3' / 'recordings.jsonl'
    if not path.is_file():
        raise FileNotFoundError(f'snapshot has no v3/recordings.jsonl under {snapshot}')
    return read_jsonl(path)


def audio_refusal(row: dict[str, Any]) -> Optional[str]:
    """Why a recording's audio must not be sent to an engine (None: it may)."""
    if row.get('deleted') or row.get('sync_merged_into'):
        return 'deleted'
    # The operator tool's source refusals: an unknown (missing) level is refused, never defaulted.
    if row.get('data_protection_level') not in ('standard', 'enhanced'):
        return 'protection_level'
    if row.get('uses_custom_stt') or row.get('listen_finalization_requires_byok'):
        return 'custom_stt'
    if row.get('excluded_speakers'):
        return 'excluded_speakers'
    if row.get('deleted_spans'):
        return 'deleted_spans'
    if row.get('is_locked'):
        return 'locked'
    return None


def select_recordings(
    rows: list[dict[str, Any]],
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    limit: Optional[int] = None,
) -> tuple[list[tuple[datetime, dict[str, Any]]], dict[str, int]]:
    """Recordings in ``[start, end)`` by ``recorded_start``: not discarded, with segments, with an id.

    Returns the selection ordered by start (ties by id) and the reasons rows were left out.
    """
    counts: Counter[str] = Counter({'total': len(rows)})
    selected: list[tuple[datetime, dict[str, Any]]] = []
    for row in rows:
        if row.get('discarded'):
            counts['discarded'] += 1
            continue
        refusal = audio_refusal(row)
        if refusal:
            # Same refusals as the operator tool: this audio must never reach a vendor.
            counts[refusal] += 1
            continue
        segments = row.get('transcript_segments')
        if not isinstance(segments, list) or not segments:
            counts['no_segments'] += 1
            continue
        if not isinstance(row.get('id'), str) or not row['id']:
            counts['no_id'] += 1
            continue
        when = parse_instant(row.get('recorded_start'))
        if when is None:
            counts['no_start'] += 1
            continue
        if (start is not None and when < start) or (end is not None and when >= end):
            counts['outside_window'] += 1
            continue
        selected.append((when, row))
    selected.sort(key=lambda pair: (pair[0], pair[1]['id']))
    if limit is not None:
        selected = selected[:limit]
    counts['selected'] = len(selected)
    return selected, dict(counts)


def wav_coverage(path: Path, max_seconds: float) -> tuple[str, float | None]:
    """``('ready', seconds)``, ``('missing', None)``, ``('invalid', None)`` or ``('too_long', seconds)``.

    Reads the header only. Admission requires mono PCM16 at 16 kHz with at least one frame.
    """
    try:
        with wave.open(str(path), 'rb') as handle:
            channels, width, rate, frames = (
                handle.getnchannels(),
                handle.getsampwidth(),
                handle.getframerate(),
                handle.getnframes(),
            )
    except FileNotFoundError:
        return 'missing', None
    except (wave.Error, EOFError, OSError):
        return 'invalid', None
    if channels != 1 or width != 2 or rate != SAMPLE_RATE or frames <= 0:
        return 'invalid', None
    seconds = frames / rate
    if seconds > max_seconds:
        return 'too_long', seconds
    return 'ready', seconds


def audio_path(audio_dir: Path, rid: str) -> Path:
    """``<audio_dir>/<id>.wav``; the id must be a plain path segment, so no id can escape the directory."""
    return Path(audio_dir) / f'{safe_segment(rid, "recording id")}.wav'


def read_key_file(path: Path, name: str = KEY_NAME) -> str:
    """The value of ``NAME=...`` from an owner-only env-style file (regular, owned, no group/other bits).

    The value is returned to the caller only; it is never printed or placed in an argv or error.
    """
    path = Path(path).expanduser()
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise FileNotFoundError('key file not found') from None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
        raise StoreRefused('key file must be a regular file owned by you')
    if info.st_mode & 0o077:
        raise StoreRefused('key file must be mode 0600 or tighter')
    for line in path.read_text(encoding='utf-8').splitlines():
        key, sep, value = line.partition('=')
        if sep and key.strip() == name:
            value = value.strip().strip('"').strip("'")
            if value:
                return value
            break
    raise ValueError(f'key file has no value for {name}')


def load_rate_usd_per_hour(service: str = 'soniox', card: Path = RATE_CARD) -> float:
    """The vendor's hourly rate from the owned rate card (micro-USD per hour, converted to USD)."""
    data = json.loads(Path(card).read_text(encoding='utf-8'))
    micro = data['transcription'][service]['micro_usd_per_hour']
    return float(micro) / 1_000_000
