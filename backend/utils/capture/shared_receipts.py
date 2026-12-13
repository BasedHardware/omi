"""Recover exact mobile WAL bytes from immutable single-channel Listen packs."""

import hashlib
import re
import struct
import time

from prometheus_client import Counter
from pydantic import BaseModel, Field

from config.audio_custody import framed_pack
from database import users
from database._client import get_firestore_client
from database.batch_pipeline_privacy import assert_batch_write_allowed
from utils import omi_flags
from utils.other import storage
from utils.other.audio_frame_table import committed_frames, io_timeout
from utils.other.raw_audio import WAL_FORMAT, decode_capture, wal_packets

MAX_BYTES = 8 * 1024 * 1024
MAX_FRAMES = 16384
ID = r'^[a-zA-Z0-9_-]{1,128}$'
ROOT = r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'


PROBES = Counter('omi_shared_capture_receipt_files', 'WALs with and without matching custody', ['result'])
BORROWED = Counter('omi_shared_capture_borrowed_bytes', 'Verified original payload bytes recovered at sync admission')


class ReceiptQuery(BaseModel):
    conversation: str = Field(pattern=ID)
    hour: int = Field(ge=0, le=100_000_000)
    root: str = Field(pattern=ROOT)
    epoch: int = Field(ge=0, le=2**53 - 1)
    first: int = Field(ge=0, le=2**53 - 1)
    count: int = Field(ge=1, le=MAX_FRAMES)


def pack_index(frames):
    """List metadata locates potential contiguous spans. The manifest binds each actual frame."""
    if not frames:
        return {}
    source = frames[0].get('source') or {}
    root, epoch, first = (source.get(k) for k in ('capture_root', 'clock_epoch', 'source_frame'))
    if not isinstance(root, str) or not re.fullmatch(ROOT, root) or type(epoch) is not int or type(first) is not int:
        return {}
    for i, frame in enumerate(frames):
        row = frame.get('source') or {}
        if (row.get('capture_root'), row.get('clock_epoch'), row.get('source_frame')) != (root, epoch, first + i):
            return {}
    return dict(receipt_root=root, receipt_epoch=epoch, receipt_first=first, receipt_count=len(frames))


def check_read(uid, conversation):
    if not (framed_pack(uid) or omi_flags.admits_shared_capture_receipts(uid)):
        return False
    if not users.get_user_private_cloud_sync_enabled(uid):
        return False
    assert_batch_write_allowed(
        get_firestore_client(), None, uid, conversation_ids=(conversation,), allow_token_mint=False
    )
    return True


def candidates(bucket, uid, q, deadline):
    prefix = f'raw-live/{uid}/{q.conversation}/{q.hour}/0/'
    for blob in bucket.list_blobs(
        prefix=prefix, max_results=512, page_size=512, timeout=io_timeout(deadline), retry=None
    ):
        m = blob.metadata or {}
        if m.get('receipt_root') != q.root or m.get('receipt_epoch') != str(q.epoch):
            continue
        start = int(m['receipt_first'])
        end = start + int(m['receipt_count'])
        if start < q.first + q.count and end > q.first and m.get('custody_manifest_path'):
            yield blob, start, end


def probe(uid, q):
    if not check_read(uid, q.conversation):
        return []
    bucket = storage.get_private_cloud_sync_bucket()
    deadline = time.monotonic() + 3
    ranges = []
    for index, (blob, start, end) in enumerate(candidates(bucket, uid, q, deadline)):
        if index >= 16:
            break
        # A media listing alone may race the subsequent manifest commit.
        table, _ = committed_frames(bucket, blob, uid, deadline=deadline)
        if pack_index(table) == dict(
            receipt_root=q.root, receipt_epoch=q.epoch, receipt_first=start, receipt_count=end - start
        ):
            ranges.append([max(start, q.first), min(end, q.first + q.count)])
    PROBES.labels('hit' if ranges else 'miss').inc()
    return ranges


def recover(uid, q, sparse, digest):
    """A zero length borrows one source frame. Refuse before admission unless every byte matches."""
    frames = []
    offset = 0
    while offset + 4 <= len(sparse) and len(frames) < q.count:
        size = struct.unpack_from('<I', sparse, offset)[0]
        offset += 4
        if size > 65536 or offset + size > len(sparse):
            raise ValueError('invalid wire frame')
        frames.append(sparse[offset : offset + size])
        offset += size
    if offset != len(sparse) or len(frames) != q.count or all(frames):
        raise ValueError('invalid sparse WAL')
    missing = {q.first + i for i, payload in enumerate(frames) if not payload}
    bucket = storage.get_private_cloud_sync_bucket()
    deadline = time.monotonic() + 8
    size = len(sparse)
    for index, (blob, start, end) in enumerate(candidates(bucket, uid, q, deadline)):
        if index >= 16:
            break
        wanted = sorted(i for i in missing if start <= i < end)
        if not wanted:
            continue
        m = blob.metadata
        table, rate = committed_frames(bucket, blob, uid, deadline=deadline)
        if not blob.size or blob.size > MAX_BYTES or len(table) != end - start:
            raise ValueError('invalid pack')
        raw = blob.download_as_bytes(if_generation_match=int(blob.generation), timeout=io_timeout(deadline), retry=None)
        if m.get('encrypted') == 'true':
            raw = storage.encryption.decrypt_audio_file(raw, uid)
        if hashlib.sha256(raw).hexdigest() != m['sha256']:
            raise ValueError('media checksum mismatch')
        if m['format'] != WAL_FORMAT:
            if m['format'] not in ('pcm16le', 'flac'):
                raise ValueError('unsupported original')
            raw = decode_capture(raw, m, output_rate=rate)
        for ordinal in wanted:
            row = table[ordinal - start]
            source = row['source'] or {}
            if (source.get('capture_root'), source.get('clock_epoch'), source.get('source_frame')) != (
                q.root,
                q.epoch,
                ordinal,
            ):
                raise ValueError('source mismatch')
            at, length = row['byte_offset'], row['bytes']
            packet = raw[at : at + length]
            if m['format'] == WAL_FORMAT:
                (packet,) = wal_packets(packet)
            if not packet or len(packet) > 65536 or hashlib.sha256(packet).hexdigest() != row['sha256']:
                raise ValueError('original frame mismatch')
            size += len(packet)
            if size > MAX_BYTES:
                raise ValueError('recovered file exceeds bound')
            frames[ordinal - q.first] = packet
            missing.remove(ordinal)
        if not missing:
            break
    original = b''.join(struct.pack('<I', len(packet)) + packet for packet in frames)
    if missing or hashlib.sha256(original).hexdigest() != digest:
        raise ValueError('incomplete or stale receipt')
    return original
