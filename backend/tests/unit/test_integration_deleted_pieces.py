"""Installed apps read conversations through the same deletion rule as a shared link."""

import json
import zlib
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from firebase_admin.auth import UserNotFoundError
from firebase_admin.exceptions import UnavailableError
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable

from database import conversation_tombstones, sync_capture_clock
from database.conversation_disclosure import NO_SPEECH_TITLE
from database.conversation_markers import ConversationMarkersUnavailable
from routers import conversations as routes, integration
from tests.unit import test_go_merge_redirect as redirects
from tests.unit.test_go_merge_redirect import delete  # noqa: F401
from tests.unit.test_merge_own_audio import world  # noqa: F401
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
        integration.apps_utils,
        'get_app_by_id_db',
        lambda app_id: dict(id='app', approved=True, private=False, external_integration=dict(actions=actions)),
    )

    def index(**kwargs):
        # This fake index returns every stored row, so only the rule can hide one.
        items = [
            dict(id=cid, structured=dict(title='withdrawn'))
            for cid, row in store._rows.items()
            if not row.get('recording')
        ]
        return dict(items=items, current_page=1, total_pages=2, per_page=10)

    monkeypatch.setattr(integration, 'search_conversations', index)
    monkeypatch.setattr(integration, 'check_rate_limit_inline', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(store, 'collection', _with_queries(store))
    api = FastAPI()
    api.include_router(integration.router)
    client = TestClient(api, headers={'Authorization': 'Bearer synthetic'})

    def call(endpoint, **params):
        params = {'uid': UID, 'max_transcript_segments': 1000, **params}
        if endpoint == 'list':
            return client.get(LIST, params=params)
        return client.post(SEARCH, params=params, json={'query': 'speech'})

    return call


both = pytest.mark.parametrize('endpoint', ['list', 'search'])


def _by_id(result):
    assert result.status_code == 200, result.text
    return {row['id']: row for row in result.json()['conversations']}


def _whole(row):
    texts = [line['text'] for line in row['transcript_segments']]
    return texts == [line['text'] for line in SPEECH] and row['structured']['title'] == 'card'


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
    _add(store, 'card', minutes=1, sources=['source'], tile_state='live')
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
    assert _whole(rows['card'])


@both
def test_card_without_lines_is_shown_only_if_its_recording_had_no_speech(store, app, endpoint):
    """Lines that are gone may still be retold by the title and the overview."""
    for cid, title in (('silent', NO_SPEECH_TITLE), ('lost', 'card')):
        _add(store, cid, speech=[], sources=[f'{cid}-source'])['structured'] = dict(title=title, overview='')
        _source(store, f'{cid}-source', [_claim(cid)])
    assert set(_by_id(app(endpoint))) == {'silent', 'visible'}


@both
@pytest.mark.parametrize('flag', ['v3_audio_erased', 'v3_audio_purge_pending'])
def test_card_with_erased_audio_is_absent(store, app, endpoint, flag):
    _add(store, 'card')[flag] = True
    assert list(_by_id(app(endpoint))) == ['visible']


@both
def test_both_reads_load_every_field_the_rule_needs(store, app, monkeypatch, endpoint):
    """Without ``v3_recording_ids`` in the read, the rule takes the row for an old one and cuts nothing."""
    row = _cut(store, external_data=_merge('first'), sync_merged_from=['bridge'])
    masked = {key: value for key, value in row.items() if key != 'v3_recording_ids'}
    assert project_card(UID, 'card', masked) is masked
    seen, rule = {}, media_disclosure.visible_cards

    def spy(uid, rows, **kwargs):
        seen.update({row['id']: row for row in rows})
        return rule(uid, rows, **kwargs)

    monkeypatch.setattr(media_disclosure, 'visible_cards', spy)
    app(endpoint)
    assert seen['card']['v3_recording_ids'] == ['card-source']
    assert seen['card']['external_data'] == _merge('first') and seen['card']['sync_merged_from'] == ['bridge']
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
UNREADABLE += ['account', 'merged_source', 'merged_marker', 'donor_marker']
# The same reads for a card that names no recordings.
UNREADABLE += ['old_row_marker', 'old_merged_source', 'old_merged_marker', 'old_donor_marker']


@both
@pytest.mark.parametrize('case', UNREADABLE)
def test_unread_deletion_state_is_a_retry_and_then_the_card_is_back(store, app, monkeypatch, case, endpoint):
    card = _add(store, 'card', sources=['source'], external_data=_merge('first'))
    source = _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)], sync_merged_from=['donor'])
    if case.startswith('old_'):
        del card['v3_recording_ids']
        card['sync_merged_from'], case = ['donor'], case.removeprefix('old_')
    assert _whole(_by_id(app(endpoint))['card'])
    target = dict(row_marker='card', partial_response='source', merged_source='first', merged_marker='first')
    target = target.get(case, case.removesuffix('_marker'))
    if case in ('row_pairing', 'account'):
        card['capture_time_trust'] = 'untrusted'
    elif case == 'source_pairing':
        source['capture_time_trust'] = 'untrusted'
    read = store.get_all

    def get_all(refs, field_paths=None, **kwargs):
        if any(ref.id == target and case.endswith('_marker') <= ('deleted_conversations' in ref.path) for ref in refs):
            if case == 'partial_response':
                return read([ref for ref in refs if ref.id != target], field_paths, **kwargs)
            raise ServiceUnavailable('synthetic')
        return read(refs, field_paths, **kwargs)

    def fails(*args, **kwargs):
        raise UnavailableError('synthetic') if case == 'account' else TimeoutError

    with monkeypatch.context() as outage:
        outage.setattr(store, 'get_all', get_all)
        if 'pairing' in case:
            outage.setattr(store, 'get', fails)
        outage.setattr(sync_capture_clock, 'account_created_at', fails)
        result = app(endpoint)
    assert result.status_code == 503
    assert int(result.headers['Retry-After']) > 0
    assert result.json() == {'detail': 'Conversations temporarily unavailable'}
    monkeypatch.setattr(sync_capture_clock, 'account_created_at', lambda uid: AT.timestamp() - 86400)
    assert _whole(_by_id(app(endpoint))['card'])


