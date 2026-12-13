"""Bounded additive evidence on the existing live frame and WAL upload messages."""

import json
import re


def _integer(value, low=0, high=2**63 - 1):
    return type(value) is int and low <= value <= high


def _epoch(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value) is not None


def _ring(value):
    return (
        isinstance(value.get('device'), str)
        and re.fullmatch('[a-f0-9]{64}', value['device']) is not None
        and isinstance(value.get('ring'), str)
        and re.fullmatch(r'-?[1-9][0-9]{0,18}', value['ring']) is not None
        and _integer(value.get('seq'))
    )


def live_fields(payload, ordinal):
    result = {}
    mark = payload.get('ring_mark')
    if isinstance(mark, dict) and _ring(mark) and _integer(mark.get('first')):
        counts = mark.get('counts')
        if (
            isinstance(counts, list)
            and 0 < len(counts) <= 256
            and all(_integer(n, 1, 219) for n in counts)
            and sum(counts) <= min(4096, ordinal - mark['first'])
        ):
            result['ring_mark'] = {key: mark[key] for key in ('device', 'ring', 'seq', 'first', 'counts')}
    if _integer(payload.get('mic_sample')) and _epoch(payload.get('mic_epoch')):
        result.update(mic_sample=payload['mic_sample'], mic_epoch=payload['mic_epoch'])
    return result


def _position_claim(item, name):
    pos = item.get('position')
    if (
        not isinstance(pos, dict)
        or not isinstance(pos.get('sha256'), str)
        or not re.fullmatch('[a-f0-9]{64}', pos['sha256'])
    ):
        return None
    count, stride = item.get('frame_count'), pos.get('samples_per_frame')
    if not (
        _integer(count, 1, 50000)
        and _integer(stride, 1, 1920)
        and item.get('channel') == 'mono'
        and type(item.get('rate_hz')) is int
        and item['rate_hz'] == 16000
    ):
        return None
    from utils.capture_evidence import validate_sync_file_claims

    s1 = validate_sync_file_claims([item], [name]).get(name, {})
    kind = pos.get('kind')
    if kind == 'mic':
        if (
            not s1
            or item.get('codec') != 'pcm16'
            or stride != 160
            or not _integer(pos.get('sample'))
            or not _epoch(pos.get('epoch'))
        ):
            return None
        detail = {'sample': pos['sample'], 'epoch': pos['epoch']}
    elif kind in ('live', 'drain'):
        counts, offset = pos.get('counts'), pos.get('offset')
        if (
            not _ring(pos)
            or item.get('codec') != 'opus'
            or not isinstance(counts, list)
            or not counts
            or any(not _integer(n, 0, 4096) for n in counts)
            or not _integer(offset)
            or (kind == 'live' and (not s1 or offset >= counts[0] or count + offset <= sum(counts[:-1])))
            or (kind == 'drain' and (offset or sum(counts) != count))
            or count + offset > sum(counts)
        ):
            return None
        detail = {key: pos[key] for key in ('device', 'ring', 'seq', 'offset', 'counts')}
    else:
        return None
    return {
        **s1,
        'frame_count': count,
        'rate_hz': 16000,
        'codec': item['codec'],
        'channel': 'mono',
        'position': {**detail, 'kind': kind, 'sha256': pos['sha256'], 'samples_per_frame': stride},
    }


def record_upload_claims(header, names, legacy):
    """Only the duplicate branch consumes ring-only claims. Older S1 readers require a full capture triple."""
    from utils.capture_evidence import MAX_ENVELOPE_BYTES

    if not isinstance(header, str) or '"position"' not in header or len(header.encode()) > MAX_ENVELOPE_BYTES:
        return legacy
    try:
        envelope = json.loads(header)
        if type(envelope['version']) is not int or envelope['version'] != 1:
            return legacy
        files = envelope['files']
        if (
            not isinstance(files, list)
            or not 0 < len(files) <= 20
            or len(set(names)) != len(names)
            or len(files) != len(names)
            or {f['name'] for f in files} != set(names)
        ):
            return legacy
        result = dict(legacy)
        for item in files:
            name = item['name']
            if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,255}', name):
                return legacy
            claim = _position_claim(item, name)
            if claim:
                result[name] = claim
        return result
    except (ValueError, KeyError, TypeError, AttributeError):
        return legacy
