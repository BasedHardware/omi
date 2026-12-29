"""Reference ownership is checked locally, even with lake reads disabled."""

import ast
import inspect
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import conversations, conversations_v3, transcript_multipart, transcript_pointer
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_sync_cross_job_assignment import chunk, intake
from scripts import repair_live_archive
from utils.conversations.v3 import Conflict
from utils.other.object_lake import LakeObjectRef


def lake(cid, owner='owner'):
    digest = 'a' * 64
    return LakeObjectRef(
        'bucket', f'v1/spaces/{owner}/transcript/{cid}/{digest}', digest, 512, 'transcript', 1
    ).to_pointer_dict()


def manifest(cid):
    return {'format': transcript_multipart.FORMAT, 'conversation_id': cid, 'parts': ['a' * 64], 'tail': b'tail'}


@pytest.mark.parametrize('reference', [lake, manifest])
def test_own_reference_round_trips_without_io(reference, monkeypatch):
    monkeypatch.setattr(transcript_pointer, 'resolve_pointer', Mock(side_effect=AssertionError))
    row = {'id': 'card', 'transcript_segments': reference('card')}
    encoded = conversations.encode_conversation_for_write('owner', row)
    assert encoded['transcript_segments'] == row['transcript_segments']


@pytest.mark.parametrize(
    'kind,value',
    [
        ('lake', lake('foreign')),
        ('lake', lake('card', owner='foreign')),
        ('lake', {**lake('card'), 'key': 'v1/spaces/owner/transcript/card'}),
        ('lake', {**lake('card'), 'key': 3}),
        ('lake', lake('')),
        ('lake', {}),
        ('multipart', manifest('foreign')),
        ('multipart', manifest(None)),
        ('multipart', manifest('bad/id')),
        ('multipart', {k: v for k, v in manifest('card').items() if k != 'conversation_id'}),
    ],
)
def test_rejects_foreign_or_unparseable_references(kind, value, caplog):
    metric = transcript_pointer.reference_refusals.labels('prepare', kind)
    before = metric._value.get()
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch) as caught:
        conversations.encode_conversation_for_write('owner', {'id': 'card', 'transcript_segments': value})
    assert metric._value.get() == before + 1
    assert 'foreign' not in str(caught.value) + caplog.text


@pytest.mark.parametrize('reference', [lake, manifest])
def test_reference_requires_destination(reference):
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        conversations.encode_conversation_for_write('owner', {'transcript_segments': reference('card')})


@pytest.mark.parametrize(
    'writer,label',
    [
        (conversations.upsert_conversation_with_lifecycle, 'upsert'),
        (conversations.create_conversation_if_absent_with_lifecycle, 'create'),
        (conversations.persist_processing_result_with_lifecycle, 'processing'),
    ],
)
def test_lifecycle_refuses_before_transaction(writer, label, monkeypatch):
    client = Mock()
    monkeypatch.setattr(conversations, 'db', client)
    metric = transcript_pointer.reference_refusals.labels(label, 'lake')
    before = metric._value.get()
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        writer('owner', {'id': 'card', 'data_protection_level': 'standard', 'transcript_segments': lake('foreign')})
    assert not client.mock_calls
    assert metric._value.get() == before + 1


def test_archive_restore_checks_the_destination_before_staging_any_row():
    recording = SimpleNamespace(uid='owner', versions=dict, actions=[], version=1)
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        repair_live_archive.Recording.commit(
            recording,
            'undo',
            {'first': {}, 'card': {'id': 'foreign', 'transcript_segments': manifest('foreign')}},
            restore=True,
        )


def test_prepare_checks_the_path_even_when_the_payload_supplies_its_own_id():
    with pytest.raises(transcript_pointer.TranscriptReferenceMismatch):
        conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage]
            {'id': 'foreign', 'transcript_segments': manifest('foreign')}, 'owner', 'standard', conversation_id='card'
        )


def test_builder_parks_a_foreign_cached_encoding(monkeypatch):
    monkeypatch.setattr(conversations_v3, 'multipart_transcript_write_enabled', lambda uid: False)
    monkeypatch.setattr(conversations_v3, 'encrypt', lambda data, uid: b'cache')
    row = {'id': 'card', 'status': 'completed', 'transcript_segments': []}
    prior = dict(row)
    row[conversations_v3.CHECKED_ENCODING] = {**row, 'transcript_segments': lake('foreign')}
    client = StrictFirestore()
    with pytest.raises(Conflict, match='recording_decode_unavailable'):
        conversations_v3.commit_projection('owner', 'token', {}, {'card': prior}, [row], {}, firestore_client=client)
    assert not client.rows


def test_record_replacement_encodes_for_the_document_path():
    store = StrictFirestore()
    original = dict(chunk('stale', 1000), record_lane_owner='batch_live_v1')
    original['transcript_segments'][0]['id'] = 'old'
    key = ('users', 'u', 'conversations', 'live')
    store.rows[key] = original
    incoming = chunk('replacement', 1000)
    incoming['transcript_segments'][0]['id'] = 'new'
    incoming['_batch_replace_live'] = {'start': 1000, 'end': 1010}
    intake(store, incoming, target_id='live')
    assert store.rows[key]['id'] == 'live'


WRITER_CALLS = (b'require_own_reference', b'count_reference_mismatch', b'_prepare_conversation_for_write')


def _writers(path):
    """The writer labels one module passes. A label that is not a literal must be a plain ``writer`` argument."""
    source = path.read_bytes()
    if not any(name in source for name in WRITER_CALLS):
        return
    for call in (node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call)):
        name = getattr(call.func, 'attr', getattr(call.func, 'id', None))
        prepares = any(
            getattr(node, 'attr', getattr(node, 'id', None)) == '_prepare_conversation_for_write'
            for node in (call.func, *call.args[:1])
        )
        given = [word.value for word in call.keywords if word.arg == 'writer']
        if name in {'require_own_reference', 'count_reference_mismatch'}:
            given = given or [call.args[3]]
        elif not prepares:
            continue
        for value in given:
            if isinstance(value, ast.Constant):
                yield value.value
            else:
                assert isinstance(value, ast.Name) and value.id == 'writer', f'{path}:{value.lineno}: use a literal'


@pytest.mark.slow  # parses every module that names a writer; over the fast-unit CPU limit
def test_every_service_writer_has_its_series():
    backend = Path(transcript_pointer.__file__).parents[1]
    # Tests and command line tools have no scraped process.
    skipped = {'tests', 'testing', 'scripts'}
    paths = [
        path
        for path in backend.rglob('*.py')
        if not any(part in skipped or part.startswith('.') for part in path.relative_to(backend).parts)
    ]
    assert {backend / 'routers/review.py', backend / 'database/conversations.py'} <= set(paths)
    signature = inspect.signature(conversations._prepare_conversation_for_write)
    used = {signature.parameters['writer'].default}
    for path in paths:
        used.update(_writers(path))
    assert used == set(transcript_pointer.REFERENCE_WRITERS)

    samples = {
        (sample.labels['writer'], sample.labels['kind'])
        for family in transcript_pointer.reference_refusals.collect()
        for sample in family.samples
        if sample.name == 'omi_transcript_reference_refusals_total'
    }
    assert samples >= set(product(transcript_pointer.REFERENCE_WRITERS, transcript_pointer.REFERENCE_KINDS))
