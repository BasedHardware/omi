"""Assign late device-sync speech inside a planned window using its recorded time or a shared relative clock."""

from datetime import timedelta
import re

from utils.conversations.v3 import receipt_copy
from utils.conversations.v3.outline import GAP_MARK, device_sync_landing, instant
from utils.sync.receipt_provenance import FILE, RUN

DEVICE_EDGE = timedelta(seconds=2)


def _keys(row):
    if not row:
        return set()
    source = row.get('source')
    if source is not None and not isinstance(source, str):
        return set()
    if row.get('sync_live_target'):
        return _closed_batch_key(row, source)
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


def _closed_batch_key(row, source):
    device = row.get('client_device_id')
    if (
        row.get('sync_live_target') is not True
        or row.get('record_lane_owner') != 'batch_live_v1'
        or row.get('record_audio_closed') is not True
        or row.get('clock') != 'device'
        or row.get('capture_time_trust') == 'untrusted'
        or row.get('status') != 'completed'
        or not source
        or not isinstance(device, str)
        or not device
    ):
        return set()
    origins = set()
    for field, key in [('external_data', 'recording_origin_id'), ('listen_batch_producer', 'origin_id')]:
        data = row.get(field)
        if isinstance(data, dict) and isinstance(value := data.get(key), str) and value:
            origins.add(value)
    if len(origins) == 1:
        return {('batch', device, source, bool(row.get('is_locked')), origins.pop())}
    return set()


def _common_keys(owner, recordings):
    rows = [recordings.get(rid) for rid in owner.get('v3_recording_ids') or ()]
    if not rows:
        return set()
    # A receipt part carried onto a batch-live card (receipt_copy.assign) rides on that card's clock: only the
    # card's own trusted batch-live sources decide its partition, so the card can still take a late burst.
    own = [row for row in rows if not (row and receipt_copy.receipt(row))]
    if own and len(own) < len(rows) and any(key[0] == 'batch' for row in own for key in _keys(row)):
        rows = own
    keys = _keys(rows[0])
    for row in rows[1:]:
        keys.intersection_update(_keys(row))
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


def device_clocked(owner, recordings):
    """Whether every source of the card is a device-sync file on one device clock: then ``extend_tail`` alone
    decides which later file continues it (a touching edge or a same-device burst)."""
    return any(key[0] == 'device' for key in _common_keys(owner, recordings))


def can_prepend(keys, recording):
    if keys is None:
        return recording.get('capture_time_trust') != 'untrusted'
    return bool(keys & _keys(recording))


def extend_tail(owners, lines, recordings, existing, ownership, *, eligible, reach, cap, burst_eligible=None):
    """Only a tail of the same planned window can extend a closed card. Every source must share one anchor."""
    last = next((i for i in reversed(range(len(owners))) if owners[i] is not None), None)
    if last is None or last == len(owners) - 1:
        return
    owner = owners[last]
    ordinary = eligible(owner)
    if (
        not (ordinary or (burst_eligible and burst_eligible(owner)))
        or owner.get('manual_end')
        or owner.get('_v3_protected')
    ):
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
    batch_live = any(key[0] == 'batch' for key in keys)
    trusted = batch_live or any(key[0] == 'device' for key in keys)
    burst = False
    for i in range(last + 1, len(lines)):
        line = lines[i]
        recording = recordings.get(line['conversation_id'], {})
        keys.intersection_update(_keys(recording))
        if trusted:
            landing = instant(recording.get('v3_speech_landed_at'))
            if landing is None or landing - line['end'] < reach:
                break
            previous = lines[i - 1]['conversation_id']
            if i == last + 1 or previous != line['conversation_id']:
                prior = instant(recordings.get(previous, {}).get('v3_speech_landed_at'))
                pause = line['start'] - end
                burst = (
                    previous != line['conversation_id']
                    and line['conversation_id'] not in owner.get('v3_recording_ids', ())
                    and prior is not None
                    and prior - end >= reach
                    and timedelta(0) <= landing - prior < GAP_MARK
                    and timedelta(0) <= pause < GAP_MARK
                )
                if not burst and (batch_live or not timedelta(0) <= pause <= DEVICE_EDGE):
                    break
        if not ordinary and not burst:
            break
        if (
            not keys
            or ownership.owner_of(line) is not None
            or (stop is not None and line['end'] > stop)
            or line['start'] - end > reach
            or line['end'] - owner['started_at'] > cap
        ):
            break
        if burst and (i == last + 1 or lines[i - 1]['conversation_id'] != line['conversation_id']):
            for rid in (*owner['v3_recording_ids'], line['conversation_id']):
                recordings[rid]['_v3_exact_capture_input'] = True
        owners[i] = owner
        end = max(end, line['end'])
