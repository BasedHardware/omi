import hashlib
import struct

import pytest

from utils.batch_pipeline.pendant_journal_wire import Extent, Source, encode, manifest, placement, verify

SOURCE = Source('ab' * 32, 'cd' * 16)
PACKETS = (b'\xf8\xff\xfe', b'\x08\x00')


def test_canonical_wire_preserves_exact_packets():
    leaf, data = encode(SOURCE, 0, PACKETS)
    expected = (
        b'omi.pendant.opus16k.mono.leaf\x00\x01'
        + bytes.fromhex('ab' * 32 + 'cd' * 16)
        + bytes.fromhex('00000000000000000201400003f8fffe014000020800')
    )
    assert data == expected
    assert leaf.sha256 == hashlib.sha256(expected).hexdigest()
    assert verify(SOURCE, leaf, data) == PACKETS


def test_membership_never_bridges_holes_or_matches_packet_content_alone():
    a, b, c = (encode(SOURCE, n, PACKETS)[0] for n in (0, 2, 4))
    assert len({a.sha256, b.sha256, c.sha256}) == 3
    assert placement(a, (c, a)) == 'identical'
    assert placement(b, (a, c)) == 'missing'
    assert placement(Extent(1, 2, a.sha256), (a, c)) == 'conflict'
    assert placement(Extent(0, 2, c.sha256), (a, c)) == 'conflict'
    assert placement(a, (a, a)) == 'conflict'
    assert manifest(SOURCE, (a, c)) != manifest(SOURCE, (a, b, c))


@pytest.mark.parametrize('start,count', [(2999, 2), (0, 0), (-1, 1), (True, 2), (0, 51), (2**53 - 1, 1)])
def test_invalid_boundaries(start, count):
    with pytest.raises(ValueError):
        Extent(start, count, '00' * 32)


def test_rejects_truncated_extra_forged_geometry_and_wrong_owner_epoch():
    leaf, data = encode(SOURCE, 16, PACKETS)
    for bad in (data[:-1], data + b'x', data.replace(struct.pack('>HH', 320, 3), struct.pack('>HH', 160, 3))):
        with pytest.raises(ValueError):
            verify(SOURCE, Extent(leaf.start, leaf.count, hashlib.sha256(bad).hexdigest()), bad)
    with pytest.raises(ValueError):
        verify(Source('ab' * 32, 'cd' * 15 + '00'), leaf, data)
    with pytest.raises(ValueError):
        encode(SOURCE, 0, (b'\xfc\x00',))
    with pytest.raises(ValueError):
        manifest(SOURCE, (leaf, leaf))
