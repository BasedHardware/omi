"""Verify one allowlisted regional pack. Only a proven missing manifest may be created."""

import hashlib
import json
import math
import re

from utils import encryption
from utils.other.audio_frame_table import FRAME_SCHEMA, MAX_MANIFEST_BYTES, validate_frames
from utils.other.audio_opus import opus_packet_samples
from utils.other.audio_outbox import AudioReceipt
from utils.other.raw_audio import MAX_PACK_BYTES, WAL_FORMAT, decode_capture, provenance, wal_packets

SCHEMA = 'audio_custody_v1'
FORMAT = 'audio-custody-manifest-v1'
IO = dict(timeout=10, retry=None)


class Refusal(Exception):
    """Only fixed, code-defined count keys leave this module."""


def require(condition, reason='invalid_pack'):
    if not condition:
        raise Refusal(reason)


def identity(item):
    path = item['path']
    prefix, uid, cid, hour, channel, session, first, filename = path.split('/')
    require(
        prefix == 'raw-live'
        and uid == item['uid']
        and cid == item['conversation_id']
        and hour.isdecimal()
        and channel.isdecimal()
        and first.isdecimal()
        and session not in ('', '.', '..')
        and re.fullmatch(r'[a-f0-9]{64}\.bin(?:\.enc)?', filename),
        'wrong_path',
    )
    return int(hour), int(channel), session, int(first), filename[:64]


def manifest_name(path):
    return 'audio-outbox/' + path.removeprefix('raw-live/')


def empty(buckets, *paths):
    # A legacy manifest may use a different digest. Check the whole pack directory,
    # including noncurrent versions, both protection suffixes and both destinations.
    for bucket in buckets:
        for name in paths:
            prefix = name.rsplit('/', 1)[0] + '/'
            if any(bucket.list_blobs(prefix=prefix, versions=True, max_results=1, **IO)):
                return False
    return True


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(blob, uid, generation, limit):
    require(blob and blob.generation and str(blob.generation) == generation, 'generation_changed')
    require(blob.size and blob.size <= limit, 'invalid_size')
    encrypted = blob.name.endswith('.enc')
    require(blob.metadata['encrypted'] == str(encrypted).lower())
    data = blob.download_as_bytes(if_generation_match=int(generation), **IO)
    require(len(data) == blob.size)
    if encrypted:
        data = encryption.decrypt_audio_file(data, uid)
    require(data and digest(data) == blob.metadata['sha256'], 'bad_hash')
    return data


