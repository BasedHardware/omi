"""The redrive tool accepts only reviewed, unchanged, permitted conversations, and never prints an id."""

# test-fidelity: allow patches of the stores around the tool only; its emulator test runs the real ones

import base64
import hashlib
import json
import logging
import os
import re
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from config.record_wal_duplicate import MERGE_TARGET_FIELD, RETAINED_DONORS_FIELD
from database.conversation_batch_purge_jobs import erasure_job_id
from database.conversations_v3 import AUDIO_PURGE_DONORS_FIELD, AUDIO_PURGE_GO_SOURCES_FIELD
from database.go_conversation_purge import GO_SESSION_BINDING
from database.legal_holds import LegalHoldActive, LegalHoldAuthorityUnavailable
from models.product_memory import MemoryItemStatus
from scripts import redrive_failed_conversation_deletes as tool

READ_CANONICAL = 'utils.memory.product_memory_read_service.fetch_authoritative_product_memory_items_for_source'
UID, CID, SECOND = 'synthetic-owner-000000000001', 'synthetic-conversation-1', 'synthetic-conversation-2'
OTHER, NOBODY = 'synthetic-owner-000000000002', 'synthetic-owner-000000000009'
OWN_KEY, OTHER_KEY = (hashlib.sha256(one.encode()).hexdigest() for one in (UID, OTHER))
MARKED = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
REVIEWED = MARKED + timedelta(days=2)
KNOWN_SINCE = MARKED - timedelta(days=30)
PLACE = ['--originals-bucket', 'demo-originals', '--writes-known-since', KNOWN_SINCE.isoformat()]
SPOKEN = {'created_at': MARKED - timedelta(minutes=9), 'finished_at': MARKED - timedelta(minutes=5)}
TASK_TIMES = ['created_at', 'updated_at', 'completed_at']
CLAIMS = 'processing_retry_claims'
MARKER, ROW = f'users/{UID}/deleted_conversations/{CID}', f'users/{UID}/conversations/{CID}'
JOB = f'conversation_erasure_jobs/{erasure_job_id(UID, CID)}'
PURGES, REC = 'conversation_batch_purge_jobs', 'synthetic-recording-1'
RECORDING = f'users/{UID}/conversations/{REC}'
# Which queries the tool may ask of the database, by collection.
QUERIES = {
    'action_items': [('conversation_id', CID), ('conversation_id', SECOND)],
    'conversations': [('sync_merged_into', CID), ('sync_merged_into', SECOND), ('v3_audio_purge_pending', True)],
    PURGES: [('conversation_id', CID)],
}


def requested(data, paths):
    """Like Firestore, only what was asked for."""
    found = {}
    for path in paths:
        name, _, inner = path.partition('.')
        if not inner and name in data:
            found[name] = data[name]
        elif inner and isinstance(data.get(name), dict) and inner in data[name]:
            found.setdefault(name, {})[inner] = data[name][inner]
    return found


class FakeStore:
    project, _database = 'demo-redrive', '(default)'

    def __init__(self, docs):
        self.docs, self.written, self.created = docs, {}, {}

    def collection(self, name):
        return FakeRef(self, name)


class FakeRef:
    match = None
    count = 2  # a query must set its own limit; the claims of one conversation are read without one

    def __init__(self, store, path):
        self.store, self.path = store, path

    def document(self, name):
        return FakeRef(self.store, f'{self.path}/{name}')

    collection = document

    def get(self, field_paths=None):
        data = self.store.docs.get(self.path)
        if data is not None and field_paths is not None:
            data = requested(data, field_paths)
        before = MARKED - timedelta(days=1)
        return SimpleNamespace(
            exists=data is not None,
            to_dict=lambda: data,
            update_time=self.store.written.get(self.path, before),
            create_time=self.store.created.get(self.path, before - timedelta(hours=1)),
        )

    def where(self, *, filter):
        name = self.path.rpartition('/')[2]
        assert filter.op_string == '==' and (filter.field_path, filter.value) in QUERIES[name]
        if name == 'action_items':
            self.count = None
        else:
            self.match = (filter.field_path, filter.value)
        return self

    def select(self, fields):
        self.fields = fields
        return self

    def limit(self, count):
        self.count = count
        return self

    def stream(self):
        if self.match:
            field, value = self.match
            paths = [path for path, row in self.store.docs.items() if row and row.get(field) == value]
            inside = [path for path in paths if path.rpartition('/')[0] == self.path]
            return [FakeRef(self.store, path).get(self.fields) for path in inside][: self.count]
        assert self.count and self.path.endswith(('/action_items', f'/{CID}/{CLAIMS}', f'/{SECOND}/{CLAIMS}'))
        return [
            self.document(name).get(self.fields) for name in ('t1', 't2') if f'{self.path}/{name}' in self.store.docs
        ][: self.count]


INDEXES = json.loads((Path(__file__).parents[3] / 'firestore.indexes.json').read_text())


def indexed(group, field):
    """Whether Firestore keeps the index that a query on this one field needs. The closest exemption counts."""
    exempt = {
        one['fieldPath']: not one['indexes'] for one in INDEXES['fieldOverrides'] if one['collectionGroup'] == group
    }
    names = field.split('.')
    paths = ['.'.join(names[:end]) for end in range(len(names), 0, -1)]
    return not next((exempt[path] for path in paths if path in exempt), False)


def value_at(row, path):
    for name in path.split('.'):
        row = row.get(name) if isinstance(row, dict) else None
    return row


class FakeTable:
    """One batch table. It answers only queries that production has an index for."""

    MATCH = {
        '==': lambda value, wanted: value == wanted,
        'in': lambda value, wanted: value in wanted,
        'array_contains_any': lambda value, wanted: isinstance(value, list) and any(one in wanted for one in value),
        '>=': lambda value, wanted: value is not None and value >= wanted,
        '<=': lambda value, wanted: value is not None and value <= wanted,
    }

    def __init__(self, group, rows, seen, filters=(), order=()):
        self.group, self.rows, self.seen, self.filters, self.order = group, rows, seen, filters, order

    def where(self, *, filter):
        assert filter.op_string not in ('in', 'array_contains_any') or 0 < len(filter.value) <= 30
        return FakeTable(self.group, self.rows, self.seen, (*self.filters, filter), self.order)

    def order_by(self, field):
        return FakeTable(self.group, self.rows, self.seen, self.filters, (*self.order, field))

    def document(self, name):
        return SimpleNamespace(table=self, id=name)

    def snapshot(self, name):
        row = self.rows.get(name)
        # A real row has these. Here a case leaves out what it is not about.
        plain = {'owner_key': OWN_KEY, 'merge_pending': False, 'capture_at': SPOKEN['created_at'].timestamp()}
        shown = None if row is None else {'owner_key': OWN_KEY, **row}
        return SimpleNamespace(id=name, to_dict=lambda: shown, searched={**plain, **(row or {})})

    def stream(self):
        fields = list(dict.fromkeys([*(one.field_path for one in self.filters), *self.order]))
        if len(fields) == 1:
            assert indexed(self.group, fields[0]), f'no index for {fields[0]} of {self.group}'
        else:
            composites = [one for one in INDEXES['indexes'] if one['collectionGroup'] == self.group]
            wanted = [*fields, '__name__']
            assert wanted in [[field['fieldPath'] for field in one['fields']] for one in composites]
        found = [
            one
            for one in map(self.snapshot, sorted(self.rows))
            if all(
                self.MATCH[rule.op_string](value_at(one.searched, rule.field_path), rule.value) for rule in self.filters
            )
        ]
        self.seen.update(one.id for one in found)
        return found


class FakeDataPlane:
    project = 'demo-batch'

    def __init__(self, batch):
        self.batch, self.seen = batch, set()

    def collection(self, group):
        namespace, table = re.fullmatch('(batch_pipeline_(?:prod|dev))_(.+)', group).groups()
        return FakeTable(group, self.batch.get((namespace, table), {}), self.seen)

    def get_all(self, documents):
        self.seen.update(one.id for one in documents)
        return [one.table.snapshot(one.id) for one in documents]


class FakeBucket:
    """The stored files of all accounts: name, metadata, and whether a newer version replaced it."""

    def __init__(self):
        self.files, self.lists = [], []

    def list_blobs(self, *, prefix, versions=False):
        self.lists.append(prefix)
        return [
            SimpleNamespace(name=name, metadata=metadata)
            for name, metadata, *old in self.files
            if name.startswith(prefix) and (versions or not old)
        ]


@pytest.fixture
def world(monkeypatch, tmp_path):
    store = FakeStore({MARKER: {'deleted_at': MARKED}, ROW: SPOKEN})
    held, accepted = set(), []

    def permitted(uid):
        if uid in held:
            raise LegalHoldActive('held')

    monkeypatch.setattr(tool, 'runtime_client', lambda: store)
    canonical, history = [], []
    monkeypatch.setattr(tool, 'live_history', lambda client, uid: list(history))
    monkeypatch.setattr(
        READ_CANONICAL,
        lambda uid, cid, *, db_client: list(canonical),
    )
    monkeypatch.setattr('database.account_deletion_marker.account_deletion_firestore_client', lambda: store)
    batch, bucket = {}, FakeBucket()
    data_plane = FakeDataPlane(batch)

    def rows(client, namespace, table, key, *, after=None):
        """Two rows a page, as the batch purge reads them."""
        assert client is data_plane and key in (OWN_KEY, OTHER_KEY) and table not in tool.LARGE_TABLES
        found = sorted(batch.get((namespace, table), {}).items()) if key != OTHER_KEY else []
        found = [(name, row) for name, row in found if after is None or name > after.id]
        return [SimpleNamespace(id=name, to_dict=lambda row=row: row) for name, row in found[:2]]

    monkeypatch.setattr('database._client.get_data_plane_firestore_client', lambda: data_plane)
    monkeypatch.setattr('database.batch_pipeline_privacy_queries.owner_documents', rows)
    monkeypatch.setattr('utils.other.storage.get_private_cloud_sync_bucket', lambda: bucket)
    monkeypatch.setattr('utils.other.storage.private_cloud_sync_bucket', 'demo-originals')
    monkeypatch.setenv('OMI_FIRESTORE_DATA_PLANE_PROJECT', 'demo-batch')
    monkeypatch.setattr('database.legal_holds.assert_account_deletion_permitted', permitted)
    monkeypatch.setattr('utils.conversations.deletion_batch_purge.accepts_conversation_deletes', lambda: True)
    monkeypatch.setattr(
        'database.conversation_tombstones.accept_deletion',
        lambda uid, cid, *, expected_exists, reviewed: accepted.append((uid, cid, expected_exists, reviewed)),
    )

    def write(name, text, mode=0o600):
        path = tmp_path / name
        path.write_text(text)
        path.chmod(mode)
        return str(path)

    def targets(*changes):
        base = {
            'uid': UID,
            'conversation_id': CID,
            'marked_at': MARKED.isoformat(),
            'reviewed_at': REVIEWED.isoformat(),
            'mode': 'cascade',
            'cleared': [],
        }
        return write('targets.json', json.dumps([{**base, **change} for change in changes or ({},)]))

    write('exclusions.csv', f'uid,reason\n{OTHER},dispute\n')
    write('protected.json', json.dumps({'accounts': {OTHER: 1}}))

    write('cleared.txt', f'{UID}\n{OTHER}\n')

    def run(*extra, exclusion_ids=1, protected_ids=1, cleared_ids=2):
        lists = ['--exclusions', str(tmp_path / 'exclusions.csv'), '--protected', str(tmp_path / 'protected.json')]
        lists += ['--exclusion-ids', str(exclusion_ids), '--protected-ids', str(protected_ids)]
        if cleared_ids is not None:
            lists += ['--cleared-accounts', str(tmp_path / 'cleared.txt'), '--cleared-account-ids', str(cleared_ids)]
        return tool.main(['--targets', str(tmp_path / 'targets.json'), *PLACE, *lists, *extra])

    targets()
    return SimpleNamespace(
        store=store,
        held=held,
        accepted=accepted,
        write=write,
        targets=targets,
        run=run,
        folder=tmp_path,
        canonical=canonical,
        history=history,
        batch=batch,
        seen=data_plane.seen,
        bucket=bucket,
    )