@both
@pytest.mark.parametrize('answer', [UserNotFoundError('synthetic'), ValueError('synthetic')])
def test_account_without_a_creation_time_hides_only_its_untrusted_card(store, app, monkeypatch, answer, endpoint):
    _add(store, 'card', capture_time_trust='untrusted')

    def lookup(uid):
        raise answer

    monkeypatch.setattr(sync_capture_clock, 'account_created_at', lookup)
    assert list(_by_id(app(endpoint))) == ['visible']


def test_reads_of_a_page_have_a_time_limit_and_a_second_attempt(store):
    row = _stored(store, claims=[('next', 0, 1), ('card', 1, 10)])
    batches = _watched(store, fail_first=True)
    assert visible_cards(UID, [row]) == [row]
    # The recordings twice, then the markers of the card and its neighbor.
    assert [size for size, _ in batches] == [2, 2, 2] and all(0 < limits['timeout'] <= 2 for _, limits in batches)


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


def test_a_single_read_tells_a_failed_account_lookup_from_an_account_without_a_date(store, monkeypatch):
    row = dict(_add(store, 'card', sources=['source']), transcript_segments=SPEECH)
    _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)], capture_time_trust='untrusted')
    lookup = Mock(side_effect=UnavailableError('synthetic'))
    monkeypatch.setattr(sync_capture_clock, 'account_created_at', lookup)
    with pytest.raises(media_disclosure.CardUnreadable):  # the caller tries again later
        media_disclosure.read_card(UID, 'card', row)
    assert project_card(UID, 'card', row) is None
    lookup.side_effect = UserNotFoundError('synthetic')
    assert media_disclosure.read_card(UID, 'card', row).view is None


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
    monkeypatch.setattr(media_disclosure, 'visible_cards', lambda uid, rows, *, for_search=False: rows)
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


@pytest.fixture
def reads(monkeypatch):
    """The offset and limit of every list read, after an optional change of the stored rows."""
    read, calls = integration.conversations_db.get_conversations, []

    def counted(*args, **kwargs):
        calls.append((kwargs['offset'], kwargs['limit']))
        rows = read(*args, **kwargs)
        for change in changes:
            change()
        changes.clear()
        return rows

    changes = []
    monkeypatch.setattr(integration.conversations_db, 'get_conversations', counted)
    return SimpleNamespace(calls=calls, after=changes)


def test_an_ordinary_page_is_one_read(store, app, reads):
    _add(store, 'older', minutes=-1)
    assert list(_by_id(app('list', limit=1))) == ['visible'] and reads.calls == [(0, 1)]
    _add(store, 'hidden', minutes=1, sources=['no-such-recording'])
    reads.calls.clear()
    assert list(_by_id(app('list', limit=100))) == ['visible', 'older'] and reads.calls == [(0, 100)]


def test_a_small_page_looks_past_a_long_hidden_run_with_a_bound(store, app, reads):
    _add(store, 'older', minutes=-1)
    for i in range(20):
        _add(store, f'c{i:03}', minutes=1000 - i, sources=['no-such-recording'])
    assert list(_by_id(app('list', limit=2))) == ['visible', 'older']
    assert reads.calls == [(0, 2), (2, 50)]
    for i in range(20, 210):
        _add(store, f'c{i:03}', minutes=1000 - i, sources=['no-such-recording'])
    reads.calls.clear()
    assert _by_id(app('list', limit=2)) == {}
    assert reads.calls == [(0, 2), (2, 50), (52, 50), (102, 50), (152, 50)] and integration.MAX_PAGE_READS == 5


