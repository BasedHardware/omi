"""Today's server must keep working for the apps people already have (testing/released_clients/README.md)."""

import json

import pytest

from scripts import released_clients as rc

SUMMARY = '''GET /v1/notes  query=limit  ok=200  reads=Note
POST /v1/notes  body=text
shape Note: id owner.name state?=done|open
live note_ready
push note_moved
'''


def spec():
    note = {
        'required': ['id', 'owner'],
        'properties': {
            'id': {'type': 'string'},
            'owner': {'$ref': '#/components/schemas/Owner'},
            'state': {'enum': ['open', 'done'], 'type': 'string'},
        },
    }
    owner = {'required': ['name'], 'properties': {'name': {'type': 'string'}}}
    new = {'required': ['text'], 'properties': {'text': {'type': 'string'}}}
    answer = {'content': {'application/json': {'schema': {'type': 'array', 'items': note}}}}
    return {
        'components': {'schemas': {'Owner': owner}},
        'paths': {
            '/v1/notes': {
                'get': {
                    'parameters': [{'name': 'limit', 'in': 'query', 'required': True}],
                    'responses': {'200': answer},
                },
                'post': {'requestBody': {'content': {'application/json': {'schema': new}}}, 'responses': {'200': {}}},
            }
        },
    }


def broken(change=lambda paths, note, owner: None, live=('note_ready',), push=('note_moved',)):
    today = spec()
    paths = today['paths']['/v1/notes']
    note = paths['get']['responses']['200']['content']['application/json']['schema']['items']
    change(paths, note, today['components']['schemas']['Owner'])
    return rc.problems(SUMMARY, rc.Server(today), set(live), set(push))


def test_every_released_app_still_works_with_todays_server():
    assert rc.check() == []


def test_an_unchanged_server_breaks_nothing():
    assert broken() == []


@pytest.mark.parametrize(
    ('change', 'problem'),
    [
        (lambda paths, note, owner: paths.pop('post'), 'POST /v1/notes: route is gone'),
        (lambda paths, note, owner: note['properties'].pop('id'), 'GET /v1/notes: Note: id is gone'),
        (lambda paths, note, owner: note['required'].remove('id'), 'GET /v1/notes: Note: id may be left out'),
        (
            lambda paths, note, owner: owner['properties'].update(
                name={'anyOf': [{'type': 'string'}, {'type': 'null'}]}
            ),
            'GET /v1/notes: Note: owner.name may be null',
        ),
        (
            lambda paths, note, owner: note['properties']['state']['enum'].append('held'),
            'GET /v1/notes: Note: state has words this app cannot read: held',
        ),
        (
            lambda paths, note, owner: paths['get']['parameters'].append(
                {'name': 'day', 'in': 'query', 'required': True}
            ),
            'GET /v1/notes: now requires query day',
        ),
        (
            lambda paths, note, owner: paths['post']['requestBody']['content']['application/json']['schema'][
                'required'
            ].append('title'),
            'POST /v1/notes: now requires body title',
        ),
        (
            lambda paths, note, owner: paths['get'].update(responses={'201': paths['get']['responses']['200']}),
            'GET /v1/notes: answers 201, not a code this app accepts',
        ),
    ],
)
def test_a_change_an_old_app_cannot_read_is_named(change, problem):
    assert broken(change) == [problem]


def test_a_retired_event_or_push_is_named():
    assert broken(live=(), push=()) == [
        'live note_ready: the server no longer sends it',
        'push note_moved: the server no longer sends it',
    ]


@pytest.mark.parametrize('optional', [{}, {'default': 'open'}])
def test_an_addition_or_a_missing_optional_word_is_harmless(optional):
    def change(paths, note, owner):
        note['properties'].update(extra={'type': 'string'}, state={'enum': ['open'], 'type': 'string', **optional})

    assert broken(change) == []


def test_the_source_of_a_phone_is_read():
    source = """
Future<Note?> getNote(String id) async {
  final response = await makeApiCall(url: '${Env.apiBaseUrl}v1/notes/$id?full=true', method: 'GET');
  if (response.statusCode == 200) return Note.fromJson(jsonDecode(response.body));
}
class Note {
  factory Note.fromJson(Map<String, dynamic> json) {
    return Note(id: json['id'] as String, title: json['title'] as String?, at: DateTime.parse(json['at']));
  }
}
"""
    shapes = rc.dart_shapes({'a.dart': source})
    calls = rc.calls_in('phone', {'a.dart': source}, shapes)

    assert rc.claims(shapes['Note'], shapes) == ['at', 'id']
    [(route, call)] = calls.items()
    assert route == ('/v1/notes/{}', 'GET')
    assert (call.query, call.status, call.answers) == ({'full'}, {'200'}, {'Note'})


def test_the_source_of_a_mac_app_is_read():
    source = """
enum State: String, Codable {
  case open
  case done = "closed"
}
struct Note: Codable {
  let id: String
  let state: State?
  let title: String?
}
extension APIClient {
  func note(id: String) async throws -> Note {
    return try await get("v1/notes/\\(id)")
  }
}
"""
    shapes = rc.swift_shapes({'A.swift': source})
    [(route, call)] = rc.calls_in('mac', {'A.swift': source}, shapes).items()

    assert rc.claims(shapes['Note'], shapes) == ['id', 'state?=closed|open']
    assert (route, call.answers) == (('/v1/notes/{}', 'GET'), {'Note'})


def test_an_accepted_break_nobody_has_any_more_is_named(tmp_path, monkeypatch):
    (tmp_path / 'accepted.json').write_text(json.dumps({'GET /v1/gone: route is gone': 'why'}))
    monkeypatch.setattr(rc, 'SUMMARIES', tmp_path)

    assert rc.check() == ['accepted.json explains a break nobody has: GET /v1/gone: route is gone']
