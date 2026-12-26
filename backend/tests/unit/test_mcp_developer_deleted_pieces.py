"""MCP and the Developer API show the owner the same cards as the conversation page in the app."""

import json
import operator
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from database import mcp_read_queries
from dependencies import ApiKeyAuth
from routers import developer, mcp as rest, mcp_sse
from tests.unit.test_integration_deleted_pieces import SHAPES, SPEECH, _add, _at, _claim, _install, _source
from tests.unit.test_integration_deleted_pieces import _cut as _cut_card
from tests.unit.test_recording_reader_visibility import AT, UID, _Snapshot, store as _store  # noqa: F401
from utils.conversations import media_disclosure, render
from utils.conversations.media_disclosure import project_card
from utils.mcp_server.errors import ToolExecutionError, stable_error_code
from utils.mcp_server.handlers import conversations as handlers

WHOLE = dict(
    title='withdrawn',
    overview='withdrawn',
    category='health',
    emoji='x',
    sections=[dict(heading='withdrawn', body_markdown='withdrawn')],
)


def _cut(store, cid='card', **fields):
    store.tombstones.add('past')  # A deletion marks the conversation before it releases its piece.
    return _cut_card(store, cid, **fields)


def _newer(store):
    _add(store, 'newer', minutes=9, speech=SPEECH[2:], starred=True, arrival_at=AT)


class _Rows:
    """The queries of these readers over live rows: filters, order, mask, position, offset, limit."""

    def __init__(self, store, read, name, **state):
        self._store, self._read, self._name = store, read, name
        self._state = dict(filters=(), order=(), fields=None, after=None, offset=0, limit=None) | state

    @property
    def _limit(self):
        return self._state['limit']

    def _with(self, **state):
        return _Rows(self._store, self._read, self._name, **{**self._state, **state})

    def where(self, *, filter):
        found = (filter.field_path, filter.op_string, filter.value)
        return self._with(filters=(*self._state['filters'], found))

    def order_by(self, path, direction='ASCENDING'):
        return self._with(order=(*self._state['order'], (path, direction == 'DESCENDING')))

    def select(self, fields):
        return self._with(fields=tuple(fields))

    def start_after(self, position):
        return self._with(after={key: getattr(value, 'id', value) for key, value in position.items()})

    def offset(self, count):
        return self._with(offset=count)

    def limit(self, count):
        return self._with(limit=count)

    def document(self, cid):
        return self._store._document(cid, self._name)

    def stream(self, **_):
        self._store.fail_if_broken([self._name])
        test = {
            '==': operator.eq,
            '>=': lambda a, b: a is not None and a >= b,
            'in': lambda a, b: a in [ref.id for ref in b],
        }
        filters = self._state['filters']
        if self._name == 'deleted_conversations':
            for path, op, refs in filters:
                if path == '__name__' and op == 'in':
                    self._store.fail_if_broken(ref.id for ref in refs)
        rows = [{'__name__': row['id'], **row} for row in self._read()]
        rows = [row for row in rows if all(test[op](row.get(path), value) for path, op, value in filters)]
        order, after = self._state['order'] or (('__name__', False),), self._state['after']
        for path, reverse in reversed(order):
            rows.sort(key=lambda row: row[path], reverse=reverse)
        if after:
            keys = [tuple(row[path] for path in after) for row in rows]
            rows = rows[keys.index(tuple(after.values())) + 1 :]
        rows = rows[self._state['offset'] :][: self._state['limit']]
        self._store.queries.append((self._name, len(rows)))
        return iter([_Snapshot(row, self._state['fields']) for row in rows])


@pytest.fixture
def store(_store, monkeypatch):  # noqa: F811
    collection, get_all = _store.collection, _store.get_all
    _store.queries, _store.points, _store.broken = [], [], set()
    rows = {
        'conversations': lambda: _store._rows.values(),
        'deleted_conversations': lambda: [dict(id=cid, deleted_at=AT, title='withdrawn') for cid in _store.tombstones],
    }
    monkeypatch.setattr(
        _store, 'collection', lambda name: _Rows(_store, rows[name], name) if name in rows else collection(name)
    )

    def fail_if_broken(names):
        if _store.broken.intersection(names):
            raise ServiceUnavailable('synthetic')

    def point_reads(refs, *args, **kwargs):
        _store.points.append(len(refs))
        fail_if_broken(ref.id for ref in refs)
        return get_all(refs, *args, **kwargs)

    _store.fail_if_broken = fail_if_broken
    monkeypatch.setattr(_store, 'get_all', point_reads)
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-test-secret-that-is-long-enough')
    ids = lambda *args, **kwargs: [cid for cid, row in _store._rows.items() if not row.get('recording')]
    outside = {
        (handlers, 'keyword_search_conversation_ids'): ids,
        (handlers, 'pinecone_enabled'): lambda: False,
        (developer, 'search_conversations'): lambda *a, **kw: dict(items=[dict(id=cid) for cid in ids()]),
        (developer, 'qa_rag'): lambda uid, question, context, **kwargs: context,
        (developer, 'check_conversation_transcript_read_limit'): lambda *args, **kwargs: None,
        (render, 'get_user_name'): lambda *args, **kwargs: 'Owner',
        (render.users_db, 'get_people_by_ids'): lambda *args, **kwargs: [],
    }
    for (module, name), stand_in in outside.items():
        monkeypatch.setattr(module, name, stand_in)
    return _store


def _tool(name, **arguments):
    def call(client, cid):
        if name in ('get_conversation_by_id', 'search_transcripts') and 'cid' in arguments:
            fields = {**arguments, 'conversation_id': cid}
            del fields['cid']
        else:
            fields = {**arguments, **(dict(conversation_ids=[cid, 'visible']) if name.endswith('_ids') else {})}
        try:
            return 200, mcp_sse.execute_tool(UID, name, fields)
        except ToolExecutionError as error:
            return error.http_status or stable_error_code(error), dict(error=error.message)

    return call