def reconstruct(raw, metadata, first):
    """Never infer packet splits from total length or a Pusher window's aggregate sequence_count."""
    require(
        metadata.get('clock_source') == 'server_projected'
        and metadata.get('gap_domain') == 'server_projected_sample_clock'
        and metadata.get('gap_count') == '0'
        and metadata.get('channels') == '1'
        and not any(key.startswith('receipt_') for key in metadata),
        'unproven_frames',
    )
    start, end = float(metadata['capture_start']), float(metadata['capture_end'])
    rate, count = int(metadata['sample_rate']), int(metadata['sequence_count'])
    # A zero gap count tolerates jitter. Endpoints alone cannot prove interior
    # frame starts. For two packets the final start is pinned by end and length.
    require(0 < count <= 2 and rate in {8000, 12000, 16000, 24000, 48000}, 'unproven_frames')
    if metadata['format'] == WAL_FORMAT and metadata['codec'] == 'opus':
        require(metadata.get('capture_sha256') == digest(raw), 'bad_hash')
        packets = list(wal_packets(raw))
        require(len(packets) == count, 'unproven_frames')
        lengths = [opus_packet_samples(packet, rate) for packet in packets]
        header = 4
    else:
        require(
            count == 1
            and (metadata['format'], metadata['codec'])
            in {('pcm16le', 'pcm16'), ('flac', 'flac'), ('pcm8-u8', 'pcm8')},
            'unproven_frames',
        )
        packet = decode_capture(raw, metadata, rate) if metadata['codec'] == 'flac' else raw
        require(metadata.get('capture_sha256') == digest(packet), 'unproven_frames')
        width = 1 if metadata['codec'] == 'pcm8' else 2
        require(len(packet) % width == 0, 'unproven_frames')
        packets, lengths, header = [packet], [len(packet) // width], 0
    require(abs((end - start) * rate - sum(lengths)) < 0.5, 'unproven_frames')
    frames = []
    offset = 0
    for index, (packet, samples) in enumerate(zip(packets, lengths)):
        size = len(packet) + header
        frames.append(
            dict(
                sequence=first + index,
                start=start if index == 0 else end - samples / rate,
                byte_offset=offset,
                bytes=size,
                samples=samples,
                gap_before=False,
                sha256=digest(packet),
            )
        )
        offset += size
    validate_frames(frames, rate)
    return frames


def prepare(bucket, item):
    uid, cid, path = item['uid'], item['conversation_id'], item['path']
    hour, channel, session, first, sha = identity(item)
    name = manifest_name(path)
    blob = bucket.get_blob(path, **IO)
    raw = read(blob, uid, item['media_generation'], MAX_PACK_BYTES + 1024)
    meta = blob.metadata
    require(meta['sha256'] == sha, 'bad_hash')
    require(meta['conversation_id'] == cid and meta['custody_schema'] == SCHEMA)
    require(int(meta['channel_index']) == channel and meta['capture_session_id'] == session)
    require(meta.get('frame_schema') in (None, FRAME_SCHEMA) and meta.get('custody_manifest_path', name) == name)
    media = dict(bucket=bucket.name, path=path, generation=str(blob.generation), sha256=sha)
    manifest = bucket.get_blob(name, **IO)
    if item['action'] == 'publish':
        payload = read(manifest, uid, item['manifest_generation'], MAX_MANIFEST_BYTES)
        require(manifest.metadata['format'] == FORMAT and manifest.metadata['conversation_id'] == cid)
        body = json.loads(payload)
        require(body['schema'] == SCHEMA and body['media'] == media, 'wrong_binding')
        capture, frames = body['capture'], body['frames']
        for key in (
            'conversation_id',
            'codec',
            'format',
            'capture_session_id',
            'frame_schema',
            'pcm_sha256',
            'sample_rate',
            'channel_index',
            'gap_count',
            'sequence_count',
            'channels',
        ):
            require(str(capture.get(key)) == str(meta.get(key)), 'wrong_binding')
        require(float(capture['capture_start']) == float(meta['capture_start']), 'wrong_binding')
        require(body['capture_end_checkpoint'] == frames[-1])
    else:
        require(manifest is None, 'manifest_exists')
        frames = reconstruct(raw, meta, first)
        capture = {k: v for k, v in meta.items() if k not in {'encrypted', 'sha256', 'schema_version'}}
        for key in ('sample_rate', 'gap_count', 'channels', 'channel_index', 'sequence_count'):
            capture[key] = int(meta[key])
        for key in ('capture_start', 'capture_end'):
            capture[key] = float(meta[key])
        body = dict(schema=SCHEMA, media=media, capture=capture, frames=frames, capture_end_checkpoint=frames[-1])
        payload = json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    start, rate = float(capture['capture_start']), int(capture['sample_rate'])
    require(math.isfinite(start) and int(start // 3600) == hour and frames[0]['sequence'] == first)
    samples = validate_frames(frames, rate, allow_empty=meta.get('frame_schema') != FRAME_SCHEMA)
    require(samples > 0)
    return (
        media,
        payload,
        dict(
            manifest_path=name,
            manifest_sha256=digest(payload),
            conversation_id=cid,
            pcm_sha256=capture.get('pcm_sha256'),
            start=start,
            samples=samples,
            sample_rate=rate,
        ),
    )


def create_manifest(bucket, item, payload, fields):
    uid = item['uid']
    blob = bucket.blob(fields['manifest_path'])
    encrypted = blob.name.endswith('.enc')
    stored = encryption.encrypt_audio_chunk(payload, uid) if encrypted else payload
    require(len(stored) <= MAX_MANIFEST_BYTES, 'invalid_size')
    blob.metadata = provenance(
        payload,
        dict(
            format=FORMAT,
            custody_schema=SCHEMA,
            conversation_id=item['conversation_id'],
            encrypted=str(encrypted).lower(),
        ),
    )
    blob.upload_from_string(stored, content_type='application/octet-stream', if_generation_match=0, **IO)
    require(blob.generation, 'generation_changed')
    return str(blob.generation)


def receipt(bucket, item, plan, generation):
    media, payload, fields = plan
    blob = bucket.get_blob(media['path'], **IO)
    require(
        blob and str(blob.generation) == media['generation'] and blob.metadata['sha256'] == media['sha256'],
        'generation_changed',
    )
    manifest = bucket.get_blob(fields['manifest_path'], **IO)
    require(read(manifest, item['uid'], generation, MAX_MANIFEST_BYTES) == payload, 'bad_hash')
    return AudioReceipt(**media, **fields, manifest_generation=generation).to_dict()
