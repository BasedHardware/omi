"""A long recording's playback list stays small, keeps every piece, and never takes the transcript's room."""

import pytest

from database import conversations as conversations_db
from database import record_projection_rebuild as jobs
from database.audio_timeline import MAX_EXACT_PARTS, group_chunks_by_coverage, join_near_groups
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import record_projection_rebuild as rebuild
from utils.firestore_document_size import estimate_firestore_value_bytes
from utils.other import storage
from utils.other.playback_identity import validate_sources
from utils.sync import playback_metadata

ROW = ('users', 'u', 'conversations', 'c')
START = 1_790_000_000.0
RATE = 16000


def piece(start, seconds=10.0, *, name=None):
    return {
        'timestamp': start,
        'path': f'chunks/u/c/{name or format(start, ".3f")}.opus',
        'generation': 1,
        'size': 1,
        'span': {'start': start, 'samples': int(seconds * RATE), 'sample_rate': RATE},
    }


def exact(chunks):
    return group_chunks_by_coverage(chunks, gap_threshold=90)


def starts(groups):
    return [[chunk['timestamp'] - START for chunk in group] for group in groups]


def test_pieces_within_a_second_share_a_part_and_the_rest_stay_apart():
    chunks = [piece(START + at) for at in (0, 10.4, 20.0, 31.1, 39.0)]  # Gap 0.4, overlap 0.4, gap 1.1, overlap 2.1.
    assert starts(join_near_groups(exact(chunks))) == [[0, pytest.approx(10.4), 20], [pytest.approx(31.1)], [39]]


def test_a_piece_inside_the_one_before_it_stays_apart():
    chunks = [piece(START), piece(START + 9.5, 0.2), piece(START + 10)]
    assert starts(join_near_groups(exact(chunks))) == [[0], [9.5, 10]]


def test_a_listing_with_a_spanless_piece_is_left_alone():
    """Wherever it sits: a part that held one would lose the spans of all its pieces."""
    groups = [
        [piece(START), {**piece(START + 10), 'span': None}, piece(START + 20)],
        [piece(START + 30.5)],
    ]
    assert join_near_groups(groups) == groups


def test_a_joined_part_stays_short_enough_to_build():
    chunks = [piece(START + 60.3 * i, 60) for i in range(180)]  # About three hours.
    groups = join_near_groups(exact(chunks))
    assert [len(group) for group in groups] == [119, 61]


@pytest.mark.parametrize('pieces, parts', [(MAX_EXACT_PARTS, MAX_EXACT_PARTS), (MAX_EXACT_PARTS + 1, 1)])
def test_only_a_long_list_is_joined_and_every_piece_stays_listed(pieces, parts):
    chunks = [piece(START + 10.3 * i) for i in range(pieces)]
    files = conversations_db.create_audio_files_from_chunks('u', 'c', listed_chunks=chunks)
    assert len(files) == parts
    assert [stamp for file in files for stamp in file.chunk_timestamps] == [chunk['timestamp'] for chunk in chunks]
    assert sum(len(file.chunk_spans) for file in files) == pieces


def test_a_joined_part_plays_on_the_true_clock(monkeypatch):
    """The gap is silent and the overlap plays once, so every second stays where it was recorded."""
    chunks = [piece(START, name='1'), piece(START + 10.5, name='2'), piece(START + 20, name='3')]
    (group,) = join_near_groups(exact(chunks))
    sound = {chunk['path']: bytes([i + 1, 0]) * 160_000 for i, chunk in enumerate(chunks)}
    monkeypatch.setattr(storage, 'download_and_decode_chunk_blob', lambda _bucket, path, *_a, **_k: sound[path])
    monkeypatch.setattr(storage, '_get_storage_client', lambda: type('C', (), {'bucket': lambda *_a: None})())
    pcm = storage.download_audio_chunks_and_merge(
        'u', 'c', [chunk['timestamp'] for chunk in group], listed_chunks=group, strict_sources=True
    )
    (file,) = [conversations_db._finalize_audio_file_group('u', 'c', group, [])]
    assert len(pcm) / 2 / RATE == pytest.approx(file.duration) == 30
    heard = [pcm[int(at * RATE) * 2] for at in (0, 9.9, 10.2, 10.6, 20.4, 20.6, 29.9)]
    assert heard == [1, 1, 0, 2, 2, 3, 3]