def _http(method, path, **options):
    def call(client, cid):
        response = client.request(method, path.format(cid=cid), **options)
        assert response.status_code != 503 or 'temporarily unavailable' in response.text
        return response.status_code, response.json()

    return call


MCP, DEV = '/v1/mcp/conversations', '/v1/dev/user/conversations'
LINES = dict(params=dict(include_transcript=True))
CARDS = {
    'tool_cards': _tool('get_conversations', include_hidden=True),
    'tool_arrivals': _tool('get_conversations', ingested_since=AT.isoformat(), include_hidden=True),
    'mcp_cards': _http('GET', MCP),
    'mcp_offset': _http('GET', MCP, params=dict(offset=1)),
    'dev_cards': _http('GET', DEV),
    'dev_search': _http('GET', f'{DEV}/search', params=dict(query='speech', limit=100)),
}
READS = {
    'tool_lines': _tool('get_conversations', include_hidden=True, include_transcript=True, format='segments'),
    'tool_one': _tool('get_conversation_by_id', cid=True, format='segments'),
    'tool_outline': _tool('get_conversation_by_id', cid=True, view='outline'),
    'tool_ids': _tool('get_conversations_by_ids', format='segments'),
    'tool_search': _tool('search_conversations', query='speech'),
    'tool_words': _tool('search_transcripts', query='retained'),
    'tool_words_one': _tool('search_transcripts', query='retained', cid=True),
    'mcp_lines': _http('GET', MCP, **LINES),
    'mcp_one': _http('GET', f'{MCP}/{{cid}}'),
    'mcp_search': _http('GET', f'{MCP}/search', params=dict(query='retained')),
    'dev_lines': _http('GET', DEV, **LINES),
    'dev_starred': _http('GET', DEV, params=dict(starred=True)),
    'dev_one': _http('GET', f'{DEV}/{{cid}}', **LINES),
    'dev_one_card': _http('GET', f'{DEV}/{{cid}}'),
    'dev_ask': _http('POST', '/v1/dev/user/ask', json=dict(question='what was said', limit=10)),
    'dev_rename': _http('PATCH', f'{DEV}/{{cid}}', json=dict(discarded=False)),
}
SINGLE = ('tool_one', 'tool_outline', 'tool_words_one', 'mcp_one', 'dev_one', 'dev_one_card', 'dev_rename')
# These rank titles and overviews, and a cut card has neither.
BY_TITLE = ('tool_search', 'mcp_search', 'dev_search', 'dev_ask')
WITH_LINES = ('tool_lines', 'tool_one', 'tool_ids', 'mcp_lines', 'mcp_one', 'dev_lines', 'dev_one', 'dev_rename')


@pytest.fixture(scope='module')
def client():
    app = FastAPI()
    app.include_router(developer.router)
    app.include_router(rest.router)
    key = ApiKeyAuth(UID, ['conversations:read', 'conversations:write'], app_id='app', key_id='key')
    for auth in (developer.get_auth_with_conversations_read, developer.get_auth_with_conversation_detail_read):
        app.dependency_overrides[auth] = lambda: key
    for owner in (
        developer.get_uid_with_conversations_read_ask,
        developer.get_uid_with_conversations_write,
        rest.get_uid_with_mcp_conversations_read,
        rest.get_uid_with_mcp_conversations_list_read,
        rest.get_uid_with_mcp_conversations_detail_read,
    ):
        app.dependency_overrides[owner] = lambda: UID
    return TestClient(app, headers={'Authorization': 'Bearer synthetic'})


@pytest.fixture
def read(store, client, monkeypatch):
    monkeypatch.setattr(developer.lifecycle_service, 'restore_discarded', lambda *args, **kwargs: None)

    def call(name, cid='card'):
        status, payload = (CARDS | READS)[name](client, cid)
        text = json.dumps(payload, default=str)
        return SimpleNamespace(status=status, text=text, payload=payload, cards=dict(_cards(payload, store)))

    return call


def _cards(value, store):
    """Every conversation in a response, however its protocol wraps it."""
    if isinstance(value, list):
        for item in value:
            yield from _cards(item, store)
    elif isinstance(value, dict):
        known = value.get('id') in store._rows
        if known and ('structured' in value or 'title' in value):
            yield value['id'], value
        for item in value.values():
            yield from _cards(item, store)


def _without_deletion_rule(monkeypatch):
    monkeypatch.setattr(media_disclosure, 'visible_cards', lambda uid, rows, **kwargs: rows)


def _title(card):
    title = card.get('structured', card).get('title')
    return '' if title == 'Untitled' else title


def _lines(card):
    return [line['text'] for line in card['transcript_segments']]


every = pytest.mark.parametrize('name', [*CARDS, *READS])


@every
def test_deleted_piece_leaves_an_untitled_card_with_the_other_words(store, read, name):
    extra = dict(external_data=dict(note='withdrawn'), apps_results=[dict(app_id='x', content='withdrawn')])
    _cut(store, starred=True, arrival_at=AT, geolocation=dict(latitude=1, longitude=2), **extra)['structured'] = WHOLE
    _newer(store)
    result = read(name)
    assert result.status == 200
    for gone in ('withdrawn', 'straddling', 'health', 'latitude'):
        assert gone not in result.text
    if name in BY_TITLE:
        assert 'newer' in result.cards and 'card' not in result.cards
        return
    assert _title(result.cards['card']) == '' and result.cards['card'].get('folder_id') in (None, 'work')
    if name in WITH_LINES:
        assert _lines(result.cards['card']) == ['retained']
    if name in ('tool_words', 'tool_words_one'):
        assert 'retained' in result.text
    if name in CARDS and not name.startswith('dev'):
        assert result.cards['card'].get('created_at', AT) and not result.cards['card'].get('participants')