def digest(capsys):
    return capsys.readouterr().out.split('digest=')[1].split()[0]


def states(capsys):
    return counts(capsys)[0]


def counts(capsys):
    """The counts per state and per sign."""
    out = capsys.readouterr().out
    return [json.loads(out.split(f'{name}=')[1].splitlines()[0]) for name in ('states', 'signs')]


SPANS = [{'conversation_id': SECOND}, {'conversation_id': CID}]


def test_check_is_read_only_and_prints_no_id(world, capsys):
    assert world.run() == 0
    out = capsys.readouterr().out
    assert 'states={"ready": 1}\nsigns={}\n' in out and 'people=1\n' in out
    assert 'batch_project=demo-batch\n' in out
    assert UID not in out and CID not in out
    assert world.run('--confirm', out.split('digest=')[1].split()[0]) == 0  # only --execute accepts anything
    assert world.accepted == []


@pytest.mark.parametrize(
    'docs, expected',
    [
        ({ROW: None}, 'erased'),
        ({ROW: None, JOB: {}}, 'accepted_not_finished'),
        ({ROW: None, f'{PURGES}/a': {'conversation_id': CID, 'uid': UID}}, 'accepted_not_finished'),
        ({ROW: None, f'{PURGES}/a': {'conversation_id': CID, 'go_owner': UID}}, 'accepted_not_finished'),
        ({ROW: None, f'{PURGES}/a': {'conversation_id': CID, 'uid': OTHER}}, 'erased'),
        ({ROW: None, f'{PURGES}/a': {'conversation_id': SECOND, 'uid': UID}}, 'erased'),
        ({ROW: None, RECORDING: {'v3_audio_purge_pending': True, 'deleted_spans': SPANS}}, 'accepted_not_finished'),
        ({ROW: None, RECORDING: {'v3_audio_purge_pending': False, 'deleted_spans': SPANS}}, 'erased'),
        ({ROW: None, RECORDING: {'v3_audio_purge_pending': True, 'deleted_spans': SPANS[:1]}}, 'erased'),
        ({ROW: None, RECORDING: {'v3_audio_purge_pending': True}}, 'erased'),
        ({ROW: {'deleted': True}, JOB: {}}, 'accepted'),
        ({ROW: {'deleted': True}}, 'accepted_without_job'),
        ({ROW: {'sync_merged_into': 'survivor'}}, 'merged'),
        ({ROW: {'status': 'merging', 'merge_job_id': 'job'}}, 'merged'),
        ({ROW: {**SPOKEN, 'sync_merged_from': ['donor']}}, 'has_merged_sources'),
        ({ROW: {**SPOKEN, 'v3_refined': True}}, 'has_merged_sources'),
        ({ROW: {**SPOKEN, 'external_data': {'merge_metadata': {'any': 1}}}}, 'has_merged_sources'),
        ({ROW: {**SPOKEN, 'external_data': {'other': 1}}}, 'ready'),
        ({MARKER: {'deleted_at': MARKED, 'has_merged_sources': True}}, 'has_merged_sources'),
        ({f'users/{UID}/conversations/donor': {'sync_merged_into': CID}}, 'has_merged_sources'),
        ({f'users/{UID}/conversations/donor': {'sync_merged_into': 'another'}}, 'ready'),
        ({f'users/{OTHER}/conversations/donor': {'sync_merged_into': CID}}, 'ready'),
        ({JOB: {}}, 'job_already_owed'),
        ({MARKER: None}, 'no_marker'),
        ({MARKER: {'deleted_at': MARKED + timedelta(seconds=1)}}, 'marker_changed'),
        ({f'account_deletions/{UID}': {'wipe_status': 'pending_deletion'}}, 'account_deletion'),
        ({f'account_deletions/{UID}': {'wipe_status': 'in_progress'}}, 'account_deletion'),
        ({f'account_deletions/{UID}': {'wipe_status': 'an-unknown-value'}}, 'account_deletion'),
        ({f'account_deletions/{UID}': {'wipe_status': 'cancelled'}}, 'ready'),
        (
            {ROW: {**SPOKEN, 'structured': {'events': [{'created': False}], 'action_items': [{'completed': True}]}}},
            'ready',
        ),
    ],
)
def test_only_an_untouched_failed_delete_is_ready(world, capsys, docs, expected):
    world.store.docs.update(docs)
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    assert world.run() == 0
    assert states(capsys) == {expected: 1}


OWN = {'conversation_id': CID, 'start': MARKED, 'end': MARKED}


@pytest.mark.parametrize(
    'fields, expected',
    [
        ({'recording': True, 'claims': [{**OWN, 'conversation_id': SECOND}]}, 'feeds_other_conversations'),
        ({'recording': True, 'claims': []}, 'feeds_other_conversations'),
        ({'recording': True, 'claims': [OWN]}, 'feeds_other_conversations'),
        ({'claims': [OWN, {**OWN, 'conversation_id': SECOND}]}, 'feeds_other_conversations'),
        ({'recording': True, 'sync_merged_from': ['donor']}, 'feeds_other_conversations'),
        *[({'recording': odd}, 'feeds_other_conversations') for odd in ('false', '', 1, [], {})],
        *[
            ({'claims': odd}, 'feeds_other_conversations')
            for odd in ('', {}, 0, False, {CID: 1}, [CID], [None], [{}], [{'conversation_id': None}])
        ],
        ({'recording': False, 'claims': [OWN]}, 'ready'),
        ({'recording': None, 'claims': None}, 'ready'),
        ({'v3_derived': True, 'v3_recording_ids': ['recording'], 'claims': []}, 'ready'),
    ],
)
def test_a_recording_that_other_conversations_play_is_never_ready(world, capsys, fields, expected):
    world.store.docs[ROW] = {**SPOKEN, **fields}
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    world.run()
    assert counts(capsys) == [{expected: 1}, {}]


TASK = f'users/{UID}/action_items/t1'
RETRIED = f'{ROW}/{CLAIMS}/t1'
# Written out here, so a field that leaves the shared list fails.
EDITS = [
    *('user_title', 'user_overview', 'user_corrections', 'has_transcript_corrections', 'transcript_correction_overlay'),
    *('manual_speaker_assignments', 'starred', 'folder_user_set', 'photos', 'has_photos', 'sync_relevance_user_kept'),
    *('v3_claims_transferred_to', 'user_action_items_revision', 'user_events_revision', 'updated_at'),
]
UNSTAMPED = ['calendar_event', 'capture_group_exclusions']
LATER = MARKED + timedelta(microseconds=1)
OLD_WRITE = KNOWN_SINCE - timedelta(days=3)


# What an empty and a filled list of corrections look like once stored (``conversations._protect_json_value``).
EMPTY, FILLED = (zlib.compress(json.dumps(value).encode()) for value in ([], [{'original': 'a', 'corrected': 'b'}]))


@pytest.mark.parametrize(
    'docs, written, signs',
    [
        ({}, {ROW: LATER}, ['row_written']),
        ({ROW: {**SPOKEN, 'finished_at': LATER}}, {}, ['new_speech']),
        ({ROW: {**SPOKEN, 'created_at': LATER}}, {}, ['new_speech']),
        ({ROW: {'finished_at': SPOKEN['finished_at']}}, {}, ['new_speech']),
        ({ROW: {}}, {}, ['new_speech']),
        ({ROW: {**SPOKEN, 'structured': {'events': [{}, {'created': True}]}}}, {}, ['event_confirmed']),
        *[
            ({ROW: {**SPOKEN, 'structured': {'action_items': [{}, {name: value}]}}}, {}, ['task_changed'])
            for name in TASK_TIMES
            for value in (LATER, 'yesterday', 0)
        ],
        ({ROW: {**SPOKEN, 'visibility': 'shared'}}, {}, ['visibility']),
        *[({ROW: {**SPOKEN, name: 'set'}}, {}, [name]) for name in EDITS],
        (
            {ROW: {**SPOKEN, 'user_corrections': FILLED, 'user_corrections_compressed': True}},
            {},
            ['user_corrections'],
        ),
        ({ROW: {**SPOKEN, 'user_corrections': EMPTY}}, {}, ['user_corrections']),  # not readable without its flag
        ({TASK: {}}, {TASK: LATER}, ['task_changed']),
        ({TASK: {'created_at': MARKED - timedelta(days=1), 'updated_at': LATER}}, {}, ['task_changed']),
        *[({TASK: {'completed_at': value}}, {}, ['task_changed']) for value in (LATER, LATER.isoformat(), 0)],
        ({RETRIED: {'created_at': LATER}}, {}, ['reprocessed']),
        ({f'{ROW}/{CLAIMS}/t2': {'created_at': LATER}, RETRIED: {'created_at': MARKED}}, {}, ['reprocessed']),
        *[({RETRIED: odd}, {}, ['reprocessed']) for odd in ({}, {'created_at': None}, {'created_at': 'now'})],
        ({ROW: {**SPOKEN, 'starred': True, 'photos': ['p']}}, {}, ['photos', 'starred']),
    ],
)
def test_each_sign_of_use_needs_its_own_decision(world, capsys, docs, written, signs):
    world.store.docs.update(docs)
    world.store.written.update(written)
    others = sorted(tool.CLEARABLE - set(signs))
    world.targets({'cleared': others})
    world.run()
    assert counts(capsys) == [{'used_after_request': 1}, dict.fromkeys(signs, 1)]
    world.targets({'cleared': [*others, *signs[1:]]})
    world.run()
    assert counts(capsys) == [{'used_after_request': 1}, {signs[0]: 1}]
    world.targets({'cleared': signs})
    clearable = signs not in (['new_speech'], ['task_changed'])
    assert world.run() == (0 if clearable else 2)
    if clearable:
        assert counts(capsys) == [{'ready': 1}, {}]