def test_a_timestamp_two_pieces_share_never_enters_a_joined_part():
    """The player finds such a piece by the exact grouping, so one inside a joined part would refuse to play."""
    pieces = [piece(START + 10.3 * i) for i in range(MAX_EXACT_PARTS + 2)]
    twin = {**piece(pieces[5]['timestamp']), 'path': 'chunks/u/c/twin.bin'}
    chunks = sorted([*pieces, twin], key=lambda chunk: (chunk['timestamp'], chunk['path']))
    files = [
        file.model_dump() for file in conversations_db.create_audio_files_from_chunks('u', 'c', listed_chunks=chunks)
    ]
    assert [len(file['chunk_timestamps']) for file in files] == [5, 1, 1, MAX_EXACT_PARTS - 4]
    validate_sources(files, chunks)


def listed(count):
    return [{'id': str(i), 'chunk_timestamps': [float(i)], 'pad': 'x' * 100} for i in range(count)]


@pytest.fixture
def apply():
    def run(files, *, current=(), text=0):
        row = {'private_cloud_sync_enabled': True, 'audio_files': list(current), 'transcript_segments': b'x' * text}
        client = StrictFirestore({('users', 'u'): {'private_cloud_sync_enabled': True}, ROW: row})
        result = jobs.apply_projection(
            'u', 'c', {'audio_files': files}, expected_audio_files=list(current), firestore_client=client
        )
        return result, len(client.rows[ROW]['audio_files'])

    return run


def test_a_list_past_its_limit_leaves_the_row_as_it_was(apply):
    big = listed(1000)
    assert estimate_firestore_value_bytes(big) > jobs.MAX_AUDIO_LIST_BYTES
    assert apply(big, current=big[:3]) == ('too_large', 3)
    assert apply(big[:300], current=big[:3]) == (True, 300)
    assert apply(big[:900], current=big) == (True, 900)  # A smaller list is always written.


def test_a_row_full_of_text_takes_no_more_entries(apply):
    assert apply(listed(300), current=listed(3), text=880 * 1024) == ('too_large', 3)
    assert apply(listed(300), current=listed(3), text=800 * 1024) == (True, 300)


def test_a_refused_list_is_counted_and_not_queued_again(monkeypatch, caplog):
    file = type('F', (), {'model_dump': lambda self: {'id': 'new', 'source_fingerprint': 'f'}})()
    monkeypatch.setattr(rebuild, 'discover', lambda *_a, **_k: ([], [], [file], True))
    monkeypatch.setattr(rebuild.jobs, 'preflight_projection', lambda *_a: True)
    monkeypatch.setattr(rebuild.jobs, 'apply_projection', lambda *_a, **_k: 'too_large')
    monkeypatch.setattr(rebuild.jobs, 'mark_due', lambda *_a: pytest.fail('listing again finds the same pieces'))
    monkeypatch.setattr(rebuild, '_wake_v3', lambda *_a: pytest.fail('nothing changed'))
    counter = rebuild.SYNC_PLAYBACK_AUDIO_FILES.labels(outcome='too_large')._value
    before = counter.get()
    rebuild.persist_sync_playback('owner-9', 'conv-9', {'recording': True})
    assert counter.get() == before + 1
    assert 'outcome=too_large parts=1' in caplog.text and 'owner-9' not in caplog.text and 'conv-9' not in caplog.text


def test_opening_a_recording_whose_list_was_refused_retires_observed_debt(monkeypatch):
    retired = []
    monkeypatch.setattr(jobs, 'pending_version', lambda *_a: 'v1')
    monkeypatch.setattr(jobs, 'preflight_projection', lambda *_a: True)
    monkeypatch.setattr(jobs, 'retire_observed', lambda *_a, observed_update_time: retired.append(observed_update_time))
    monkeypatch.setattr(rebuild, 'rebuild', lambda *_a: 'too_large')
    monkeypatch.setattr(conversations_db, 'get_conversation_raw_snapshot', lambda *_a, **_k: {'audio_files': []})
    assert playback_metadata._refresh('u', 'c') == {'audio_files': []} and retired == ['v1']


