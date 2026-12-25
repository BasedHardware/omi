"""Extra evidence for an old, unsigned rollover. Only the original authenticated upload can use this path."""

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import re
import struct
from time import time

from config.record_wal_packet_diff import (
    selected_old_original_owner,
    selected_python_record_owner,
    selected_unsigned_owner,
)
from database.batch_engine_pin import EnginePin
from utils import encryption
from utils.batch_pipeline.record_wal_alignment import CLOCK_RATE
from utils.batch_pipeline.record_wal_duplicate import rollover_qualifier
from utils.batch_pipeline.record_wal_sample import pack_address, slice_address
from utils.capture.shared_receipts import MAX_BYTES, ROOT
from utils.other.raw_audio import wal_packets
from utils.sync.capture_end import units_landed
from utils.sync.recording_session_target import START_SKEW_SECONDS, TRAILING_AUDIO_SECONDS


@dataclass(frozen=True)
class Candidate:
    epoch: int
    cutoff: float
    receipt: dict | None
    original_only: bool = False
    moved_pin: EnginePin | None = None

    def matches_moved_owner(self, uid: str, pin: EnginePin) -> bool:
        return (
            self.original_only
            and self.moved_pin == pin
            and pin.admits_go
            and pin.epoch > 0
            and pin.epoch == self.epoch
            and selected_python_record_owner(uid)
        )

    def selected(self, uid: str) -> bool:
        if self.moved_pin is not None:
            return self.matches_moved_owner(uid, self.moved_pin)
        return selected_old_original_owner(uid) if self.original_only else selected_unsigned_owner(uid)

    def permits(self, row, epoch, files):
        # The routing shortcut can report epoch zero. The live snapshot must always
        # have an explicit positive epoch and both snapshots must agree.
        start = row.get('started_at')
        return (
            epoch > 0
            and self.epoch in (0, epoch)
            and units_landed(row)
            and isinstance(start, datetime)
            and start.tzinfo is not None
            and start <= row['finished_at']
            and row['finished_at'].timestamp() < self.cutoff
            and row['record_sealed_at'] < self.cutoff
            and all(
                start.timestamp() - START_SKEW_SECONDS <= f['capture_start']
                and f['capture_start'] + f['sample_count'] / 16000
                <= row['finished_at'].timestamp() + TRAILING_AUDIO_SECONDS
                and f['capture_start'] + f['sample_count'] / 16000 < self.cutoff
                and f['sample_rate'] == 16000
                and f['codec'] == 'opus'
                for f in files
            )
            and (
                self.receipt is None
                or len(files) == 1
                and all(files[0][key] == self.receipt[key] for key in ('sha256', 'name'))
            )
        )