def test_cut_changes_the_revision_and_list_and_detail_agree_on_it(store, read):
    _add(store, 'card')
    before = read('tool_cards').cards['card']['revision']
    _cut(store)
    after = read('tool_cards').cards['card']['revision']
    assert before != after == read('tool_one').cards['card']['revision']


@every
def test_deleted_conversation_is_absent_while_its_row_is_stored(store, read, name):
    _add(store, 'card', starred=True, arrival_at=AT)['structured'] = WHOLE
    _newer(store)
    assert 'card' in read(name).cards
    store.tombstones.add('card')
    result = read(name)
    assert 'card' not in result.cards and 'withdrawn' not in result.text
    assert result.status == (200 if name not in SINGLE else 'not_found' if name.startswith('tool') else 404)


@every
def test_marker_of_a_neighbor_cuts_before_the_piece_is_written(store, read, name):
    _add(store, 'card', sources=['source'], starred=True, arrival_at=AT)['structured'] = WHOLE
    _newer(store)
    _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)])
    assert _title(read(name).cards['card']) == 'withdrawn'
    store.tombstones.add('neighbor')
    result = read(name)
    assert 'straddling' not in result.text and 'withdrawn' not in result.text
    assert ('card' in result.cards) == (name not in BY_TITLE)


@every
@pytest.mark.parametrize('broken', ['source', 'neighbor', 'deleted_conversations'])
def test_unread_deletion_state_is_a_retry_in_every_protocol(store, read, name, broken):
    if broken == 'deleted_conversations':
        if name not in CARDS:
            pytest.skip('reads its sources without this query')
        # Marker probes are batched on pages with ten or more ids.
        for i in range(10):
            _add(store, f'other{i}', arrival_at=AT)
    _add(store, 'card', sources=['source'], starred=True, arrival_at=AT)['structured'] = WHOLE
    _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)])
    store.tombstones.add('other')
    store.broken.add(broken)
    result = read(name)
    assert result.status == 503 and 'withdrawn' not in result.text and not result.cards


def test_tools_report_unread_state_with_the_retryable_code(store):
    _add(store, 'card', sources=['source'])
    store.broken.add('source')
    with pytest.raises(ToolExecutionError) as error:
        handlers._visible_cards(UID, [dict(store._rows['card'], transcript_segments=SPEECH)])
    assert (stable_error_code(error.value), error.value.http_status) == ('unavailable', 503)


@every
@pytest.mark.parametrize('claims', [[(0, 1), (2, 10)], [(0.2, 10)], [(0, 2.9)]], ids=['gap', 'late', 'early end'])
def test_an_account_without_a_deletion_reads_its_cards_as_stored(store, read, monkeypatch, name, claims):
    row = _add(store, 'card', minutes=1, sources=['source'], starred=True, arrival_at=AT)
    row.update(structured=dict(WHOLE), finished_at=_at(claims[-1][1]))
    _source(store, 'source', [_claim('card', *claim) for claim in claims])
    ours = read(name)
    _without_deletion_rule(monkeypatch)
    timeless = lambda text: re.sub(r'\d\d:\d\d\.\d{6}\+00:00', '', text)
    assert timeless(read(name).text) == timeless(ours.text)


@every
def test_uncut_rows_keep_the_same_response(store, read, monkeypatch, name):
    extra = dict(starred=True, arrival_at=AT, language='en', is_call=True, apps_results=[dict(app_id='x', content='y')])
    _add(store, 'card', minutes=1, sources=['source'], **extra)
    _source(store, 'source', [_claim('card')])
    _add(store, 'missing', minutes=2, sources=['no-such-recording'], **extra)
    _add(store, 'legacy', minutes=3, **extra)
    store.tombstones.add('other')
    ours = read(name)
    assert ours.status == 200 and 'card' in ours.cards
    if name not in SINGLE and name != 'tool_ids':
        skipped = {'legacy'} if name == 'mcp_offset' else set()  # the newest
        assert {'card', 'missing', 'legacy'} - skipped <= ours.cards.keys()
    if name in CARDS:
        # The rule reads these fields; no list hands them out.
        assert 'no-such-recording' not in ours.text and '"v3_derived": true' not in ours.text
    _without_deletion_rule(monkeypatch)
    # An arrivals page also names the moment it was read.
    timeless = lambda text: re.sub(r'\d\d:\d\d\.\d{6}\+00:00', '', text)
    assert timeless(read(name).text) == timeless(ours.text)


def test_every_projection_loads_what_the_rule_reads():
    needed = {*media_disclosure.PAIRING_FIELDS, 'id', 'v3_recording_ids', 'deleted', 'is_locked'}
    needed |= {'v3_audio_erased', 'v3_audio_purge_pending', 'created_at', 'status'}
    assert needed <= set(mcp_read_queries.MCP_CONVERSATION_CARD_FIELD_PATHS)
    assert needed | {'transcript_segments'} <= set(mcp_read_queries.MCP_CONVERSATION_TRANSCRIPT_FIELD_PATHS)


@pytest.mark.parametrize('flag', ['v3_audio_erased', 'v3_audio_purge_pending'])
@every
def test_card_with_erased_audio_is_absent(store, read, name, flag):
    _add(store, 'card', starred=True, arrival_at=AT)[flag] = True
    assert 'card' not in read(name).cards


