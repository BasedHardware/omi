"""Installed apps read conversations through the same deletion rule as a shared link."""

import json
import zlib
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from database import conversation_tombstones
from routers import conversations as routes, integration
from tests.unit.test_recording_reader_visibility import AT, UID, _row, store  # noqa: F401
from utils.conversations import media_disclosure
from utils.conversations.media_disclosure import _owner_text, project_card, visible_cards

LIST = '/v2/integrations/app/conversations'
SEARCH = '/v2/integrations/app/search/conversations'
SPEECH = [
    dict(
        id='a',
        start=0,
        end=1,
        is_user=True,
        text='withdrawn',
        person_id='p',
        translations=[dict(lang='en', text='withdrawn')],
    ),
    dict(id='b', start=0.5, end=1.5, is_user=False, text='straddling'),
    dict(
        id='c',
        start=2,
        end=3,
        is_user=True,
        text='retained',
        person_id='p',
        translations=[dict(lang='en', text='whole')],
    ),
]


def _at(seconds):
    return AT + timedelta(seconds=seconds)


def _claim(cid, start=0, end=10):
    return dict(conversation_id=cid, start=_at(start), end=_at(end))


def _add(store, cid, *, minutes=0, speech=SPEECH, sources=None, **fields):
    row = _row(cid, v3_derived=True, **fields)
    row['created_at'] = AT + timedelta(minutes=minutes)
    row['transcript_segments'] = zlib.compress(json.dumps(speech).encode())
    if sources is not None:
        row['v3_recording_ids'] = sources
    store._rows[cid] = row
    store._conversations._rows.append(row)
    return row


def _source(store, rid, claims, **fields):
    store._rows[rid] = _row(rid, recording=True, claims=claims, **fields)
    return store._rows[rid]


def _cut(store, cid='card', **fields):
    """A card whose recording lost its first second when the owner deleted the card beside it."""
    _source(store, f'{cid}-source', [_claim(cid, 1)], deleted_spans=[_claim('past', 0, 1)])
    return _add(store, cid, sources=[f'{cid}-source'], **fields)


@pytest.fixture
def app(store, monkeypatch):
    actions = [{'action': 'read_conversations'}]
    monkeypatch.setattr(integration.apps_utils, 'get_api_key_by_hash_db', lambda app_id, key: {'id': app_id})
    monkeypatch.setattr(
        integration.apps_db,
        'get_app_by_id_db',
        lambda app_id: dict(id='app', external_integration=dict(actions=actions)),
    )

    def index(**kwargs):
        # The index keeps the stored title and overview of every row, deleted or not.
        items = [
            dict(id=cid, structured=dict(title='withdrawn'))
            for cid, row in store._rows.items()
            if not row.get('recording')
        ]
        return dict(items=items, current_page=1, total_pages=2, per_page=10)

    monkeypatch.setattr(integration, 'search_conversations', index)
    api = FastAPI()
    api.include_router(integration.router)
    client = TestClient(api, headers={'Authorization': 'Bearer synthetic'})

    def call(endpoint, **params):
        params = {'uid': UID, 'max_transcript_segments': -1, **params}
        if endpoint == 'list':
            return client.get(LIST, params=params)
        return client.post(SEARCH, params=params, json={'query': 'speech'})

    return call


both = pytest.mark.parametrize('endpoint', ['list', 'search'])


def _by_id(result):
    assert result.status_code == 200, result.text
    return {row['id']: row for row in result.json()['conversations']}


@both
def test_deleted_piece_leaves_only_the_other_words(store, app, endpoint):
    whole = dict(title='withdrawn', overview='withdrawn', category='health', emoji='x')
    whole['action_items'] = [dict(description='withdrawn')]
    whole['events'] = [dict(title='withdrawn', start=AT)]
    card = _cut(
        store,
        app_id='withdrawn',
        language='en',
        external_data=dict(note='withdrawn'),
        geolocation=dict(latitude=1, longitude=2),
        apps_results=[dict(app_id='x', content='withdrawn')],
        audio_files=[dict(id='withdrawn')],
        photos=[dict(id='withdrawn')],
    )
    card['structured'] = whole
    result = app(endpoint)
    for gone in ('withdrawn', 'straddling', 'health', 'latitude', 'external_data', 'person_id'):
        assert gone not in result.text
    assert _by_id(result)['card'] == {
        'id': 'card',
        'created_at': '2026-01-01T00:00:00Z',
        'started_at': '2026-01-01T00:00:00Z',
        'finished_at': '2026-01-01T00:00:10Z',
        'source': 'omi',
        'status': 'completed',
        'discarded': False,
        'structured': dict(title='', overview='', emoji='🧠', category='other', action_items=[], events=[]),
        'transcript_segments': [dict(text='retained', is_user=True, start=2.0, end=3.0)],
    }


