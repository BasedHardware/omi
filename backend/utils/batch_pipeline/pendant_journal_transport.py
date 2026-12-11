"""A single bounded Offer/Put/End handler. HTTP and socket framing convey no authority."""

from __future__ import annotations

import base64
import binascii
from dataclasses import asdict, dataclass
import hmac
import json

from database.pendant_journal_page import Key
from utils.batch_pipeline.pendant_journal_archive import pack, store_pack
from utils.batch_pipeline.pendant_journal_wire import MAX_BODY, MAX_LEAVES, Extent, Source, manifest

MAX_ENVELOPE = (MAX_BODY * 4 // 3) + 32_768


class ProtocolInvalid(ValueError):
    pass


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate journal member')
    return obj


def _keys(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError('unsupported journal fields')


@dataclass(frozen=True)
class Request:
    operation: str
    source: Source
    generation: int
    extents: tuple[Extent, ...]
    packets: tuple[bytes, ...]
    end: int | None


def parse(body: object) -> Request:
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_ENVELOPE:
        raise ValueError('journal envelope size')
    try:
        row = json.loads(body.decode('utf-8'), object_pairs_hook=_unique)
    except (UnicodeDecodeError, RecursionError) as e:
        raise ValueError('invalid journal envelope') from e
    if not isinstance(row, dict) or type(row.get('version')) is not int or row['version'] != 1:
        raise ValueError('unsupported journal version')
    op = row.get('operation')
    if op not in ('offer', 'put', 'end'):
        raise ValueError('unsupported journal operation')
    base = {'version', 'operation', 'device', 'epoch', 'generation'}
    _keys(row, base | ({'end'} if op == 'end' else {'leaves', 'manifest'}))
    src = Source(row['device'], row['epoch'])
    generation = row['generation']
    if type(generation) is not int or not 0 <= generation < 2**53:
        raise ValueError('invalid journal generation')
    if op == 'end':
        if type(row['end']) is not int or not 0 <= row['end'] < 2**53:
            raise ValueError('invalid End')
        return Request(op, src, generation, (), (), row['end'])
    leaves = row['leaves']
    if not isinstance(leaves, list) or not 1 <= len(leaves) <= MAX_LEAVES:
        raise ValueError('invalid journal leaves')
    extents, packets = [], []
    for leaf in leaves:
        _keys(leaf, {'start', 'count', 'sha256'} | ({'body'} if op == 'put' else set()))
        extents.append(Extent(leaf['start'], leaf['count'], leaf['sha256']))
        if op == 'put':
            if not isinstance(leaf['body'], str):
                raise ValueError('invalid journal body')
            try:
                packets.append(base64.b64decode(leaf['body'], validate=True))
            except binascii.Error as e:
                raise ValueError('invalid base64') from e
    if any(e.page != extents[0].page for e in extents):
        raise ValueError('split offer at page')
    proof = manifest(src, tuple(extents))
    if (
        not isinstance(row['manifest'], str)
        or not row['manifest'].isascii()
        or not hmac.compare_digest(proof, row['manifest'])
    ):
        raise ValueError('manifest mismatch')
    return Request(op, src, generation, tuple(extents), tuple(packets), None)


def handle(intake, bucket, uid, body, *, observe=None, opus320=False):
    from database.batch_pipeline_privacy import privacy_owner_key

    try:
        req = parse(body)
    except (ValueError, TypeError, RecursionError) as error:
        raise ProtocolInvalid('invalid journal request') from error
    key = Key(privacy_owner_key(uid), req.source, req.generation, req.extents[0].page if req.extents else 0)
    binding = {'version': 1, 'device': req.source.device, 'epoch': req.source.epoch, 'generation': req.generation}
    if req.operation == 'end':
        return {**binding, 'end': intake.end(key, req.end)}
    if req.operation == 'offer':
        states = intake.offer(key, req.extents)
    else:
        leaves = tuple(zip(req.extents, req.packets, strict=True))
        try:
            body_size = len(pack(req.source, leaves))
            if opus320:
                from utils.other.audio_opus import opus_packet_samples
                from utils.batch_pipeline.pendant_journal_wire import verify

                if any(
                    opus_packet_samples(packet, 16000) != 320
                    for extent, raw in leaves
                    for packet in verify(req.source, extent, raw)
                ):
                    raise ValueError('unexpected packet duration')
        except (TypeError, ValueError) as error:
            raise ProtocolInvalid('invalid original') from error
        if observe:
            observe('received', sum(e.count for e in req.extents))
        states, intent = intake.prepare(key, req.extents, body_size, bucket)
        if observe:
            observe('replayed', sum(e.count for e, state in zip(req.extents, states) if state == 'stored'))
            observe('conflict', sum(e.count for e, state in zip(req.extents, states) if state == 'conflict'))
        if intent is not None:
            original = store_pack(bucket, uid, intent, req.source, leaves)
            states = intake.stored(key, req.extents, original)
        if observe:
            observe('would_store', sum(e.count for e, state in zip(req.extents, states) if state == 'stored'))
    return {
        **binding,
        'manifest': manifest(req.source, req.extents),
        'leaves': [{**asdict(e), 'state': s} for e, s in zip(req.extents, states, strict=True)],
    }
