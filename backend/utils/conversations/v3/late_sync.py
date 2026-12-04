"""Assign late device-sync speech inside a planned window using its recorded time or a shared relative clock."""

from datetime import timedelta
import re

from utils.conversations.v3.outline import device_sync_landing, instant
from utils.sync.receipt_provenance import FILE, RUN

DEVICE_EDGE = timedelta(seconds=2)


def _keys(row):
    if not row or row.get('sync_live_target'):
        return set()
    source = row.get('source')
    if source is not None and not isinstance(source, str):
        return set()
    if row.get('capture_time_trust') != 'untrusted':
        device = row.get('client_device_id')
        if source and row.get('clock') == 'device' and device_sync_landing(row) and isinstance(device, str) and device:
            return {('device', device, source, bool(row.get('is_locked')))}
        return set()
    return {
        (field, value, source, bool(row.get('is_locked')))
        for field in (FILE, RUN)
        if isinstance(value := row.get(field), str) and re.fullmatch('[0-9a-f]{64}', value)
    }


def _common_keys(owner, recordings):
    sources = owner.get('v3_recording_ids') or ()
    if not sources:
        return set()
    keys = _keys(recordings.get(sources[0]))
    for rid in sources[1:]:
        keys.intersection_update(_keys(recordings.get(rid)))
        if not keys:
            break
    return keys


def clock_partition(owner, recordings):
    """None for ordinary sources. An empty set is an estimated card without a common relative clock."""
    if any(
        (recordings.get(rid) or {}).get('capture_time_trust') == 'untrusted'
        for rid in owner.get('v3_recording_ids') or ()
    ):
        return _common_keys(owner, recordings)
    return None


def can_prepend(keys, recording):
    if keys is None:
        return recording.get('capture_time_trust') != 'untrusted'
    return bool(keys & _keys(recording))


def extend_tail(owners, lines, recordings, existing, ownership, *, eligible, reach, cap):
    """Only a tail of the same planned window can extend a closed card. Every source must share one anchor."""
    last = next((i for i in reversed(range(len(owners))) if owners[i] is not None), None)
    if last is None or last == len(owners) - 1:
        return
    owner = owners[last]
    if not eligible(owner) or owner.get('manual_end') or owner.get('_v3_protected'):
        return
    keys = _common_keys(owner, recordings)
    if not keys:
        return
    # A published or open neighbour may be on this page even when its lines are in a different planned
    # window. Its interval is a barrier, including a tombstone. Never extend into someone else's claim.
    barriers = [
        row['started_at']
        for row in existing.values()
        if row['id'] != owner['id']
        and row.get('started_at')
        and row.get('finished_at')
        and row['finished_at'] >= owner['finished_at']
    ]
    stop = min(barriers) if barriers else None
    end = lines[last]['end']
    trusted = any(key[0] == 'device' for key in keys)
    for i in range(last + 1, len(lines)):
        line = lines[i]
        recording = recordings.get(line['conversation_id'], {})
        keys.intersection_update(_keys(recording))
        if trusted:
            # A live continuation stays independent. Only old sync speech at a touching recorded edge
            # can cross from a different recording. Subsequent turns stay on that recording's clock.
            landing = instant(recording.get('v3_speech_landed_at'))
            if landing is None or landing - line['end'] < reach:
                break
            # The first tail line always meets the edge, even on the card's own recording: a later file on the
            # same recording after a pause is the settle-older hold's case (#26771), ramped by owner allowlist.
            if i == last + 1 or lines[i - 1]['conversation_id'] != line['conversation_id']:
                if not timedelta(0) <= line['start'] - end <= DEVICE_EDGE:
                    break
        if (
            not keys
            or ownership.owner_of(line) is not None
            or (stop is not None and line['end'] > stop)
            or line['start'] - end > reach
            or line['end'] - owner['started_at'] > cap
        ):
            break
        owners[i] = owner
        end = max(end, line['end'])
