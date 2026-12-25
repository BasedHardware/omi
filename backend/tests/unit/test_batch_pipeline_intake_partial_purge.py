"""A conversation purge trims a shared capture_span intake instead of deleting it.

One upload's intake (``batch_pipeline_*_intakes/<job_id>``) lists units that
project into several conversations. Deleting the whole row when one of those
conversations is purged left the other conversations' units with no intake, and
spend admission looped on them. The purge now deletes the row only when every
unit is purged; otherwise it removes the purged units and everything the row
keeps about them, in one transaction, and recomputes the derived total.
"""

from __future__ import annotations

import ast
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from database import batch_pipeline_purge as purge
from database.batch_pipeline_privacy import privacy_owner_key
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils.batch_pipeline import frame_outcomes, upload_originals

BACKEND = Path(__file__).resolve().parents[2]
NS = 'batch_pipeline_prod'
UID = 'synthetic-owner'
KEY = privacy_owner_key(UID)
PURGED, SURVIVOR, OTHER = 'seg-purged-unit', 'seg-survivor-b', 'seg-survivor-c'
PURGED_URI = 'gs://synthetic/result-of-the-purged-unit'


def shared_intake() -> dict:
    """An intake as accept_upload writes it, with every per-unit field populated."""
    return {
        'owner_id': UID,
        'owner_key': KEY,
        'content_id': 'content',
        'conversation_id': None,
        'segment_ids': [PURGED, SURVIVOR, OTHER],
        'total_units': 3,
        'total_files': 2,
        'total_audio_seconds': 95.0,
        'lane': 'backfill',
        'raw_capture_paths': ['raw/one', 'raw/two'],
        'repair_lineage': '{}',
        'wal_overlap_repair': {'cuts': {'0': [16000, 32000]}, 'ceiling': 30, 'per_file': False},
        'repair_languages': {
            PURGED: {'stt_language': 'de'},
            SURVIVOR: {'stt_language': 'en'},
            OTHER: {'stt_language': 'en'},
        },
        'language_receipts': {PURGED: {'receipt': 'purged-receipt'}, OTHER: {'receipt': 'kept'}},
        frame_outcomes.RUNS_FIELD: json.dumps(
            {PURGED: [['root-purged', 1, 0, 10, 0, 160]], SURVIVOR: [['root-b', 1, 10, 20, 0, 160]]},
            sort_keys=True,
            separators=(',', ':'),
        ),
        frame_outcomes.TEXT_FIELD: {
            PURGED: {'0': {'of': 1, 'uri': PURGED_URI, 'spans': [0, 5]}},
            SURVIVOR: {'0': {'of': 1, 'uri': 'gs://synthetic/result-b', 'spans': [1, 2]}},
        },
        'record_ranges': [{'start': 0, 'end': 40}, {'start': 40, 'end': 70}, {'start': 70, 'end': 95}],
        'record_partial_parent': PURGED,
        'usage_period': '2026-11',
    }


def test_intake_field_names_match_their_writers():
    assert purge.INTAKE_SEGMENT_JSON_MAP == frame_outcomes.RUNS_FIELD
    assert 'frame_outcome_text_v1' == frame_outcomes.TEXT_FIELD
    assert 'frame_outcome_text_v1' in purge.INTAKE_SEGMENT_MAPS


# Every key the upload intake writers put on the row, classified. A new per-unit field must be
# trimmed by the partial purge (or its writer moved off the shared row) before it lands here.
PER_UNIT_FIELDS = {
    'segment_ids',
    'total_audio_seconds',
    *purge.INTAKE_SEGMENT_MAPS,
    purge.INTAKE_SEGMENT_JSON_MAP,
    purge.INTAKE_SEGMENT_ALIGNED,
    'record_partial_parent',
}
UPLOAD_FIELDS = {
    'owner_id',
    'owner_key',
    'content_id',
    'conversation_id',  # None on capture_span intakes; a conversation intake is deleted whole
    'total_units',  # All that the upload came with. A purge leaves it, so the row shows that units went.
    'total_files',
    'lane',
    'raw_capture_paths',
    'repair_lineage',
    'wal_overlap_repair',  # Cut keys index the original decoded upload for exact re-upload.
    'usage_period',
    'release',
    'record_partial_generation',
    'record_partial_page',
    'record_partial_content',
    'server_batch_only',
}
WRITERS = ('utils/batch_pipeline/intake.py', 'utils/batch_pipeline/record_partial.py', 'utils/batch_pipeline/live.py')