@both
def test_deleted_conversation_is_absent_while_its_row_is_stored(store, app, endpoint):
    for cid in ('visible', 'card'):
        store._rows.get(cid) or _add(store, cid)
        assert cid in _by_id(app(endpoint))
        store.tombstones.add(cid)
        assert cid not in _by_id(app(endpoint))


@both
def test_card_still_recording_keeps_its_place_and_state(store, app, endpoint):
    """A live card can start a moment before its first claim. Nothing was deleted, so an app must still see it."""
    _add(store, 'card', minutes=1, speech=SPEECH[2:], sources=['source'], tile_state='live')
    _source(store, 'source', [_claim('card', 0.5)])
    store._rows['card']['status'] = 'in_progress'
    rows = _by_id(app(endpoint))
    assert set(rows) == {'card', 'visible'}
    assert {key: rows['card'][key] for key in ('status', 'created_at', 'started_at', 'finished_at', 'source')} == {
        'status': 'in_progress',
        'created_at': '2026-01-01T00:01:00Z',
        'started_at': '2026-01-01T00:00:00Z',
        'finished_at': '2026-01-01T00:00:10Z',
        'source': 'omi',
    }
    assert [line['text'] for line in rows['card']['transcript_segments']] == ['retained']


@both
def test_card_without_speech_follows_the_shared_rule(store, app, endpoint):
    row = _add(store, 'card', speech=[], sources=['source'])
    _source(store, 'source', [_claim('card')])
    alone = project_card(UID, 'card', dict(row, transcript_segments=[]))
    assert ('card' in _by_id(app(endpoint))) == (alone is not None)


@both
@pytest.mark.parametrize('flag', ['v3_audio_erased', 'v3_audio_purge_pending'])
def test_card_with_erased_audio_is_absent(store, app, endpoint, flag):
    _add(store, 'card')[flag] = True
    assert list(_by_id(app(endpoint))) == ['visible']


@both
def test_both_reads_load_every_field_the_rule_needs(store, app, monkeypatch, endpoint):
    """Without ``v3_recording_ids`` in the read, the rule takes the row for an old one and cuts nothing."""
    row = _cut(store)
    masked = {key: value for key, value in row.items() if key != 'v3_recording_ids'}
    assert project_card(UID, 'card', masked) is masked
    seen, rule = {}, media_disclosure.visible_cards

    def spy(uid, rows, **kwargs):
        seen.update({row['id']: row for row in rows})
        return rule(uid, rows, **kwargs)

    monkeypatch.setattr(media_disclosure, 'visible_cards', spy)
    app(endpoint)
    assert seen['card']['v3_recording_ids'] == ['card-source']
    assert [seen['card'][key] for key in ('started_at', 'finished_at')] == [AT, _at(10)]
    assert [line['text'] for line in seen['card']['transcript_segments']] == ['withdrawn', 'straddling', 'retained']


def test_shared_function_checks_the_marker_itself(store):
    row = store._rows['visible']
    assert visible_cards(UID, [row]) == [row]
    store.tombstones.add('visible')
    assert visible_cards(UID, [row]) == []


@both
def test_marker_of_a_neighbor_card_cuts_before_the_span_is_written(store, app, endpoint):
    _add(store, 'card', sources=['source'])
    _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)])
    store.tombstones.add('neighbor')
    row = _by_id(app(endpoint))['card']
    assert [line['text'] for line in row['transcript_segments']] == ['retained']
    assert row['structured']['title'] == ''


UNREADABLE = ['row_marker', 'source', 'neighbor_marker', 'partial_response', 'row_pairing', 'source_pairing']


