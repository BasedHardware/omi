"""Relative capture evidence for Home. The original recording and its sync assignment stay independent."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import re
from typing import Any, TYPE_CHECKING

from config.conversations_v3 import absorb_late_speech_enabled
from utils.sync.clock_run import capture_clock_run_from_path

if TYPE_CHECKING:
    from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem

FILE = 'v3_receipt_file'
RUN = 'v3_receipt_run'


def upload_run(
    content_id: str, device: str | None, paths: Sequence[str], context: Mapping[str, Any] | None
) -> str | None:
    """Freeze one relative clock only when every original in this upload explicitly declares the same run."""
    from utils.sync.receipt_clock import ESTIMATED_POLICY

    if (
        not context
        or context.get('capture_clock_policy') != ESTIMATED_POLICY
        or context.get('retained_capture_offsets_by_name')
        or not device
        or not paths
        or not absorb_late_speech_enabled()
    ):
        return None
    runs = {capture_clock_run_from_path(path) for path in paths}
    if len(runs) == 1 and (run := runs.pop()):
        return hashlib.sha256(f'{content_id}:{device}:{run}'.encode()).hexdigest()
    return None


def _provenance(item: WorkItem, binding: ProjectionBinding) -> dict[str, str]:
    """Before splitting replaced the recording id, admission named the exact file with an owner-keyed HMAC."""
    source = item.conversation_id
    if (
        item.capture_time_trust != 'untrusted'
        or not absorb_late_speech_enabled()
        or binding.record_origin
        or binding.target_conversation_id
        or not isinstance(source, str)
        or not re.fullmatch(r'receipt-[0-9a-f]{64}', source)
    ):
        return {}
    proof = {FILE: source.removeprefix('receipt-')}
    if item.receipt_clock_group:
        proof[RUN] = item.receipt_clock_group
    return proof


def stamp(row: dict[str, Any], part: WorkItem, binding: ProjectionBinding, original: WorkItem | None) -> None:
    # Sync assignment (including old readers) still isolates every part. Only Home reads the relative evidence.
    row['capture_time_trust'] = part.capture_time_trust
    row['id'] = part.conversation_id or row['id']
    row['sync_clock_run'] = row['id']
    row['clock'] = 'imported'
    if original is not None:
        row.update(_provenance(original, binding))