def test_a_card_stored_between_two_reads_of_a_page_repeats_nothing(store, app, reads):
    for i, cid in enumerate(['a', 'hidden', 'b', 'c']):
        _add(store, cid, minutes=9 - i, sources=['no-such-recording'] if cid == 'hidden' else None)
    reads.after += [lambda: _add(store, 'new', minutes=10), lambda: _add(store, 'newer', minutes=11)]
    # The rows move by two, so the second read starts before ``b`` again.
    result = app('list', limit=3)
    assert [row['id'] for row in result.json()['conversations']] == ['a', 'b', 'c']
    assert reads.calls == [(0, 3), (3, 50)]


@pytest.mark.parametrize('discarded', [False, True])
def test_a_page_moves_by_the_rows_it_used_up(store, app, reads, discarded):
    """The list drops the raw recording itself. By how many rows were returned, the next read would repeat ``a``."""
    _add(store, 'raw', minutes=9, recording=True)
    _add(store, 'hidden', minutes=8, sources=['no-such-recording'])
    for i, cid in enumerate(['a', 'b', 'c']):
        _add(store, cid, minutes=7 - i)
    result = app('list', limit=2, include_discarded=discarded)
    assert [row['id'] for row in result.json()['conversations']] == ['a', 'b']
    # With discarded rows the database layer counts the rows it shows, not the stored ones.
    assert reads.calls == [(0, 2), (2 if discarded else 3, 50)]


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
# No deletion here, only a claim that does not cover every line. The link shows no line without a claim. An app
# reads every live conversation of the account, so it gets the card as stored.
APP_UNCUT = ['piece_unclaimed', 'neighbor_live', 'not_claimed']
# One of its recordings is gone. An app gets nothing of the card.
APP_NOTHING = ['one_audio_erased']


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
def test_an_app_reads_what_the_shared_link_shows_and_every_undeleted_card(store, app, monkeypatch, endpoint, shape):
    monkeypatch.setattr(routes.users_db, 'get_people_by_ids', lambda *a: [])
    _add(store, 'card', sources=_install(store, shape))
    integration.redis_db.store_conversation_to_uid('card', UID)
    try:
        shared = routes.get_shared_conversation_by_id('card', Response())
    except HTTPException as error:
        assert error.status_code == 404
        shared = None
    row = _by_id(app(endpoint)).get('card')
    assert (shared is None) == (shape in ('not_claimed', 'audio_erased', 'source_missing'))
    if shape in APP_UNCUT:
        assert _whole(row) and (shared is None or shared.structured.title == '')
        return
    assert (row is None) == (shared is None or shape in APP_NOTHING)
    if row is None:
        return
    fields = ('text', 'start', 'end', 'is_user')
    assert [[line[key] for key in fields] for line in row['transcript_segments']] == [
        [getattr(line, key) for key in fields] for line in shared.transcript_segments
    ]
    assert row['structured']['title'] == shared.structured.title == ('card' if shape in UNCUT else '')
    assert row['structured']['overview'] == shared.structured.overview


@pytest.mark.parametrize('owner', [False, True])
def test_page_gives_the_same_cards_as_one_by_one_and_an_app_every_undeleted_card(store, monkeypatch, owner):
    rows = []
    for shape in SHAPES:
        cid = f'{shape}-card'
        rows.append(dict(_row(cid), v3_recording_ids=_install(store, shape, f'{shape}-'), transcript_segments=SPEECH))
    monkeypatch.setattr(store, 'collection', _with_queries(store))
    single = [project_card(UID, row['id'], row, owner=owner) for row in rows]
    whole = {row['id'] for row, card in zip(rows, single) if card is row}
    assert whole == {f'{shape}-card' for shape in UNCUT + ['neighbor_live'] * owner}
    assert sum(card is None for card in single) == (1 if owner else 3)
    if owner:
        # A page keeps the stored row where a single read keeps its title and lines only, or trims unclaimed lines.
        uncut = lambda row, card: card == _owner_text(row) or row['id'] == 'piece_unclaimed-card'
        text = [row if uncut(row, card) else card for row, card in zip(rows, single)]
        assert text != single
        single = text
    else:
        single = [row if row['id'].removesuffix('-card') in APP_UNCUT else card for row, card in zip(rows, single)]
        single = [None if row['id'].removesuffix('-card') in APP_NOTHING else card for row, card in zip(rows, single)]
    assert visible_cards(UID, rows, owner=owner) == [card for card in single if card is not None]


def _merge(*sources):
    return dict(merge_metadata=dict(source_conversation_ids=list(sources)))


def _stored(store, *, claims, speech=SPEECH, spans=(), other=None, live=(), **fields):
    """A card with its recordings, as a page hands it to the rule: with decoded lines."""
    _source(store, 'source', [_claim(*claim) for claim in claims], deleted_spans=[_claim('past', *at) for at in spans])
    if other:
        _source(store, 'second', [_claim(*claim) for claim in other])
    for cid in live:
        _add(store, cid)
    row = _add(store, 'card', speech=speech, sources=['source', 'second'][: 2 if other else 1], **fields)
    return dict(row, transcript_segments=speech)


