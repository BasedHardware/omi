"""Bounded diagnostics for the existing loss log. Never a recovery receipt."""

import json
from hashlib import sha256
from itertools import chain, islice
from uuid import UUID

from routers.listen.contracts import persisted_started_seconds

MAX_INSPECT = 64
MAX_WINDOWS = 8


def _recording(host, row):
    state = host.state
    cid = state.current_conversation_id
    if (
        host.private_cloud_sync_enabled is not True
        or host.request.owner_persistence_blocked.is_set()
        or host.request.owner_access_refused.is_set()
        or not row
        or row.get('deleted')
        or row.get('discarded')
        or row.get('id') != cid
        or type(cid) is not str
        or len(cid) != 36
        or cid == host.client_conversation_id
    ):
        return None
    # Only fresh server-generated IDs. The existing recording correlation
    # convention is unkeyed and unsuitable for guessable client identifiers.
    key = UUID(cid)
    if key.version != 4 or str(key) != cid:
        return None
    origin = state.conversation_capture_origins.get(cid)
    ranges = state.conversation_sample_ranges
    clock = state.capture_timeline
    if not origin or not origin.pinnable or not ranges or not clock.anchors:
        return None
    # Receiver coalesces contiguous accepted samples per owner. Require the
    # fresh generation's first frame and restrict placement to its last
    # continuous clock interval (never project across an anchor hiatus).
    first, stop, owner = ranges[-1]
    if owner != cid or stop != clock.next_sample or clock.wall_strict(first) != origin.wall:
        return None
    window = clock.project_window(max(first, clock.anchors[-1][0]), stop)
    base = persisted_started_seconds(row.get('started_at'))
    if not window or not base or base <= 0:
        return None
    if state.capture_timeline_v2 and (
        (row.get('audio_timeline') or {}).get('version') != 2 or abs(base - origin.wall) > 0.000001
    ):
        return None
    return cid, base, window, first, stop


def _interval(raw, recording, v2):
    cid, base, (lower, upper), first, stop = recording
    if (
        raw.get('audio_alignment') is not None
        or raw.get('_capture_unplaced')
        or raw.get('_capture_window_unavailable')
        or raw.get('_provider_send_owner', cid) != cid
        or raw.get('_checkpoint_owner', cid) != cid
        or raw.get('_conversation_id', cid) != cid
    ):
        return None
    if v2:
        run = raw.get('audio_capture_run')
        if raw.get('_conversation_id') != cid or type(run) is not int or not first <= run < stop:
            return None
        start, end = raw.get('start'), raw.get('end')
    else:
        # Legacy provider timestamps restart on failover. Only the receiver's
        # projected sample window can independently establish ownership.
        start, end = raw.get('_capture_abs_start'), raw.get('_capture_abs_end')
    if type(start) not in (float, int) or type(end) not in (float, int) or not lower <= start < end <= upper:
        return None
    left, right = start - base, end - base
    if 0 <= left < right <= 86400 and base + left == start and base + right == end:
        return [left, right]
    return None


def loss_details(processor, row, count: int, *, current_consent: bool | None = None) -> str:
    """One interval per segment, with separate counts for unknown and omitted inputs."""
    # Listen only knows consent at connect. It can be revoked before clear(),
    # so require independent confirmation at teardown before inspecting any gaps.
    unknown_details = f' {{"unknown":{count},"omitted":0}}'
    if current_consent is not True:
        return unknown_details
    try:
        recording = _recording(processor.host, row)
        if recording:
            windows: list[list[float]] = []
            unknown = 0
            pending = chain(processor.unsaved_segments, processor.segment_buffer, processor._v2_legacy_fallback)
            for raw in islice(pending, MAX_INSPECT):
                interval = _interval(raw, recording, processor.host.state.capture_timeline_v2)
                if interval is None:
                    unknown += 1
                else:
                    windows.append(interval)
                if len(windows) == MAX_WINDOWS:
                    break
            result: dict[str, int | str | list[list[float]]] = {
                'unknown': unknown,
                'omitted': count - unknown - len(windows),
            }
            if windows:
                result.update(recording_correlation_id=sha256(recording[0].encode()).hexdigest()[:16], gaps_s=windows)
            return ' ' + json.dumps(result, separators=(',', ':'), allow_nan=False)
    except Exception:
        # Cleanup and the original loss counter must survive observer faults.
        pass
    return unknown_details