@pytest.mark.parametrize(
    'sign, fields',
    [
        *[(name, {name: 'set'}) for name in (*EDITS, *UNSTAMPED)],
        ('visibility', {'visibility': 'shared'}),
        ('event_confirmed', {'structured': {'events': [{'created': True}]}}),
    ],
)
def test_an_undated_edit_wins_unless_the_row_is_older_than_the_request(world, capsys, sign, fields):
    world.store.docs[ROW] = {**SPOKEN, **fields}
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    stopped = [{'used_after_request': 1}, {sign: 1}]
    for written, found in ((MARKED, [{'ready': 1}, {}]), (LATER, stopped)):
        world.store.written[ROW] = written
        world.run()
        assert counts(capsys) == found
    # Its only write is older than the times that are known, and the request is older still.
    marked = OLD_WRITE - timedelta(days=25)
    row = {**SPOKEN, 'created_at': marked, 'finished_at': marked, **fields}
    world.store.docs.update({MARKER: {'deleted_at': marked}, ROW: row})
    world.store.created[ROW] = world.store.written[ROW] = OLD_WRITE
    world.targets({'marked_at': marked.isoformat(), 'cleared': sorted(tool.CLEARABLE)})
    world.run()
    assert counts(capsys) == stopped


def test_an_empty_stored_list_of_corrections_is_no_sign(world, capsys):
    world.store.docs[ROW] = {**SPOKEN, 'user_corrections': EMPTY, 'user_corrections_compressed': True}
    world.run()
    assert states(capsys) == {'ready': 1}


def test_a_summary_before_the_request_and_empty_task_times_are_no_sign(world, capsys):
    world.store.docs.update(
        {
            RETRIED: {'created_at': MARKED, 'completed_at': LATER},
            TASK: {'created_at': MARKED, 'completed_at': None},
            ROW: {**SPOKEN, 'structured': {'action_items': [{'completed_at': None}]}},
        }
    )
    world.run()
    assert counts(capsys) == [{'ready': 1}, {}]


@pytest.mark.parametrize('days', [-25, 1], ids=['before_the_write', 'after_the_write'])
@pytest.mark.parametrize('name', UNSTAMPED)
def test_a_field_without_a_date_cannot_be_cleared_if_nobody_knows_when_it_was_set(world, capsys, name, days):
    marked = OLD_WRITE + timedelta(days=days)
    world.store.docs.update(
        {MARKER: {'deleted_at': marked}, ROW: {'created_at': marked, 'finished_at': marked, name: ['set']}}
    )
    # Written once or again later: either way nobody can say when this field was set.
    only, later = {name: 1, 'history_unknown': 1}, {name: 1, 'row_written': 1}
    for written, signs in ((OLD_WRITE, only), (OLD_WRITE + timedelta(days=9), later)):
        world.store.created[ROW], world.store.written[ROW] = OLD_WRITE, written
        world.targets({'marked_at': marked.isoformat()})
        world.run()
        assert counts(capsys) == [{'used_after_request': 1}, signs]
        world.targets({'marked_at': marked.isoformat(), 'cleared': sorted(tool.CLEARABLE - {name})})
        world.run()
        assert counts(capsys) == [{'used_after_request': 1}, {name: 1}]
        world.targets({'marked_at': marked.isoformat(), 'cleared': sorted(signs)})
        world.run()
        assert counts(capsys) == [{'used_after_request': 1}, {name: 1}]
    # A row whose last write is older than the request had the field before it.
    world.store.written[ROW] = OLD_WRITE
    world.store.docs[MARKER] = {'deleted_at': MARKED}
    world.targets()
    world.run()
    assert counts(capsys) == [{'ready': 1}, {}]


@pytest.mark.parametrize(
    'marked, created, written, signs',
    [
        (OLD_WRITE - timedelta(days=25), OLD_WRITE, OLD_WRITE, ['history_unknown']),
        (OLD_WRITE + timedelta(hours=1), OLD_WRITE, OLD_WRITE, ['history_unknown']),
        (KNOWN_SINCE - timedelta(microseconds=1), OLD_WRITE, OLD_WRITE, ['history_unknown']),
        (KNOWN_SINCE, OLD_WRITE, OLD_WRITE, []),
        (MARKED, OLD_WRITE, OLD_WRITE, []),
        # A second write has a time that says something.
        (OLD_WRITE + timedelta(hours=2), OLD_WRITE, OLD_WRITE + timedelta(hours=1), []),
        (OLD_WRITE - timedelta(days=25), OLD_WRITE, OLD_WRITE + timedelta(hours=1), ['row_written']),
    ],
)
def test_a_request_older_than_a_single_old_write_is_for_a_person(world, capsys, marked, created, written, signs):
    world.store.docs.update({MARKER: {'deleted_at': marked}, ROW: {'created_at': marked, 'finished_at': marked}})
    world.store.created[ROW], world.store.written[ROW] = created, written
    world.targets({'marked_at': marked.isoformat(), 'cleared': sorted(tool.CLEARABLE - set(signs))})
    world.run()
    assert counts(capsys) == [{'used_after_request' if signs else 'ready': 1}, dict.fromkeys(signs, 1)]
    world.targets({'marked_at': marked.isoformat(), 'cleared': signs})
    world.run()
    assert counts(capsys) == [{'ready': 1}, {}]


def test_app_results_alone_do_not_stop_an_old_conversation(world, capsys):
    marked = OLD_WRITE - timedelta(days=25)
    row = {'created_at': marked, 'finished_at': marked, 'apps_results': [{'app_id': 'a', 'content': 'c'}]}
    world.store.docs.update({MARKER: {'deleted_at': marked}, ROW: row})
    world.store.created[ROW] = world.store.written[ROW] = OLD_WRITE
    world.targets({'marked_at': marked.isoformat(), 'cleared': ['history_unknown']})
    world.run()
    assert counts(capsys) == [{'ready': 1}, {}]
    # A run of an app leaves a claim, and an edit of its result sets ``updated_at``.
    world.store.docs.update({RETRIED: {'created_at': marked + timedelta(days=1)}, ROW: {**row, 'updated_at': marked}})
    world.run()
    assert counts(capsys) == [{'used_after_request': 1}, {'reprocessed': 1, 'updated_at': 1}]


@pytest.mark.parametrize('path', [ROW, TASK, RETRIED, 'inside', 'canonical', 'history'])
def test_a_write_after_the_review_cannot_be_cleared(world, capsys, path):
    late = REVIEWED + timedelta(microseconds=1)
    if path == 'inside':
        world.store.docs[ROW] = {**SPOKEN, 'structured': {'action_items': [{'completed_at': late}]}}
    elif path == 'canonical':
        world.canonical.append(item('m1', CID, changed=late))
    elif path == 'history':
        world.history.append(old('m1', CID, changed=late))
    elif path == RETRIED:
        world.store.docs[RETRIED] = {'created_at': late}
    else:
        world.store.docs.setdefault(TASK, {})
        world.store.written[path] = late
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    world.run()
    assert states(capsys) == {'changed_since_review': 1}


def test_a_write_at_the_very_time_of_the_request_or_the_review_is_not_later(world, capsys):
    world.store.docs[ROW] = {**SPOKEN, 'calendar_event': {'id': 'event'}}
    world.store.written[ROW] = MARKED
    world.run()
    assert counts(capsys) == [{'ready': 1}, {}]
    world.store.written[ROW] = REVIEWED
    world.run()
    assert counts(capsys) == [{'used_after_request': 1}, {'calendar_event': 1, 'row_written': 1}]


def test_a_single_old_write_is_not_a_change_but_a_later_one_is(world, capsys):
    marked = OLD_WRITE - timedelta(days=25)
    world.store.docs.update(
        {
            MARKER: {'deleted_at': marked},
            ROW: {'created_at': marked, 'finished_at': marked, 'visibility': 'private', 'starred': False},
            TASK: {},
        }
    )
    world.store.created.update({ROW: OLD_WRITE, TASK: OLD_WRITE})
    world.store.written.update({ROW: OLD_WRITE, TASK: OLD_WRITE})
    world.targets({'marked_at': marked.isoformat(), 'cleared': ['history_unknown']})
    world.run()
    assert states(capsys) == {'ready': 1}
    world.store.written[ROW] = OLD_WRITE + timedelta(seconds=1)
    world.run()
    assert states(capsys) == {'used_after_request': 1}
    # One single write from a later day counts.
    world.store.created[ROW] = world.store.written[ROW] = KNOWN_SINCE + timedelta(microseconds=1)
    world.run()
    assert states(capsys) == {'used_after_request': 1}


BEFORE = MARKED - timedelta(minutes=1)


def item(name, *sources, status=MemoryItemStatus.active, changed=BEFORE, asserted=False, review=None, named=False):
    evidence = [
        SimpleNamespace(source_id='segment' if named else source, conversation_id=source if named else None)
        for source in sources
    ]
    promotion = None if review is None else {'user_review': review}
    return SimpleNamespace(
        memory_id=name,
        status=status,
        evidence=evidence,
        updated_at=changed,
        user_asserted=asserted,
        promotion=promotion,
    )


def old(name, conversation, *sources, changed=BEFORE, **flags):
    """Every row of the older store says it was reviewed."""
    evidence = [SimpleNamespace(source_type=kind, source_id=source) for kind, source in sources]
    flags = {'reviewed': True, 'manually_added': False, 'edited': False, 'user_review': None, **flags}
    memory = SimpleNamespace(id=name, conversation_id=conversation, evidence=evidence, updated_at=changed, **flags)
    return SimpleNamespace(memory=memory)


@pytest.mark.parametrize(
    'canonical, history, count',
    [
        ([], [], 0),
        ([item('m1', CID)], [], 1),
        ([item('m1', CID, CID)], [old('m2', CID)], 2),
        ([item('m1', CID, named=True)], [], 1),
        ([item('m1', CID)], [old('m1', CID)], 1),
        ([item('m1', CID, 'another-conversation')], [], None),
        ([item('m1', CID, None)], [], None),
        ([item('m1', CID, 'another-conversation', status=MemoryItemStatus.tombstoned)], [], 0),
        ([item('m1', CID, 'another-conversation', status=MemoryItemStatus.superseded)], [], None),
        ([item('m1', CID, 'another-conversation', status=MemoryItemStatus.hidden)], [], None),
        ([item('m1', CID, status=MemoryItemStatus.superseded), item('m2', CID, status=MemoryItemStatus.hidden)], [], 2),
        ([], [old('m1', 'another-conversation', ('conversation', CID))], None),
        ([], [old('m1', CID, ('conversation', CID), ('manual', None))], None),
        ([], [old('m1', CID, ('import', CID))], None),
        ([], [old('m1', 'another-conversation', ('conversation', 'another-conversation'))], 0),
        ([], [old('m1', None, ('import', CID))], 0),
        ([item('m1', CID)], [old('m1', CID, ('conversation', 'another-conversation'))], None),
        ([item('m1', CID, 'another-conversation')], [old('m1', CID)], None),
    ],
)
def test_a_memory_with_other_sources_keeps_the_conversation(world, capsys, canonical, history, count):
    world.canonical += canonical
    world.history += history
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    assert world.run() == 0
    out = capsys.readouterr().out
    assert f'memories_of_ready={count or 0}\n' in out
    assert ('states={"shared_memories": 1}' if count is None else 'states={"ready": 1}') in out
    assert world.run('--execute', '--confirm', out.split('digest=')[1].split()[0]) == (1 if count is None else 0)
    assert len(world.accepted) == (0 if count is None else 1)