def _line(start, end):
    return dict(id='x', start=start, end=end, is_user=False, text='line')


UNTOUCHED = {
    'overlapping_voices': dict(claims=[('next', 0, 1), ('card', 0.8, 10)]),
    'second_device': dict(claims=[('card', 0, 1), ('next', 1, 10)], other=[('next', 0, 1), ('card', 1.7, 10)]),
    'merged': dict(claims=[('card', 0, 1), ('card', 2, 10)], external_data=_merge('first', 'last')),
    'merge_still_running': dict(
        claims=[('first', 0, 1), ('last', 1, 10)], live=['first', 'last'], external_data=_merge('first', 'last')
    ),
    'merge_rounding': dict(
        claims=[('card', 0, 10)], speech=[_line(0, 10.000000001)], external_data=_merge('first', 'last')
    ),
    'claim_after_the_start': dict(claims=[('card', 0.2, 10)]),
    'single_instant': dict(claims=[('card', 0, 10)], speech=[_line(0, 1), _line(10, 10)]),
    'line_past_the_end': dict(claims=[('card', 0, 10)], speech=[_line(9, 11)]),
    'deleted_elsewhere': dict(claims=[('card', 0.2, 10)], spans=[(-20, -10), (30, 40)]),
    'deleted_up_to_the_edge': dict(claims=[('card', 0.2, 10)], spans=[(-20, 0), (10, 40)]),
}


@both
@pytest.mark.parametrize('case', UNTOUCHED)
def test_a_card_no_deletion_touches_reaches_an_app_as_stored(store, app, endpoint, case):
    row = _stored(store, **UNTOUCHED[case])
    assert project_card(UID, 'card', row) is not row, 'the strict rule must cut it, or this shows nothing'
    assert visible_cards(UID, [row]) == [row]
    answer = _by_id(app(endpoint))['card']
    assert [line['text'] for line in answer['transcript_segments']] == [
        line['text'] for line in row['transcript_segments']
    ]
    assert answer['structured']['title'] == 'card'


TOUCHED_BY_TIME = {
    'on_a_line': dict(spans=[(2, 2.5)]),
    'between_the_lines': dict(spans=[(5, 6)]),
    'on_the_edge': dict(spans=[(9.9995, 12)]),
    'on_a_line_past_the_end': dict(spans=[(10.5, 12)], speech=[*SPEECH, _line(9, 11)]),
    'at_a_single_instant': dict(spans=[(10, 12)], speech=[*SPEECH, _line(10, 10)]),
    'at_a_single_instant_at_the_start': dict(spans=[(-5, 0)], speech=[*SPEECH, _line(0, 0)]),
    'by_a_marked_neighbor': dict(claims=[('gone', 5, 6), ('card', 0.2, 10)]),
}


@pytest.mark.parametrize('case', TOUCHED_BY_TIME)
def test_a_card_a_deletion_touches_follows_the_strict_rule(store, case):
    store.tombstones.add('gone')
    row = _stored(store, **{'claims': [('card', 0.2, 10)], **TOUCHED_BY_TIME[case]})
    strict = project_card(UID, 'card', row)
    assert strict['structured']['title'] == '' and len(strict['transcript_segments']) < len(row['transcript_segments'])
    assert visible_cards(UID, [row]) == [strict]


UNKNOWN = {
    'no_lines': dict(speech=[]),
    'lines_not_a_list': dict(speech='x'),
    'line_without_an_end': dict(speech=[*SPEECH, dict(id='x', start=3, text='line')]),
    'line_backwards': dict(speech=[*SPEECH, _line(5, 4)]),
    'line_before_the_start': dict(speech=[*SPEECH, _line(-1, 1)]),
    'line_not_a_number': dict(speech=[*SPEECH, _line(float('nan'), 4)]),
    'line_out_of_range': dict(speech=[*SPEECH, _line(1, 1e300)]),
    'recording_missing': dict(other=[('card', 0, 10)]),
    'card_that_ends_before_it_starts': dict(),
    'neighbor_without_an_end': dict(claims=[('next', 20, 30), ('card', 0.2, 10)]),
}


@pytest.mark.parametrize('case', UNKNOWN)
def test_a_card_whose_times_cannot_be_checked_follows_the_strict_rule(store, case):
    row = _stored(store, **{'claims': [('card', 0.2, 10)], **UNKNOWN[case]})
    if case == 'card_that_ends_before_it_starts':
        row['finished_at'] = _at(-5)
    if case == 'recording_missing':
        del store._rows['second']
    if case == 'neighbor_without_an_end':
        del store._rows['source']['claims'][0]['end']
    strict = project_card(UID, 'card', row)
    assert strict is None or strict['structured']['title'] == ''
    assert visible_cards(UID, [row]) == [strict] * (strict is not None)