@pytest.mark.parametrize('name', CARDS)
def test_list_checks_each_recording_and_its_marker_in_one_batch_per_page(store, read, monkeypatch, name):
    for i in range(12):
        _add(store, f'c{i}', minutes=i, sources=[f's{i}'], arrival_at=AT)
        _source(store, f's{i}', [_claim(f'c{i}')])
    rule, pages = media_disclosure.visible_cards, []

    def counted(*args, **kwargs):
        pages.append(sum(len(row.get("v3_recording_ids", [])) for row in args[1]))
        return rule(*args, **kwargs)

    def cost(applied):
        store.points.clear(), store.queries.clear()
        monkeypatch.setattr(media_disclosure, 'visible_cards', applied)
        assert len(read(name).cards) >= 10
        return store.points[:], store.queries[:]

    without, ours = cost(lambda uid, rows, **kwargs: rows), cost(counted)
    # Hosted tools read recording documents, then query their markers with neighboring claims.
    assert sum(ours[0]) - sum(without[0]) == (1 if name.startswith('tool_') else 2) * sum(pages)
    assert len(ours[1]) == len(without[1]) + len(pages)


def test_uncut_list_reads_sources_without_loading_lines(store):
    rows = [dict(id=f'c{i}', v3_recording_ids=[f's{i}'], started_at=AT, finished_at=_at(10)) for i in range(40)]
    assert media_disclosure.visible_cards(UID, rows, owner=True, load=lambda ids: pytest.fail('lines')) == rows
    assert store.queries == [('deleted_conversations', 0)] and store.points == [80]


def test_list_loads_lines_only_near_a_deletion(store):
    whole = _add(store, 'whole', sources=['whole-source'])
    _source(store, 'whole-source', [_claim('whole')])
    cut = _cut(store, 'cut')
    # Its first word is not claimed, so the page shows it without a title. A list goes by deletions alone.
    beside = _add(store, 'beside', sources=['split'])
    beside['finished_at'] = _at(5)
    _source(store, 'split', [_claim('beside', 0.2, 5)], deleted_spans=[_claim('past', 5, 10)])
    uncertain = _add(store, 'uncertain', sources=['no-such-recording'])
    rows = [{k: v for k, v in row.items() if k != 'transcript_segments'} for row in (whole, cut, beside, uncertain)]
    asked = []

    def load(ids):
        asked.append(ids)
        return [dict(store._rows[cid], transcript_segments=SPEECH) for cid in ids]

    cards = media_disclosure.visible_cards(UID, rows, owner=True, load=load)
    assert asked == [['cut', 'beside']]
    assert [cards[0], cards[3]] == [rows[0], rows[3]]
    assert cards[2]['id'] == 'beside' and _title(cards[2]) == 'beside'
    assert cards[1]['structured'] == dict(title='', overview='')
    assert _lines(cards[1]) == ['retained']
    assert media_disclosure.visible_cards(UID, rows, load=load) == []


@every
def test_line_that_runs_out_of_the_card_into_a_deleted_piece_counts(store, read, name):
    speech = [dict(SPEECH[2], start=0, end=1), dict(SPEECH[0], start=2, end=3)]
    card = _add(store, 'card', sources=['source'], speech=speech, starred=True, arrival_at=AT)
    card.update(finished_at=_at(2.5), structured=WHOLE)
    _source(store, 'source', [_claim('card', 0, 2.5)], deleted_spans=[_claim('past', 2.5, 10)])
    store.tombstones.add('past')
    result = read(name)
    assert result.status == 200 and 'withdrawn' not in result.text


@pytest.mark.parametrize('name', ['dev_one', 'dev_one_card', 'dev_starred', 'dev_lines'])
def test_a_cut_card_keeps_its_folder(store, read, monkeypatch, name):
    monkeypatch.setattr(
        'utils.conversations.render.folders_db.get_folders', lambda uid: [SimpleNamespace(id='work', name='W')]
    )
    _cut(store, starred=True, folder_id='work')
    assert read(name).cards['card']['folder_id'] == 'work'


@pytest.mark.parametrize('first_cut', [False, True])
def test_a_deletion_between_two_pages_of_lines_starts_over(store, monkeypatch, first_cut):
    options, by_id = [], handlers.conversations_db.get_mcp_conversations_by_id
    spied = lambda *args, **kwargs: options.append(kwargs) or by_id(*args, **kwargs)
    monkeypatch.setattr(handlers.conversations_db, 'get_mcp_conversations_by_id', spied)
    speech = [dict(id=str(i), start=i, end=i + 0.9, is_user=True, text=f'line{i}') for i in range(9)]
    _add(store, 'card', sources=['source'], speech=speech)
    _source(store, 'source', [_claim('first', 0, 1), _claim('second', 1, 3), _claim('card')])
    if first_cut:
        store.tombstones.add('first')
    fields = dict(conversation_id='card', max_segments=2, format='segments')
    page = mcp_sse.execute_tool(UID, 'get_conversation_by_id', fields)
    seen = _lines(page['conversation'])
    again = mcp_sse.execute_tool(UID, 'get_conversation_by_id', dict(fields, cursor=page['next_cursor']))
    # The store compares the revision of the stored lines. It would refuse one that names a cut.
    assert options[-1].get('expected_transcript_revision') == (None if first_cut else '')
    first = 1 if first_cut else 0
    assert seen + _lines(again['conversation']) == [f'line{i}' for i in range(first, first + 4)]
    store.tombstones.add('second')
    with pytest.raises(ToolExecutionError, match='Transcript changed'):
        mcp_sse.execute_tool(UID, 'get_conversation_by_id', dict(fields, cursor=page['next_cursor']))


@pytest.mark.parametrize('deleted', [False, True])
@pytest.mark.parametrize('untrusted', ['card', 'recording'])
def test_a_page_of_untrusted_times_reads_the_account_once(store, monkeypatch, untrusted, deleted):
    reads, get = [], store.get
    monkeypatch.setattr(store, 'get', lambda *args, **kwargs: reads.append(1) or get(*args, **kwargs))
    monkeypatch.setattr('database.sync_capture_clock.account_created_at', lambda uid: 1.0)
    if deleted:
        store.tombstones.add('past')
    times = dict(started_at=AT, finished_at=_at(10), capture_time_trust='untrusted', v3_derived=True)
    rows = [dict(times, id=f'c{i}') for i in range(20)]
    if untrusted == 'recording':
        for row in rows:
            _source(store, f'{row["id"]}-source', [_claim(row['id'])], capture_time_trust='untrusted', v3_derived=True)
        rows = [
            dict(_add(store, row['id'], sources=[f'{row["id"]}-source']), transcript_segments=SPEECH) for row in rows
        ]
    assert media_disclosure.visible_cards(UID, rows, owner=True) == rows and len(reads) == 1


