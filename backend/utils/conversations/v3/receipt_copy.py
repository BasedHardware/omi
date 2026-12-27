"""Match an estimated or bridge-bound WAL to a co-planned live capture without using its clock as identity."""

from collections import defaultdict
from datetime import datetime

from utils.conversations.v3 import sync_repeats
from utils.conversations.v3.deleted_copies import cut_by_owner
from utils.sync.receipt_provenance import FILE

# An exact, unique eight-word anchor tolerates different segment boundaries. Two clocks may be displaced
# by up to a minute, but all anchors in the receipt must agree on one displacement to within ten seconds.
ANCHOR = 8
MAX_OFFSET = 60
MAX_DRIFT = 10


def receipt(row):
    return (
        row.get('clock') == 'imported'
        and row.get('capture_time_trust') == 'untrusted'
        and not row.get('sync_live_target')
        and (row.get(FILE) or str(row.get('id', '')).startswith('receipt-part-'))
    )


def _partition(row, *, allow_unknown_device=False):
    device = row.get('client_device_id')
    if not isinstance(row.get('source'), str) or not row['source']:
        return None
    if (isinstance(device, str) and device) or (allow_unknown_device and device is None):
        return device, row['source'], bool(row.get('is_locked'))
    return None


def paired_sources(members):
    """Only independent captures from one device and protection partition can enter receipt matching."""
    # The existing outline uses deleted speech to keep its copies hidden. Preserve that path
    # for the whole loaded group, even when a second, intact live recording shares its device.
    if any(cut_by_owner(row) for row in members):
        return {}
    live = defaultdict(set)
    by_id = {}
    for row in members:
        key = _partition(row)
        if (
            row.get('clock') == 'device'
            and row.get('sync_live_target') is True
            and row.get('record_lane_owner') == 'batch_live_v1'
            and row.get('capture_time_trust') != 'untrusted'
        ):
            by_id[row['id']] = row
            if key:
                live[key].add(row['id'])
    pairs = {}
    for row in members:
        state = row.get('sync_bridge_pending')
        if state is None:
            if receipt(row) and (key := _partition(row)) in live:
                pairs[row['id']] = live[key]
            elif (
                row.get('sync_live_target') is False
                and row.get('record_lane_owner') is None
                and row.get('clock') == 'device'
                and row.get('capture_time_trust') != 'untrusted'
                and not row.get('imported')
                and (key := _partition(row)) in live
            ):
                candidates = {
                    live_id
                    for live_id in live[key]
                    if live_id != row['id'] and row.get('sync_clock_run') == by_id[live_id].get('sync_clock_run')
                }
                if candidates:
                    pairs[row['id']] = candidates
            continue
        target = state.get('target_id') if isinstance(state, dict) else None
        other = by_id.get(target) if isinstance(target, str) and target else None
        # Only the explicit binding allows the unknown-device partition. A
        # missing device on one side cannot match a known device on the other.
        if (
            other
            and row.get('sync_live_target') is False
            and row.get('id') != target
            and row.get('clock') == 'device'
            and row.get('capture_time_trust') != 'untrusted'
            and not row.get('imported')
            and row.get('sync_clock_run') == other.get('sync_clock_run')
            and (key := _partition(row, allow_unknown_device=True)) is not None
            and key == _partition(other, allow_unknown_device=True)
        ):
            pairs[row['id']] = {target}
    return pairs


def _overlaps(left, right):
    a, b = left.get('started_at'), left.get('finished_at')
    c, d = right.get('started_at'), right.get('finished_at')
    return (
        isinstance(a, datetime)
        and isinstance(b, datetime)
        and isinstance(c, datetime)
        and isinstance(d, datetime)
        and a < d
        and c < b
    )