def _marked(cid):
    return lambda store: store.tombstones.add(cid)


def _left(**fields):
    return lambda store: store._rows.update(first=_row('first', **fields))


TOUCHED_BY_ORIGIN = {
    'its_audio_erased': _left(v3_audio_erased=True),
    'its_erasure_pending': _left(v3_audio_purge_pending=True),
    'its_row_locked': _left(is_locked=True),
    'its_row_hidden': _left(home_hidden_reason='pre_pairing', pre_pairing_quarantined=True),
    'its_row_deleted': _left(deleted=True),
    'its_row_moved_elsewhere': _left(deleted=True, sync_merged_into='elsewhere'),
    'merged_into_the_card': _marked('bridge'),
    'merged_into_the_recording': _marked('donor'),
    'recording_deleted': _marked('source'),
    'recording_erased': lambda store: store._rows['source'].update(
        v3_audio_erased=True, started_at=_at(50), finished_at=_at(60)
    ),
    'recording_locked_and_deleted': lambda store: (
        store._rows['source'].update(is_locked=True),
        store.tombstones.add('source'),
    ),
    'recording_locked_and_erased': lambda store: store._rows['source'].update(is_locked=True, v3_audio_erased=True),
}


# How the card names its recordings. A claim over the whole card says nothing about what else it was made from.
RECORDED = {
    'late_claim': dict(claims=[('card', 0.2, 10)]),
    'full_claim': dict(claims=[('card', 0, 10)]),
    'two_full_claims': dict(claims=[('card', 0, 10)], other=[('card', 0, 10)]),
    'locked': dict(claims=[('card', 0, 10)], is_locked=True),
    'none': dict(claims=[]),
}


def _recorded(store, recorded, **fields):
    row = _stored(store, **RECORDED[recorded], **fields)
    if recorded == 'none':
        for stored in (row, store._rows['card']):
            del stored['v3_recording_ids']
    return row


# A card that names no recording has none to lose, and a locked card is a blank row whatever became of its recording.
ORIGINS = [
    (case, recorded)
    for case in TOUCHED_BY_ORIGIN
    for recorded in RECORDED
    if not (recorded == 'none' and 'recording' in case or recorded == 'locked' and case.startswith('recording'))
]


@pytest.mark.parametrize('case, recorded', ORIGINS)
def test_an_app_gets_nothing_of_a_card_made_from_something_deleted_whatever_the_times_say(store, case, recorded):
    row = _recorded(store, recorded, external_data=_merge('first', 'last'), sync_merged_from=['bridge'])
    store._rows['source']['sync_merged_from'] = ['donor']
    mine = visible_cards(UID, [row], owner=True)
    assert visible_cards(UID, [row]) == [row]
    TOUCHED_BY_ORIGIN[case](store)
    assert visible_cards(UID, [row]) == []
    if not case.startswith('recording'):
        assert visible_cards(UID, [row], owner=True) == mine


def _shown_to_others(row):
    """To an app, and to anyone who opens the shared link."""
    app, link = visible_cards(UID, [row]) != [], project_card(UID, row['id'], row) is not None
    assert app == link
    return app


def test_nobody_else_gets_a_card_with_a_recording_that_was_merged_with_a_deleted_one(store):
    """The card still names the recording it was made from, and that one moved into ``target``."""
    row = dict(_row('card'), v3_recording_ids=_install(store, 'merged'), transcript_segments=SPEECH)
    store._rows['target']['sync_merged_from'].append('donor')
    assert visible_cards(UID, [row]) == [row] and _shown_to_others(row)
    store.tombstones.add('donor')
    assert not _shown_to_others(row)


@both
def test_a_locked_recording_takes_only_its_own_words_from_an_app(store, app, endpoint):
    """The plan withholds it. Nobody deleted it, so the app keeps the words of the other recording."""
    row = _stored(store, claims=[('card', 0, 1.8)], other=[('card', 1.8, 10)])
    store._rows['source'].update(started_at=_at(0), finished_at=_at(1.8), is_locked=True)
    store._rows['second'].update(started_at=_at(1.8), finished_at=_at(10))
    (card,) = visible_cards(UID, [row])
    assert card == project_card(UID, 'card', row) and card['structured'] == {'title': '', 'overview': ''}
    assert [line['text'] for line in card['transcript_segments']] == ['retained']
    assert 'card' in _by_id(app(endpoint))
    # Its own times can be wrong. Its words stay withheld.
    store._rows['source'].update(started_at=_at(50), finished_at=_at(60))
    (card,) = visible_cards(UID, [row])
    assert [line['text'] for line in card['transcript_segments']] == ['retained']
    store.tombstones.add('source')
    assert visible_cards(UID, [row]) == [] and 'card' not in _by_id(app(endpoint))