def _intake_literal_keys(path: str) -> set[str]:
    keys: set[str] = set()
    for node in ast.walk(ast.parse((BACKEND / path).read_text())):
        literal = None
        if isinstance(node, ast.keyword) and node.arg == 'intake' and isinstance(node.value, ast.Dict):
            literal = node.value
        elif (
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == 'intake' for target in node.targets)
            and isinstance(node.value, ast.Dict)
        ):
            literal = node.value
        if literal is None:
            continue
        for key, value in zip(literal.keys, literal.values):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                keys.add(key.value)
            elif isinstance(key, ast.Name):
                keys.add(key.id)
            elif key is None:
                # ``**({'usage_period': ...} if ... else {})`` spreads literal keys.
                for inner in ast.walk(value):
                    if isinstance(inner, ast.Dict):
                        keys.update(
                            k.value for k in inner.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)
                        )
    return keys


@pytest.mark.parametrize('path', WRITERS)
def test_every_intake_writer_field_is_classified_for_the_partial_purge(path):
    keys = _intake_literal_keys(path)
    assert 'segment_ids' in keys
    # SOURCE_FIELD (live.py) is the upload's source attestation, not a unit's.
    unclassified = keys - PER_UNIT_FIELDS - UPLOAD_FIELDS - {'SOURCE_FIELD'}
    assert unclassified == set()


def test_trimmed_intake_drops_every_trace_of_the_purged_unit_and_recomputes_the_total():
    intake = shared_intake()
    trimmed = purge.trimmed_intake(intake, {PURGED}, {SURVIVOR: 30.0, OTHER: 25.0})
    assert trimmed['segment_ids'] == [SURVIVOR, OTHER]
    assert trimmed['total_audio_seconds'] == 55.0
    assert trimmed['repair_languages'] == {SURVIVOR: {'stt_language': 'en'}, OTHER: {'stt_language': 'en'}}
    assert trimmed['language_receipts'] == {OTHER: {'receipt': 'kept'}}
    assert json.loads(trimmed[frame_outcomes.RUNS_FIELD]) == {SURVIVOR: [['root-b', 1, 10, 20, 0, 160]]}
    assert trimmed[frame_outcomes.TEXT_FIELD] == {
        SURVIVOR: {'0': {'of': 1, 'uri': 'gs://synthetic/result-b', 'spans': [1, 2]}}
    }
    assert trimmed['record_ranges'] == [{'start': 40, 'end': 70}, {'start': 70, 'end': 95}]
    assert 'record_partial_parent' not in trimmed
    serialized = json.dumps(trimmed, default=str)
    for trace in (PURGED, PURGED_URI, 'root-purged', 'purged-receipt', "'de'", '"de"'):
        assert trace not in serialized
    # Upload-level fields describe the shared upload and stay as they were.
    for field in (
        'owner_id',
        'owner_key',
        'content_id',
        'total_units',
        'total_files',
        'lane',
        'raw_capture_paths',
        'usage_period',
        'wal_overlap_repair',
    ):
        assert trimmed[field] == intake[field]
    assert intake == shared_intake()  # the input row is not mutated