@pytest.mark.parametrize(
    'store, change, sign',
    [
        ('canonical', item('m1', CID, changed=LATER), 'memory_changed'),
        ('canonical', item('m1', CID, changed=LATER, asserted=True), 'memory_by_person'),
        ('canonical', item('m1', CID, changed=LATER, review=True), 'memory_by_person'),
        ('canonical', item('m1', CID, changed=LATER, review=False), 'memory_by_person'),
        ('canonical', item('m1', CID, changed=MARKED, asserted=True), None),
        ('history', old('m1', CID, changed=LATER), 'memory_changed'),
        ('history', old('m1', CID, changed=LATER.replace(tzinfo=None)), 'memory_changed'),
        ('history', old('m1', CID, changed=LATER, edited=True), 'memory_by_person'),
        ('history', old('m1', CID, changed=LATER, manually_added=True), 'memory_by_person'),
        ('history', old('m1', CID, changed=LATER, user_review=True), 'memory_by_person'),
        ('history', old('m1', CID, changed=MARKED, edited=True, user_review=True), None),
    ],
)
def test_a_memory_changed_after_the_request_is_a_sign_of_use(world, capsys, store, change, sign):
    getattr(world, store).append(change)
    world.run()
    assert counts(capsys) == ([{'used_after_request': 1}, {sign: 1}] if sign else [{'ready': 1}, {}])
    world.targets({'cleared': [sign] if sign else []})
    assert world.run() == (2 if sign == 'memory_by_person' else 0)
    if sign != 'memory_by_person':
        assert counts(capsys) == [{'ready': 1}, {}]


SOURCE = {'kind': 'conversation', 'id': CID}


@pytest.mark.parametrize(
    'provenance, expected',
    [
        (None, 'ready'),
        ([], 'ready'),
        ([SOURCE, {'kind': 'chat_message', 'id': SECOND}], 'ready'),
        ([SOURCE, {**SOURCE, 'id': SECOND}], 'shared_tasks'),
        ([{**SOURCE, 'id': SECOND}], 'shared_tasks'),
        ([{'kind': 'conversation'}], 'shared_tasks'),
        ([SECOND], 'shared_tasks'),
        ({'kind': 'conversation', 'id': CID}, 'shared_tasks'),
        ('unreadable', 'shared_tasks'),
        (1, 'shared_tasks'),
    ],
)
def test_a_task_from_another_conversation_too_is_never_erased(world, capsys, provenance, expected):
    world.store.docs.update({TASK: {}, TASK.replace('t1', 't2'): {'provenance': provenance}})
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    world.run()
    assert counts(capsys) == [{expected: 1}, {}]


def links(*ids, one=None):
    """What a stored original says about its conversations."""
    return ({'conversation_ids': json.dumps(ids)} if ids else {}) | ({'conversation_id': one} if one else {})


def original(metadata, prefix='raw-sync', uid=UID, name='one', *old):
    return (f'{prefix}/{uid}/{name}/digest.bin', metadata, *old)


def originals(capsys):
    """The state, and the two counts of originals without a name."""
    out = capsys.readouterr().out
    line = out.split('originals_without_conversation_id=')[1].splitlines()[0]
    assert not any(one in out for one in (UID, CID, SECOND, REC, 'raw-'))
    return next(iter(json.loads(out.split('states=')[1].splitlines()[0]))), *map(int, line.split(' of_ready='))


SHARED = ('shares_original_upload', 0, 0)


@pytest.mark.parametrize('prefix', ['raw-sync', 'raw-mobile-batch'])
@pytest.mark.parametrize(
    'metadata, expected',
    [
        (links(one=CID), ('ready', 0, 0)),
        (links(CID, one=CID), ('ready', 0, 0)),
        (links(CID), ('ready', 0, 0)),
        (links(SECOND, 'third', one='multiple'), ('ready', 0, 0)),
        (links(CID, SECOND, one='multiple'), SHARED),
        (links(CID, SECOND), SHARED),
        (links(SECOND, one=CID), SHARED),
        (links(CID, one=SECOND), SHARED),
        # Links that cannot be read could name this conversation.
        *[({'conversation_ids': odd}, SHARED) for odd in ('', '{', 'null', '1', f'"{CID}"', f'{{"{CID}": 1}}', '[1]')],
        (links(one='multiple'), SHARED),
        (links(CID, one='multiple'), SHARED),
        *[(nothing, ('ready', 1, 0)) for nothing in ({}, None, links(one='unknown'), {'conversation_id': ''})],
    ],
)
def test_an_original_that_another_conversation_needs_is_never_erased(world, capsys, prefix, metadata, expected):
    world.bucket.files.append(original(metadata, prefix))
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    world.run()
    assert originals(capsys) == expected


def test_an_upload_row_that_names_another_conversation_says_where_the_file_went(world, capsys):
    world.batch['batch_pipeline_prod', 'jobs'] = {'s1': {'conversation_id': CID}}
    row = {'raw_capture_paths': [original({})[0]], 'segment_ids': ['s1'], 'conversation_id': SECOND}
    world.batch['batch_pipeline_prod', 'intakes'] = {'a': row}
    world.bucket.files.append(original(links(one=CID)))
    world.run()
    assert originals(capsys) == SHARED


def test_every_version_of_an_original_counts_and_no_other_account(world, capsys):
    world.bucket.files += [original(links(CID, SECOND), uid=uid) for uid in (OTHER, UID + 'x', 'x')]
    world.bucket.files += [original({}), original({}), original({}, name='two')]
    world.run()
    assert originals(capsys) == ('ready', 2, 0)
    world.bucket.files.append(original(links(CID, SECOND), 'raw-sync', UID, 'one', 'old'))
    world.run()
    assert originals(capsys) == SHARED


PATH = original({})[0]


@pytest.mark.parametrize('scope', [{}, {'conversation_link_scope': 'sync_job'}])
@pytest.mark.parametrize(
    'jobs, intakes, signs',
    [
        ({}, {}, ['original_unproven']),
        ({}, {'a': {'raw_capture_paths': [PATH]}}, ['original_unproven']),
        ({}, {'a': {'raw_capture_paths': ['another path'], 'conversation_id': CID}}, ['original_unproven']),
        ({}, {'a': {'raw_capture_paths': [PATH], 'conversation_id': CID}}, []),
        ({'s1': {'conversation_id': CID}}, {'a': {'raw_capture_paths': [PATH], 'segment_ids': ['s1']}}, []),
        # What became of one of its units is not known.
        *[
            (jobs, {'a': {'raw_capture_paths': [PATH], 'segment_ids': ['s1', 's2'], **itself}}, ['original_unproven'])
            for jobs in ({'s1': {'conversation_id': CID}}, {'s1': {'conversation_id': CID}, 's2': {}})
            for itself in ({}, {'conversation_id': CID})
        ],
    ],
)
def test_an_original_that_only_its_own_name_ties_to_the_conversation_is_for_a_person(
    world, capsys, jobs, intakes, signs, scope
):
    label = links(CID, one=CID) | scope
    world.bucket.files += [original(label), original(links(SECOND), name='two'), original({}, name='three')]
    world.batch['batch_pipeline_prod', 'jobs'] = jobs
    world.batch['batch_pipeline_prod', 'intakes'] = intakes
    world.targets({'cleared': sorted(tool.CLEARABLE - set(signs))})
    world.run()
    assert counts(capsys) == [{'used_after_request' if signs else 'ready': 1}, dict.fromkeys(signs, 1)]
    world.targets({'cleared': signs})
    world.run()
    assert counts(capsys) == [{'ready': 1}, {}]


CLAIM, FOREIGN = {'conversation_id': CID}, {'conversation_id': SECOND}
DONE = {'recording': True, 'status': 'completed', 'claims': [CLAIM]}
DONOR = f'users/{UID}/conversations/donor'
LISTS = ('sync_merged_from', RETAINED_DONORS_FIELD, AUDIO_PURGE_DONORS_FIELD, AUDIO_PURGE_GO_SOURCES_FIELD)
LISTED = {**DONE, 'sync_merged_from': ['donor']}
GONE = {'deleted': True, 'sync_merged_into': REC}


def reached_through_the_recording(world, capsys, field, recording, donor, names):
    """The state if an original names these conversations, if a batch row does, and if an upload row does."""
    world.store.docs.update({ROW: {**SPOKEN, **field}, RECORDING: recording, DONOR: donor})
    world.targets({'cleared': ['original_unproven']})
    world.bucket.files.append(original(links(*names, one='multiple' if len(names) > 1 else None)))
    world.run()
    found = [states(capsys)]
    world.bucket.files.clear()
    for table in ('jobs', 'intakes'):
        world.batch.clear()
        world.batch['batch_pipeline_prod', table] = {'s1': {'conversation_ids': names}}
        world.run()
        found.append(states(capsys))
    return found


READY = [{'ready': 1}] * 3
SHARES = [{'shares_original_upload': 1}, *[{'shares_batch_rows': 1}] * 2]
FEEDS = [{'feeds_other_conversations': 1}] * 3


@pytest.mark.parametrize(
    'recording, donor, names, expected',
    [
        (DONE, None, [REC], READY),
        (DONE, None, [REC, CID], READY),
        (DONE, None, [REC, SECOND], SHARES),
        ({**DONE, 'claims': []}, None, [REC], READY),  # the failed request gave them up already
        ({**DONE, 'claims': []}, None, [REC, SECOND], SHARES),
        # What another card claims is not erased, but a file is, if it also names this conversation.
        ({**DONE, 'claims': [CLAIM, FOREIGN]}, None, [REC, SECOND], READY),
        ({**DONE, 'claims': [CLAIM, FOREIGN]}, None, [REC, CID], SHARES),
        *[({**DONE, name: ['donor']}, GONE, ['donor', SECOND], SHARES) for name in LISTS],
        *[({**DONE, name: ['donor']}, GONE, ['donor', REC, CID], READY) for name in LISTS],
        (DONE, GONE, ['donor', SECOND], READY),
        # It is not a finished recording of its own.
        *[
            ({**DONE, **change}, None, [REC, CID], SHARES)
            for change in ({'recording': None}, {'status': 'in_progress'}, {'status': None})
        ],
        *[
            ({**DONE, **change}, None, [REC, CID], FEEDS)
            for change in (
                {'v3_pending': True},
                {'v3_backfill_run': 'run'},
                {'sync_merged_into': SECOND},
                {MERGE_TARGET_FIELD: SECOND},
            )
        ],
        (None, None, [REC, CID], SHARES),
        ({**LISTED, 'status': 'in_progress'}, GONE, ['donor', CID], SHARES),
        # What it lists is in use, gone without a trace, or belongs to something else.
        *[
            (LISTED, donor, ['donor', CID], SHARES)
            for donor in (
                {},
                None,
                {'sync_merged_into': REC},
                {'deleted': True},
                {**GONE, 'sync_merged_into': SECOND},
                {**GONE, 'claims': [FOREIGN]},
                {**GONE, 'v3_backfill_run': 'run'},
                {**GONE, MERGE_TARGET_FIELD: SECOND},
            )
        ],
        (LISTED, {**GONE, MERGE_TARGET_FIELD: REC}, ['donor', CID], READY),
        (LISTED, {'recording': True}, ['donor'], SHARES),
    ],
)
@pytest.mark.parametrize('field', [{'v3_recording_ids': [REC]}, {'recording_pieces': [{'recording_id': REC}]}])
def test_only_what_belongs_to_the_last_card_of_a_recording_goes_with_it(
    world, capsys, recording, donor, names, expected, field
):
    assert reached_through_the_recording(world, capsys, field, recording, donor, names) == expected