def unambiguous(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate field')
    return result


def candidate(uid, request, pin, record_end):
    if not request or not uid:
        return None
    moved_pin = pin if pin.engine != 'python' else None
    if moved_pin is not None and not (pin.admits_go and pin.epoch > 0 and selected_python_record_owner(uid)):
        return None
    original_only = not selected_unsigned_owner(uid)
    if original_only and (not selected_old_original_owner(uid) or request.scope['path'] != '/v2/sync-local-files'):
        return None
    cutoff = time() - 6 * 3600
    if not record_end or not 0 < record_end < cutoff:
        return None
    # Expansion has already checked the receipt, hash and conversation. Reject
    # extensions, duplicates and coercions, then match the claimed span to the pack.
    receipt = None
    if request.scope['path'].endswith('/capture-receipts/upload'):
        from utils.capture.shared_receipt_http import SparseFile

        try:
            receipt = json.loads(request.headers['X-Omi-Shared-Receipt'], object_pairs_hook=unambiguous)
            if SparseFile.model_validate(receipt, strict=True).model_dump() != receipt:
                return None
        except (KeyError, ValueError, TypeError, RecursionError):
            return None
    valid = (
        not request.headers.getlist('X-Omi-Sync-Capture-Manifest')
        and not request.headers.getlist('X-Omi-Wal-Retry')
        and len(request.headers.getlist('X-Omi-Shared-Receipt')) == int(receipt is not None)
        and request.headers.get('X-App-Platform', '').lower() in ('ios', 'android')
        and all(len(request.headers.getlist(k)) == 1 for k in ('X-App-Platform', 'X-Device-Id-Hash'))
        and all(len(request.query_params.getlist(k)) == 1 for k in ('conversation_id', 'recording_session_id'))
    )
    return Candidate(pin.epoch, cutoff, receipt, original_only=original_only, moved_pin=moved_pin) if valid else None


class RetainedProof:
    """Use the very same anchors and archive generations as the committed-slice comparison."""

    def __init__(self, uid, candidate, descriptors, row):
        self.uid = uid
        self.candidate = candidate
        self.descriptors = descriptors
        self.placements = {}
        self.earliest = (row['started_at'].timestamp() - START_SKEW_SECONDS) * CLOCK_RATE
        self.latest = min(candidate.cutoff, row['finished_at'].timestamp() + TRAILING_AUDIO_SECONDS) * CLOCK_RATE

    @staticmethod
    def disjoint(slices, versions):
        lengths = {pack_address(obj): sum(p.ticks for p in run) // 3 for obj, _, run in versions}
        ends = {}
        for span in sorted(slices, key=lambda s: s['first']):
            key = slice_address(span)
            if ends.get(key, 0) > span['first']:
                return False
            ends[key] = span['first'] + span['count']
            if ends[key] > lengths.get(key, 0):
                return False
        return True

    def qualifier(self, claims, runs, covered, versions, budget):
        qualify = rollover_qualifier(claims, runs, covered, versions, budget)

        def match(name, wal, anchors):
            if not claims or name not in claims or 0 not in anchors or name in self.placements:
                return False
            run, pos = anchors[0]
            first = runs[run][pos].source
            if not first:
                return False
            root, epoch, ordinal = first
            if (
                not isinstance(root, str)
                or not re.fullmatch(ROOT, root)
                or not 0 <= epoch < 2**53
                or not 0 <= ordinal <= 2**53 - len(wal)
            ):
                return False
            receipt = self.candidate.receipt
            if receipt is not None and (root, epoch, ordinal, len(wal)) != (
                receipt['root'],
                receipt['epoch'],
                receipt['first'],
                receipt['count'],
            ):
                return False
            if not qualify(name, wal, anchors):
                return False
            positions = [anchors[i] for i in range(len(wal))]
            if any(
                runs[r][p].start < self.earliest or runs[r][p].start + runs[r][p].ticks >= self.latest
                for r, p in positions
            ):
                return False
            self.placements[name] = positions
            return True

        return match

    def verify(self, versions, budget):
        # Rebuild each WAL digest in packet order from actual immutable raw-live
        # bytes. A digest table alone cannot prove the archive is still readable.
        if self.placements.keys() != self.descriptors.keys():
            return False
        needed = {}
        digests = {}
        for name, positions in self.placements.items():
            digests[name] = hashlib.sha256()
            for run, pos in positions:
                if (run, pos) in needed:
                    return False
                needed[run, pos] = name
        for run in sorted({r for r, _ in needed}):
            obj, _, frames = versions[run]
            if (
                type(obj.size) is not int
                or not 0 < obj.size <= MAX_BYTES
                or type(obj.metageneration) is not int
                or obj.metageneration < 1
            ):
                return False
            budget.begin()
            budget.reserve(obj.size)
            raw = obj.bucket.blob(obj.name).download_as_bytes(
                raw_download=True,
                if_generation_match=obj.generation,
                if_metageneration_match=obj.metageneration,
                timeout=budget.timeout(2),
                retry=None,
            )
            budget.record_received(len(raw))
            if len(raw) != obj.size:
                return False
            if obj.metadata['encrypted'] == 'true':
                raw = encryption.decrypt_audio_file(raw, self.uid)
            if hashlib.sha256(raw).hexdigest() != obj.metadata['sha256']:
                return False
            for pos, (payload, frame) in enumerate(zip(wal_packets(raw), frames, strict=True)):
                budget.timeout(2)
                if len(payload) != frame.size or hashlib.sha256(payload).hexdigest() != frame.digest:
                    return False
                if name := needed.pop((run, pos), None):
                    digests[name].update(struct.pack('<I', len(payload)))
                    digests[name].update(payload)
            del raw
        return not needed and all(h.hexdigest() == self.descriptors[name]['sha256'] for name, h in digests.items())