@pytest.mark.parametrize(
    'version,switch,allowed',
    [(None, 'true', False), ('unknown', 'true', False), ('z1', 'false', False), ('z1', 'true', True)],
)
def test_packing_needs_serving_readers_and_respects_the_kill_switch(apply, monkeypatch, version, switch, allowed):
    if version is None:
        monkeypatch.delenv('PLAYBACK_SPAN_READER_VERSION', raising=False)
    else:
        monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', version)
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', switch)
    keys = [START + i * 0.75 for i in range(2100)]
    file = {'id': 'source', 'chunk_timestamps': keys, 'chunk_spans': [{'start': t, 'end': t + 0.5} for t in keys]}
    assert estimate_firestore_value_bytes([file]) > jobs.MAX_AUDIO_LIST_BYTES
    assert apply([file]) == ((True, 1) if allowed else ('too_large', 0))


def test_check_exact_packed_floats_before_write(apply, monkeypatch):
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', 'true')
    spans = [{'start': -0.0, 'end': 5e-324}, {'start': 0.1, 'end': 0.10000000000000002}] * 1100
    file = {'id': 'odd', 'chunk_timestamps': list(range(len(spans))), 'chunk_spans': spans}
    assert apply([file]) == (True, 1)
    pack = jobs.pack_audio_file
    before = jobs.PACK_MISMATCH._value.get()

    def change_sign(value):
        return pack({**value, 'chunk_spans': [dict(spans[0], start=0.0), *spans[1:]]})

    monkeypatch.setattr(jobs, 'pack_audio_file', change_sign)
    assert apply([file]) == (None, 0)
    monkeypatch.setattr(jobs, 'pack_audio_file', lambda value: dict(value, chunk_spans='z1:bad'))
    assert apply([file]) == (None, 0)
    assert jobs.PACK_MISMATCH._value.get() == before + 2
    monkeypatch.setattr(jobs, 'pack_audio_file', lambda _: pytest.fail('short list went through packing'))
    assert apply([dict(file, chunk_timestamps=[0, 1], chunk_spans=spans[:2])]) == (True, 1)


@pytest.mark.parametrize('damaged', [True, False])
def test_repair_packed_list_while_new_packing_off(monkeypatch, damaged):
    keys = [START + i * 0.75 for i in range(2100)]
    file = {
        'id': 'source',
        'legacy_ids': [],
        'chunk_timestamps': keys,
        'chunk_spans': [{'start': t, 'end': t + 0.5} for t in keys],
    }
    packed = jobs.pack_audio_file(file)
    current = [dict(packed, chunk_spans='z1:bad') if damaged else packed]
    row = {'private_cloud_sync_enabled': True, 'recording': True, 'audio_files': current}
    client = StrictFirestore({('users', 'u'): {'private_cloud_sync_enabled': True}, ROW: row})
    monkeypatch.delenv('PLAYBACK_SPAN_READER_VERSION', raising=False)
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', 'false')
    result = jobs.apply_projection(
        'u', 'c', {'audio_files': [file]}, expected_audio_files=current, firestore_client=client, skip_unchanged=True
    )
    assert result == (True if damaged else 'wake_pending')
    assert client.rows[ROW]['audio_files'] == [packed]


def test_matching_fingerprint_does_not_hide_damage(monkeypatch):
    file = conversations_db.create_audio_files_from_chunks('u', 'c', listed_chunks=[piece(START)])[0]
    broken = dict(file.model_dump(), chunk_spans='z1:bad')
    monkeypatch.setattr(rebuild, 'discover', lambda *a, **kw: ([broken], [], [file], True))
    monkeypatch.setattr(jobs, 'preflight_projection', lambda *a: True)
    writes = []
    monkeypatch.setattr(jobs, 'apply_projection', lambda u, c, payload, **kw: writes.append(payload) or True)
    assert rebuild.project_sync_playback('u', 'c', recording=False) == 'applied'
    assert writes == [{'audio_files': [file.model_dump()]}]


def test_open_repair_leaves_recording_marker_for_owed_wake(monkeypatch):
    monkeypatch.setattr(jobs, 'pending_version', lambda *_a: 'v1')
    monkeypatch.setattr(jobs, 'preflight_projection', lambda *_a: True)
    monkeypatch.setattr(jobs, 'retire_observed', lambda *a, **kw: pytest.fail('lost recording wake'))
    monkeypatch.setattr(rebuild, 'rebuild', lambda *_a: True)
    row = {'recording': True, 'audio_files': [{'id': 'part'}]}
    monkeypatch.setattr(conversations_db, 'get_conversation_raw_snapshot', lambda *a, **kw: row)
    assert playback_metadata._refresh('u', 'c') == row