def test_a_page_compares_each_card_with_the_pairing_of_its_own_device(store, monkeypatch):
    paired = dict(early=AT, late=_at(10**6))
    monkeypatch.setattr(
        media_disclosure.pairing, 'resolve_pairing_anchor', lambda uid, *, device_key, **kwargs: paired[device_key]
    )
    times = dict(started_at=AT, finished_at=_at(10), capture_time_trust='untrusted', v3_derived=True)
    rows = [dict(times, id=f'{device}{i}', client_device_id=device) for i in range(2) for device in paired]
    shown = media_disclosure.visible_cards(UID, rows, owner=True)
    assert [card['id'] for card in shown] == ['early0', 'early1']


@every
def test_card_with_no_words_left_is_absent(store, read, name):
    """The list needs the lines of a card that a deletion touches to learn this."""
    _cut(store, speech=SPEECH[:2], starred=True, arrival_at=AT)['structured'] = WHOLE
    result = read(name)
    assert 'card' not in result.cards and 'withdrawn' not in result.text


@pytest.fixture
def lose_lines(monkeypatch):
    """From this call on, a conversation read by its id comes without its lines. Only the MCP reader says so."""

    def lose():
        for reader in ('get_mcp_conversations_by_id', 'get_conversations_by_id'):
            by_id = getattr(handlers.conversations_db, reader)

            def unavailable(*args, by_id=by_id, mark=reader.startswith('get_mcp'), **kwargs):
                rows = [dict(row) for row in by_id(*args, **kwargs)]
                for row in rows:
                    if row.pop('transcript_segments', None) is not None and mark:
                        row['_mcp_transcript_unavailable'] = True
                return rows

            monkeypatch.setattr(handlers.conversations_db, reader, unavailable)

    return lose


@pytest.mark.parametrize('name', ['tool_cards', 'mcp_cards', 'dev_cards', 'tool_one', 'mcp_one'])
def test_cut_card_whose_lines_cannot_be_read_keeps_no_notes(store, read, lose_lines, name):
    _cut(store, starred=True)['structured'] = WHOLE
    lose_lines()
    result = read(name)
    assert 'withdrawn' not in result.text
    if name in CARDS:
        assert result.status == 200 and _title(result.cards['card']) == ''
    else:
        assert result.status == 503


@pytest.mark.parametrize('name', BY_TITLE)
@pytest.mark.parametrize('reach', [5, 0], ids=['past the card', 'into the card'])
def test_a_search_does_not_drop_a_card_whose_lines_cannot_be_read(store, read, lose_lines, name, reach):
    """Only its lines tell whether the deletion reached it."""
    store.tombstones.add('past')
    _source(store, 'source', [_claim('card', 0, 4)], deleted_spans=[_claim('past', reach, reach + 1)])
    _add(store, 'card', sources=['source'])['finished_at'] = _at(4)
    assert ('card' in read(name).cards) == bool(reach)
    lose_lines()
    assert read(name).status == 503


@every
@pytest.mark.parametrize('deleted', [False, True])
@pytest.mark.parametrize('shape', ['whole', 'second', 'merged'])
def test_a_recording_locked_by_the_plan_takes_nothing_from_its_owner(store, read, name, shape, deleted):
    """The plan is asked on the card. Nobody deleted anything from this one."""
    sources = _install(store, 'whole' if shape == 'second' else shape)
    if shape == 'second':
        _source(store, 'second', [_claim('card')])
        sources.append('second')
    store.tombstones.clear()
    if deleted:
        store.tombstones.add('elsewhere')
    _add(store, 'card', sources=sources, starred=True, arrival_at=AT)
    stored = read(name)
    for row in store._rows.values():
        if row.get('recording') and row['id'] != ('source' if shape == 'second' else ''):
            row['is_locked'] = True
    locked = read(name)
    # A page of arrivals also tells the time of the call.
    assert (locked.cards or locked.text) == (stored.cards or stored.text)
    if name == 'tool_cards':
        store._rows['card']['is_locked'] = True
        assert _title(read(name).cards['card']) == 'card'


@pytest.mark.parametrize('shape', SHAPES)
@pytest.mark.parametrize('name', ['tool_one', 'mcp_lines', 'dev_one', 'dev_lines', 'tool_ids'])
def test_owner_reads_what_the_conversation_page_shows(store, read, name, shape):
    row = _add(store, 'card', sources=_install(store, shape), starred=True)
    card = project_card(UID, 'card', dict(row, transcript_segments=SPEECH), owner=True)
    result = read(name).cards.get('card')
    assert (result is None) == (card is None)
    if card is not None:
        # The page also trims lines that no claim covers. Nothing was deleted from this one, so it reads as stored.
        shown = row | dict(transcript_segments=SPEECH) if shape == 'piece_unclaimed' else card
        assert _title(result) == shown['structured']['title']
        assert _lines(result) == [line['text'] for line in shown['transcript_segments']]


@pytest.mark.parametrize('shape', SHAPES)
def test_list_title_follows_the_page_whenever_something_was_deleted(store, read, shape):
    """A list card that no deletion touches stays as stored, even where the page trims lines for another reason."""
    row = _add(store, 'card', sources=_install(store, shape))
    page = project_card(UID, 'card', dict(row, transcript_segments=SPEECH), owner=True)
    listed = read('tool_cards').cards.get('card')
    if shape == 'piece_unclaimed':
        assert _title(listed) == 'card' and page['structured']['title'] == ''
    else:
        assert (listed is None) == (page is None)
        assert page is None or _title(listed) == page['structured']['title']


