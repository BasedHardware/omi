"""A raw v3 recording never answers the owner's speaker and folder routes. All data is synthetic."""

import copy
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from database import _client as firestore_client_module
from database import conversation_disclosure
from database import conversations as conversations_db
from database import conversations_v3
from database import folders as folders_db
from database.cells.adapters.folders import CellFolders
from database.ports.folders import FolderEntity
from routers import conversations as conversations_router
from routers import folders as folders_router
from routers import speaker_labels as speaker_labels_router
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.other import endpoints as auth
from utils.speaker_assignment_teaching import commit_manual_assignment

UID = 'synthetic-owner'
T0 = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
SECRET = 'words the owner deleted'
RAW, CARD = 'raw-recording', 'card'


def line(line_id, start, text, speaker_id=4):
    return dict(
        id=line_id,
        text=text,
        speaker=f'SPEAKER_0{speaker_id}',
        speaker_id=speaker_id,
        start=start,
        end=start + 5,
        is_user=False,
    )


def cut(start, end):
    return {'start': T0 + timedelta(seconds=start), 'end': T0 + timedelta(seconds=end)}


def stored(row_id, lines, **fields):
    return dict(
        id=row_id,
        created_at=T0,
        started_at=T0,
        finished_at=T0 + timedelta(minutes=1),
        status='completed',
        discarded=False,
        structured={'title': 'Synthetic', 'overview': 'Synthetic'},
        transcript_segments=lines,
        **fields,
    )


