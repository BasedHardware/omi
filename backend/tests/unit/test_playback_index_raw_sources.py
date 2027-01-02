"""Real raw packs behind a playback index check: covered packs, and lists saved before encoding."""

import hashlib
import io
import json
import wave

import pytest

from database import record_projection_rebuild as jobs
from database.audio_timeline import span_blob_metadata
from models.playback_spans import pack_audio_file
from tests.unit.test_audio_durable_outbox import Blob, remote  # noqa: F401
from tests.unit.test_raw_live_gapped_packs import CID, RATE, UID, build_pack, native_opus, tone, wire  # noqa: F401
from utils import audio_index
from utils.other import raw_audio_read, storage
from utils.other import relay_archive_recovery as recovery
from utils.other.audio_outbox import commit_pcm
from utils.sync import legacy_segment_core


@pytest.fixture(autouse=True)
def archive(remote, monkeypatch):
    wire(remote, monkeypatch)
    monkeypatch.setattr(audio_index.audio_archive, 'admitted', lambda *args: True)
    monkeypatch.setattr(jobs, 'apply_index', lambda *args: pytest.fail('shadow must not publish'))
    recovery._proofs.clear()
    raw_audio_read._indexes.clear()


def encode(remote, start, samples, *, generation=17):
    """One measured encoded chunk, as the projection uploads it."""
    blob = remote.blob(f'chunks/{UID}/{CID}/{start:.3f}.opus')
    blob.data, blob.generation = b'x' * 300, generation
    span = {'start': start, 'samples': samples, 'sample_rate': RATE}
    blob.metadata = blob.stored_metadata = span_blob_metadata(span)
    return blob


def saved():
    """The list a live writer saves from what is stored now."""
    files = audio_index.conversations_db.create_audio_files_from_chunks(UID, CID)
    assert files and all(file.source_fingerprint for file in files)
    return [pack_audio_file(file.model_dump()) for file in files]


def check(stored, reason):
    def metric(outcome):
        return audio_index.ATTEMPTS.labels('shadow', 'urls', outcome, 'open', reason)

    before = {outcome: metric(outcome)._value.get() for outcome in ('match', 'grew', 'lost', 'partial')}
    outcome, files = audio_index.refresh(UID, CID, 'shadow', 'urls', owner=({'audio_files': stored}, 1))
    assert files == stored
    assert metric(outcome)._value.get() == before[outcome] + 1
    return outcome


def overlap(remote, receipt):
    """Give an immutable manifest the frame overlap that no reader can place."""
    manifest = remote.blob(receipt.manifest_path)
    value = json.loads(manifest.data)
    value['frames'][1]['start'] = value['frames'][0]['start']
    manifest.data = json.dumps(value).encode()
    manifest.stored_metadata['sha256'] = hashlib.sha256(manifest.data).hexdigest()


def test_broken_pack_fails_the_check_only_when_its_audio_is_needed(remote, native_opus):
    receipt, *_ = build_pack(remote, [(1000.0, tone(320, 1)), (1003.0, tone(320, 2))])
    overlap(remote, receipt)
    encode(remote, 1000.0, 2 * RATE)
    with pytest.raises(ValueError):
        recovery.validated_uncovered_packs(
            remote, UID, CID, storage.list_audio_chunks(UID, CID, source_identity=True, include_archive=False)
        )
    assert check(saved(), 'validation') == 'partial'

    encode(remote, 1002.0, 2 * RATE)
    assert check(saved(), 'none') == 'match'


def test_covered_packs_cost_no_manifest_reads(remote, native_opus, monkeypatch):
    for index in range(3):
        build = [(1000.0 + index, tone(320, 1)), (1000.5 + index, tone(320, 2))]
        monkeypatch.setattr('tests.unit.test_raw_live_gapped_packs.NAME', f'{CID}/pack-{index}')
        build_pack(remote, build)
    encode(remote, 1000.0, 4 * RATE)
    stored = saved()
    reads = []
    list_blobs = remote.list_blobs

    def listing(prefix='', **kwargs):
        reads.append(prefix.split('/', 1)[0])
        return list_blobs(prefix=prefix, **kwargs)

    monkeypatch.setattr(remote, 'list_blobs', listing)
    for blob in remote.blobs.values():
        if blob.name.startswith(('raw-live/', 'audio-outbox/')):
            monkeypatch.setattr(blob, 'download_as_bytes', lambda **kw: pytest.fail('covered pack was read'))
    assert check(stored, 'none') == 'match'
    assert 'audio-outbox' not in reads


def test_covered_listing_is_never_cached_as_the_whole_inventory(remote):
    commit_pcm(UID, tone(RATE, 1), CID, 1000, RATE, 'session', 0)
    assert raw_audio_read.list_packs(remote, UID, CID, fresh=True, covered=lambda start, end: True) == []
    assert len(raw_audio_read.list_packs(remote, UID, CID)) == 1


@pytest.mark.parametrize(
    'spans,covered',
    [
        ([(1000.0, 32000)], True),
        ([(999.0, 32000), (1001.0, 16000)], True),
        ([(1000.0, 31999)], False),
        ([(1000.0, 8000), (1001.0, 16000)], False),
        ([], False),
    ],
)
def test_coverage_needs_every_sample_from_measured_chunks(spans, covered):
    chunks = [{'timestamp': s, 'span': {'start': s, 'samples': n, 'sample_rate': RATE}} for s, n in spans]
    chunks.append({'timestamp': 1000.5, 'size': 10**6})
    assert raw_audio_read.covers_interval(chunks)(1000.0, 1002.0) is covered