@pytest.mark.parametrize('deleted', ['span', 'neighbor'])
def test_what_was_deleted_from_a_locked_recording_still_counts(store, deleted):
    """Its stored times can miss the deletion."""
    row = _stored(store, claims=[('gone', 2, 2.5), ('card', 0, 1)], other=[('card', 0, 10)])
    store._rows['source'].update(started_at=_at(0), finished_at=_at(1), is_locked=True)
    (card,) = visible_cards(UID, [row])
    assert [line['text'] for line in card['transcript_segments']] == ['retained']
    if deleted == 'span':
        store._rows['source']['deleted_spans'] = [_claim('past', 2, 2.5)]
    else:
        store.tombstones.add('gone')
    assert not any(
        line['text'] == 'retained' for card in visible_cards(UID, [row]) for line in card['transcript_segments']
    )


def test_a_page_for_the_owner_asks_the_plan_on_the_card(store):
    """A locked recording hides nothing from its owner there. What was deleted from it still counts."""
    row = _stored(store, claims=[('card', 0, 1), ('next', 2, 3)], other=[('card', 0, 2)])
    store._rows['source'].update(started_at=_at(0), finished_at=_at(1), is_locked=True)
    assert visible_cards(UID, [row], owner=True) == [row]
    store.tombstones.add('next')
    (card,) = visible_cards(UID, [row], owner=True)
    assert card['structured']['title'] == '' and [line['text'] for line in card['transcript_segments']] != [
        line['text'] for line in SPEECH
    ]


@pytest.mark.parametrize(
    'fields',
    [
        dict(deleted=True),
        dict(v3_claims_transferred_to='elsewhere'),
        dict(v3_audio_erased=True),
        dict(v3_audio_purge_pending=True),
        dict(home_hidden_reason='pre_pairing', pre_pairing_quarantined=True),
        dict(id=None),
    ],
)
def test_a_locked_recording_that_was_also_withdrawn_hides_the_whole_card(store, fields):
    """Its stored times lie elsewhere and another recording claims the card, so only the rule for origins can tell.

    Without its id the marker of the recording cannot be found.
    """
    row = _stored(store, claims=[('card', 0, 1)], other=[('card', 0, 10)])
    store._rows['source'].update(started_at=_at(50), finished_at=_at(60), is_locked=True)
    assert visible_cards(UID, [row]) != []
    store._rows['source'].update(fields)
    if fields == dict(id=None):
        del store._rows['source']['id']
    assert visible_cards(UID, [row]) == []


ORIGINS_UNKNOWN = {
    'merged_from_nothing': dict(external_data=_merge()),
    'merged_from_a_bad_id': dict(external_data=_merge('first', 'a/b')),
    'merged_without_a_list': dict(external_data=dict(merge_metadata=dict(merged_at='x'))),
    'merge_not_readable': dict(external_data=dict(merge_metadata='first')),
    'earlier_merge_not_a_list': dict(
        external_data=dict(merge_metadata=dict(source_conversation_ids=['first'], earlier_source_ids='last'))
    ),
    'earlier_merge_with_a_bad_id': dict(
        external_data=dict(merge_metadata=dict(source_conversation_ids=['first'], earlier_source_ids=['a/b']))
    ),
    'donors_not_a_list': dict(sync_merged_from='first'),
    'donor_with_a_bad_id': dict(sync_merged_from=['first', 'a/b']),
}


@pytest.mark.parametrize('recorded', RECORDED)
@pytest.mark.parametrize('case', ORIGINS_UNKNOWN)
def test_an_app_gets_nothing_of_a_card_that_does_not_say_what_it_was_made_from(store, case, recorded):
    row = _recorded(store, recorded, **ORIGINS_UNKNOWN[case])
    assert not _shown_to_others(row)
    assert visible_cards(UID, [row, store._rows['visible']]) == [store._rows['visible']]


@pytest.mark.parametrize('left', ['nothing', 'redirect', 'marker'])
def test_what_a_merge_leaves_behind_is_not_a_deletion(store, world, delete, left):
    """The merge is the real one. ``merge_cleanup.go`` removes a source with a marker that names the merged card."""
    for i, (cid, rid) in enumerate([('source', 'rec'), ('last', 'rec2')]):
        world.v3(cid, rid, 200 * i, 10, 1)
        world.rows[cid]['transcript_segments'] = [dict(SPEECH[2], id=cid, text=cid)]
    world.merge('merged', 'source', 'last')
    card = world.rows['merged']
    assert card['external_data']['merge_metadata']['source_conversation_ids'] == ['source', 'last']
    assert [line['text'] for line in card['transcript_segments']] == ['source', 'last']
    if left == 'redirect':
        documents = {redirects.SOURCE: redirects._source(), redirects.MERGED: card}
        delete(documents)
        world.rows['source'] = documents[redirects.SOURCE]
        assert world.rows['source']['sync_merged_into'] == 'merged' and card['sync_merged_from'] == ['source']
    if left == 'marker':
        store.tombstones.add('source')
        store.moved['source'] = 'merged'
    store._rows.update(world.rows)
    assert visible_cards(UID, [card]) == [card]
    store.moved['source'] = 'elsewhere'
    assert visible_cards(UID, [card]) == [card] * (left != 'marker') and _shown_to_others(card) is (left != 'marker')
    store.moved.clear()
    store.tombstones.add('last')
    assert not _shown_to_others(card)