@pytest.mark.parametrize('name', LISTS)
@pytest.mark.parametrize('donor', [{'status': 'completed'}, None, {**GONE, 'sync_merged_into': SECOND}])
def test_a_donor_that_is_not_its_own_keeps_its_audio(world, capsys, name, donor):
    """A listed donor that is not provably its own stops the card."""
    world.store.docs.update({ROW: {**SPOKEN, 'v3_recording_ids': [REC]}, RECORDING: {**DONE, name: ['donor']}})
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    for row, own in ((donor, False), (GONE, True)):
        world.store.docs[DONOR] = row
        world.run()
        kept = not own and name in (RETAINED_DONORS_FIELD, AUDIO_PURGE_DONORS_FIELD)
        assert counts(capsys) == [{'feeds_other_conversations' if kept else 'ready': 1}, {}]


@pytest.mark.parametrize('field', ['sync_merged_into', MERGE_TARGET_FIELD])
def test_a_recording_that_another_conversation_holds_stops_the_card(world, capsys, field):
    world.store.docs.update({ROW: {**SPOKEN, 'v3_recording_ids': [REC]}, ROW.replace(CID, SECOND): SPOKEN})
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    for fields, expected in (({}, 'ready'), ({field: SECOND}, 'feeds_other_conversations')):
        world.store.docs[RECORDING] = {**DONE, **fields}
        world.run()
        assert counts(capsys) == [{expected: 1}, {}]


@pytest.mark.parametrize(
    'path, listed', [(ROW, {}), (RECORDING, {}), *[(DONOR, {name: ['donor']}) for name in LISTS], (DONOR, None)]
)
def test_a_go_batch_session_is_for_a_person(world, capsys, path, listed):
    card, recording = {**SPOKEN, 'v3_recording_ids': [REC]}, {**DONE, **(listed or {})}
    world.store.docs.update({ROW: card, RECORDING: recording, DONOR: GONE})
    world.store.docs[path] = {**world.store.docs[path], GO_SESSION_BINDING: 'session'}
    world.run()
    signs = {} if listed is None else {'original_unproven': 1}  # nothing lists that donor
    assert counts(capsys) == [{'used_after_request' if signs else 'ready': 1}, signs]
    world.targets({'cleared': list(signs)})
    world.run()
    assert counts(capsys) == [{'ready': 1}, {}]


def test_a_donor_can_lead_to_the_recording_through_another_merged_row(world, capsys):
    between = f'users/{UID}/conversations/between'
    donor = {**GONE, 'sync_merged_into': 'between'}
    for row, expected in ((GONE, READY), ({**GONE, 'sync_merged_into': SECOND}, SHARES), ({}, SHARES)):
        world.batch.clear()
        world.store.docs[between] = row
        given = (LISTED, donor, ['donor', CID])
        assert reached_through_the_recording(world, capsys, {'v3_recording_ids': [REC]}, *given) == expected


@pytest.mark.parametrize('namespace', ['batch_pipeline_prod', 'batch_pipeline_dev'])
def test_the_batch_rows_say_where_an_upload_went(world, capsys, namespace):
    path = original({})[0]
    world.batch[namespace, 'jobs'] = {f's{number}': {'conversation_id': CID} for number in range(5)}
    world.batch[namespace, 'intakes'] = {
        'a': {'segment_ids': ['elsewhere']},
        'b': {'raw_capture_paths': ['another path'], 'segment_ids': ['s0']},
        'c': {'raw_capture_paths': ['another path', path], 'segment_ids': ['s3', 's4']},
    }
    named, unnamed = original(links(one=CID)), original({})
    world.bucket.files[:] = [unnamed]
    world.run()
    assert originals(capsys) == ('ready', 1, 1)
    world.batch[namespace, 'intakes']['aa'] = {'raw_capture_paths': [path], 'segment_ids': ['unknown']}
    world.run()
    assert originals(capsys) == ('ready', 1, 0)
    del world.batch[namespace, 'intakes']['aa']
    world.bucket.files[:] = [named]
    world.run()
    assert originals(capsys) == ('ready', 0, 0)
    # One unit of the same upload went to another conversation, which also needs the file.
    del world.batch[namespace, 'jobs']['s3']
    world.batch[namespace, 'results'] = {'s3': {'projection': {'conversation_id': SECOND}}}
    world.run()
    assert originals(capsys) == SHARED
    world.bucket.files[:] = [unnamed]
    world.run()
    assert originals(capsys) == ('ready', 1, 0)


# Written out here, so a table that the check stops reading fails.
DEPENDENT = [
    *('artifacts', 'projections', 'intakes', 'shadow_jobs', 'language_decisions'),
    *('coalesce_groups', 'coalesce_sources', 'coalesce_heads'),
]


@pytest.mark.parametrize(
    'rows, expected',
    [
        ({'jobs': {'s1': {'conversation_id': CID}, 's2': {'conversation_id': SECOND}}}, 'ready'),
        ({'jobs': {'s1': {'conversation_ids': [SECOND, 'third']}}}, 'ready'),
        ({'jobs': {'s1': {'conversation_id': CID, 'source_conversation_id': None, 'other': SECOND}}}, 'ready'),
        ({'artifacts': {'a1': {'conversation_id': CID}, 'a2': {'conversation_id': SECOND}}}, 'ready'),
        *[
            (
                {'jobs': {'x': {}}, table: {'x': {'segment_id': 'x', 'conversation_ids': [CID, SECOND]}}},
                'shares_batch_rows',
            )
            for table in ('jobs', 'results', *DEPENDENT)
        ],
        *[({table: {'x': CLAIM, 'y': FOREIGN}}, 'ready') for table in ('jobs', 'results', *DEPENDENT)],
        # Only the rows of one unit belong together, not two rows with the same id.
        ({'jobs': {'x': CLAIM}, 'coalesce_heads': {'x': FOREIGN}, 'shadow_jobs': {'x': FOREIGN}}, 'ready'),
        ({'jobs': {'s1': CLAIM}, 'projections': {'p': {'segment_id': 's1', **FOREIGN}}}, 'shares_batch_rows'),
        ({'coalesce_groups': {'g': {'members': [CLAIM, FOREIGN]}}}, 'shares_batch_rows'),
        *[
            ({'jobs': {'s1': {'conversation_id': CID, **row}}}, 'shares_batch_rows')
            for row in (
                {'source_conversation_ids': [SECOND]},
                {'item': {'conversation_id': SECOND}},
                {'projection_binding': {'target_conversation_id': SECOND}},
                {'source_alias_fallback': {'prior_dependencies': [SECOND]}},
                {'client_result': {'new_memories': [SECOND]}},
                {'client_result': {'updated_memories': [SECOND]}},
                {'entries': [{'conversation_id': SECOND}]},
                {'projection_parts': {'p': {'size_rollover_outputs': [{'conversation_id': SECOND}]}}},
            )
        ],
        # The purge takes the job, the result and the artifacts of a unit together.
        (
            {'jobs': {'s1': {'conversation_id': CID}}, 'results': {'s1': {'projection': {'conversation_id': SECOND}}}},
            'shares_batch_rows',
        ),
        (
            {'jobs': {'s1': {'conversation_id': CID}}, 'artifacts': {'a': {'segment_id': 's1', **FOREIGN}}},
            'shares_batch_rows',
        ),
        ({'jobs': {'s1': CLAIM, 's2': CLAIM, 's3': {'conversation_ids': [CID, SECOND]}}}, 'shares_batch_rows'),
    ],
)
def test_batch_rows_of_another_conversation_are_never_erased(world, capsys, rows, expected):
    for table, found in rows.items():
        world.batch['batch_pipeline_prod', table] = found
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    world.run()
    assert counts(capsys) == [{expected: 1}, {}]


THREE = {'s1': CLAIM, 's2': CLAIM, 's3': FOREIGN}


@pytest.mark.parametrize(
    'intake, expected',
    [
        # The purge takes the whole row if the row itself names the conversation.
        ({'conversation_ids': [CID, SECOND]}, 'shares_batch_rows'),
        ({'conversation_ids': [CID, SECOND], 'segment_ids': []}, 'shares_batch_rows'),
        ({'conversation_ids': [CID, SECOND], 'segment_ids': ['s1']}, 'shares_batch_rows'),
        ({'conversation_ids': [CID, SECOND], 'segment_ids': ['s3']}, 'shares_batch_rows'),
        ({**CLAIM, 'segment_ids': ['s1', 's3']}, 'shares_batch_rows'),
        ({**CLAIM, 'segment_ids': ['s3']}, 'shares_batch_rows'),
        ({**CLAIM, 'segment_ids': ['s1', 's2', 'unknown']}, 'ready'),
        # Otherwise it takes the units of the conversation out of the row, and the row itself with the last one.
        ({'segment_ids': ['s1', 's3']}, 'ready'),
        ({**FOREIGN, 'segment_ids': ['s1', 's3']}, 'ready'),
        ({**FOREIGN, 'segment_ids': ['s3']}, 'ready'),
        ({'segment_ids': ['s1', 's2']}, 'ready'),
        ({**FOREIGN, 'segment_ids': ['s1', 's2']}, 'shares_batch_rows'),
        ({'kind': 'another', 'segment_ids': ['s1', 's3']}, 'ready'),
        # It never takes units out of these two kinds.
        *[
            ({'kind': kind, 'segment_ids': segments, **itself}, expected)
            for kind in ('record_wal_file', 'record_wal_reservation')
            for segments, itself, expected in (
                (['s1', 's3'], {}, 'shares_batch_rows'),
                (['s1', 's2'], {}, 'ready'),
                (['s3'], FOREIGN, 'ready'),
            )
        ],
    ],
)
def test_an_upload_row_that_another_conversation_needs_is_never_erased(world, capsys, intake, expected):
    world.batch['batch_pipeline_prod', 'jobs'] = THREE
    world.batch['batch_pipeline_prod', 'intakes'] = {'a': {'segment_ids': ['s3']}, 'b': intake}
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    world.run()
    assert counts(capsys) == [{expected: 1}, {}]


@pytest.mark.parametrize('table', ['jobs', 'intakes', 'coalesce_heads'])
def test_a_batch_row_found_only_by_its_capture_time_counts(world, capsys, monkeypatch, table):
    monkeypatch.setattr('utils.sync.capture.chunk_identity', lambda owner, *rest: CID if owner == UID else 'third')
    world.store.docs[ROW] = {**SPOKEN, 'recording_pieces': [{}]}  # a piece without a recording matches nothing
    row = {'projection_binding': {'owner_id': UID}, 'capture_at': MARKED.timestamp(), 'segment_ids': ['s1']}
    world.batch['batch_pipeline_prod', 'jobs'] = {'s1': {}}
    world.batch['batch_pipeline_prod', table] = {'s1': row}
    world.run()
    assert states(capsys) == {'ready': 1}
    world.batch['batch_pipeline_prod', table] = {'s1': {**row, 'conversation_id': SECOND}}
    world.run()
    assert states(capsys) == {'shares_batch_rows': 1}
    row['projection_binding']['owner_id'] = OTHER
    world.run()
    assert states(capsys) == {'ready': 1}


