"""Verify independent backing after a server-owned source cut.

Neither a caller-supplied card id nor a transcript timestamp is a source cut.
The lifecycle owner must supply the authoritative cut revision, prepare every
object intent, and validate both again in the release transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from utils.batch_pipeline.pendant_journal_archive import Original, read_pack
from utils.batch_pipeline.pendant_journal_wire import Extent, Source, encode, verify


@dataclass(frozen=True)
class Cut:
    domain: str
    first: int
    end: int

    def __post_init__(self):
        if not isinstance(self.domain, str) or not re.fullmatch('[a-f0-9]{64}', self.domain):
            raise ValueError('invalid deletion domain')
        if type(self.first) is not int or type(self.end) is not int or not 0 <= self.first < self.end <= 2**53 - 1:
            raise ValueError('invalid cut')


def partition(source: Source, leaf: Extent, raw: bytes, cuts: tuple[Cut, ...]):
    packets = verify(source, leaf, raw)
    position = leaf.start
    pieces = []
    for cut in cuts:
        if cut.first != position or cut.end > leaf.end:
            raise ValueError('ambiguous or incomplete deletion-domain partition')
        first, end = cut.first - leaf.start, cut.end - leaf.start
        pieces.append((cut, *encode(source, cut.first, packets[first:end])))
        position = cut.end
    if position != leaf.end:
        raise ValueError('missing original tail')
    return tuple(pieces)


@dataclass(frozen=True)
class Backing:
    cut: Cut
    extent: Extent
    original: Original


def verify_backing(bucket, uid: str, source: Source, expected: Extent, proposed: tuple[Backing, ...]):
    """Read and reconstruct the original packet sequence before any release CAS.

    A v1 single-slice object contains *only* packets for one deletion domain.
    Authenticated reads validate the committed pack manifest and complete byte
    consumption, so a shared parent cannot masquerade as a materialized slice.
    """
    from database.batch_pipeline_privacy import privacy_owner_key

    owner_key = privacy_owner_key(uid)
    if not 1 <= len(proposed) <= expected.count:
        raise ValueError('invalid backing cardinality')
    pos = expected.start
    packets = []
    used = set()
    for item in proposed:
        cut, part, original = item.cut, item.extent, item.original
        locator = (original.bucket, original.intent.path)
        if original.intent.owner_key != owner_key or locator in used:
            raise ValueError('foreign or shared backing')
        if not (pos == cut.first == part.start and cut.end == part.end <= expected.end):
            raise ValueError('non-contiguous backing')
        used.add(locator)
        (raw,) = read_pack(bucket, uid, original, source, (part,))
        packets.extend(verify(source, part, raw))
        pos = part.end
    if pos != expected.end or encode(source, expected.start, tuple(packets))[0] != expected:
        raise ValueError('backing does not reconstruct the leaf')
