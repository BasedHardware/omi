from datetime import datetime, timedelta, timezone
import struct

import pytest

from utils.batch_pipeline import recording_parts as parts


def cut(sounds):
    packets = [struct.pack('<I', 1) + bytes([s]) for s in sounds]
    frames = (
        {'codec': 'pcm16', 'frame_size': 160},
        b''.join(packets),
        list(range(0, len(sounds) * 5 + 1, 5)),
        list(range(1, len(sounds) + 2)),
        [bytes([s]) for s in sounds],
    )
    cuts = [dict(id=str(i), first=i, limit=i + 1) for i in range(len(sounds))]
    return parts.split('owner', 'job', frames, cuts, lambda pcm: bool(any(pcm)))


@pytest.mark.parametrize(
    'sounds,expected',
    [([0], ['silent']), ([1, 0], ['original_stored', 'silent']), ([1, 2, 3], ['original_stored'] * 3)],
)
def test_private_parts(sounds, expected):
    manifest, payloads = cut(sounds)
    objects = {}
    events = []

    def write(part, raw):
        assert events == ['pending']
        objects[part['id']] = raw
        return objects[part['id']]

    parts.persist(manifest, payloads, lambda: events.append('pending'), write, lambda: events.append('stored'))
    assert events == ['pending', 'stored']
    receipt = parts.disposition('job', manifest)
    assert receipt['parts'] == expected and receipt['status'] != 'completed'
    assert set(objects) == {str(i) for i, sound in enumerate(sounds) if sound}
    if 0 in sounds:
        assert receipt['reason_code'] == 'silent'
    if len(sounds) == 3:
        del objects['1']
        assert set(objects) == {'0', '2'}


@pytest.mark.parametrize('change', ['drop', 'reorder', 'alter', 'error', 'crash', 'delete'])
def test_no_receipt_for_failed_copy(change):
    frames = ({'codec': 'pcm16', 'frame_size': 1}, b'abcdef', [0, 2, 4, 6], [1, 2, 3, 4], [b'a', b'b', b'c'])
    manifest, payloads = parts.split('owner', 'job', frames, [dict(id='a', first=0, limit=3)], bool)
    records = []

    def write(part, raw):
        assert records == [part['path']]
        if change in ('error', 'crash'):
            raise OSError()
        return dict(drop=raw[:-2], reorder=raw[2:] + raw[:2], alter=b'xx' + raw[2:], delete=raw)[change]

    def commit():
        if change == 'delete':
            raise ValueError()
        records.append('receipt')

    with pytest.raises((ValueError, OSError)):
        parts.persist(manifest, payloads, lambda: records.append(manifest[0]['path']), write, commit)
    assert records == [manifest[0]['path']]


def test_expiry_rechecks_and_holds_uncovered():
    manifest, _ = cut([1, 2, 3])
    now = datetime.now(timezone.utc)
    erased = []
    proof = parts.review(manifest, {}, now, lambda p: p['id'] != '2', erased.append)
    assert not erased
    assert parts.review(manifest, proof, now + timedelta(days=6), lambda p: p['id'] != '2', erased.append) == proof
    checks = iter([True, False, True, True, False])
    parts.review(manifest, proof, now + timedelta(days=7), lambda p: next(checks), erased.append)
    assert erased == [manifest[1]]


def test_missing_end_refuses():
    with pytest.raises(KeyError):
        parts.recording_window('deleted', dict(started_at=datetime.now(timezone.utc)))


def test_only_long_uncovered_speech(monkeypatch):
    manifest = [dict(id='a', path='p', start=100, end=140)]
    payloads = {'a': (b'', bytes(40 * 32000), [dict(start=0, end=10), dict(start=12, end=37)])}
    monkeypatch.setattr(parts, 'transcription_gaps', lambda *args: [(100, 120), (122, 140)])
    assert parts.speech_cuts(None, 'u', manifest, payloads, 'omi', 'phone') == [(122, bytes(15 * 32000))]
