"""A manual merge may carry forward bounded leaves, never the gaps between them."""

from datetime import datetime, timedelta, timezone
from typing import Any

from database.conversation_disclosure import transcript_fits_card
from database.conversation_merge_policy import TARGET_JOB

LIMIT = 500
Window = tuple[datetime, datetime]


def metadata(row):
    external = row.get('external_data')
    return external.get('merge_metadata') if isinstance(external, dict) else None


def typed(row):
    merge = metadata(row)
    details = merge.get('source_details') if isinstance(merge, dict) else None
    return isinstance(details, list) and any(isinstance(d, dict) and 'speech' in d for d in details)


def _id(key):
    if not isinstance(key, str) or not key.strip() or '/' in key:
        raise ValueError('Invalid merge identity')
    return key


def _time(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError('Missing merge clock')
    return value.astimezone(timezone.utc)


def bounds(row, parent: Window | None = None) -> Window:
    start, end = _time(row.get('started_at')), _time(row.get('finished_at'))
    if start >= end or (parent and (start < parent[0] or end > parent[1])):
        raise ValueError('Invalid merge window')
    return start, end


def leaves(row) -> list[tuple[str, Window, list[str]]]:
    """Validate the whole tree before trusting a single window. Chains run from leaf to direct source."""
    _id(row.get(TARGET_JOB))
    clock = bounds(row)
    merge = metadata(row)
    if not isinstance(merge, dict):
        raise ValueError('Missing merge metadata')
    direct, earlier = merge.get('source_conversation_ids'), merge.get('earlier_source_ids', [])
    details = merge.get('source_details')
    if not (
        isinstance(direct, list)
        and isinstance(earlier, list)
        and isinstance(details, list)
        and 2 <= len(direct) == len(details) <= 100
        and len(direct) + len(earlier) <= LIMIT
    ):
        raise ValueError('Invalid merge size')
    known = {_id(cid) for cid in [*direct, *earlier]}
    if (
        len(known) != len(direct) + len(earlier)
        or _id(row.get('id')) in known
        or {_id(d.get('id')) for d in details if isinstance(d, dict)} != set(direct)
    ):
        raise ValueError('Conflicting origins')
    earlier = set(earlier)
    result = []
    parents: dict[str, str] = {}
    seen: set[str] = set()
    for detail in details:
        envelope = bounds(detail, clock)
        speech = detail.get('speech')
        nested = isinstance(speech, list)
        parts = speech if nested else [detail]
        if not parts or len(result) + len(parts) > LIMIT or detail.get('via', []) != []:
            raise ValueError('Invalid merge parts')
        for part in parts:
            if not isinstance(part, dict) or part.get('speech') not in ('ordinary', 'v3'):
                raise ValueError('Unknown speech origin')
            cid = _id(part.get('id'))
            via = part.get('via', [])
            if not isinstance(via, list) or len(via) > LIMIT:
                raise ValueError('Invalid merge chain')
            chain = [cid, *map(_id, via)]
            if nested:
                if not earlier.issuperset(chain):
                    raise ValueError('Unknown prior source')
                chain.append(detail['id'])
            if len(set(chain)) != len(chain) or cid in seen:
                raise ValueError('Repeated origin')
            seen.add(cid)
            for key, target in zip(chain, chain[1:]):
                if parents.setdefault(key, target) != target:
                    raise ValueError('Conflicting merge paths')
            result.append((part['speech'], bounds(part, envelope), chain))
    if row.get('v3_recording_ids') and not any(kind == 'v3' for kind, _, _ in result):
        raise ValueError('Missing recording part')
    if seen.intersection(parents.values()):
        raise ValueError('Leaf also named as a merge')
    return result


def detail(source: dict[str, Any]) -> dict[str, Any]:
    start, end = bounds(source)
    segments = source.get('transcript_segments')
    if segments and (
        not transcript_fits_card(segments, float('inf'))
        or not transcript_fits_card([clock_line(s) for s in segments], (end - start).total_seconds())
        or any(s.get('audio_alignment') == 'unplaced' for s in segments)
    ):
        raise ValueError('Speech outside source window')
    result = dict(
        id=source['id'],
        started_at=start.isoformat(),
        finished_at=end.isoformat(),
        source=source.get('source', 'unknown'),
    )
    if metadata(source) is not None:
        result['speech'] = [
            dict(id=chain[0], via=chain[1:], speech=kind, started_at=a.isoformat(), finished_at=b.isoformat())
            for kind, (a, b), chain in leaves(source)
        ]
    else:
        result['speech'] = 'v3' if source.get('v3_derived') or source.get('v3_recording_ids') else 'ordinary'
    return result


def clock_line(segment):
    """Put a placed word on the same microsecond clock as the stored bounds."""
    return dict(segment, start=round(segment['start'], 6), end=round(segment['end'], 6))


def verify_placements(rows, segments, placements, details):
    # A source-relative offset must still fit a single original leaf on the target clock.
    start = bounds(rows[0])[0]
    for row, positions in zip(rows, placements, strict=True):
        if len(positions) != len(row.get('transcript_segments') or []):
            raise ValueError('Missing merged speech')
        detail_row = details[row['id']]
        speech = detail_row['speech']
        spans = [bounds(part) for part in (speech if isinstance(speech, list) else [detail_row])]
        offsets = [((a - start).total_seconds(), (b - start).total_seconds()) for a, b in spans]
        for position in positions:
            segment = segments[position]
            # Addition of the source offset can put an exact endpoint a fraction of a tick past its leaf.
            segments[position] = segment = clock_line(segment)
            if not any(a <= segment['start'] <= segment['end'] <= b for a, b in offsets):
                raise ValueError('Invalid merged placement')


def recording_windows(claims, barriers):
    """Join touching claims before rounding. Only a clear edge can borrow the reader's 10 ms."""
    joined: list[Window] = []
    for left, right in sorted(claims):
        if joined and left <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(right, joined[-1][1]))
        else:
            joined.append((left, right))
    margin = timedelta(milliseconds=10)
    result = []
    for start, end in joined:
        left, right = start - margin, end + margin
        for a, b in barriers:
            if a < start and b > left:
                left = min(start, b)
            if b > end and a < right:
                right = max(end, a)
        result.append((left, right))
    return result
