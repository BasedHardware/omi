"""Only offline inventory records, no storage or credentials."""

from io import StringIO

import pytest

from scripts.audit_listen_merge_drain import private_checks, regional_checks, summarize


def test_regional_audit_includes_unmarked_legacy_reservations():
    base = dict(bucket='regional', conversation_id='cid', path='raw-live/u/cid/pack/a.bin')
    published = dict(
        base, published_for='cid', receipt=dict(base, generation='1', manifest_path='manifest', manifest_generation='2')
    )
    rows = [
        dict(base, bucket='private'),
        base,
        dict(base, pending_for='cid'),
        published,
        dict(published, published_for='other'),
    ]
    gaps = StringIO()
    assert summarize(regional_checks(rows, 'private', 'regional'), 'regional', gaps) == {'examined': 4, 'matched': 1}
    assert gaps.getvalue().splitlines() == ['regional 2', 'regional 3', 'regional 5']
    with pytest.raises(ValueError, match='unknown route bucket'):
        list(regional_checks([dict(base, bucket='unknown')], 'private', 'regional'))


def test_private_audit_requires_unique_manifest_and_exact_framed_name():
    def raw(name, **metadata):
        return dict(bucket='private', name='raw-live/u/cid/' + name, metadata=metadata)

    def manifest(name):
        return dict(
            bucket='private', name='audio-outbox/u/cid/' + name, metadata={'format': 'audio-custody-manifest-v1'}
        )

    rows = [
        raw('a/media'),
        manifest('a/different-digest'),
        raw('b/media'),
        manifest('c/manifest'),
        raw('d/media', custody_manifest_path='audio-outbox/u/cid/d/media'),
        manifest('d/other'),
        raw('e/media'),
        manifest('e/first'),
        manifest('e/second'),
        raw('f/media.enc', custody_manifest_path='audio-outbox/u/cid/f/media.enc'),
        manifest('f/media.enc'),
        raw('g/media', frame_schema='audio_frames_v1'),
        manifest('g/other'),
    ]
    gaps = StringIO()
    assert summarize(private_checks(rows, 'private'), 'private', gaps) == {'examined': 6, 'matched': 2}
    assert gaps.getvalue().splitlines() == ['private 3', 'private 5', 'private 7', 'private 12']
    with pytest.raises(ValueError, match='sorted'):
        list(private_checks(reversed(rows), 'private'))