def test_trimmed_intake_drops_unreadable_or_misaligned_per_unit_data():
    intake = {
        **shared_intake(),
        'repair_languages': 'not-a-map',
        frame_outcomes.RUNS_FIELD: '{not json',
        'record_ranges': [{'start': 0, 'end': 1}],
    }
    trimmed = purge.trimmed_intake(intake, {PURGED}, {})
    assert 'repair_languages' not in trimmed
    assert frame_outcomes.RUNS_FIELD not in trimmed
    assert 'record_ranges' not in trimmed
    # A survivor whose job is gone contributes nothing to the admission total.
    assert trimmed['total_audio_seconds'] == 0


def _client(intake: dict, *, jobs: dict[str, dict] | None = None) -> StrictFirestore:
    rows = {(f'{NS}_intakes', 'bp_shared'): intake}
    for segment, job in (jobs or {}).items():
        rows[(f'{NS}_jobs', segment)] = job
    return StrictFirestore(rows)


def _jobs(**durations) -> dict[str, dict]:
    return {segment: {'owner_key': KEY, 'duration_seconds': seconds} for segment, seconds in durations.items()}


def test_erase_intake_segments_trims_in_one_fenced_transaction(monkeypatch):
    refreshed = []
    monkeypatch.setattr(purge, 'mirror_refresh', lambda namespace, keys: refreshed.append((namespace, keys)))
    client = _client(shared_intake(), jobs={PURGED: {'duration_seconds': 40}, **_jobs(**{SURVIVOR: 30, OTHER: 25})})
    fenced = []
    reference = client.collection(f'{NS}_intakes').document('bp_shared')
    outcome = purge.erase_intake_segments(client, NS, reference, {PURGED}, fence=lambda tx: fenced.append(tx))
    assert outcome == 'trimmed'
    row = client.rows[(f'{NS}_intakes', 'bp_shared')]
    assert row['segment_ids'] == [SURVIVOR, OTHER]
    assert row['total_audio_seconds'] == 55.0
    assert PURGED not in json.dumps(row, default=str) and PURGED_URI not in json.dumps(row, default=str)
    # One transaction: the fence, the intake and the survivors' jobs are read before its single write.
    (transaction,) = client.transactions
    assert fenced == [transaction]
    assert [path for path, _ in transaction.sets] == [(f'{NS}_intakes', 'bp_shared')]
    assert transaction.deletes == []
    assert refreshed == [(NS, [('intakes', 'bp_shared')])]
    # A replay (crash after commit, resumed run) finds nothing left to erase.
    assert purge.erase_intake_segments(client, NS, reference, {PURGED}) is None
    assert client.rows[(f'{NS}_intakes', 'bp_shared')] == row


def test_erase_intake_segments_writes_nothing_once_authority_is_lost(monkeypatch):
    monkeypatch.setattr(purge, 'mirror_refresh', lambda *a: None)
    client = _client(shared_intake(), jobs=_jobs(**{SURVIVOR: 30, OTHER: 25}))
    reference = client.collection(f'{NS}_intakes').document('bp_shared')

    def lost(transaction):
        raise RuntimeError('purge run superseded')

    with pytest.raises(RuntimeError, match='superseded'):
        purge.erase_intake_segments(client, NS, reference, {PURGED}, fence=lost)
    assert client.rows[(f'{NS}_intakes', 'bp_shared')] == shared_intake()


@pytest.mark.parametrize('files', [{purge.INTAKE_ORIGINALS_LINKED: True}, {'raw_capture_paths': []}])
def test_erase_intake_segments_deletes_the_row_when_no_unit_survives(monkeypatch, files):
    monkeypatch.setattr(purge, 'mirror_refresh', lambda *a: None)
    client = _client({**shared_intake(), **files})
    reference = client.collection(f'{NS}_intakes').document('bp_shared')
    assert purge.erase_intake_segments(client, NS, reference, {PURGED, SURVIVOR, OTHER}) == 'deleted'
    assert (f'{NS}_intakes', 'bp_shared') not in client.rows
    assert purge.erase_intake_segments(client, NS, reference, {PURGED}) is None