def spoken_at(**distance):
    return {'capture_at': (SPOKEN['created_at'] + timedelta(**distance)).timestamp()}


@pytest.mark.parametrize(
    'row, found',
    [
        ({**spoken_at(hours=-5), 'source_conversation_ids': [CID, SECOND]}, True),
        ({**spoken_at(hours=5), 'source_conversation_ids': [CID, SECOND]}, True),
        ({**spoken_at(hours=-7), 'source_conversation_ids': [CID, SECOND]}, False),
        ({**spoken_at(hours=7), 'source_conversation_ids': [CID, SECOND]}, False),
        ({**spoken_at(hours=5), 'merge_pending': True, 'source_conversation_ids': [CID, SECOND]}, True),
        # Named in a field with an index, it is found at any time.
        *[
            ({**spoken_at(days=-90), 'client_result': {'new_memories': [SECOND]}, **named}, True)
            for named in (
                {'conversation_id': CID},
                {'item': {'conversation_id': CID}},
                {'source_conversation_id': CID},
                {'projection_binding': {'target_conversation_id': CID, 'owner_id': UID}},
                {'projection': {'conversation_id': CID}},
                {'conversation_ids': [CID]},
                {'source_alias_fallback': {'prior_dependencies': [CID]}},
            )
        ],
        ({'owner_key': OTHER_KEY, 'conversation_ids': [CID, SECOND]}, False),
    ],
)
def test_only_the_rows_that_lead_to_the_conversation_are_read(world, capsys, row, found):
    world.batch['batch_pipeline_prod', 'jobs'] = {'s1': row, 'far': {**spoken_at(days=-3), **FOREIGN}}
    world.batch['batch_pipeline_prod', 'results'] = {'far': FOREIGN}
    world.run()
    assert states(capsys) == {'shares_batch_rows' if found else 'ready': 1}
    assert 'far' not in world.seen


def test_the_tables_that_are_searched_have_the_indexes(world):
    for namespace in ('batch_pipeline_prod', 'batch_pipeline_dev'):
        fields = [(table, field) for table in tool.LARGE_TABLES for field in (*tool.NAME_FIELDS, *tool.NAME_LISTS)]
        missing = {(table, field) for table, field in fields if not indexed(f'{namespace}_{table}', field)}
        assert missing <= tool.NOT_INDEXED
        assert namespace == 'batch_pipeline_dev' or missing == tool.NOT_INDEXED


@pytest.mark.parametrize(
    'rows, expected',
    [
        # A small table names the conversation, and the job of that unit is far away in time.
        ({'projections': {'p': {'segment_id': 's1', 'entries': [CLAIM]}}}, 'shares_batch_rows'),
        ({'projections': {'p': {'segment_id': 's1', 'entries': [{'conversation_id': 'third'}]}}}, 'ready'),
        # The purge finds an artifact by the id of the owner too.
        (
            {'artifacts': {'a': {'owner_key': 'damaged', 'owner_id': UID, **CLAIM, 'segment_id': 's1'}}},
            'shares_batch_rows',
        ),
        ({'results': {'s1': {'owner_key': 'damaged', 'owner_id': UID, **CLAIM}}}, 'ready'),
        # The upload of a file with its label went elsewhere, long before.
        ({'intakes': {'u': {'raw_capture_paths': [original({})[0]], 'segment_ids': ['s1']}}}, 'shares_original_upload'),
    ],
)
def test_a_unit_far_away_in_time_is_read_if_something_leads_to_it(world, capsys, rows, expected):
    world.batch['batch_pipeline_prod', 'jobs'] = {'s1': {**spoken_at(days=-9), **FOREIGN}}
    for table, found in rows.items():
        world.batch['batch_pipeline_prod', table] = found
    world.bucket.files[:] = [original(links(one=CID))]
    world.targets({'cleared': ['original_unproven']})
    world.run()
    assert states(capsys) == {expected: 1}


@pytest.mark.parametrize(
    'times, hours, found',
    [
        ({'created_at': MARKED - timedelta(hours=20)}, -19, True),  # nothing says when it started
        ({'started_at': MARKED - timedelta(hours=20)}, -19, True),  # it was stored much later
        ({'started_at': MARKED - timedelta(hours=1), 'created_at': MARKED - timedelta(hours=20)}, -19, False),
        ({'started_at': MARKED - timedelta(hours=20), 'finished_at': None}, -19, True),
    ],
)
def test_the_time_of_the_speech_says_where_to_look(world, capsys, times, hours, found):
    world.store.docs[ROW] = {**SPOKEN, **times}
    row = {'capture_at': (MARKED + timedelta(hours=hours)).timestamp(), 'source_conversation_ids': [CID, SECOND]}
    world.batch['batch_pipeline_prod', 'jobs'] = {'s1': row}
    world.run()
    assert ('shares_batch_rows' in states(capsys)) is found


@pytest.mark.parametrize('far, expected', [([CID], 'shares_batch_rows'), (['third'], 'ready')])
def test_another_upload_of_a_unit_that_only_an_upload_leads_to_is_read(world, capsys, far, expected):
    """The purge deletes a registered recording whole, with the units of others in it."""
    world.batch['batch_pipeline_prod', 'jobs'] = {
        's1': CLAIM,
        's2': {**spoken_at(days=9), 'source_conversation_ids': far},
        's3': {**spoken_at(days=9), **FOREIGN},
    }
    world.batch['batch_pipeline_prod', 'intakes'] = {
        'a': {**CLAIM, 'segment_ids': ['s1', 's2']} if far == [CID] else {'segment_ids': ['s1', 's2']},
        'b': {'kind': 'record_wal_file', 'segment_ids': ['s2', 's3']},
    }
    world.run()
    assert states(capsys) == {expected: 1} and ('s3' in world.seen) is (far == [CID])


@pytest.mark.parametrize('table, other', [('jobs', 'results'), ('results', 'jobs')])
def test_a_row_of_the_unit_counts_even_if_it_does_not_say_whose_it_is(world, capsys, table, other):
    """The purge takes the job and the result of a unit by their id."""
    world.batch['batch_pipeline_prod', table] = {'s1': CLAIM}
    world.batch['batch_pipeline_prod', other] = {'s1': {**spoken_at(days=9), 'owner_key': 'damaged', **FOREIGN}}
    world.run()
    assert states(capsys) == {'shares_batch_rows': 1}


def test_every_unit_of_a_large_upload_is_read(world, capsys):
    parts = [f's{number:02}' for number in range(70)]
    world.batch['batch_pipeline_prod', 'jobs'] = {'s00': CLAIM, **{part: spoken_at(days=9) for part in parts[1:]}}
    world.batch['batch_pipeline_prod', 'intakes'] = {'a': {**CLAIM, 'segment_ids': parts}}
    world.run()
    assert states(capsys) == {'ready': 1}
    world.batch['batch_pipeline_prod', 'jobs'][parts[-1]] = {**spoken_at(days=9), **FOREIGN}
    world.run()
    assert states(capsys) == {'shares_batch_rows': 1}


def test_a_recording_that_changes_during_the_reads_stops_the_card(world, monkeypatch, capsys):
    world.store.docs.update({ROW: {**SPOKEN, 'v3_recording_ids': [REC]}, RECORDING: DONE})

    def slow(*args):
        world.store.docs[RECORDING] = {**DONE, 'claims': [CLAIM, FOREIGN]}
        return NO_ROWS

    monkeypatch.setattr(tool, 'batch_rows', slow)
    world.run()
    assert states(capsys) == {'changed_since_review': 1}


def test_the_originals_of_an_erased_conversation_are_counted(world, capsys):
    unreadable = original({'conversation_ids': '{'}, name='three')
    world.bucket.files += [original({}), original(links(one=SECOND), name='two'), unreadable]
    for docs, expected in (({ROW: None}, ('erased', 1, 0)), ({ROW: {'deleted': True}, JOB: {}}, ('accepted', 1, 0))):
        world.store.docs.update(docs)
        world.run()
        assert originals(capsys) == expected
    world.store.docs.update({ROW: {**SPOKEN, 'starred': True}, JOB: None})
    world.bucket.files.remove(unreadable)
    world.run()
    assert originals(capsys) == ('used_after_request', 0, 0)


@pytest.mark.parametrize('late', ['original', 'batch row', 'task', 'merge'])
def test_what_becomes_shared_after_the_check_stops_the_run(world, monkeypatch, capsys, late):
    world.run()
    confirmed = digest(capsys)

    def arrive():
        if late == 'original':
            world.bucket.files.append(original(links(CID, SECOND)))
        elif late == 'batch row':
            world.batch['batch_pipeline_prod', 'jobs'] = {'s1': {'conversation_ids': [CID, SECOND]}}
        elif late == 'task':
            world.store.docs[TASK] = {'provenance': [{**SOURCE, 'id': SECOND}]}
        else:
            world.store.docs[f'users/{UID}/conversations/donor'] = {'sync_merged_into': CID}
        return True

    monkeypatch.setattr('utils.conversations.deletion_batch_purge.accepts_conversation_deletes', arrive)
    assert world.run('--execute', '--confirm', confirmed) == 2
    states = {'original': 'shares_original_upload', 'batch row': 'shares_batch_rows', 'task': 'shared_tasks'}
    assert f'became {states.get(late, "has_merged_sources")} after' in capsys.readouterr().err
    assert world.accepted == []


def test_signs_are_counted_per_conversation_and_memories_only_for_ready_ones(world, capsys):
    world.store.docs.update(
        {
            ROW: {**SPOKEN, 'starred': True, 'visibility': 'shared'},
            f'users/{OTHER}/conversations/{CID}': {**SPOKEN, 'starred': True},
            f'users/{OTHER}/deleted_conversations/{CID}': {'deleted_at': MARKED},
        }
    )
    world.canonical += [item('m1', CID), item('m2', CID)]
    world.write('exclusions.csv', NOBODY)
    world.write('protected.json', NOBODY)
    world.targets({}, {'uid': OTHER})
    world.run()
    out = capsys.readouterr().out
    assert 'signs={"starred": 2, "visibility": 1}\nmemories_of_ready=0\n' in out and 'people=2\n' in out
    assert UID not in out and CID not in out
    world.targets({}, {'uid': OTHER, 'cleared': ['starred']})
    world.run()
    out = capsys.readouterr().out
    assert 'states={"ready": 1, "used_after_request": 1}\n' in out and 'memories_of_ready=2\n' in out


