"""The raw-audio replay tool on synthetic recordings written by the real writers.

Every sample is generated noise. ``Recording`` stores what production stores for
one capture: Listen's original pack, Pusher's PCM pack and the ``chunks/`` copy.
"""

import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from scripts import raw_audio_replay as replay
from tests.unit.test_audio_durable_outbox import remote  # noqa: F401
from tests.unit.test_raw_live_gapped_packs import native_opus, wire  # noqa: F401
from utils import encryption
from utils.batch_pipeline import live
from utils.other import storage
from utils.other.audio_outbox import commit_capture, commit_pcm_window
from utils.other.audio_raw_read_metrics import FRAGMENT_CUTS
from utils.other.gcs_read_reuse import CALLS_AVOIDED
from utils.other.raw_audio import CapturePack, _get_opuslib

UID, CID = 'synthetic-owner', 'synthetic-conversation'
START = 1_700_000_000.0
ONLY_ORIGINALS = 'chunks_and_pusher_packs'


def noise(seconds, rate=16000, seed=1):
    # Band-limited, so resampled and Opus renditions keep most of the energy.
    raw = np.random.default_rng(seed).normal(0, 1, round(seconds * rate) + 32)
    smooth = np.convolve(raw, np.hanning(32), 'valid')[: round(seconds * rate)]
    return (smooth / np.abs(smooth).max() * 12000).astype('<i2').tobytes()