@both
@pytest.mark.parametrize('case', UNREADABLE)
def test_unread_deletion_state_is_a_retry_not_a_shorter_list(store, app, monkeypatch, case, endpoint):
    card = _add(store, 'card', sources=['source'])
    source = _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)])
    assert 'card' in _by_id(app(endpoint))
    target = dict(row_marker='card', source='source', partial_response='source', neighbor_marker='neighbor').get(case)
    if case == 'row_pairing':
        card['capture_time_trust'] = 'untrusted'
    elif case == 'source_pairing':
        source['capture_time_trust'] = 'untrusted'
    read = store.get_all

    def get_all(refs, field_paths=None, **kwargs):
        if any(ref.id == target and (case != 'row_marker' or 'deleted_conversations' in ref.path) for ref in refs):
            if case == 'partial_response':
                return read([ref for ref in refs if ref.id != target], field_paths, **kwargs)
            raise ServiceUnavailable('synthetic')
        return read(refs, field_paths, **kwargs)

    def user(**kwargs):
        raise TimeoutError

    monkeypatch.setattr(store, 'get_all', get_all)
    if 'pairing' in case:
        monkeypatch.setattr(store, 'get', user)
    result = app(endpoint)
    assert result.status_code == 503
    assert int(result.headers['Retry-After']) > 0
    assert result.json() == {'detail': 'Conversations temporarily unavailable'}


@pytest.mark.parametrize('case', ['marker', 'source', 'neighbor', 'pairing'])
def test_single_card_readers_still_answer_hidden_when_a_read_fails(store, monkeypatch, case):
    row = _add(store, 'card', sources=['source'])
    source = _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)])
    row = dict(row, transcript_segments=SPEECH)
    if case == 'marker':
        monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda *a: (_ for _ in ()).throw(TimeoutError()))
        assert media_disclosure.is_visible(UID, 'card', row) is False
        return
    if case == 'pairing':
        source['capture_time_trust'] = 'untrusted'
        monkeypatch.setattr(store, 'get', lambda **kw: (_ for _ in ()).throw(TimeoutError()))
        assert media_disclosure.pairing_allows(UID, source) is False
    read, target = store.get_all, 'source' if case == 'source' else 'neighbor'

    def get_all(refs, field_paths=None, **kwargs):
        if case != 'pairing' and any(ref.id == target for ref in refs):
            raise ServiceUnavailable('synthetic')
        return read(refs, field_paths, **kwargs)

    monkeypatch.setattr(store, 'get_all', get_all)
    assert project_card(UID, 'card', row) is None


@both
@pytest.mark.parametrize(
    'evidence', [dict(deleted_spans='x'), dict(claims='x'), dict(claims=7), dict(claims=[_claim('a/b')]), dict(id=1)]
)
def test_undecodable_evidence_hides_only_its_row(store, app, endpoint, evidence):
    _add(store, 'card', sources=['source'])
    _source(store, 'source', [_claim('card')]).update(evidence)
    assert list(_by_id(app(endpoint))) == ['visible']


@both
def test_uncut_rows_keep_the_same_response_bytes(store, app, monkeypatch, endpoint):
    extra = dict(external_data=dict(note='kept'), language='en', app_id='kept')
    _add(store, 'card', minutes=1, sources=['source'], **extra)
    _source(store, 'source', [_claim('card')])
    _add(store, 'legacy', minutes=2, **extra)
    _add(store, 'empty-list', minutes=3, sources=[], **extra)
    ours = app(endpoint)
    assert set(_by_id(ours)) == {'card', 'legacy', 'empty-list', 'visible'}
    assert ours.text.count('kept') == 6 and ours.text.count('withdrawn') == 3
    monkeypatch.setattr(media_disclosure, 'visible_cards', lambda uid, rows: rows)
    assert app(endpoint).content == ours.content


@both
def test_locked_card_stays_a_blank_row(store, app, endpoint):
    """Its recording is locked too, so the card rule alone would drop the row apps already list."""
    _add(store, 'card', sources=['source'], is_locked=True)
    _source(store, 'source', [_claim('card')], is_locked=True)
    row = _by_id(app(endpoint))['card']
    assert row['transcript_segments'] == [] and row['structured']['title'] == ''


def test_mixed_page_keeps_order_and_only_what_each_row_allows(store, app):
    _add(store, 'whole', minutes=5, sources=['whole-source'])
    _source(store, 'whole-source', [_claim('whole')])
    _cut(store, 'cut', minutes=4)
    _add(store, 'lost', minutes=3, sources=['no-such-recording'])
    _add(store, 'removed', minutes=2)
    store.tombstones.add('removed')
    _add(store, 'legacy', minutes=1)
    rows = _by_id(app('list'))
    assert list(rows) == ['whole', 'cut', 'legacy', 'visible']
    assert [len(row['transcript_segments']) for row in rows.values()] == [3, 1, 3, 1]


def test_search_reports_index_pages_and_nothing_from_the_index(store, app):
    _cut(store)
    result = app('search')
    assert {key: value for key, value in result.json().items() if key != 'conversations'} == dict(
        total_pages=2, current_page=1, per_page=10
    )
    assert 'withdrawn' not in result.text