@pytest.mark.parametrize('stop', ['protected', 'excluded', 'held', 'erased', 'has_merged_sources'])
def test_the_memories_of_a_stopped_conversation_are_not_read(world, monkeypatch, capsys, stop):
    monkeypatch.setattr(tool, 'live_history', never)
    monkeypatch.setattr(READ_CANONICAL, never)
    monkeypatch.setattr('database.batch_pipeline_privacy_queries.owner_documents', never)
    if stop in ('protected', 'excluded'):
        world.write({'protected': 'protected.json', 'excluded': 'exclusions.csv'}[stop], UID)
    elif stop == 'held':
        world.held.add(UID)
    else:
        world.store.docs[ROW] = None if stop == 'erased' else {**SPOKEN, 'sync_merged_from': ['donor']}
    assert world.run() == 0
    assert states(capsys) == {stop: 1}
    assert bool(world.bucket.lists) is (stop == 'erased')  # only to count them


def two_ready(world):
    world.store.docs.update({path.replace(CID, SECOND): world.store.docs[path] for path in (ROW, MARKER)})
    world.targets({}, {'conversation_id': SECOND})


def test_a_person_with_several_conversations_is_read_once_per_check(world, monkeypatch):
    reads = []
    monkeypatch.setattr(tool, 'live_history', lambda client, uid: reads.append(uid) or [])
    two_ready(world)
    assert world.run() == 0
    assert reads == [UID] and world.bucket.lists == [f'raw-sync/{UID}/', f'raw-mobile-batch/{UID}/']


@pytest.mark.parametrize(
    'late, became',
    [
        (old('m1', CID, ('conversation', 'another-conversation')), 'shared_memories'),
        (old('m1', CID, edited=True, changed=LATER), 'used_after_request'),
    ],
)
def test_a_memory_that_changes_after_the_check_stops_the_run(world, monkeypatch, capsys, late, became):
    world.run()
    confirm = digest(capsys)
    reads = iter([[], [late]])
    monkeypatch.setattr(tool, 'live_history', lambda client, uid: next(reads))
    assert world.run('--execute', '--confirm', confirm) == 2
    assert world.accepted == [] and f'became {became}' in capsys.readouterr().err


NO_ROWS = tool.Batch({}, [], {})


@pytest.mark.parametrize(
    'path, sign', [(TASK, 'task_changed'), (RETRIED, 'reprocessed'), ('memory', 'memory_by_person')]
)
@pytest.mark.parametrize('read, nothing', [('live_history', []), ('batch_rows', NO_ROWS), ('original_uploads', [])])
def test_what_arrives_during_a_slow_read_is_still_seen(world, monkeypatch, capsys, path, sign, read, nothing):
    def slow(*args):
        world.store.docs[path] = {'created_at': LATER}
        if path == 'memory':
            world.canonical[:] = [item('m1', CID, changed=LATER, asserted=True)]
        return nothing

    monkeypatch.setattr(tool, read, slow)
    world.run()
    assert counts(capsys) == [{'used_after_request': 1}, {sign: 1}]


def test_a_reader_that_logs_ids_stays_silent_and_logging_comes_back(world, monkeypatch, caplog):
    def noisy(client, uid):
        logging.getLogger('utils.memory').warning('skipping uid=%s', uid)
        return []

    noisy(None, UID)
    assert len(caplog.records) == 1
    monkeypatch.setattr(tool, 'live_history', noisy)
    assert world.run() == 0
    assert len(caplog.records) == 1
    noisy(None, UID)
    assert len(caplog.records) == 2


def test_too_many_tasks_hold_back_only_that_conversation(world, monkeypatch, capsys):
    monkeypatch.setattr(tool, 'TASK_LIMIT', 1)
    world.store.docs.update(
        {
            TASK: {},
            f'users/{OTHER}/conversations/{CID}': SPOKEN,
            f'users/{OTHER}/deleted_conversations/{CID}': {'deleted_at': MARKED},
        }
    )
    world.write('exclusions.csv', NOBODY)
    world.write('protected.json', NOBODY)
    world.targets({'cleared': sorted(tool.CLEARABLE)}, {'uid': OTHER})
    assert world.run() == 0
    assert states(capsys) == {'too_many_tasks': 1, 'ready': 1}


@pytest.mark.parametrize('form', ['uid_{}', '{}_dispute', 'dispute-{}', '{}-2026', '"{}"', '{}'])
def test_an_account_is_listed_whatever_surrounds_its_id(world, capsys, form):
    world.write('exclusions.csv', form.format(UID))
    world.run()
    assert states(capsys) == {'excluded': 1}
    world.write('protected.json', form.format(UID))
    world.run()
    assert states(capsys) == {'protected': 1}


def test_no_target_can_clear_an_account_or_a_later_change_by_the_person(world, capsys):
    by_the_person = ('new_speech', 'memory_by_person', 'task_changed')
    for name in ('excluded', 'protected', 'account_not_cleared', 'held', *by_the_person):
        world.targets({'cleared': [name]})
        assert world.run() == 2
        assert capsys.readouterr() == ('', 'refused: a target clears a check that cannot be cleared\n')
    for cleared in ({'starred': True}, 'starred'):
        world.targets({'cleared': cleared})
        assert world.run() == 2
    world.targets({'cleared': sorted(tool.CLEARABLE)})
    world.write('exclusions.csv', f'{UID}\n{UID}\n')  # two rows, one account
    world.run()
    confirmed = digest(capsys)
    world.run()
    assert states(capsys) == {'excluded': 1}
    assert world.run('--execute', '--confirm', confirmed) == 1
    assert world.accepted == []


def test_a_runtime_that_looks_in_another_place_is_refused(world, capsys, monkeypatch):
    monkeypatch.setattr(tool, 'runtime_client', never)
    assert world.run('--originals-bucket', 'another-bucket') == 2
    other = 'refused: this runtime reads the originals from another bucket than --originals-bucket\n'
    assert capsys.readouterr() == ('', other)
    for value in (' ', '', None):
        name = 'OMI_FIRESTORE_DATA_PLANE_PROJECT'
        monkeypatch.delenv(name) if value is None else monkeypatch.setenv(name, value)
        assert world.run() == 2
        assert capsys.readouterr() == ('', f'refused: this runtime must set {name}\n')


def test_hold_and_unproven_mode_are_not_ready(world, capsys):
    world.targets({'mode': 'unknown'})
    world.run()
    assert states(capsys) == {'unknown_mode': 1}
    world.held.add(UID)
    world.run()
    assert states(capsys) == {'held': 1}


def test_execute_needs_the_digest_of_the_same_inputs_and_runtime(world, capsys, monkeypatch):
    world.run()
    confirmed = digest(capsys)
    assert world.run('--execute') == 2
    world.targets({'cleared': ['starred']})
    assert world.run('--execute', '--confirm', confirmed) == 2
    world.targets()
    for name, other in (('exclusions.csv', NOBODY), ('protected.json', NOBODY), ('cleared.txt', f'{UID}\n{NOBODY}')):
        right = (world.folder / name).read_text()
        world.write(name, other)
        assert world.run('--execute', '--confirm', confirmed) == 2
        assert 'not the digest' in capsys.readouterr().err
        world.write(name, right)
    with monkeypatch.context() as patch:
        patch.setenv('PINECONE_INDEX_NAME', 'another-index')
        assert world.run('--execute', '--confirm', confirmed) == 2
    assert world.run('--execute', '--confirm', confirmed, '--writes-known-since', MARKED.isoformat()) == 2
    assert world.accepted == []
    assert world.run('--execute', '--confirm', confirmed) == 0
    assert world.accepted == [(UID, CID, True, (MARKED - timedelta(days=1), MARKED))]


def test_execute_refuses_a_check_that_found_something_else(world, capsys):
    two_ready(world)
    world.run()
    confirmed = digest(capsys)
    world.store.docs[ROW.replace(CID, SECOND)] = {**SPOKEN, 'starred': True}
    assert world.run('--execute', '--confirm', confirmed) == 2
    assert 'not the digest' in capsys.readouterr().err and world.accepted == []


@pytest.mark.parametrize('change', ['exclusions.csv', 'protected.json', 'cleared.txt', 'stale'])
def test_the_account_lists_are_read_again_before_each_erasure(world, capsys, monkeypatch, change):
    two_ready(world)
    pauses = []

    def meanwhile(seconds):
        pauses.append(seconds)
        if change == 'stale':
            yesterday = (datetime.now(timezone.utc) - timedelta(hours=25)).timestamp()
            os.utime(world.folder / 'exclusions.csv', (yesterday, yesterday))
        else:
            world.write(change, f'{NOBODY}\n{OTHER}\n' if change == 'cleared.txt' else UID)

    monkeypatch.setattr(tool.time, 'sleep', meanwhile)
    world.run()
    assert world.run('--execute', '--limit', '2', '--pause', '7', '--confirm', digest(capsys)) == 2
    printed = capsys.readouterr()
    assert 'accepted=1\n' in printed.out
    assert ('older than 24 hours' if change == 'stale' else 'changed after the check') in printed.err
    assert pauses == [7] and [entry[1] for entry in world.accepted] == [CID]


def test_holds_in_another_database_are_refused(world, capsys, monkeypatch):
    other = SimpleNamespace(project='demo-redrive', _database='other')
    monkeypatch.setattr('database.account_deletion_marker.account_deletion_firestore_client', lambda: other)
    assert world.run() == 2
    assert 'different databases' in capsys.readouterr().err


def test_an_unreadable_hold_stops_the_run(world, capsys, monkeypatch):
    def down(uid):
        raise LegalHoldAuthorityUnavailable('down')

    monkeypatch.setattr('database.legal_holds.assert_account_deletion_permitted', down)
    assert world.run() == 2
    assert capsys.readouterr().err == 'failed: LegalHoldAuthorityUnavailable\n'


def test_execute_accepts_one_by_default_and_skips_the_rest(world, capsys):
    held = 'synthetic-owner-000000000003'
    world.store.docs.update(
        {
            f'users/{held}/conversations/{CID}': {'sync_merged_into': 'survivor'},
            f'users/{OTHER}/conversations/{CID}': SPOKEN,
            f'users/{OTHER}/deleted_conversations/{CID}': {'deleted_at': MARKED},
        }
    )
    world.write('exclusions.csv', held)
    world.write('protected.json', held)
    world.targets({'uid': held}, {}, {'uid': OTHER})
    world.run()
    confirmed = digest(capsys)
    assert world.run('--execute', '--confirm', confirmed) == 0
    assert [entry[0] for entry in world.accepted] == [UID]
    assert 'accepted=1\n' in capsys.readouterr().out


def test_execute_with_nothing_ready_is_not_a_success(world, capsys):
    world.held.add(UID)
    world.run()
    assert world.run('--execute', '--confirm', digest(capsys)) == 1
    assert 'accepted=0\n' in capsys.readouterr().out


def test_execute_stops_when_a_conversation_changes_after_the_check(world, capsys, monkeypatch):
    world.run()
    confirmed = digest(capsys)
    monkeypatch.setattr('utils.conversations.deletion_batch_purge.accepts_conversation_deletes', lambda: use(world))
    assert world.run('--execute', '--confirm', confirmed) == 2
    printed = capsys.readouterr()
    assert 'became used_after_request' in printed.err and 'accepted=0\n' in printed.out
    assert world.accepted == []


def use(world):
    world.store.docs[ROW] = {**SPOKEN, 'starred': True}
    return True