def app_client(*routers):
    app = FastAPI()
    for router in routers:
        app.include_router(router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
    return TestClient(app)


@pytest.fixture
def speakers(monkeypatch):
    store = StrictFirestore()
    lines = [line('s0', 0, 'kept words'), line('s1', 10, SECRET), line('s2', 20, 'more kept words')]
    store.rows[('users', UID)] = {}
    store.rows[('users', UID, 'conversations', RAW)] = stored(RAW, lines, recording=True)
    store.rows[('users', UID, 'conversations', CARD)] = stored(CARD, lines[:1], v3_derived=True)
    store.rows[('users', UID, 'people', 'p1')] = dict(id='p1', name='Synthetic person')
    monkeypatch.setattr(firestore_client_module, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(conversations_db, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(
        conversation_disclosure.conversation_tombstones,
        'is_deleted',
        lambda uid, cid: ('users', uid, 'deleted_conversations', cid) in store.rows,
    )
    for module in (conversations_router, speaker_labels_router):
        monkeypatch.setattr(module, 'record_exclusion_markers', lambda *a, **k: None)
        monkeypatch.setattr(module, 'retire_exclusion_markers', lambda *a, **k: None)
    monkeypatch.setattr(conversations_router, '_emit_speaker_identity_confirmed', lambda **k: None)
    client = app_client(conversations_router.router, speaker_labels_router.router)
    return SimpleNamespace(store=store, client=client, row=lambda cid: store.rows[('users', UID, 'conversations', cid)])


def by_index(client, cid):
    return client.patch(
        f'/v1/conversations/{cid}/segments/0/assign',
        params={'assign_type': 'person_id', 'value': 'p1', 'use_for_speech_training': 'false'},
    )


def by_speaker(client, cid, **params):
    return client.patch(
        f'/v1/conversations/{cid}/assign-speaker/4',
        params={'assign_type': 'person_id', 'value': 'p1', 'use_for_speech_training': 'false', **params},
    )


def by_lines(client, cid, ids=('s0',), **answer):
    return client.patch(
        f'/v1/conversations/{cid}/segments/assign-bulk',
        json={'segment_ids': list(ids), **(answer or {'assign_type': 'not_a_person'})},
    )


def reject(client, cid):
    return client.post(f'/v1/conversations/{cid}/speakers/4/reject', json={'kind': 'not_a_person'})


ROUTES = pytest.mark.parametrize('call', [by_index, by_speaker, by_lines, reject])


@ROUTES
@pytest.mark.parametrize('spans', [[], [cut(9, 16)]], ids=['whole', 'part-deleted'])
def test_a_raw_recording_answers_like_a_missing_conversation(speakers, call, spans):
    speakers.row(RAW)['deleted_spans'] = spans
    before = copy.deepcopy(speakers.store.rows)

    response = call(speakers.client, RAW)

    assert (response.status_code, SECRET in response.text) == (404, False)
    assert response.json() == call(speakers.client, 'never-existed').json()
    assert speakers.store.rows == before


@ROUTES
def test_a_card_can_still_be_labelled(speakers, call):
    response = call(speakers.client, CARD)

    assert response.status_code == 200
    body = response.json()
    assert body['id'] == CARD and body['structured']['title'] == 'Synthetic'
    assert [s['text'] for s in body['transcript_segments']] == ['kept words']
    assert speakers.row(CARD).get('manual_speaker_assignments')


@ROUTES
def test_a_card_with_a_deletion_marker_is_not_returned(speakers, call):
    speakers.store.rows[('users', UID, 'deleted_conversations', CARD)] = {'conversation_id': CARD}
    before = copy.deepcopy(speakers.store.rows)

    assert call(speakers.client, CARD).status_code == 404
    assert speakers.store.rows == before


@pytest.mark.parametrize(
    'call',
    [by_lines, lambda client, cid: by_speaker(client, cid, start=0, end=1000000000), by_speaker],
    ids=['not-a-person', 'one-line', 'whole-voice'],
)
def test_the_live_transcript_keeps_naming_speakers_without_deleted_words(speakers, call):
    """The phone holds the raw id while it records: its in-progress list serves that row."""
    speakers.row(RAW).update(
        status='in_progress',
        deleted_spans=[cut(9, 16)],
        claims=[{'conversation_id': CARD, **cut(0, 5)}],
        structured={'title': 'Synthetic', 'overview': SECRET},
    )

    response = call(speakers.client, RAW)

    assert response.status_code == 200
    assert SECRET not in response.text
    body = response.json()
    assert body['id'] == RAW and [s['id'] for s in body['transcript_segments']] == ['s0', 's2']
    assert speakers.row(RAW).get('manual_speaker_assignments')
    # The stored recording keeps every line; only the answer is reduced.
    kept = conversations_db._decode_transcript_segments_strict(
        UID, speakers.row(RAW)['transcript_segments'], bool(speakers.row(RAW).get('transcript_segments_compressed'))
    )
    assert [s['id'] for s in kept] == ['s0', 's1', 's2']


def test_a_deleted_line_of_a_live_recording_teaches_nothing(speakers):
    speakers.row(RAW).update(status='in_progress', deleted_spans=[cut(9, 16)])

    result = conversations_db.assign_conversation_speaker(UID, RAW, person_id='p1', speaker_id=4, live_capture=True)

    assert result[1] == ['s0', 's2']
    assert [s['id'] for s in result[0]['transcript_segments']] == ['s0', 's2']
    before = copy.deepcopy(speakers.store.rows)
    assert by_lines(speakers.client, RAW, ['s1'], assign_type='person_id', value='p1').status_code == 404
    assert speakers.store.rows == before


def test_a_hidden_line_of_a_live_recording_is_like_a_deleted_one(speakers):
    """Its owner deleted the words in another recording. A conversation of this one claims only the first line."""
    claims = [{'conversation_id': CARD, **cut(0, 5)}]
    speakers.row(RAW).update(status='in_progress', v3_hides_speech=True, claims=claims)

    response = by_speaker(speakers.client, RAW)

    assert response.status_code == 200 and SECRET not in response.text
    assert [s['id'] for s in response.json()['transcript_segments']] == ['s0']
    before = copy.deepcopy(speakers.store.rows)
    assert by_lines(speakers.client, RAW, ['s1'], assign_type='person_id', value='p1').status_code == 404
    assert speakers.store.rows == before


@pytest.mark.parametrize(
    'state, taught',
    [
        ({}, True),
        ({'deleted_spans': [cut(9, 16)]}, False),
        ({'v3_hides_speech': True, 'claims': [{'conversation_id': CARD, **cut(0, 5)}]}, False),
        ({'v3_hides_speech': False}, True),
    ],
    ids=['whole', 'part deleted', 'part hidden', 'shown again'],
)
@pytest.mark.parametrize('voice', [{'person_id': 'p1', 'is_user': False}, {'person_id': None, 'is_user': True}])
def test_a_live_recording_with_a_deleted_part_teaches_no_voice(speakers, voice, state, taught):
    """The teaching job reads the recording again, so what it may join is not limited to the edited lines."""
    speakers.row(RAW).update(status='in_progress', **state)
    jobs = SimpleNamespace(tasks=[])
    jobs.add_task = lambda job, *args, **kwargs: jobs.tasks.append(job)

    commit_manual_assignment(UID, RAW, **voice, speaker_id=4, live_capture=True, background_tasks=jobs)

    assert bool(jobs.tasks) is taught
    receipt = conversations_db.decode_manual_speaker_assignments(
        UID,
        speakers.row(RAW)['manual_speaker_assignments'],
        bool(speakers.row(RAW).get('manual_speaker_assignments_compressed')),
    )
    allowed = [entry.get('use_for_speech_training', True) for entry in receipt['speakers'].values()]
    assert allowed and all(allowed) is taught


@pytest.mark.parametrize('call', [by_index, reject])
def test_routes_no_live_client_uses_stay_closed_to_a_live_recording(speakers, call):
    speakers.row(RAW)['status'] = 'in_progress'

    assert call(speakers.client, RAW).status_code == 404


@pytest.mark.parametrize(
    'change',
    [
        {'claims': [{'conversation_id': 'gone', **cut(0, 5)}]},
        {'v3_audio_purge_pending': True},
        {'discarded': True},
        {'deleted_spans': [cut(0, 60)]},
        {'v3_hides_speech': True, 'claims': []},
    ],
    ids=['card-being-deleted', 'purge-pending', 'discarded', 'all-deleted', 'all-hidden'],
)
def test_a_live_recording_under_deletion_is_missing(speakers, change):
    speakers.row(RAW).update(status='in_progress', **change)
    speakers.store.rows[('users', UID, 'deleted_conversations', 'gone')] = {}

    response = by_lines(speakers.client, RAW)

    assert (response.status_code, SECRET in response.text) == (404, False)


class Snapshot:
    def __init__(self, ref, data, fields=None):
        self.reference, self.id, self.exists = ref, ref.id, data is not None
        self._data = data if fields is None or data is None else {k: data[k] for k in fields if k in data}

    def to_dict(self):
        return copy.deepcopy(self._data)


class Ref:
    def __init__(self, store, path):
        self.store, self.path, self.id = store, path, path.rsplit('/', 1)[-1]

    def collection(self, name):
        return Query(self.store, f'{self.path}/{name}')

    def get(self, transaction=None):
        return Snapshot(self, self.store.rows.get(self.path))

    def update(self, values):
        self.store.rows[self.path].update(values)


class Query:
    """Evaluates the folder reader's filters, order, cursor, offset, limit, mask and count."""

    def __init__(self, store, path, **options):
        self.store, self.path = store, path
        self.options = dict(filters=(), order=None, after=None, offset=0, limit=None, fields=None, count=False)
        self.options.update(options)

    def _with(self, **options):
        return Query(self.store, self.path, **{**self.options, **options})

    def document(self, doc_id):
        return Ref(self.store, f'{self.path}/{doc_id}')

    def where(self, *, filter):
        return self._with(filters=(*self.options['filters'], filter))

    def order_by(self, field, direction=None):
        return self._with(order=field)

    def start_after(self, snapshot):
        return self._with(after=snapshot.id)

    def offset(self, value):
        return self._with(offset=value)

    def limit(self, value):
        return self._with(limit=value)

    def select(self, fields):
        return self._with(fields=list(fields))

    def count(self):
        return self._with(count=True)

    def _matches(self, row):
        for item in self.options['filters']:
            value = row.get(item.field_path)
            if item.op_string == '==' and not (item.field_path in row and value == item.value):
                return False
            if item.op_string == '>' and not (isinstance(value, str) and value > item.value):
                return False
        return True

    def get(self, transaction=None):
        assert self.options['count']
        return [[SimpleNamespace(value=len(self._rows()))]]

    def _rows(self):
        found = [
            (key.rsplit('/', 1)[-1], row)
            for key, row in self.store.rows.items()
            if key.rsplit('/', 1)[0] == self.path and self._matches(row)
        ]
        if self.options['order']:
            found.sort(key=lambda item: (item[1][self.options['order']], item[0]), reverse=True)
        if self.options['after'] is not None:
            found = found[[key for key, _ in found].index(self.options['after']) + 1 :]
        found = found[self.options['offset'] :]
        return found if self.options['limit'] is None else found[: self.options['limit']]

    def stream(self, transaction=None, **_):
        for key, row in self._rows():
            yield Snapshot(self.document(key), row, self.options['fields'])


class Store:
    def __init__(self):
        self.rows = {}

    def collection(self, name):
        return Query(self, name)

    def get_all(self, refs, field_paths=None, **_):
        return [Snapshot(ref, self.rows.get(ref.path), field_paths) for ref in refs]


@pytest.fixture
def folder(monkeypatch):
    store = Store()
    root = f'users/{UID}'
    store.rows[f'{root}/folders/work'] = FolderEntity(
        id='work', name='Work', color='#000000', icon='x', order=0, created_at=T0, updated_at=T0
    ).model_dump()
    monkeypatch.setattr(folders_db, 'get_firestore_client', lambda: store)
    client = app_client(folders_router.router)

    def add(row_id, minute, **fields):
        row = {**stored(row_id, [line('s0', 0, 'kept words')], folder_id='work'), **fields}
        store.rows[f'{root}/conversations/{row_id}'] = {**row, 'created_at': T0 + timedelta(minutes=minute)}

    def page(**params):
        response = client.get('/v1/folders/work/conversations', params=params)
        assert response.status_code == 200
        return response

    return SimpleNamespace(store=store, root=root, add=add, page=page)


def donor(folder, row_id, minute, **fields):
    """An old conversation after the real v3 conversion patch; it keeps its folder."""
    folder.add(
        row_id,
        minute,
        **conversations_v3.backfill_conversion({'_v3_backfill_run': 'run', '_v3_backfill_prior': {}}),
        transcript_segments=[line('s0', 0, SECRET)],
        structured={'title': SECRET, 'overview': SECRET},
        **fields,
    )


def claims(*copies):
    return [{'conversation_id': cid, 'start': T0, 'end': T0 + timedelta(minutes=1)} for cid in copies]


def converted_copy(folder, row_id, minute, **fields):
    """As the conversion writes it: the folder stays behind on the donor."""
    folder.add(row_id, minute, v3_derived=True, backfilled=True, folder_id=None, **fields)


def count(folder, folder_id='work'):
    return folders_db.update_folder_conversation_count(UID, folder_id)


def ids(response):
    return [row['id'] for row in response.json()]


@pytest.mark.parametrize('include_discarded', [False, True])
def test_a_converted_donor_never_comes_back_in_its_folder(folder, include_discarded):
    donor(folder, 'donor-of-live-copy', 1)
    folder.add('copy', 1, v3_derived=True)
    donor(folder, 'donor-of-deleted-copy', 2, deleted_spans=[cut(0, 60)])

    response = folder.page(include_discarded=include_discarded)

    assert ids(response) == ['copy'] and SECRET not in response.text


def test_a_living_copy_takes_its_donors_place_in_the_folder(folder):
    folder.add('newer', 9)
    donor(folder, 'donor', 5, claims=claims('copy'))
    converted_copy(folder, 'copy', 5)
    folder.add('older', 1)

    response = folder.page()

    assert ids(response) == ['newer', 'copy', 'older'] and SECRET not in response.text
    assert response.json()[1]['folder_id'] == 'work'
    assert [ids(folder.page(limit=1, offset=n)) for n in range(4)] == [['newer'], ['copy'], ['older'], []]
    assert count(folder) == 3


@pytest.mark.parametrize('state', ['released', 'flagged', 'marked'])
def test_a_copy_the_owner_deleted_leaves_the_folder_with_its_donor(folder, state):
    """Deletion marks the copy, then takes its claim off the donor, then removes the row."""
    donor(folder, 'donor', 1, claims=[] if state == 'released' else claims('copy'), deleted_spans=[cut(0, 60)])
    if state != 'released':
        converted_copy(folder, 'copy', 1, deleted=state == 'flagged')
    folder.store.rows[f'{folder.root}/deleted_conversations/copy'] = {'conversation_id': 'copy'}

    response = folder.page(include_discarded=True)

    assert ids(response) == [] and SECRET not in response.text
    if state != 'marked':  # The count follows the row's own flag, as for every other card.
        assert count(folder) == 0


def test_a_missing_copy_never_brings_its_donor_back(folder):
    donor(folder, 'donor', 1, claims=claims('copy'))

    response = folder.page(include_discarded=True)

    assert ids(response) == [] and SECRET not in response.text
    assert count(folder) == 0


def test_split_and_joined_copies_are_listed_once_each(folder):
    """One donor cut into two, and a hundred and fifty joined into one across storage reads."""
    donor(folder, 'split', 500, claims=claims('part-1', 'part-2'))
    converted_copy(folder, 'part-1', 500)
    converted_copy(folder, 'part-2', 500)
    for number in range(150):
        donor(folder, f'donor-{number}', number, claims=claims('joined'))
    converted_copy(folder, 'joined', 0)

    assert ids(folder.page()) == ['part-1', 'part-2', 'joined']
    assert count(folder) == 3


def test_a_copy_the_owner_filed_stays_where_the_owner_put_it(folder):
    donor(folder, 'donor', 1, claims=claims('moved', 'unfiled', 'sorted-here', 'sorted-elsewhere'))
    folder.add('moved', 1, v3_derived=True, folder_id='personal', folder_user_set=True)
    folder.add('unfiled', 1, v3_derived=True, folder_id=None, folder_user_set=True)
    folder.add('sorted-here', 1, v3_derived=True)
    folder.add('sorted-elsewhere', 1, v3_derived=True, folder_id='personal')

    response = folder.page()

    assert sorted(ids(response)) == ['sorted-elsewhere', 'sorted-here']
    assert count(folder) == 2


def test_pages_count_visible_rows_only(folder):
    """150 donors sit between the cards, more than one storage read."""
    for number in range(6):
        folder.add(f'card-{number}', 1000 - number)
    for number in range(150):
        donor(folder, f'donor-{number}', 998)

    pages = [ids(folder.page(limit=2, offset=offset)) for offset in (0, 2, 4, 6)]

    assert pages == [['card-0', 'card-1'], ['card-2', 'card-3'], ['card-4', 'card-5'], []]
    assert ids(folder.page()) == [f'card-{number}' for number in range(6)]


def test_folder_count_equals_the_list(folder):
    folder.add('card-1', 1)
    folder.add('card-2', 2, v3_derived=True)
    donor(folder, 'donor', 3)
    donor(folder, 'deleted-donor', 4, deleted=True)
    folder.add('deleted', 5, deleted=True)
    folder.add('failed-and-quarantined', 6, status='failed', pre_pairing_quarantined=True)
    folder.add('duplicate', 7, dream_duplicate_of='card-1')
    folder.add('duplicate-elsewhere', 8, dream_duplicate_of='card-1', folder_id='personal')
    folder.add('discarded', 9, discarded=True)

    assert ids(folder.page()) == ['card-2', 'card-1']
    assert count(folder) == 2 == folder.store.rows[f'{folder.root}/folders/work']['conversation_count']


def test_a_deletion_marker_hides_a_folder_row(folder):
    folder.add('kept', 1)
    folder.add('marked', 2)
    folder.store.rows[f'{folder.root}/deleted_conversations/marked'] = {'conversation_id': 'marked'}

    assert ids(folder.page()) == ['kept']


def test_an_unreadable_deletion_marker_serves_no_folder_page(folder, monkeypatch):
    folder.add('card', 1)
    monkeypatch.setattr(folder.store, 'get_all', lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    client = app_client(folders_router.router)

    assert client.get('/v1/folders/work/conversations').status_code == 503


def test_the_cell_folder_reader_follows_the_same_rule():
    rows = {
        'donor': stored('donor', [], folder_id='work', recording=True, claims=claims('copy', 'missing')),
        'copy': stored('copy', [], folder_id=None, v3_derived=True),
        'card': stored('card', [], folder_id='work'),
        'older': stored('older', [], folder_id='work'),
    }
    cells = CellFolders.__new__(CellFolders)
    cells.store = SimpleNamespace(
        query=lambda *a, **k: [item for item in rows.items() if item[1]['folder_id'] == 'work'],
        state={'conversations': rows, 'folders': {}},
    )
    cells.receipt, cells.save = lambda *a: (None, None), lambda *a: None
    listed = CellFolders.conversations_in_folder.__wrapped__

    assert [r['id'] for r in listed(cells, 'work', limit=1)] == ['copy']
    assert [r['id'] for r in listed(cells, 'work', limit=2, offset=1)] == ['card', 'older']
    assert CellFolders.refresh_conversation_count.__wrapped__(cells, 'work') == 3