def test_erase_intake_segments_leaves_the_row_whose_files_still_wait_for_their_links(monkeypatch):
    """The caller saw other units on it. They are gone by now, and with this row goes the only list of the files."""
    monkeypatch.setattr(purge, 'mirror_refresh', lambda *a: None)
    client = _client(shared_intake())
    reference = client.collection(f'{NS}_intakes').document('bp_shared')
    assert purge.erase_intake_segments(client, NS, reference, {PURGED, SURVIVOR, OTHER}) == 'unlinked'
    assert client.rows[(f'{NS}_intakes', 'bp_shared')] == shared_intake()


@pytest.mark.parametrize('first, last', [(None, {'c1'}), ({'c1'}, None), (None, None)])
def test_a_unit_that_cannot_say_where_it_went_stays_on_the_note(monkeypatch, first, last):
    monkeypatch.setattr(purge, 'mirror_refresh', lambda *a: None)
    client = _client(shared_intake())
    reference = client.collection(f'{NS}_intakes').document('bp_shared')
    for unit, used in ((PURGED, first), (OTHER, last)):
        assert purge.erase_intake_segments(client, NS, reference, {unit}, also_used_by=used) == 'trimmed'
    row = client.rows[(f'{NS}_intakes', 'bp_shared')]
    assert row[purge.INTAKE_ORIGINALS_USED_BY] is None and purge.noted_users(row, ()) is None


@pytest.mark.parametrize(
    'segments, scope',
    [({'x'}, None), ({PURGED}, 'some'), ({PURGED, SURVIVOR}, 'some'), ({PURGED, SURVIVOR, OTHER, 'x'}, 'all')],
)
def test_intake_purge_scope(segments, scope):
    assert purge.intake_purge_scope(shared_intake(), segments) == scope
    assert purge.intake_purge_scope({'segment_ids': []}, segments) is None


# --- purge_batch_owner: the conversation scope trims, the full-owner scope is unchanged ---


class _Deletable(StrictFirestoreDocument):
    """The owner purge's plain ``reference.delete()`` for a whole row; transactions stay strict."""

    def delete(self, *args, **kwargs):
        self._database.rows.pop(self.path, None)


def _owner_plane(monkeypatch, jobs: dict[str, dict], intake: dict) -> StrictFirestore:
    rows = {(f'{NS}_intakes', 'bp_shared'): intake}
    for segment, job in jobs.items():
        rows[(f'{NS}_jobs', segment)] = {'owner_key': KEY, 'owner_id': UID, **job}
    for cid in ('c1', 'c2', 'c3'):
        rows[('users', UID, 'deleted_conversations', cid)] = {'conversation_id': cid}
    client = StrictFirestore(rows)
    deleted_jobs = []

    def owner_documents(_client, namespace, table, key, *, after=None):
        if after is not None or namespace != NS:
            return []
        snapshots = []
        for path, row in sorted(client.rows.items()):
            if path[0] == f'{namespace}_{table}' and len(path) == 2 and row.get('owner_key') == key:
                reference = _Deletable(client, path)
                snapshots.append(SimpleNamespace(id=path[1], reference=reference, to_dict=lambda row=row: dict(row)))
        return snapshots

    def delete_job(_client, namespace, snapshot, *, retain_ordering, fence=None):
        deleted_jobs.append((snapshot.id, retain_ordering))
        client.rows.pop((f'{namespace}_jobs', snapshot.id), None)

    monkeypatch.setattr(purge.queries, 'owner_documents', owner_documents)
    monkeypatch.setattr(purge.queries, 'artifacts_by_owner_id', lambda *a, **k: [])
    monkeypatch.setattr(purge, '_delete_job', delete_job)
    monkeypatch.setattr(purge, '_erase_result', lambda _client, _namespace, row: client.rows.pop(row.reference.path))
    monkeypatch.setattr(purge, 'begin_privacy_purge', lambda *a, **k: (1, datetime(2026, 1, 1, tzinfo=timezone.utc)))
    monkeypatch.setattr(purge, 'finish_privacy_purge', lambda *a, **k: None)
    monkeypatch.setattr(purge, '_purge_owner_fairness', lambda *a, **k: None)
    monkeypatch.setattr(purge, 'purge_jobstore_owner', lambda *a, **k: 0)
    monkeypatch.setattr(purge, 'mirror_refresh', lambda *a, **k: None)
    client.deleted_jobs = deleted_jobs  # type: ignore[attr-defined]
    client.linked = []  # type: ignore[attr-defined]

    def link(_uid, paths, conversation_ids):
        assert (f'{NS}_intakes', 'bp_shared') in client.rows, 'the only list of these files is gone already'
        client.linked.append((paths, conversation_ids))

    monkeypatch.setattr(upload_originals, 'link', link)
    return client


