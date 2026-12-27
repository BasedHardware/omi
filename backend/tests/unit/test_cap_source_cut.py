"""Synthetic tests of the canonical frame clock and the immutable handoff."""

from types import SimpleNamespace
from unittest.mock import Mock
import wave

import pytest

from utils.batch_pipeline import cap_hold_admission, go_session
from utils.sync import cap_hold, cap_hold_reservations, live_cap_codec
from utils.sync.cap_source_cut import SourceBinding, source_cut


def bind(tmp_path, monkeypatch):
    # The clock in the legacy row is deliberately wrong. The decoded file wins.
    path = str(tmp_path / 'source.wav')
    with wave.open(path, 'wb') as output:
        output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        output.writeframes(b'\0\0' * 48100)
    source = dict(_measured_generation=123, _measured_sha256='a' * 64, lease_token='lease', seconds=90)
    binding = SourceBinding('tenant', SimpleNamespace(reference='ref'), source)
    upload = go_session.Upload('tenant')
    keys = []
    try:
        for unit in cap_hold_admission.wav_units(path, 12345.67, 1.0, binding=binding):
            key = go_session.chunk_key(b'tenant', unit.wav, unit.capture_at)
            keys.append(key)
            assert upload.add(unit.wav, unit.capture_at, 'gpu', {}) == key
            binding.observe(key, unit.wav)
        save = Mock(return_value=True)
        monkeypatch.setattr(cap_hold, 'checkpoint', save)
        binding.bind(upload)
        row = save.call_args.args[-1]
        assert row['batch_job_id'] == upload.handle()
        save.return_value = False
        with pytest.raises(RuntimeError):
            binding.bind(upload)
    finally:
        upload.close()
    return row, keys


def receipt(row, keys, removed, outcome='silence'):
    return {
        'segments': len(keys),
        'purged_count': len(removed),
        'job_id': row['batch_job_id'],
        'audio_parts': {k: outcome for i, k in enumerate(keys) if i not in removed},
        'remaining_audio_saved': False,
        'cancelled': True,
    }


@pytest.mark.parametrize('removed, start, end', [({0}, 0, 16000), ({1, 2}, 16000, 48000), ({3}, 48000, 48100)])
@pytest.mark.parametrize('outcome', ['silence', 'no_words', 'staged_missing', 'conflict', 'row_sync_off', 'sync_off'])
def test_middle_first_last_and_later_purge(tmp_path, monkeypatch, removed, start, end, outcome):
    row, keys = bind(tmp_path, monkeypatch)
    first = receipt(row, keys, removed, outcome)
    fields = cap_hold_reservations.cut_fields(row, first)
    assert fields['partial_audio_unsaved'] and not fields['partial_audio_blocked']
    cut = fields['source_cut']
    assert cut['complete'] and cut['total_samples'] == 48100 and cut['sample_rate'] == 16000
    assert cut['erase'] == [{'from': start, 'to': end}]
    assert all(r['outcome'] == outcome for r in cut['keep'])
    assert sum(r['to'] - r['from'] for r in cut['keep']) + end - start == 48100
    row.update(fields, state='awaiting_audio')
    assert source_cut(row, first) == cut
    assert not cap_hold_admission.eligible(row)
    with pytest.raises(ValueError, match='replayed'):
        cap_hold.read_audio('tenant', row, str(tmp_path / 'refused'))
    later = receipt(row, keys, removed | ({0} if start else {1}), outcome)
    second = source_cut(row, later)
    assert second['revision'] == cut['revision'] + 1
    assert second['erase'][0]['from'] == 0
    row['source_cut'] = second
    assert source_cut(row, first) == second


@pytest.mark.parametrize(
    'change', ['old', 'wrong_generation', 'gap', 'wrong_handle', 'partial', 'unknown', 'wrong_count']
)
def test_unknown_positions_are_not_guessed(tmp_path, monkeypatch, change):
    row, keys = bind(tmp_path, monkeypatch)
    current = receipt(row, keys, {1})
    if change == 'old':
        del row['source_binding']
    if change == 'wrong_generation':
        row['audio_generation'] = 999
    if change == 'gap':
        row['source_binding']['total_samples'] += 1
    if change == 'wrong_handle':
        current['job_id'] = 'another'
    if change == 'partial':
        row['text_coverage'] = True
    if change == 'unknown':
        current['audio_parts'][keys[2]] = 'pending'
    if change == 'wrong_count':
        current['purged_count'] = 2
    update = cap_hold_reservations.cut_fields(row, current)
    assert not update['source_cut']['complete'] and update['partial_audio_blocked']
    if change == 'old':
        assert update['source_cut']['total_samples'] is None and not update['source_cut']['erase']


def test_opus_tail_counts_decoded_samples_and_rejects_short_source(tmp_path):
    compressed, decoded = str(tmp_path / 'tail.opus'), str(tmp_path / 'out.wav')
    live_cap_codec.encode(compressed, b'\0\0' * 100, 16000)
    live_cap_codec.decode(compressed, decoded, 16000, 100)
    binding = SourceBinding('tenant', None, {'source_frames': 992})
    list(cap_hold_admission.wav_units(decoded, 0, 1, binding=binding))
    assert binding.total == 100
    with pytest.raises(ValueError, match='clock mismatch'):
        live_cap_codec.decode(compressed, str(tmp_path / 'short.wav'), 16000, 992)


def test_pre_binding_purges_advance_revision_and_reject_stale_receipts():
    row = {}
    first = dict(segments=4, purged_count=1, cancelled=True)
    row.update(cap_hold_reservations.cut_fields(row, first))
    row.update(cap_hold_reservations.cut_fields(row, dict(first, purged_count=2)))
    assert row['partial_audio_blocked'] and row['source_cut']['revision'] == 2
    assert not row['source_cut']['erase']
    with pytest.raises(ValueError, match='stale'):
        cap_hold_reservations.cut_fields(row, first)


def test_binding_hashes_the_stored_generation_before_decryption(tmp_path, monkeypatch):
    import hashlib
    import struct

    payload = struct.pack('>I', 30) + b'a' * 30
    output = tmp_path / 'held.wav'
    blob = SimpleNamespace(generation=7, download_to_file=lambda f: f.write(payload))
    bucket = Mock()
    bucket.blob.return_value = blob
    monkeypatch.setattr(cap_hold, 'get_private_cloud_sync_bucket', lambda: bucket)
    monkeypatch.setattr(cap_hold, 'decrypt_audio_chunk', lambda *args: (b'decoded', None))
    source = dict(audio_path='chunks/tenant/cap-held/audio', audio_generation=7, _measure_source=True)
    cap_hold.read_audio('tenant', source, str(output))
    bucket.blob.assert_called_with(source['audio_path'], generation=7)
    assert source['_measured_generation'] == 7
    assert source['_measured_sha256'] == hashlib.sha256(payload).hexdigest()
    assert output.read_bytes() == b'decoded'