@pytest.mark.parametrize('left', ['nothing', 'marker', 'redirect'])
@pytest.mark.parametrize('deleted', ['source', 'last'])
@pytest.mark.parametrize('before', [True, False])
def test_a_card_merged_again_is_hidden_when_a_source_of_the_first_merge_is_deleted(store, world, left, deleted, before):
    """Both merges are the real ones. The row of the first result is gone after the second."""
    for i, (cid, rid) in enumerate([('source', 'rec'), ('last', 'rec2'), ('next', 'rec3')]):
        world.v3(cid, rid, 200 * i, 10, 1)
        world.rows[cid]['transcript_segments'] = [dict(SPEECH[2], id=cid, text=cid)]
    world.merge('merged', 'source', 'last')
    if before:
        store.tombstones.add(deleted)
    world.merge('twice', 'merged', 'next')
    card = world.rows['twice']
    assert [line['text'] for line in card['transcript_segments']] == ['source', 'last', 'next']
    if left == 'marker':
        store.tombstones.update(['source', 'last', 'merged', 'next'])
        store.moved.update(source='merged', last='merged', merged='twice', next='twice')
        if before:
            del store.moved[deleted]
    if left == 'redirect':
        for cid in ('source', 'last'):
            world.rows[cid] = _row(cid, deleted=True, sync_merged_into='merged')
    store._rows.update(world.rows)
    assert visible_cards(UID, [card]) == [card] * (not before) and _shown_to_others(card) is not before
    store.tombstones.add(deleted)
    store.moved.pop(deleted, None)
    assert not _shown_to_others(card)


def test_a_card_merged_three_times_still_names_the_sources_of_the_first_merge(store, world):
    for i, cid in enumerate(['source', 'last', 'next', 'final']):
        world.v3(cid, f'rec{i}', 200 * i, 10, 1)
        world.rows[cid]['transcript_segments'] = [dict(SPEECH[2], id=cid, text=cid)]
    world.merge('merged', 'source', 'last')
    world.merge('twice', 'merged', 'next')
    world.merge('thrice', 'twice', 'final')
    card = world.rows['thrice']
    store._rows.update(world.rows)
    assert visible_cards(UID, [card]) == [card] and _shown_to_others(card)
    store.tombstones.add('source')
    assert not _shown_to_others(card)


def test_a_redirect_of_a_redirect_still_leads_to_the_merged_card(store):
    row = _stored(store, claims=[('card', 0.2, 10)], external_data=_merge('first', 'last'))
    _left(deleted=True, sync_merged_into='middle')(store)
    store._rows['middle'] = _row('middle', deleted=True, sync_merged_into='card')
    assert visible_cards(UID, [row]) == [row] and _shown_to_others(row)
    # The owner can delete a source that a merge already moved.
    store.tombstones.add('first')
    assert not _shown_to_others(row)


@pytest.mark.parametrize('merges,shown', [(15, True), (16, False), (40, False)])
def test_a_shared_page_follows_a_chain_of_merges_only_so_far(store, monkeypatch, merges, shown):
    row = dict(_row('card'), external_data=_merge('source-0'), transcript_segments=SPEECH)
    for n in range(merges):
        into = f'source-{n + 1}' if n + 1 < merges else 'card'
        store._rows[f'source-{n}'] = _row(f'source-{n}', deleted=True, sync_merged_into=into)
    read, get_all = [], store.get_all
    monkeypatch.setattr(store, 'get_all', lambda refs, *a, **k: read.extend(refs) or get_all(refs, *a, **k))
    assert (project_card(UID, 'card', row) is not None) is shown
    assert len(read) <= 2 * 16


@pytest.mark.parametrize('field', ['sources', 'donors'])
@pytest.mark.parametrize('many,shown', [(500, True), (501, False)])
def test_a_shared_page_asks_about_only_so_many_merged_conversations(store, monkeypatch, field, many, shown):
    monkeypatch.setattr(media_disclosure, 'deleted_ids', lambda *_, **__: set())
    ids = [f'source-{n}' for n in range(many)]
    row = dict(_row('card'), transcript_segments=SPEECH)
    row.update({'external_data': _merge(*ids)} if field == 'sources' else {'sync_merged_from': ids})
    read, get_all = [], store.get_all
    monkeypatch.setattr(store, 'get_all', lambda refs, *a, **k: read.extend(refs) or get_all(refs, *a, **k))
    assert (project_card(UID, 'card', row) is not None) is shown
    assert shown or read == []