def result_of(segment: str) -> dict:
    return {'owner_key': KEY, 'owner_id': UID, 'segment_id': segment}


def _purge(client, conversation_id):
    return purge.purge_batch_owner(
        UID, firestore_client=client, conversation_id=conversation_id, namespaces=[NS], delete_uri=lambda *a: None
    )


def test_conversation_purge_keeps_a_shared_intake_for_the_other_conversations_units(monkeypatch):
    """(a) The shared intake survives; the purged unit, its per-unit data and its seconds are gone."""
    client = _owner_plane(
        monkeypatch,
        {
            PURGED: {'conversation_id': 'c1', 'duration_seconds': 40},
            SURVIVOR: {'conversation_id': 'c2', 'duration_seconds': 30},
            OTHER: {'conversation_id': 'c3', 'duration_seconds': 25},
        },
        shared_intake(),
    )
    _purge(client, 'c1')
    assert client.deleted_jobs == [(PURGED, True)]
    row = client.rows[(f'{NS}_intakes', 'bp_shared')]
    assert row['segment_ids'] == [SURVIVOR, OTHER]
    assert row['total_audio_seconds'] == 55.0
    for trace in (PURGED, PURGED_URI, 'root-purged', 'purged-receipt'):
        assert trace not in json.dumps(row, default=str)
    assert (f'{NS}_jobs', SURVIVOR) in client.rows and (f'{NS}_jobs', OTHER) in client.rows
    # The finish of the other units links the files. It also erases them if only the deleted one had speech in them.
    assert client.linked == [] and row[purge.INTAKE_ORIGINALS_USED_BY] == {'units': 1, 'conversations': ['c1']}


def test_a_trimmed_intake_names_who_else_needs_its_files(monkeypatch):
    """A merge purges its source's units too, and one unit's speech can have gone on in a second conversation."""
    client = _owner_plane(
        monkeypatch,
        {PURGED: {'conversation_id': 'c1'}, SURVIVOR: {'conversation_id': 'c2'}, OTHER: {'conversation_id': 'c3'}},
        shared_intake(),
    )
    used = lambda: client.rows[(f'{NS}_intakes', 'bp_shared')][purge.INTAKE_ORIGINALS_USED_BY]
    receipts = [{'conversation_id': cid} for cid in ('c2', 'next')]
    placed = {'projection_state': 'ready', 'projection': {**receipts[0], 'size_rollover_outputs': receipts}}
    client.rows[(f'{NS}_results', SURVIVOR)] = {**result_of(SURVIVOR), **placed}
    _purge(client, 'c1')
    assert used() == {'units': 1, 'conversations': ['c1']}
    _purge(client, 'c2')
    assert used() == {'units': 2, 'conversations': ['c1', 'c2', 'next']} and client.linked == []

    _purge(client, 'c3')
    assert (f'{NS}_intakes', 'bp_shared') not in client.rows
    assert client.linked == [(['raw/one', 'raw/two'], {'c1', 'c2', 'next', 'c3'})]


