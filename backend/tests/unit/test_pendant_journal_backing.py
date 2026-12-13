from dataclasses import replace
import hashlib

import pytest

from utils.batch_pipeline.pendant_journal_archive import Intent, erase_versions, read_pack, store_pack
from utils.batch_pipeline.pendant_journal_backing import Backing, Cut, partition, verify_backing
from utils.batch_pipeline.pendant_journal_wire import Source, encode
from utils.other.local_storage import LocalStorageClient

S = Source('ab' * 32, 'cd' * 16)
UID = 'synthetic-backing-owner'
OWNER = hashlib.sha256(UID.encode()).hexdigest()
A, B = '11' * 32, '22' * 32
LEAF, RAW = encode(S, 20, (b'\xf8\xff\xfe', b'\x08\x00', b'\xf8\x00'))


@pytest.mark.parametrize(
    'cuts',
    [
        (),
        (Cut(A, 20, 21),),
        (Cut(A, 20, 22), Cut(B, 21, 23)),
        (Cut(A, 20, 21), Cut(B, 22, 23)),
    ],
)
def test_partial_or_ambiguous_cut_cannot_partition(cuts):
    with pytest.raises(ValueError):
        partition(S, LEAF, RAW, cuts)


def test_erasing_a_sibling_after_exact_reconstruction(tmp_path):
    bucket = LocalStorageClient(tmp_path).bucket('demo')
    cuts = (Cut(A, 20, 21), Cut(B, 21, 23))
    parts = partition(S, LEAF, RAW, cuts)
    backing = tuple(
        Backing(c, e, store_pack(bucket, UID, Intent(OWNER, c.domain), S, ((e, raw),))) for c, e, raw in parts
    )
    verify_backing(bucket, UID, S, LEAF, backing)
    with pytest.raises(ValueError):
        verify_backing(bucket, UID, S, LEAF, backing[:1])
    with pytest.raises(ValueError):
        verify_backing(bucket, UID, S, replace(LEAF, sha256='aa' * 32), backing)
    with pytest.raises(ValueError):
        verify_backing(bucket, UID, S, LEAF, (backing[0], replace(backing[1], original=backing[0].original)))
    assert erase_versions(bucket, backing[0].original.intent)
    assert read_pack(bucket, UID, backing[1].original, S, (parts[1][1],)) == (parts[1][2],)


def test_shared_original_pack_cannot_act_as_isolated_slice(tmp_path):
    bucket = LocalStorageClient(tmp_path).bucket('demo')
    parts = partition(S, LEAF, RAW, (Cut(A, 20, 21), Cut(B, 21, 23)))
    whole = store_pack(bucket, UID, Intent(OWNER, A), S, ((LEAF, RAW),))
    with pytest.raises(ValueError):
        verify_backing(bucket, UID, S, LEAF, tuple(Backing(c, e, whole) for c, e, _ in parts))


@pytest.mark.parametrize(
    'host,project',
    [('localhost.example.org:8080', 'demo-ok'), ('127.0.0.1:8090', 'real-project'), ('127.0.0.1:99999', 'demo-ok')],
)
def test_local_qualification_rejects_external_destinations_before_clients(monkeypatch, host, project):
    from scripts.qualify_pendant_journal import run

    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', host)
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', project)
    with pytest.raises(ValueError):
        run()