@pytest.mark.parametrize('many,shown', [(249, True), (251, False)])
def test_a_shared_page_counts_the_merges_before_a_merge_too(store, monkeypatch, many, shown):
    monkeypatch.setattr(media_disclosure, 'deleted_ids', lambda *_, **__: set())
    ids = [f'source-{n}' for n in range(many)]
    for cid in ids:
        store._rows[cid] = _row(cid, deleted=True, sync_merged_into=f'{cid}-next')
        store._rows[f'{cid}-next'] = _row(f'{cid}-next', deleted=True, sync_merged_into='card')
    row = dict(_row('card'), external_data=_merge(*ids), transcript_segments=SPEECH)
    read, get_all = [], store.get_all
    monkeypatch.setattr(store, 'get_all', lambda refs, *a, **k: read.extend(refs) or get_all(refs, *a, **k))
    assert (project_card(UID, 'card', row) is not None) is shown
    assert len(read) <= 2 * 500


def test_a_shared_page_whose_merged_conversations_cannot_be_checked_is_not_decided(store, monkeypatch):
    row = dict(_row('card'), sync_merged_from=['donor'], transcript_segments=SPEECH)
    monkeypatch.setattr(media_disclosure, 'deleted_ids', Mock(side_effect=ConversationMarkersUnavailable()))
    with pytest.raises(media_disclosure.CardUnreadable):
        media_disclosure.read_card(UID, 'card', row)


MERGES = {
    'source_still_there': dict(claims=[('first', 0, 1), ('last', 1, 10)], live=['first', 'last']),
    'source_gone': dict(claims=[('card', 0, 10)]),
    'without_recordings': dict(claims=[]),
    'locked': dict(claims=[('card', 0, 10)], is_locked=True),
}


@both
@pytest.mark.parametrize('case', MERGES)
def test_a_source_deleted_while_its_merge_runs_hides_the_merged_card_from_others(store, app, endpoint, case):
    row = _stored(store, external_data=_merge('first', 'last'), **MERGES[case])
    if case == 'without_recordings':
        for stored in (row, store._rows['card']):
            del stored['v3_recording_ids']
    assert 'card' in _by_id(app(endpoint)) and visible_cards(UID, [row]) == [row]
    store.tombstones.add('first')
    if case == 'source_still_there':
        store._rows['first']['deleted'] = True
    assert 'card' not in _by_id(app(endpoint)) and not _shown_to_others(row)
    # The owner's own read keeps its rule.
    mine = project_card(UID, 'card', row, owner=True)
    assert (mine is row) == (case != 'source_still_there')
    assert visible_cards(UID, [row], owner=True) == [mine] * (mine is not None)


def _watched(store, fail_first=False):
    """The size and the limits of every batch this store answers from now on."""
    batches, get_all = [], store.get_all

    def watched(refs, field_paths=None, **limits):
        batches.append((len(refs), limits))
        if fail_first and len(batches) == 1:
            raise ServiceUnavailable('synthetic')
        return get_all(refs, field_paths, **limits)

    store.get_all = watched
    return batches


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


def test_a_big_page_is_read_in_batches_that_each_keep_the_time_limit(store):
    rows = []
    for i in range(250):
        _source(store, f's{i}', [_claim(f'c{i}')])
        rows.append(dict(_row(f'c{i}'), v3_recording_ids=[f's{i}'], transcript_segments=SPEECH))
    store.collection = _with_queries(store)
    read = store.get_all

    def slow(refs, field_paths=None, **limits):
        if len(refs) > 200:
            raise DeadlineExceeded('synthetic')
        return read(refs, field_paths, **limits)

    store.get_all = slow
    batches = _watched(store, fail_first=True)
    assert visible_cards(UID, rows) == rows
    # Only the batch that failed is read again.
    assert [size for size, _ in batches] == [200, 200, 200, 100]
    assert all(limits == dict(retry=None, timeout=2.0) for _, limits in batches)


def test_page_without_recordings_reads_only_markers(store):
    batches = _watched(store)
    rows = [dict(_row(f'c{i}'), sync_merged_from=['donor']) for i in range(3)]
    assert visible_cards(UID, rows) == rows
    # The three cards and what was merged into them.
    assert visible_cards(UID, []) == [] and [size for size, _ in batches] == [4]


@pytest.mark.parametrize('owner, expected', [(False, [6, 2]), (True, [2, 1])])
def test_a_merged_card_reads_what_it_was_made_from_in_the_same_batches(store, owner, expected):
    row = _stored(store, claims=[('card', 0, 10)], external_data=_merge('first', 'last'))
    store._rows['source']['sync_merged_from'] = ['donor']
    batches = _watched(store)
    assert visible_cards(UID, [row], owner=owner) == [row]
    assert [size for size, _ in batches] == expected