def test_hidden_cards_do_not_shorten_a_page_or_lose_older_rows(store, app):
    del store._conversations._rows[:4]
    for i in range(12):
        hidden = i % 3 == 0
        _add(store, f'c{i:02}', minutes=60 - i, sources=['no-such-recording'] if hidden else None)
    expected = [f'c{i:02}' for i in range(12) if i % 3] + ['visible']
    seen, offset = [], 0
    while True:
        page = list(_by_id(app('list', limit=2, offset=offset)))
        seen += page
        if len(page) < 2:
            break
        offset += 2
    # A page that was filled reads past its own window, so the next one may repeat a row. None is lost.
    assert list(dict.fromkeys(seen)) == expected
    assert list(_by_id(app('list', limit=1))) == ['c01']
    assert list(_by_id(app('list', limit=3))) == ['c01', 'c02', 'c04']


def test_an_ordinary_page_is_one_read_and_a_long_hidden_run_is_bounded(store, app, monkeypatch):
    read, calls = integration.conversations_db.get_conversations, []

    def counted(*args, **kwargs):
        calls.append(kwargs['offset'])
        return read(*args, **kwargs)

    monkeypatch.setattr(integration.conversations_db, 'get_conversations', counted)
    _add(store, 'older', minutes=-1)
    assert list(_by_id(app('list', limit=1))) == ['visible'] and calls == [0]
    _add(store, 'hidden', minutes=1, sources=['no-such-recording'])
    assert list(_by_id(app('list'))) == ['visible', 'older'] and calls == [0, 0]
    for i in range(20):
        _add(store, f'c{i:02}', minutes=60 - i, sources=['no-such-recording'])
    calls.clear()
    assert _by_id(app('list', limit=2)) == {}
    assert calls == [0, 2, 4, 6, 8] and integration.MAX_PAGE_READS == 5


MERGED = dict(deleted=True, sync_merged_into='middle')
SHAPES = {
    'whole': dict(source=dict(claims=[('card', 0, 10)])),
    'piece_deleted': dict(source=dict(claims=[('card', 1, 10)], deleted_spans=[('past', 0, 1)])),
    'piece_unclaimed': dict(source=dict(claims=[('card', 0, 1), ('card', 2, 10)])),
    'neighbor_deleted': dict(source=dict(claims=[('gone', 0, 1), ('card', 1, 10)])),
    'neighbor_live': dict(source=dict(claims=[('next', 0, 1), ('card', 1, 10)])),
    'overlap_deleted': dict(source=dict(claims=[('gone', 0, 1), ('card', 0, 10)])),
    'overlap_live': dict(source=dict(claims=[('next', 0, 1), ('card', 0, 10)])),
    'not_claimed': dict(source=dict(claims=[('next', 0, 10)])),
    'audio_erased': dict(source=dict(claims=[], v3_audio_erased=True)),
    'one_audio_erased': dict(
        source=dict(claims=[], v3_audio_erased=True, finished_at=_at(1.8)), other=dict(claims=[('card', 0, 10)])
    ),
    'source_missing': dict(),
    'merged': dict(
        source=MERGED,
        middle=dict(MERGED, sync_merged_into='target'),
        target=dict(claims=[('card', 0, 10)], sync_merged_from=['source', 'middle']),
    ),
    'merged_piece_deleted': dict(
        source=dict(MERGED, sync_merged_into='target'),
        target=dict(claims=[('card', 1, 10)], sync_merged_from=['source'], deleted_spans=[('past', 0, 1)]),
    ),
    'merged_neighbor_deleted': dict(
        source=dict(MERGED, sync_merged_into='target'),
        target=dict(claims=[('gone', 0, 1), ('card', 1, 10)], sync_merged_from=['source']),
    ),
}
UNCUT = ['whole', 'overlap_live', 'merged']


def _install(store, shape, prefix=''):
    """Store the recordings of one shape under their own ids and return the ids its card names."""
    store.tombstones.add(f'{prefix}gone')
    for rid, fields in SHAPES[shape].items():
        row = store._rows[prefix + rid] = _row(prefix + rid, recording=True)
        for key, value in fields.items():
            if key in ('claims', 'deleted_spans'):
                value = [_claim(prefix + cid, start, end) for cid, start, end in value]
            elif key == 'sync_merged_from':
                value = [prefix + old for old in value]
            row[key] = prefix + value if key == 'sync_merged_into' else value
    return [prefix + rid for rid in ('source', 'other') if rid == 'source' or rid in SHAPES[shape]]


