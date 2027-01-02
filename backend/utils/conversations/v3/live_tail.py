"""Timing and coverage of legacy End records awaiting authoritative speech."""

from datetime import timedelta, timezone

from utils.conversations.v3.word_floor import text_word_count

COVER_PAD = timedelta(seconds=2)


def word_count(lines) -> int:
    return sum(text_word_count(entry[0]) for line in lines or () for entry in line)


def covered_by(row, lines) -> bool:
    """Legacy Ends without summary timing markers still have per-word times on the cut."""
    stored = stored_word_coverage(row)
    return all(stored((start + end) / 2) for line in lines for _, start, end in line)


def stored_word_coverage(row):
    """Return a timestamp lookup over the row's nonempty stored segments, with recogniser timing slack."""
    started = row['started_at']
    origin = (started if started.tzinfo else started.replace(tzinfo=timezone.utc)).timestamp()
    pad = COVER_PAD.total_seconds()
    spans = []
    for segment in row.get('transcript_segments') or []:
        start, end = segment.get('start'), segment.get('end')
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            continue
        if not str(segment.get('text') or '').strip():
            continue
        spans.append((origin + start - pad, origin + max(end, start) + pad))
    spans.sort()
    merged: list[tuple[float, float]] = []
    for span in spans:
        if merged and span[0] <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], span[1]))
        else:
            merged.append(span)

    def stored(at) -> bool:
        low, high = 0, len(merged)
        while low < high:
            mid = (low + high) // 2
            if merged[mid][1] < at:
                low = mid + 1
            else:
                high = mid
        return low < len(merged) and merged[low][0] <= at

    return stored