def _words(lines):
    words, times, breaks, ranges = [], [], set(), []
    previous = None
    for line in lines:
        if previous is not None and line['start'] - previous > sync_repeats.STREAM_GAP:
            breaks.add(len(words))
        tokens = list(sync_repeats.WORD.finditer(line['text']))
        ranges.append((len(words), tokens))
        start = line['start'].timestamp()
        step = (line['end'] - line['start']).total_seconds() / len(tokens) if tokens else 0
        words.extend(word.group().casefold() for word in tokens)
        times.extend(start + (i + 0.5) * step for i in range(len(tokens)))
        previous = line['end']
    anchors = {}
    for i in range(len(words) - ANCHOR + 1):
        if any(j in breaks for j in range(i + 1, i + ANCHOR)):
            continue
        key = tuple(words[i : i + ANCHOR])
        anchors[key] = None if key in anchors else i
    return times, anchors, ranges


def _match(copy, live):
    times, anchors, _ = copy
    clock, reference, _ = live
    matched = set()
    offsets = []
    last_copy = last_live = -ANCHOR
    for key, start in anchors.items():
        pos = reference.get(key)
        if start is None or pos is None:
            continue
        delta = times[start] - clock[pos]
        if abs(delta) > MAX_OFFSET:
            continue
        copy_step, live_step = start - last_copy, pos - last_live
        # Overlapping anchors must map every word one-to-one. An extra repeated word in a BLE gap
        # can otherwise spend one live occurrence twice, even when both anchor starts move forward.
        if live_step <= 0 or (min(copy_step, live_step) < ANCHOR and copy_step != live_step):
            return None
        last_copy, last_live = start, pos
        offsets.append(delta)
        matched.update(range(start, start + ANCHOR))
    if matched and len(matched) * 4 >= len(times) * 3 and max(offsets) - min(offsets) <= MAX_DRIFT:
        return matched
    return None


def matches(lines, recordings):
    """Yield only a single corroborated live recording per receipt in this window."""
    by_id = defaultdict(list)
    for line in lines:
        by_id[line['conversation_id']].append(line)
    pairs = paired_sources([recordings.get(rid, {}) for rid in by_id])
    if not pairs:
        return
    indexed = {}
    for rid, candidates in pairs.items():
        own = _words(by_id[rid])
        found = []
        for live in candidates:
            if not _overlaps(recordings[rid], recordings[live]):
                continue
            if live not in indexed:
                indexed[live] = _words([line for line in by_id[live] if not line.get(sync_repeats.HIDDEN)])
            matched = _match(own, indexed[live])
            if matched:
                found.append((live, matched))
        if len(found) == 1:
            live, matched = found[0]
            yield rid, live, by_id[rid], own[2], matched


def matched_ids(lines, recordings):
    """Receipt sources corroborated against exactly one live recording in these lines."""
    return {rid for rid, *_ in matches(lines, recordings)}


def shown(lines, recordings):
    if not sync_repeats.enabled() or not any(
        receipt(row) or row.get('sync_bridge_pending') is not None or row.get('sync_live_target') is False
        for row in recordings.values()
    ):
        return lines
    edits = {}
    for rid, live, copy, ranges, matched in matches(lines, recordings):
        # The transaction may normally tolerate speech moving. This display decision needs the exact inputs.
        recordings[rid]['_v3_exact_capture_input'] = recordings[live]['_v3_exact_capture_input'] = True
        for line, (start, words) in zip(copy, ranges):
            kept = [start + i not in matched for i in range(len(words))]
            if all(kept):
                continue
            edits[id(line)] = sync_repeats.trim_to_words(line, words, kept)
    return [edits.get(id(line), line) for line in lines]


def assign(owners, lines, recordings, ownership, eligible):
    """A verified part wholly inside a single eligible live card may carry its gap words onto that card."""
    if not sync_repeats.enabled():
        return
    for rid, live, copy, _, _ in matches(lines, recordings):
        held = [owner for owner, line in zip(owners, lines) if line['conversation_id'] == live]
        owner = held[0]
        if (
            not eligible(owner)
            or live not in owner.get('v3_recording_ids', ())
            or any(other is not owner for other in held)
        ):
            continue
        if owner.get('manual_end') or owner.get('_v3_protected') or any(ownership.owner_of(line) for line in copy):
            continue
        if all(owner['started_at'] <= line['start'] <= line['end'] <= owner['finished_at'] for line in copy):
            for i, line in enumerate(lines):
                if line['conversation_id'] == rid:
                    owners[i] = owner