class Recording:
    def __init__(self, bucket, *, codec='pcm16', rate=16000, protection='standard'):
        self.bucket, self.codec, self.rate, self.cid = bucket, codec, rate, CID
        self.protection = protection
        self.packs = 0

    def packets(self, pcm):
        """20 ms packets and the PCM a live decoder produces for them."""
        size = self.rate // 50 * 2
        frames = [pcm[at : at + size] for at in range(0, len(pcm), size)]
        if self.codec == 'opus':
            opus = _get_opuslib()
            encoder, decoder = opus.Encoder(self.rate, 1, opus.APPLICATION_AUDIO), opus.Decoder(self.rate, 1)
            packets = [encoder.encode(frame, len(frame) // 2) for frame in frames]
            return packets, [decoder.decode(packet, len(frame) // 2) for packet, frame in zip(packets, frames)]
        if self.codec == 'pcm8':
            frames = [(np.frombuffer(f, '<i2') >> 8 << 8).astype('<i2').tobytes() for f in frames]
            return [((np.frombuffer(f, '<i2') >> 8) + 128).astype('u1').tobytes() for f in frames], frames
        return frames, frames

    def original(self, packets, decoded, starts, *, as_flac=False, **extra):
        """Commit one pack as Listen does when no frame schema is declared."""
        pack, table = CapturePack(self.codec, self.rate, 1), []
        for index, (packet, pcm, start) in enumerate(zip(packets, decoded, starts, strict=True)):
            previous, offset = pack.end, len(pack.data)
            pack.append(packet, self.cid, start, len(pcm) // 2, pcm or None)
            table.append(
                {
                    'sequence': index,
                    'byte_offset': offset,
                    'bytes': len(pack.data) - offset,
                    'start': start,
                    'samples': len(pcm) // 2,
                    'gap_before': previous is not None and abs(start - previous) > 0.002,
                    'sha256': hashlib.sha256(packet).hexdigest(),
                }
            )
        raw, metadata = pack.encoded(preserve_pcm=not as_flac)
        metadata.update(
            channel_index=0,
            capture_session_id='session',
            clock_source='server_projected',
            gap_domain='server_projected_sample_clock',
            source_layout='mono',
            **extra,
        )
        self.packs += 1
        return commit_capture(
            UID, raw, f'{self.cid}/0/0/session/{self.packs}', metadata, table, data_protection_level=self.protection
        )

    def chunk(self, pcm, start):
        # The object ``upload_audio_chunks_batch`` leaves for one contiguous run.
        encrypted = self.protection == 'enhanced'
        blob = self.bucket.blob(f'chunks/{UID}/{self.cid}/{start:.3f}.batch.{"enc" if encrypted else "bin"}')
        span = {'start': start, 'samples': len(pcm) // 2, 'sample_rate': self.rate}
        blob.metadata = {**storage.span_blob_metadata(span), 'pcm_sha256': hashlib.sha256(pcm).hexdigest()}
        blob.upload_from_string(encryption.encrypt_audio_chunk(pcm, UID) if encrypted else pcm, if_generation_match=0)

    def pusher_pack(self, pcm, start):
        return commit_pcm_window(
            UID, pcm, self.cid, start, self.rate, 'pusher', 0, [], data_protection_level='standard'
        )

    def capture(self, pcm, start=START, *, chunk=True, **extra):
        packets, decoded = self.packets(pcm)
        starts, at = [], 0
        for part in decoded:
            starts.append(start + at / self.rate)
            at += len(part) // 2
        receipt = self.original(packets, decoded, starts, **extra)
        if chunk:
            self.chunk(b''.join(decoded), start)
        return receipt


@pytest.fixture
def bucket(remote, monkeypatch, native_opus):  # noqa: F811
    wire(remote, monkeypatch)
    monkeypatch.delenv('BUCKET_RAW_LIVE_REGIONAL', raising=False)
    monkeypatch.setattr(replay.conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    live._coldline_proofs = type(live._coldline_proofs)(max_bytes=4 * 1024 * 1024)
    return remote


def budget(**limits):
    values = {'lists': 100, 'objects': 1000, 'payload_bytes': 100_000_000, 'documents': 100, 'seconds': 60}
    return replay.ReadBudget(**{**values, **limits})


def run(bucket, *, conversations=((UID, CID),), limits=None):
    spend = budget(**(limits or {}))
    client = SimpleNamespace(bucket=lambda name: bucket)
    report = replay.replay(client, conversations, spend)
    return report.output(spend)


def rows(output, hidden=ONLY_ORIGINALS):
    found = {row['surface']: row for row in output['results'] if row['hidden'] == hidden}
    assert set(found) == {'playback', 'batch'}
    return found


def assert_same_audio(row, seconds):
    assert row['today_seconds'] == row['replayed_seconds'] == pytest.approx(seconds, abs=1e-3)
    for name in ('missing_seconds', 'extra_seconds', 'shifted_seconds', 'degraded_seconds', 'changed_units'):
        assert row[name] == 0, name
    assert row['decode_failures_today'] == row['decode_failures_replayed'] == {}


@pytest.mark.parametrize('codec', ['pcm16', 'pcm8', 'flac'])
def test_lossless_original_replaces_the_copy_exactly(bucket, codec):
    recording = Recording(bucket, codec='pcm16' if codec == 'flac' else codec)
    recording.capture(noise(3), as_flac=codec == 'flac')
    output = run(bucket)
    assert output['complete'] is True and output['conversations'] == {'compared': 1}
    for row in rows(output).values():
        assert (row['codec'], row['gaps']) == (codec, 'continuous')
        assert_same_audio(row, 3)
        assert row['different_seconds'] == 0 and row['conversations_identical'] == 1


def test_encrypted_recordings_are_compared(bucket):
    Recording(bucket, protection='enhanced').capture(noise(2))
    assert all(path.endswith('.enc') for path in bucket.blobs)
    for row in rows(run(bucket)).values():
        assert_same_audio(row, 2)
        assert row['different_seconds'] == 0


def test_opus_keeps_every_sample_position_but_not_every_sample(bucket):
    recording = Recording(bucket, codec='opus')
    pcm = noise(4)
    packets, decoded = recording.packets(pcm)
    starts = [START + index / 50 for index in range(len(packets))]
    # Two packs, one session decoder: the second pack restarts its decoder.
    recording.original(packets[:100], decoded[:100], starts[:100])
    recording.original(packets[100:], decoded[100:], starts[100:])
    recording.chunk(b''.join(decoded), START)
    for row in rows(run(bucket)).values():
        assert row['codec'] == 'opus'
        assert row['missing_seconds'] == row['extra_seconds'] == row['shifted_seconds'] == 0
        assert row['changed_units'] == 0
        assert 0 < row['different_seconds'] < 2
        assert row['conversations_identical'] == 0


@pytest.mark.parametrize('codec', ['pcm16', 'opus'])
@pytest.mark.parametrize('surface', ['playback', 'batch'])
def test_a_removed_second_is_reported(bucket, codec, surface):
    recording = Recording(bucket, codec=codec)
    packets, decoded = recording.packets(noise(5))
    starts = [START + index / 50 for index in range(len(packets))]
    recording.original(packets[:100], decoded[:100], starts[:100])
    recording.original(packets[150:], decoded[150:], starts[150:])
    recording.chunk(b''.join(decoded), START)
    row = rows(run(bucket))[surface]
    assert row['today_seconds'] == 5
    assert row['missing_seconds'] == 1
    assert row['conversations_identical'] == 0


@pytest.mark.parametrize('codec', ['pcm16', 'opus'])
def test_a_gap_inside_a_pack_keeps_its_place(bucket, codec):
    recording = Recording(bucket, codec=codec)
    packets, decoded = recording.packets(noise(2))
    starts = [START + index / 50 + (3 if index >= 50 else 0) for index in range(len(packets))]
    recording.original(packets, decoded, starts)
    recording.chunk(b''.join(decoded[:50]), START)
    recording.chunk(b''.join(decoded[50:]), START + 4)
    found = rows(run(bucket))
    for row in found.values():
        assert (row['codec'], row['gaps']) == (codec, 'gapped')
        assert_same_audio(row, 2)
    assert found['playback']['units_today'] == found['playback']['units_replayed'] == 2


def test_an_undecodable_packet_is_a_gap_not_a_failure(bucket):
    recording = Recording(bucket, codec='opus')
    packets, decoded = recording.packets(noise(1))
    starts = [START + index / 50 for index in range(len(packets))]
    packets.insert(25, b'\xff\xff\xff')
    decoded.insert(25, b'')
    starts.insert(25, starts[25])
    recording.original(packets, decoded, starts)
    recording.chunk(b''.join(decoded), START)
    for row in rows(run(bucket)).values():
        assert row['gaps'] == 'gapped'
        assert_same_audio(row, 1)


def test_a_gapped_pack_without_its_manifest_cannot_replace_the_copy(bucket):
    recording = Recording(bucket)
    packets, decoded = recording.packets(noise(2))
    starts = [START + index / 50 + (3 if index >= 50 else 0) for index in range(len(packets))]
    receipt = recording.original(packets, decoded, starts)
    recording.chunk(b''.join(decoded[:50]), START)
    recording.chunk(b''.join(decoded[50:]), START + 4)
    del bucket.blobs[receipt.manifest_path]
    output = run(bucket)
    found = rows(output)
    assert found['playback']['missing_seconds'] == 2
    # Batch already refuses today: the copy cannot prove what lies in the pack's gap.
    refusal = {'raw_manifest_missing': 1}
    assert found['batch']['decode_failures_today'] == found['batch']['decode_failures_replayed'] == refusal
    assert found['batch']['conversations_identical'] == 0
    assert output['pack_exclusions'] == {'missing_manifest': 1}


def test_reconnect_overlap_is_not_counted_twice(bucket):
    recording = Recording(bucket)
    pcm = noise(4)
    second = 32000
    # The client resends its last half second after a reconnect.
    recording.capture(pcm[: 2 * second], chunk=False)
    recording.capture(pcm[2 * second - 16000 :], START + 1.5, chunk=False)
    recording.chunk(pcm, START)
    for row in rows(run(bucket)).values():
        assert_same_audio(row, 4)
        assert row['different_seconds'] == 0


def test_clock_change_is_reported_as_a_shift_not_as_equal_audio(bucket):
    recording = Recording(bucket)
    pcm = noise(4)
    recording.capture(pcm, START + 0.02, chunk=False)
    recording.chunk(pcm, START)
    for row in rows(run(bucket)).values():
        # Today the pack fills the 20 ms after the copy ends.
        assert row['today_seconds'] == 4.02
        assert row['shifted_seconds'] == pytest.approx(3.98)
        assert row['max_shift_samples'] == 320
        assert row['missing_seconds'] == 0.02
        assert row['changed_units'] == 1


def partly_copied(bucket, rate=16000):
    """A continuous pack whose first two of four seconds are also in ``chunks/``."""
    recording = Recording(bucket, rate=rate)
    pcm = noise(4, rate)
    recording.capture(pcm, chunk=False)
    recording.chunk(pcm[: len(pcm) // 2], START)


def test_batch_cuts_a_partly_copied_pack_at_the_copy(bucket):
    partly_copied(bucket)
    cut = FRAGMENT_CUTS.labels(outcome='cut')._value
    before = cut.get()
    for row in rows(run(bucket)).values():
        assert_same_audio(row, 4)
        assert row['different_seconds'] == 0
    assert cut.get() == before + 1


def test_a_reused_coldline_proof_keeps_the_cut(bucket):
    partly_copied(bucket)
    for blob in bucket.blobs.values():
        blob.storage_class, blob.metageneration = 'COLDLINE', 1
    reused = CALLS_AVOIDED.labels('coldline_decode', 'payload')._value
    first, before = rows(run(bucket))['batch'], reused.get()
    second = rows(run(bucket))['batch']
    assert reused.get() > before
    assert first == second
    assert_same_audio(second, 4)
    assert second['different_seconds'] == 0


def test_fragment_cut_switch_restores_the_whole_pack(bucket, monkeypatch):
    monkeypatch.setenv('RAW_PACK_FRAGMENT_CUT_ENABLED', 'false')
    partly_copied(bucket)
    whole = FRAGMENT_CUTS.labels(outcome='whole_pack')._value
    before = whole.get()
    found = rows(run(bucket))
    # The first two seconds are repeated and the last two arrive late.
    assert found['batch']['today_seconds'] == 6
    assert found['playback']['today_seconds'] == 4
    assert whole.get() == before + 1


@pytest.mark.parametrize('enabled', [True, False])
def test_an_8khz_tail_that_ends_one_resampled_sample_early_is_readable(bucket, monkeypatch, enabled):
    monkeypatch.setenv('RAW_PACK_FRAGMENT_CUT_ENABLED', str(enabled).lower())
    partly_copied(bucket, 8000)
    found = rows(run(bucket))
    assert found['playback']['decode_failures_today'] == ({} if enabled else {'source_unreadable': 1})
    if enabled:
        assert found['batch']['today_seconds'] == pytest.approx(4, abs=1e-3)
        assert found['batch']['missing_seconds'] == 0


def test_clock_jump_changes_unit_boundaries(bucket):
    recording = Recording(bucket)
    pcm = noise(4)
    recording.capture(pcm[:64000], chunk=False)
    recording.capture(pcm[64000:], START + 42, chunk=False)
    recording.chunk(pcm, START)
    for row in rows(run(bucket)).values():
        # Today the jumped pack already plays again after the copy; the copy's
        # own last two seconds are what the original puts somewhere else.
        assert (row['units_today'], row['units_replayed'], row['changed_units']) == (2, 2, 1)
        assert row['missing_seconds'] == 2


def test_multi_channel_is_served_only_by_the_pusher_mix(bucket):
    recording = Recording(bucket)
    pcm = noise(3)
    recording.capture(pcm, START, chunk=False, source_file='left')
    for blob in bucket.blobs.values():
        if blob.name.startswith('raw-live/'):
            blob.metadata['source_layout'] = blob.stored_metadata['source_layout'] = 'multi-channel'
    recording.pusher_pack(pcm, START)
    recording.chunk(pcm, START)
    output = run(bucket)
    # Hiding chunks/ alone would look safe: Pusher's second PCM pack answers.
    for row in rows(output, 'chunks').values():
        assert_same_audio(row, 3)
    for row in rows(output).values():
        assert row['missing_seconds'] == 3 and row['replayed_seconds'] == 0
    assert output['pack_exclusions'] == {'layout': 1}


def test_aac_original_is_excluded(bucket):
    recording = Recording(bucket, codec='aac')
    pcm = noise(1)
    recording.original([b'synthetic'], [pcm], [START])
    recording.chunk(pcm, START)
    output = run(bucket)
    assert output['pack_exclusions'] == {'codec': 1}
    assert all(row['codec'] == 'other' and row['missing_seconds'] == 1 for row in rows(output).values())


def test_an_arrival_clock_original_is_excluded(bucket):
    recording = Recording(bucket)
    receipt = recording.capture(noise(1))
    blob = bucket.blobs[receipt.path]
    blob.metadata['clock_source'] = blob.stored_metadata['clock_source'] = 'arrival_estimate'
    output = run(bucket)
    assert output['pack_exclusions'] == {'arrival_clock': 1}
    assert all(row['missing_seconds'] == 1 for row in rows(output).values())


def test_a_recording_with_no_original_is_all_missing(bucket):
    Recording(bucket).chunk(noise(2), START)
    for row in rows(run(bucket)).values():
        assert (row['codec'], row['gaps']) == ('none', 'unknown')
        assert row['missing_seconds'] == 2


def test_an_8khz_copy_is_played_at_the_wrong_rate_today(bucket):
    Recording(bucket, rate=8000).capture(noise(3, 8000))
    found = rows(run(bucket))
    # Playback reads a .batch.bin object as 16 kHz; batch reads its stored rate.
    assert (found['playback']['today_seconds'], found['playback']['replayed_seconds']) == (
        1.5,
        pytest.approx(3, abs=1e-3),
    )
    assert_same_audio(found['batch'], 3)


@pytest.mark.parametrize('codec,rate', [('pcm16', 8000), ('pcm16', 48000), ('opus', 48000), ('pcm8', 8000)])
def test_resampled_original_keeps_batch_audio(bucket, codec, rate):
    Recording(bucket, codec=codec, rate=rate).capture(noise(3, rate))
    assert_same_audio(rows(run(bucket))['batch'], 3)


def test_corrupt_original_is_a_decode_failure(bucket):
    receipt = Recording(bucket).capture(noise(2))
    blob = bucket.blobs[receipt.path]
    blob.data = blob.data[:-4] + b'\0\0\0\0'
    found = rows(run(bucket))
    assert found['playback']['decode_failures_replayed'] == {'source_unreadable': 1}
    assert found['batch']['decode_failures_replayed'] == {'retained_capture_checksum_mismatch': 1}
    assert all(row['missing_seconds'] == 2 for row in found.values())


# --- read-only, budget and privacy ---


def test_replay_never_writes_and_restores_the_readers(bucket, monkeypatch):
    Recording(bucket, codec='opus').capture(noise(2))
    before = {name: (blob.data, dict(blob.stored_metadata)) for name, blob in bucket.blobs.items()}
    write = Mock(side_effect=AssertionError('replay attempted a write'))
    for name in ('upload_from_string', 'delete'):
        monkeypatch.setattr(type(next(iter(bucket.blobs.values()))), name, write)
    readers = storage._get_storage_client, replay.raw_live_routes.committed_receipts
    assert run(bucket)['complete'] is True
    write.assert_not_called()
    assert {name: (blob.data, dict(blob.stored_metadata)) for name, blob in bucket.blobs.items()} == before
    assert (storage._get_storage_client, replay.raw_live_routes.committed_receipts) == readers
    methods = {name for name in dir(replay.ReplayBlob) if not name.startswith('_')}
    assert methods == {'reload', 'download_as_bytes'}
    assert {n for n in dir(replay.ReplayBucket) if not n.startswith('_')} == {'blob', 'list_blobs'}


class CountingBucket:
    """Counts the requests that reach storage."""

    def __init__(self, bucket):
        self.source, self.name = bucket, bucket.name
        self.lists, self.objects, self.payload_bytes = 0, 0, 0

    def list_blobs(self, **options):
        self.lists += 1
        return self.source.list_blobs(**options)

    def blob(self, name, generation=None):
        blob, outer = self.source.blob(name, generation), self

        class Counted:
            def __getattr__(self, attribute):
                return getattr(blob, attribute)

            def reload(self, **options):
                outer.objects += 1
                blob.reload(**options)

            def download_as_bytes(self, **options):
                outer.objects += 1
                body = blob.download_as_bytes(**options)
                outer.payload_bytes += len(body)
                return body

        return Counted()


def test_every_storage_request_is_charged_and_shared_by_all_arms(bucket):
    Recording(bucket, codec='opus').capture(noise(3))
    counted = CountingBucket(bucket)
    output = run(counted)
    assert output['complete'] is True
    assert output['reads'] == {
        'lists': counted.lists,
        'objects': counted.objects,
        'payload_bytes': counted.payload_bytes,
        'documents': 1,
    }
    # One chunk and one pack are each downloaded once for three arms and two surfaces.
    assert counted.objects == 2


@pytest.mark.parametrize('limit', ['lists', 'objects', 'payload_bytes', 'documents'])
def test_a_budget_is_never_exceeded_and_never_reads_as_missing_audio(bucket, limit):
    Recording(bucket, codec='opus').capture(noise(3))
    spent = run(bucket)['reads'][limit]
    counted = CountingBucket(bucket)
    output = run(counted, conversations=((UID, CID), (UID, 'second')), limits={limit: spent - 1})
    assert output['complete'] is False and output['results'] == []
    assert output['conversations'] == {'budget_exhausted': 1, 'not_reached': 1}
    assert output['reads'][limit] <= spent - 1
    if limit != 'documents':
        assert getattr(counted, limit) <= spent - 1


def test_each_list_page_is_charged_before_it_is_requested(bucket):
    class Pages:
        next_page_token = 'more'
        requested = 0

        @property
        def pages(self):
            while True:
                self.requested += 1
                yield []

    listing = Pages()
    source = SimpleNamespace(bucket=lambda name: SimpleNamespace(list_blobs=lambda **options: listing))
    snapshot = replay.Snapshot(source, budget(lists=3))
    with pytest.raises(replay.BudgetExhausted):
        snapshot.list('bucket', 'chunks/', None)
    assert listing.requested == 3


def test_replay_never_publishes_a_lost_receipt(bucket, monkeypatch):
    Recording(bucket, codec='opus').capture(noise(2))
    # The regional bucket is a separate one, so a strict listing consults the receipt routes.
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'canonical-regional')
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    query = Mock(return_value=[])
    monkeypatch.setattr(replay.raw_live_routes, 'committed_receipts', query)
    recovery = Mock(side_effect=AssertionError('replay attempted a recovery'))
    monkeypatch.setattr(replay.raw_live_source, 'receipts_after_recovery', recovery)
    run(bucket)
    assert query.called
    recovery.assert_not_called()
    assert replay.raw_live_source.raw_live_receipt_recovery_enabled()


@pytest.mark.parametrize('documents,complete', [(100, True), (2, False)])
def test_regional_routes_are_charged_by_document(bucket, monkeypatch, documents, complete):
    pusher = Recording(bucket).pusher_pack(noise(1), START)
    original = Recording(bucket).capture(noise(1), chunk=False)
    receipts = [{'bucket': bucket.name, 'path': receipt.path} for receipt in (pusher, original)]
    query = Mock(side_effect=lambda uid, cid, *, limit, timeout: receipts[:limit])
    monkeypatch.setattr(replay.raw_live_routes, 'committed_receipts', query)
    spend = budget(documents=documents)
    spend.charge(documents=1)
    snapshot = replay.Snapshot(SimpleNamespace(bucket=lambda name: bucket), spend)
    for hidden, visible in ((replay.TODAY, 2), (ONLY_ORIGINALS, 1)):
        with replay.ReplayClient(snapshot, hidden).serving():
            if complete:
                rows = replay.raw_live_routes.committed_receipts(UID, CID, limit=10001, timeout=1)
                assert len(rows) == visible
            else:
                with pytest.raises(replay.BudgetExhausted):
                    replay.raw_live_routes.committed_receipts(UID, CID, limit=10001, timeout=1)
    assert query.call_count == 1
    assert spend.spent['documents'] == (3 if complete else 2)


def test_a_storage_error_is_inconclusive_not_missing_audio(bucket, monkeypatch):
    Recording(bucket).capture(noise(1))
    listed = bucket.list_blobs

    def fail_raw(prefix, **options):
        if prefix.startswith('raw-live/'):
            raise ConnectionError(prefix)
        return listed(prefix, **options)

    monkeypatch.setattr(bucket, 'list_blobs', fail_raw)
    output = run(bucket)
    assert output['conversations'] == {'read_error': 1}
    assert output['results'] == [] and output['complete'] is False


def test_a_deleted_conversation_is_not_read(bucket, monkeypatch):
    Recording(bucket).capture(noise(1))
    monkeypatch.setattr(replay.conversation_tombstones, 'is_deleted', lambda uid, cid: True)
    counted = CountingBucket(bucket)
    assert run(counted)['conversations'] == {'deleted': 1}
    assert (counted.lists, counted.objects) == (0, 0)


def test_command_reports_aggregates_without_identities(bucket, tmp_path, capsys):
    Recording(bucket).capture(noise(2))
    path = tmp_path / 'conversations.jsonl'
    path.write_text(json.dumps({'uid': UID, 'conversation_id': CID}) + '\n')
    client = SimpleNamespace(bucket=lambda name: bucket)
    assert replay.main([str(path)], client=client) == 0
    printed = capsys.readouterr()
    assert json.loads(printed.out)['complete'] is True
    for private in (UID, CID, 'raw-live/', 'chunks/', str(int(START))):
        assert private not in printed.out + printed.err
    assert replay.main([str(path), '--max-objects', '1'], client=client) == 2
    receipt = next(blob for name, blob in bucket.blobs.items() if name.startswith('raw-live/'))
    receipt.data = None
    capsys.readouterr()
    assert replay.main([str(path)], client=client) == 1


@pytest.mark.parametrize(
    'line', ['private-id', '{"uid": "private-id"}', '{"uid": "private-id/x", "conversation_id": "c"}']
)
def test_invalid_input_is_refused_without_echoing_it(tmp_path, capsys, line):
    path = tmp_path / 'conversations.jsonl'
    path.write_text(line)
    with pytest.raises(SystemExit) as stopped:
        replay.main([str(path)], client=object())
    assert stopped.value.code == 2
    assert 'private-id' not in capsys.readouterr().err