@every
def test_locked_card_shows_no_words(store, read, name):
    _cut(store, starred=True, is_locked=True, arrival_at=AT)['structured'] = dict(WHOLE)
    _add(store, 'whole', sources=['whole-source'], starred=True, is_locked=True, arrival_at=AT)
    # The plan locks the recording as well. Without a deletion the title stays.
    _source(store, 'whole-source', [_claim('whole')], is_locked=True)
    _source(store, 'card-source', [_claim('card', 1)], deleted_spans=[_claim('past', 0, 1)], is_locked=True)
    result = read(name)
    assert not [word for word in ('straddling', 'retained', 'withdrawn', 'health') if word in result.text]
    assert name not in SINGLE or result.status in (402, 404, 'paid_plan_required')
    if name in CARDS and name not in ('dev_cards', 'dev_search', 'mcp_offset'):
        assert _title(result.cards['whole']) == 'whole' and _title(result.cards['card']) == ''


def test_deletion_feed_carries_an_id_and_a_time_only(store):
    store.tombstones.add('gone')
    feed = mcp_sse.execute_tool(UID, 'get_deleted_conversations', {})
    assert [set(row) for row in feed['deleted']] == [{'id', 'deleted_at'}]
    assert 'withdrawn' not in json.dumps(feed, default=str)


def _hide(store, cid, minutes):
    return _cut(store, cid, speech=SPEECH[:2], minutes=minutes)


@pytest.mark.parametrize('offset', [0, 1])
def test_hidden_cards_do_not_shorten_a_page_or_lose_older_rows(store, offset):
    for row in list(store._rows):
        del store._rows[row]
    for i in range(12):
        if i % 3 == 0:
            _hide(store, f'c{i:02}', 60 - i)
        else:
            _add(store, f'c{i:02}', minutes=60 - i)
    page, cursor = handlers.conversation_cards_page_core(UID, limit=3, offset=offset, cursor_kind='test')
    assert [row['id'] for row in page] == ['c01', 'c02', 'c04']
    seen = [row['id'] for row in page]
    while cursor:
        page, cursor = handlers.conversation_cards_page_core(UID, limit=3, cursor_token=cursor, cursor_kind='test')
        seen += [row['id'] for row in page]
    assert seen == [f'c{i:02}' for i in range(12) if i % 3]


def test_a_long_run_of_hidden_cards_is_bounded_and_resumes(store, monkeypatch):
    for i in range(10):
        _hide(store, f'c{i}', 60 - i)
    reads, page_of = [], handlers.mcp_conversation_pages.get_mcp_conversation_cards_page
    monkeypatch.setattr(
        handlers.mcp_conversation_pages,
        'get_mcp_conversation_cards_page',
        lambda *args, **kwargs: reads.append(1) or page_of(*args, **kwargs),
    )
    page, cursor = handlers.conversation_cards_page_core(UID, limit=1, cursor_kind='test')
    assert page == [] and cursor and len(reads) == handlers.MAX_PAGE_READS == 5
    page, _ = handlers.conversation_cards_page_core(UID, limit=5, cursor_token=cursor, cursor_kind='test')
    assert [row['id'] for row in page] == ['visible']


def test_arrival_feed_resumes_after_a_cut_card_when_the_response_is_full(store, monkeypatch):
    _cut(store, arrival_at=_at(1))
    _add(store, 'second', arrival_at=_at(2))
    monkeypatch.setattr(handlers, '_admit_list_cards', lambda cards, zone: (cards[:1], 0 if len(cards) > 1 else None))
    query = dict(ingested_since=AT.isoformat())
    first = mcp_sse.execute_tool(UID, 'get_conversations', query)
    assert [row['id'] for row in first['conversations']] == ['card']
    second = mcp_sse.execute_tool(UID, 'get_conversations', dict(query, cursor=first['next_cursor']))
    assert [row['id'] for row in second['conversations']] == ['second'] and not second['has_more']


def test_word_search_moves_past_a_hidden_conversation(store):
    _hide(store, 'card', 5)
    result = mcp_sse.execute_tool(UID, 'search_transcripts', dict(query='visible speech'))
    assert result['complete'] and result['examined'] == len(store._rows)
    assert [match['conversation']['id'] for match in result['matches']] == ['visible']


@pytest.mark.parametrize('name', ['tool_lines', 'mcp_lines'])
def test_list_uses_the_same_deletion_state_for_the_title_and_lines(store, read, monkeypatch, name):
    apps = [dict(app_id='x', content='withdrawn')]
    _add(store, 'card', sources=['source'], apps_results=apps)['structured'] = WHOLE
    _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)])
    get = handlers.CardTranscripts.get

    def after_delete(self, index):
        store.tombstones.add('neighbor')
        return get(self, index)

    monkeypatch.setattr(handlers.CardTranscripts, 'get', after_delete)
    result = read(name)
    assert 'withdrawn' not in json.dumps(result.cards['card'], default=str)
    assert _title(result.cards['card']) == '' and _lines(result.cards['card']) == ['retained']


@pytest.mark.parametrize('first_sources', [1, 13])
def test_word_search_charges_sources_and_resumes_at_first_unchecked_card(store, first_sources):
    store._rows.clear()
    for i in range(25):
        cid = f'card{i:02}'
        sources = [f'source{i}-{j}' for j in range(first_sources if i == 0 else 1)]
        _add(store, cid, sources=sources, minutes=60 - i)
        for source in sources:
            _source(store, source, [_claim(cid)])
    cursor, seen = None, []
    for _ in range(12):
        store.queries.clear()
        store.points.clear()
        result = mcp_sse.execute_tool(UID, 'search_transcripts', dict(query='retained', cursor=cursor))
        assert sum(max(1, size) for _, size in store.queries) + sum(store.points) <= 50
        seen.extend(hit['conversation']['id'] for hit in result['matches'])
        if result['complete']:
            break
        cursor = result['next_cursor']
        assert cursor
    assert result['complete'] and seen == [f'card{i:02}' for i in range(25)]