@both
@pytest.mark.parametrize('shape', SHAPES)
def test_an_app_reads_what_the_shared_link_shows(store, app, monkeypatch, endpoint, shape):
    monkeypatch.setattr(routes.users_db, 'get_people_by_ids', lambda *a: [])
    _add(store, 'card', sources=_install(store, shape))
    integration.redis_db.store_conversation_to_uid('card', UID)
    try:
        shared = routes.get_shared_conversation_by_id('card', Response())
    except HTTPException as error:
        assert error.status_code == 404
        shared = None
    row = _by_id(app(endpoint)).get('card')
    assert (row is None) == (shared is None) == (shape in ('not_claimed', 'audio_erased', 'source_missing'))
    if row is None:
        return
    fields = ('text', 'start', 'end', 'is_user')
    assert [[line[key] for key in fields] for line in row['transcript_segments']] == [
        [getattr(line, key) for key in fields] for line in shared.transcript_segments
    ]
    assert row['structured']['title'] == shared.structured.title == ('card' if shape in UNCUT else '')
    assert row['structured']['overview'] == shared.structured.overview


@pytest.mark.parametrize('owner', [False, True])
def test_page_gives_the_same_cards_as_one_by_one(store, monkeypatch, owner):
    rows = []
    for shape in SHAPES:
        cid = f'{shape}-card'
        rows.append(dict(_row(cid), v3_recording_ids=_install(store, shape, f'{shape}-'), transcript_segments=SPEECH))
    monkeypatch.setattr(store, 'collection', _with_queries(store))
    single = [project_card(UID, row['id'], row, owner=owner) for row in rows]
    whole = {row['id'] for row, card in zip(rows, single) if card is row}
    assert whole == {f'{shape}-card' for shape in UNCUT + ['neighbor_live'] * owner}
    assert sum(card is None for card in single) == (1 if owner else 3)
    # A page keeps the stored row where a single read keeps its title and lines only.
    text = [row if card == _owner_text(row) else card for row, card in zip(rows, single)]
    assert visible_cards(UID, rows, owner=owner) == [card for card in text if card is not None]
    assert (text != single) is owner


def _with_queries(store, reads=None):
    """Marker collection with the query the batched reader uses to learn that nothing was ever deleted."""
    collection = store.collection

    def wrapped(name):
        if name != 'deleted_conversations':
            return collection(name)

        def stream(**kwargs):
            if reads is not None:
                reads.append(1)
            return iter([SimpleNamespace(id=cid) for cid in sorted(store.tombstones)[:1]])

        query = SimpleNamespace(limit=lambda count: SimpleNamespace(stream=stream))
        return SimpleNamespace(document=collection(name).document, select=lambda fields: query)

    return wrapped


@pytest.mark.parametrize('deleted', [False, True])
def test_reads_do_not_grow_with_rows(store, monkeypatch, deleted):
    def cost(count):
        rows = []
        for i in range(count):
            _source(store, f's{i}', [_claim(f'n{i}', 0, 0.1), _claim(f'c{i}', 0.1)])
            rows.append(dict(_row(f'c{i}'), v3_recording_ids=[f's{i}'], transcript_segments=SPEECH[2:]))
        reads = []
        with monkeypatch.context() as patch:
            get_all = store.get_all
            patch.setattr(store, 'collection', _with_queries(store, reads))
            patch.setattr(store, 'get_all', lambda refs, *a, **kw: reads.append(len(refs)) or get_all(refs, *a, **kw))
            assert len(visible_cards(UID, rows)) == count
        return reads

    if deleted:
        store.tombstones.add('something-else')
    # Sources with their markers, one probe, then the markers of the cards and of their neighbors.
    assert cost(20) == ([40, 1, 40] if deleted else [40, 1])
    assert cost(50) == ([100, 1, 100] if deleted else [100, 1])
    assert cost(100) == ([200, 1, 100, 100] if deleted else [200, 1])


def test_page_without_recordings_reads_only_markers(store, monkeypatch):
    reads, get_all = [], store.get_all
    monkeypatch.setattr(store, 'get_all', lambda refs, *a, **kw: reads.append(len(refs)) or get_all(refs, *a, **kw))
    rows = [dict(_row(f'c{i}')) for i in range(3)]
    assert visible_cards(UID, rows) == rows
    assert reads == [3]
    assert visible_cards(UID, []) == [] and reads == [3]