@pytest.mark.parametrize(
    'chunks',
    [[(1000.0, 3 * RATE)], [(1000.0, RATE), (1001.0, 2 * RATE)], [(1000.0, 2 * RATE), (1002.0, RATE)]],
)
def test_list_saved_from_raw_packs_is_an_explained_loss_once_they_are_encoded(remote, chunks):
    commit_pcm(UID, tone(RATE, 1), CID, 1000, RATE, 'session', 0)
    commit_pcm(UID, tone(2 * RATE, 2), CID, 1001, RATE, 'session', 1)
    stored = saved()
    for start, samples in chunks:
        encode(remote, start, samples)
    sources = audio_index.list_sources(UID, CID)
    derived = [
        file.model_dump()
        for file in audio_index.conversations_db.create_audio_files_from_chunks(UID, CID, listed_chunks=sources)
    ]
    assert audio_index.compare(stored, derived, sources)[0] == 'lost'
    assert check(stored, 'superseded_unproven') == 'lost'


@pytest.mark.parametrize('rest', [[RATE], [RATE // 2, RATE // 2]])
def test_list_saved_from_encoded_and_raw_audio_is_an_explained_loss_after_the_rest_is_encoded(remote, rest):
    commit_pcm(UID, tone(2 * RATE, 1), CID, 1000, RATE, 'session', 0)
    encode(remote, 1000.0, RATE)
    stored = saved()
    start = 1001.0
    for samples in rest:
        encode(remote, start, samples)
        start += samples / RATE
    assert check(stored, 'superseded_unproven') == 'lost'


@pytest.mark.parametrize(
    'change,reason',
    [('short', 'coverage'), ('raw_gone', 'source_identity'), ('raw_replaced', 'source_identity')],
)
def test_missing_audio_or_changed_originals_stay_unexplained(remote, change, reason):
    receipt = commit_pcm(UID, tone(2 * RATE, 1), CID, 1000, RATE, 'session', 0)
    stored = saved()
    if change == 'short':
        encode(remote, 1000.0, RATE)
        remote.blob(receipt.path).data = None
    else:
        encode(remote, 1000.0, 2 * RATE)
        if change == 'raw_gone':
            remote.blob(receipt.path).data = None
        else:
            remote.blob(receipt.path).generation += 1
    assert check(stored, reason) == 'lost'


def test_replaced_encoded_chunk_stays_lost(remote):
    encode(remote, 1000.0, RATE)
    stored = saved()
    encode(remote, 1000.0, RATE, generation=18)
    assert check(stored, 'source_identity') == 'lost'


@pytest.mark.parametrize('error', [TimeoutError('capture proof deadline exhausted'), RuntimeError('storage')])
def test_failed_diagnosis_never_hides_the_loss(remote, monkeypatch, error):
    commit_pcm(UID, tone(RATE, 1), CID, 1000, RATE, 'session', 0)
    stored = saved()
    encode(remote, 1000.0, RATE)
    list_packs = raw_audio_read.list_packs

    def failing(*args, **kwargs):
        if 'refusals' in kwargs:
            raise error
        return list_packs(*args, **kwargs)

    monkeypatch.setattr(raw_audio_read, 'list_packs', failing)
    assert check(stored, 'source_identity') == 'lost'


def wav(pcm):
    out = io.BytesIO()
    with wave.open(out, 'wb') as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(RATE)
        target.writeframes(pcm)
    return out.getvalue()


@pytest.mark.parametrize('span', [RATE, 2 * RATE])
def test_serve_never_publishes_different_audio_written_over_the_saved_time(remote, monkeypatch, span):
    """An ordinary sync write replaces a same-key chunk, while the saved raw pack stays stored."""
    receipt = commit_pcm(UID, tone(RATE, 1), CID, 1000, RATE, 'session', 0)
    stored = saved()
    original = remote.blob(receipt.path).data
    # Same payload rule as Opus: bytes depend on the sound. No native codec is needed for this.
    monkeypatch.setattr(storage, 'encode_pcm_to_opus', lambda pcm: b'opus' + hashlib.sha256(pcm).digest() * 10)
    create = Blob.upload_from_string

    def upload(blob, data, *, if_generation_match=None, **kwargs):
        if if_generation_match is not None:
            return create(blob, data, if_generation_match=if_generation_match, **kwargs)
        generation, blob.data = blob.generation, None
        create(blob, data, if_generation_match=0, **kwargs)
        blob.generation = generation + 1

    monkeypatch.setattr(Blob, 'upload_from_string', upload)
    for value in (1, 7):
        legacy_segment_core._store_sync_audio_chunk(UID, CID, 1000.0, wav(tone(span, value)), 'standard')
    chunk = remote.blob(f'chunks/{UID}/{CID}/1000.000.opus')
    assert chunk.generation == 18
    assert chunk.data == storage.encode_pcm_to_opus(tone(span, 7))
    assert remote.blob(receipt.path).data == original

    published, due = [], []
    monkeypatch.setattr(jobs, 'apply_index', lambda *args: published.append(args) or args[-1])
    monkeypatch.setattr(jobs, 'mark_due', lambda *args: due.append(args))
    owner = ({'audio_files': stored}, 1)
    assert audio_index.refresh(UID, CID, 'serve', 'urls', owner=owner) == ('lost', stored)
    assert published == [] and due == [(UID, CID)]
    assert check(stored, 'superseded_unproven') == 'lost'