@pytest.mark.parametrize('name', ['tool_cards', 'mcp_cards', 'dev_cards', 'dev_search'])
def test_no_markers_still_checks_both_sources(store, read, name):
    _add(store, 'card', sources=['early', 'live'])['structured'] = WHOLE
    _source(store, 'early', [_claim('card', 0, 1)], pre_pairing_quarantined=True)['finished_at'] = _at(1)
    _source(store, 'live', [_claim('card', 1, 10)])
    assert not store.tombstones
    result = read(name)
    assert result.status == 200 and 'withdrawn' not in result.text
    if name != 'dev_search':
        assert _title(result.cards['card']) == ''


@pytest.mark.parametrize(
    'fields',
    [
        dict(pre_pairing_quarantined=True),
        dict(v3_claims_transferred_to='next'),
        dict(deleted=True),
        dict(v3_audio_erased=True),
        dict(v3_audio_purge_pending=True),
        dict(owner_uid='other'),
        dict(recording=False),
    ],
)
def test_locked_card_with_withdrawn_source_stays_hidden(store, read, fields):
    _add(store, 'card', sources=['source'], is_locked=True)['structured'] = WHOLE
    _source(store, 'source', [_claim('card')]).update(fields)
    store.tombstones.add('elsewhere')
    assert read('mcp_one').status == 404
    assert 'card' not in read('tool_cards').cards


def test_locked_card_with_invalid_sources_or_no_remaining_words_is_absent(store, read):
    _cut(store, is_locked=True, speech=SPEECH[:2])
    _add(store, 'invalid', sources=[{}], is_locked=True)
    assert read('mcp_one').status == 404
    assert read('mcp_one', 'invalid').status == 404
    assert not {'invalid', 'card'}.intersection(read('tool_cards').cards)


def test_rest_transcripts_keep_current_app_results_for_an_uncut_card(store, read):
    apps = [dict(app_id='example', content='kept')]
    _add(store, 'card', apps_results=apps)
    assert read('mcp_lines').cards['card']['apps_results'] == apps


@pytest.mark.parametrize('count', [20, 50])
def test_hosted_page_deduplicates_card_recording_and_neighbor_checks(store, monkeypatch, count):
    store._rows.clear()
    for i in range(count):
        _add(store, f'c{i}', minutes=i, sources=[f's{i}', f's{i}'])
        _source(store, f's{i}', [_claim(f'c{i}'), _claim('shared', 11, 12)])['discarded'] = True
    queries = []
    stream = _Rows.stream

    def capture(self, **kwargs):
        if self._name == 'deleted_conversations':
            ((path, op, refs),) = self._state['filters']
            assert path == '__name__' and op == 'in' and 0 < len(refs) <= 30
            queries.append([ref.id for ref in refs])
        return stream(self, **kwargs)

    monkeypatch.setattr(_Rows, 'stream', capture)
    result = mcp_sse.execute_tool(UID, 'get_conversations', dict(limit=count, include_hidden=True))
    assert len(result['conversations']) == count
    requested = [key for group in queries for key in group]
    assert len(requested) == len(set(requested))
    assert set(requested) >= {'shared', *(f'c{i}' for i in range(count)), *(f's{i}' for i in range(count))}
    assert len(queries) <= 5
    assert sum(store.points) == count


def test_incomplete_recording_batch_refuses_every_card(store, monkeypatch):
    _add(store, 'card', sources=['source', 'second'])
    _source(store, 'source', [_claim('card')])
    _source(store, 'second', [_claim('card')])
    get_all = store.get_all

    def incomplete(refs, **kwargs):
        rows = get_all(refs, **kwargs)
        return rows[:-1] if any(ref.id == 'source' for ref in refs) else rows

    monkeypatch.setattr(store, 'get_all', incomplete)
    with pytest.raises(ToolExecutionError) as result:
        mcp_sse.execute_tool(UID, 'get_conversation_by_id', {'conversation_id': 'card'})
    assert result.value.http_status == 503


def test_marker_result_expires_with_the_snapshot_and_owner():
    from database.conversation_markers import McpReadBudget

    budget = McpReadBudget.for_request(None, route='mcp')
    budget.remember_cards('other', ['other-card'], set())
    budget.remember_cards(UID, ['card', 'hidden'], {'hidden'})
    assert budget.take_cards(UID) == {'card': False, 'hidden': True}
    assert budget.take_cards(UID) == {}
    assert budget.take_cards('other') == {}


def test_short_transcripts_share_followup_batches(store, monkeypatch):
    store._rows.clear()
    for i in range(20):
        _add(store, f'card{i}', minutes=i, sources=[f'source{i}'])
        _source(store, f'source{i}', [_claim(f'card{i}')])['discarded'] = True
    batches = []
    read_batch = handlers.conversations_db.get_mcp_conversations_by_id

    def capture(uid, ids, **kw):
        batches.append((len(ids), kw['budget']))
        return read_batch(uid, ids, **kw)

    monkeypatch.setattr(handlers.conversations_db, 'get_mcp_conversations_by_id', capture)
    result = mcp_sse.execute_tool(
        UID, 'get_conversations', dict(limit=20, include_transcript=True, include_hidden=True)
    )
    assert len(result['conversations']) == 20
    assert [size for size, _ in batches] == [5, 8, 7]
    assert all(budget is batches[0][1] for _, budget in batches)
    assert sum(max(1, count) for name, count in store.queries if name == 'deleted_conversations') <= 9