def test_a_purge_that_meets_another_one_on_the_last_unit_links_the_whole_upload(monkeypatch):
    jobs = {PURGED: {'conversation_id': 'c1'}, SURVIVOR: {'conversation_id': 'c2'}, OTHER: {'conversation_id': 'c2'}}
    client = _owner_plane(monkeypatch, jobs, shared_intake())
    went_on = [{'conversation_id': cid} for cid in ('c1', 'next')]
    placed = {'projection_state': 'ready', 'projection': {**went_on[0], 'size_rollover_outputs': went_on}}
    client.rows[(f'{NS}_results', PURGED)] = {**result_of(PURGED), **placed}
    trim, runs = purge.erase_intake_segments, iter(['c1'])

    def meets(*args, **kwargs):
        for cid in runs:
            _purge(client, cid)  # After this one read the row, and before it takes its units off.
        return trim(*args, **kwargs)

    monkeypatch.setattr(purge, 'erase_intake_segments', meets)
    _purge(client, 'c2')
    assert (f'{NS}_intakes', 'bp_shared') not in client.rows
    assert client.linked == [(['raw/one', 'raw/two'], {'c1', 'next', 'c2'})]


def test_conversation_purge_still_deletes_an_intake_whose_units_are_all_purged(monkeypatch):
    """(b) Every unit in the purged conversation: the intake is deleted exactly as before."""
    client = _owner_plane(
        monkeypatch,
        {segment: {'conversation_id': 'c1', 'duration_seconds': 30} for segment in (PURGED, SURVIVOR, OTHER)},
        shared_intake(),
    )
    monkeypatch.setattr(purge, 'erase_intake_segments', _never)
    _purge(client, 'c1')
    assert (f'{NS}_intakes', 'bp_shared') not in client.rows
    assert sorted(segment for segment, _ in client.deleted_jobs) == sorted([PURGED, SURVIVOR, OTHER])
    assert client.linked == [(['raw/one', 'raw/two'], {'c1'})]


def test_a_purge_that_is_repeated_after_the_jobs_went_still_names_the_conversation(monkeypatch):
    client = _owner_plane(monkeypatch, {}, {**shared_intake(), 'segment_ids': [PURGED], 'total_units': 1})
    placed = {'projection_state': 'ready', 'projection': {'conversation_id': 'c1'}}
    client.rows[(f'{NS}_results', PURGED)] = {**result_of(PURGED), **placed}
    _purge(client, 'c1')
    assert (f'{NS}_intakes', 'bp_shared') not in client.rows
    assert client.linked == [(['raw/one', 'raw/two'], {'c1'})]


def test_conversation_intake_matched_directly_is_deleted_whole(monkeypatch):
    intake = {**shared_intake(), 'conversation_id': 'c1'}
    client = _owner_plane(
        monkeypatch,
        {PURGED: {'conversation_id': 'c1'}, SURVIVOR: {'conversation_id': 'c2'}, OTHER: {'conversation_id': 'c2'}},
        intake,
    )
    monkeypatch.setattr(purge, 'erase_intake_segments', _never)
    _purge(client, 'c1')
    assert (f'{NS}_intakes', 'bp_shared') not in client.rows


def test_full_owner_purge_is_unchanged(monkeypatch):
    """(d) An owner purge matches every row: the shared intake and every unit are deleted, nothing is trimmed."""
    client = _owner_plane(
        monkeypatch,
        {
            PURGED: {'conversation_id': 'c1', 'duration_seconds': 40},
            SURVIVOR: {'conversation_id': 'c2', 'duration_seconds': 30},
            OTHER: {'conversation_id': 'c3', 'duration_seconds': 25},
        },
        shared_intake(),
    )
    monkeypatch.setattr(purge, 'erase_intake_segments', _never)
    deleted = _purge(client, None)
    assert (f'{NS}_intakes', 'bp_shared') not in client.rows
    assert sorted(client.deleted_jobs) == sorted((segment, False) for segment in (PURGED, SURVIVOR, OTHER))
    assert deleted == 4 and client.linked == []


def _never(*args, **kwargs):
    raise AssertionError('a whole-intake erasure must not trim')