def test_execute_stops_at_the_first_failure_without_its_text(world, capsys, monkeypatch):
    def fail(uid, cid, **_):
        raise RuntimeError(f'{uid} {cid}')

    monkeypatch.setattr('database.conversation_tombstones.accept_deletion', fail)
    world.run()
    confirmed = digest(capsys)
    assert world.run('--execute', '--confirm', confirmed) == 2
    printed = capsys.readouterr()
    assert printed.err == 'failed: RuntimeError\n' and 'accepted=0 last=unknown' in printed.out
    assert UID not in printed.out + printed.err and CID not in printed.out + printed.err


@pytest.mark.parametrize(
    'error, text', [(ConnectionError(ROW), 'failed: ConnectionError'), (KeyboardInterrupt(ROW), 'interrupted')]
)
def test_a_stopped_read_prints_no_id(world, capsys, monkeypatch, error, text):
    def fail(*args):
        raise error

    monkeypatch.setattr(tool, 'state', fail)
    assert world.run() == 2
    printed = capsys.readouterr().err
    assert printed.startswith(text) and UID not in printed


def test_wrong_arguments_are_not_repeated(world, capsys):
    for extra in (
        ['--uid', UID],
        ['--limit', UID],
        ['--limit', '-1'],
        ['--limit', '0'],
        ['--pause', '-1'],
        ['--pause', 'nan'],
        ['--exclusion-ids', '0'],
        ['--protected-ids', '0'],
        ['--protected-ids', UID],
        ['--cleared-account-ids', '0'],
        ['--cleared-account-ids', UID],
        ['--writes-known-since', UID],
        ['--writes-known-since', '2026-11-20T12:00:00'],
        ['--writes-known-since', '9999-01-01T00:00:00+00:00'],
    ):
        with pytest.raises(SystemExit) as stopped:
            world.run(*extra)
        assert stopped.value.code == 2 and UID not in capsys.readouterr().err


def test_execute_refuses_a_runtime_that_cannot_dispatch(world, capsys, monkeypatch):
    monkeypatch.setattr('utils.conversations.deletion_batch_purge.accepts_conversation_deletes', lambda: False)
    world.run()
    confirmed = digest(capsys)
    assert world.run('--execute', '--confirm', confirmed) == 2
    assert world.accepted == []


@pytest.mark.parametrize('name', ['exclusions.csv', 'protected.json'])
def test_a_list_must_name_the_expected_number_of_accounts(world, capsys, name):
    count = {'exclusions.csv': 'exclusion_ids', 'protected.json': 'protected_ids'}[name]
    ids = [f'synthetic-owner-{number:012}' for number in range(3)]
    rows = 'an_account_identifier,why\n' + ''.join(f'{uid},dispute\n' for uid in ids)
    world.write(name, rows)
    assert world.run(**{count: 4}) == 0  # its header is as long as an id, so it counts too
    assert f'{count}=4' in capsys.readouterr().out
    hashed = [hashlib.new(kind, uid.encode()) for kind in ('md5', 'sha1', 'sha256') for uid in ids]
    packed = [base64.urlsafe_b64encode(one.digest()).decode() for one in hashed[-3:]]
    for text, expected in (
        (rows, 3),
        (rows, 5),
        ('an_account_identifier,why\n', 3),
        (json.dumps([one.hexdigest() for one in hashed]), 9),
        (json.dumps(packed), 3),
        ('uid,why\nshort-id,dispute\n', 1),
    ):
        world.write(name, text)
        assert world.run(**{count: expected}) == 2
        printed = capsys.readouterr()
        assert 'expected number' in printed.err and printed.out == ''


@pytest.mark.parametrize(
    'missing', ['--targets', '--exclusions', '--exclusion-ids', '--protected', '--protected-ids', PLACE[0], PLACE[2]]
)
def test_every_input_is_required(world, capsys, missing):
    given = {'--targets': 'targets.json', '--exclusions': 'exclusions.csv', '--protected': 'protected.json'}
    given = {name: str(world.folder / file) for name, file in given.items()}
    given |= {'--exclusion-ids': '1', '--protected-ids': '1', PLACE[0]: PLACE[1], PLACE[2]: PLACE[3]}
    assert tool.main([part for pair in given.items() for part in pair]) == 0
    del given[missing]
    with pytest.raises(SystemExit) as stopped:
        tool.main([part for pair in given.items() for part in pair])
    assert stopped.value.code == 2


def never(*args, **kwargs):
    raise AssertionError('read')


def test_execute_needs_the_cleared_accounts_and_a_check_does_not(world, capsys, monkeypatch):
    assert world.run(cleared_ids=None) == 0
    out = capsys.readouterr().out
    assert 'cleared_account_ids=not given\n' in out and 'states={"ready": 1}\n' in out
    confirm = ('--execute', '--confirm', out.split('digest=')[1].split()[0])
    assert world.run(*confirm) == 2  # that check did not see the file
    assert 'not the digest' in capsys.readouterr().err
    monkeypatch.setattr(tool, 'runtime_client', never)
    assert world.run(*confirm, cleared_ids=None) == 2
    needs = 'refused: --execute needs --cleared-accounts and --cleared-account-ids\n'
    assert capsys.readouterr() == ('', needs)
    for half in (['--cleared-accounts', str(world.folder / 'cleared.txt')], ['--cleared-account-ids', '2']):
        with pytest.raises(SystemExit) as stopped:
            world.run(*half, cleared_ids=None)
        assert stopped.value.code == 2
    assert world.accepted == []


def test_a_word_is_an_account_id_by_its_length_and_letters():
    letters = 'synthetic-Owner_0000000000000000000000000000'
    assert [size for size in range(len(letters)) if tool.is_account_id(letters[:size])] == list(range(20, 43))
    digest = hashlib.md5(b'synthetic').hexdigest()
    assert not any(map(tool.is_account_id, (digest, digest.upper(), '1' * 28)))


def test_only_a_cleared_account_is_erased(world, capsys):
    world.store.docs.update(
        {
            f'users/{OTHER}/conversations/{CID}': SPOKEN,
            f'users/{OTHER}/deleted_conversations/{CID}': {'deleted_at': MARKED},
        }
    )
    for name in ('exclusions.csv', 'protected.json'):
        world.write(name, NOBODY)
    world.canonical += [item('m1', CID), item('m2', CID)]
    world.targets({'cleared': sorted(tool.CLEARABLE)}, {'uid': OTHER})
    world.write('cleared.txt', f'{UID}-2026\n{UID[:-1]}\n{OTHER}')  # a longer or a shorter id is another account
    world.run(cleared_ids=3)
    out = capsys.readouterr().out
    assert 'cleared_account_ids=3\n' in out and 'memories_of_ready=2\n' in out
    assert 'states={"account_not_cleared": 1, "ready": 1}\nsigns={}\n' in out
    execute = ('--execute', '--limit', '5', '--confirm', out.split('digest=')[1].split()[0])
    assert world.run(*execute, cleared_ids=3) == 0
    assert [entry[0] for entry in world.accepted] == [OTHER]
    printed = capsys.readouterr()
    assert not any(uid in out + printed.out + printed.err for uid in (UID, OTHER))

    world.write('cleared.txt', NOBODY)
    world.run(cleared_ids=1)
    assert world.run(*execute[:-1], digest(capsys), cleared_ids=1) == 1
    assert states(capsys) == {'account_not_cleared': 2} and len(world.accepted) == 1
    # It counts only what nothing else stops, and a target cannot clear it.
    world.store.docs[ROW] = {**SPOKEN, 'starred': True}
    world.targets()
    world.run(cleared_ids=1)
    assert states(capsys) == {'used_after_request': 1}
    world.targets({'cleared': ['account_not_cleared']})
    assert world.run(cleared_ids=1) == 2


ONLY_IDS, WRONG_COUNT = 'one account id per line and nothing else', 'expected number'


@pytest.mark.parametrize(
    'text, mode, ids, error',
    [
        (None, None, 2, 'must exist'),
        ('', 0o600, 1, WRONG_COUNT),
        (f'{UID}\n{OTHER}\n', 0o000, 2, 'failed: PermissionError'),
        *[(f'{UID}\n{OTHER}\n', mode, 2, 'readable by their owner only') for mode in (0o644, 0o640, 0o604)],
        *[(f'{UID}\n{OTHER}\n', 0o600, ids, WRONG_COUNT) for ids in (1, 3)],
        (f'{UID}\n{UID}\n', 0o600, 2, WRONG_COUNT),
        (f'uid\n{UID}\n', 0o600, 1, ONLY_IDS),
        (f'{UID}\n\n', 0o600, 1, ONLY_IDS),
        (f'{UID},{OTHER}\n', 0o600, 2, ONLY_IDS),
        (f'{UID}\n{OTHER} not yet\n', 0o600, 2, ONLY_IDS),
        (f'{UID}\n{hashlib.md5(OTHER.encode()).hexdigest()}\n', 0o600, 1, ONLY_IDS),
    ],
)
def test_a_bad_file_of_cleared_accounts_stops_every_run(world, capsys, monkeypatch, text, mode, ids, error):
    if mode == 0 and os.geteuid() == 0:
        pytest.skip('root reads every file')
    world.run()
    confirmed = digest(capsys)
    monkeypatch.setattr(tool, 'runtime_client', never)
    path = world.folder / 'cleared.txt'
    path.unlink()
    if text is not None:
        world.write('cleared.txt', text, mode)
    for extra in ((), ('--execute', '--confirm', confirmed)):
        assert world.run(*extra, cleared_ids=ids) == 2
        printed = capsys.readouterr()
        assert printed.out == '' and error in printed.err and UID not in printed.err
    assert world.accepted == []


@pytest.mark.parametrize('empty', ['[]', '{}', 'null', '{"uid": 1}'])
def test_an_empty_target_list_is_refused(world, capsys, empty):
    world.write('targets.json', empty)
    assert world.run() == 2
    assert capsys.readouterr() == ('', 'refused: the target list is empty\n')


def test_unsafe_input_files_are_refused(world):
    os.chmod(world.folder / 'targets.json', 0o644)
    assert world.run() == 2
    world.targets()
    world.write('protected.json', '{}')
    assert world.run() == 2
    world.write('protected.json', OTHER)
    for hours in (-25, 1):
        moment = (datetime.now(timezone.utc) + timedelta(hours=hours)).timestamp()
        os.utime(world.folder / 'exclusions.csv', (moment, moment))
        assert world.run() == 2
    world.write('exclusions.csv', OTHER)
    for name in ('protected.json', 'cleared.txt'):  # these lists have no age limit
        os.utime(world.folder / name, (0, 0))
    for bad in (
        *({'note': 'x'}, {'uid': ''}, {'conversation_id': ''}, {'cleared': ['used_after_request']}),
        *({'marked_at': '2026-12-20T12:00:00'}, {'reviewed_at': '2026-12-22T12:00:00'}),
    ):
        world.targets(bad)
        assert world.run() == 2
    world.targets({}, {})
    assert world.run() == 2
    world.targets({'reviewed_at': (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
    assert world.run() == 2
    world.targets()
    assert world.run() == 0