def test_final_marker_response_cannot_outlive_shared_deadline(store, monkeypatch):
    from database.conversation_markers import McpReadBudget
    from utils.other.list_budget import ListReadBudgetExhausted

    now = [0.0]
    budget = McpReadBudget(deadline_monotonic=1.0, clock=lambda: now[0])
    row = _add(store, 'card', sources=['source'])
    _source(store, 'source', [_claim('card'), _claim('neighbor', 11, 12)])
    original = _Rows.stream
    calls = []

    def delayed(self, **kwargs):
        calls.append(kwargs['timeout'])
        result = original(self, **kwargs)
        now[0] += 1.1
        return result

    monkeypatch.setattr(_Rows, 'stream', delayed)
    with pytest.raises(ListReadBudgetExhausted) as error:
        media_disclosure.visible_cards(UID, [row], owner=True, budget=budget)
    assert error.value.reason == 'deadline'
    assert len(calls) == 1 and 0 < calls[0] <= 1


@pytest.mark.parametrize('stage', ['source', 'markers'])
@pytest.mark.parametrize('failures', [1, 2])
def test_retry_only_failed_visibility_batch_before_returning_text(store, monkeypatch, stage, failures):
    _add(store, 'card', sources=['source'])
    _source(store, 'source', [_claim('card'), _claim('neighbor', 11, 12)])
    points, stream = store.get_all, _Rows.stream
    calls = []

    def attempt(kwargs):
        calls.append(kwargs['timeout'])
        if len(calls) <= failures:
            raise ServiceUnavailable('synthetic')

    def read_docs(refs, **kwargs):
        if stage == 'source' and any(ref.id == 'source' for ref in refs):
            attempt(kwargs)
        return points(refs, **kwargs)

    def read_markers(self, **kwargs):
        if stage == 'markers' and self._name == 'deleted_conversations':
            attempt(kwargs)
        return stream(self, **kwargs)

    monkeypatch.setattr(store, 'get_all', read_docs)
    monkeypatch.setattr(_Rows, 'stream', read_markers)
    status, body = READS['tool_one'](None, 'card')
    assert len(calls) == 2 and 0 < calls[1] <= calls[0] <= 2
    if failures == 1:
        assert status == 200 and 'retained' in json.dumps(body, default=str)
    else:
        assert status == 503 and set(body) == {'error'} and 'retained' not in json.dumps(body)


@pytest.mark.parametrize('new_marker', [None, 'card', 'source', 'neighbor'])
@pytest.mark.parametrize('seconds', [5, 8])
def test_slow_list_only_rechecks_admitted_markers(store, monkeypatch, new_marker, seconds):
    from database.conversation_markers import McpReadBudget

    store._rows.clear()
    _add(store, 'card', sources=['source'], minutes=3)['structured'] = WHOLE
    _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)])['discarded'] = True
    _add(store, 'kept', minutes=2)
    _add(store, 'lookahead', minutes=1)
    clock = [0.0]
    render_page = handlers._list_conversations
    renders, checks = [], []
    init, stream = McpReadBudget.__init__, _Rows.stream

    def slow_page(uid, args, limit, offset, budget):
        result = render_page(uid, args, limit, offset, budget)
        renders.append(result['next_cursor'])
        clock[0] += seconds
        if new_marker:
            store.tombstones.add(new_marker)
        return result

    def capture(self, **kwargs):
        if renders:
            assert self._name == 'deleted_conversations'
            checks.append({ref.id for ref in self._state['filters'][0][2]})
        return stream(self, **kwargs)

    monkeypatch.setattr(McpReadBudget, '__init__', lambda self, **kw: init(self, clock=lambda: clock[0], **kw))
    monkeypatch.setattr(handlers, '_list_conversations', slow_page)
    monkeypatch.setattr(_Rows, 'stream', capture)
    result = mcp_sse.execute_tool(UID, 'get_conversations', dict(limit=2, fields=['title']))
    assert renders == [result['next_cursor']]
    assert checks == [{'card', 'source', 'neighbor', 'kept'}]
    assert [row['id'] for row in result['conversations']] == (['kept'] if new_marker else ['card', 'kept'])
    assert ('withdrawn' in json.dumps(result)) == (new_marker is None)


@pytest.mark.parametrize('failures', [1, 2])
def test_slow_list_only_fails_after_both_final_attempts(store, monkeypatch, failures):
    from database.conversation_markers import McpReadBudget

    store._rows.clear()
    _add(store, 'card', sources=['source'])['structured'] = WHOLE
    _source(store, 'source', [_claim('card')])['discarded'] = True
    original = _Rows.stream
    attempts = []

    def final_markers(self, **kwargs):
        if self._name == 'deleted_conversations':
            attempts.append(kwargs['timeout'])
            if len(attempts) <= failures:
                raise ServiceUnavailable('synthetic')
        return original(self, **kwargs)

    monkeypatch.setattr(McpReadBudget, 'needs_refresh', lambda self: True)
    monkeypatch.setattr(_Rows, 'stream', final_markers)
    status, body = CARDS['tool_cards'](None, 'card')
    assert len(attempts) == 2
    assert status == (200 if failures == 1 else 503)
    assert ('withdrawn' in json.dumps(body, default=str)) == (failures == 1)


def test_detail_combines_card_and_its_marker_and_requires_both(store, monkeypatch):
    _add(store, 'card')
    read = store.get_all
    batches = []

    def incomplete(refs, **kwargs):
        batches.append([ref.path for ref in refs])
        return read(refs, **kwargs)[:1]

    monkeypatch.setattr(store, 'get_all', incomplete)
    status, body = READS['tool_one'](None, 'card')
    assert status == 503 and set(body) == {'error'}
    assert batches == [[f'users/{UID}/conversations/card', f'users/{UID}/deleted_conversations/card']]
