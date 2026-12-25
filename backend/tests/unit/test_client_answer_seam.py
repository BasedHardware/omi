"""What the servers write and what the released clients read, checked against both sources.

Each side passes its own tests while the pair is broken, so this reads the real writers (Python,
Go) and the real readers (phone, Mac, web, MCP, CLI). A new status word, event or list route that a
client cannot understand fails here. An exemption names why the gap is harmless, and must be
removed once it is no longer true.
"""

import __future__
import ast
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import get_args

import pytest
import requests

from database.sync_jobs import TERMINAL_STATUSES
from models.sync_job_status import SyncJobStatusResponse

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / 'backend'

PHONE_EVENTS = 'app/lib/backend/schema/message_event.dart'
MAC_EVENTS = 'desktop/macos/Desktop/Sources/AppState/AppState+ListenEvents.swift'
PHONE_JOB = 'app/lib/backend/schema/conversation.dart'
MAC_JOB = 'desktop/macos/Desktop/Sources/Services/APIClient/APIClient+Messages.swift'
GO_JOB_ROUTE = 'backend-go/internal/api/synchttp/status.go'
GO_JOB_WIRE = 'backend-go/internal/api/synchttp/ports.go'
WEB_PROXY = 'web/app/src/app/api/proxy/[...path]/route.ts'
MCP = 'mcp/src/mcp_server_omi/server.py'
CLI = 'sdks/python-cli/omi_cli/client.py'

# event -> why a client may ignore it
PHONE_IGNORES = {
    'ping': 'keepalive, no content',
    'proactive_message': 'the phone gets it as a push notification',
    'proactivity_v2': 'wakes a feed that is also fetched on its own',
}
MAC_IGNORES = {
    'audio_custody': 'phone recording receipts',
    'ping': 'keepalive, no content',
    'proactivity_v2': 'wakes a feed that is also fetched on its own',
    'stt_cap_live_held': 'known gap: the Mac does not say live words are paused; the audio is held',
}
# router function -> why it opens a list budget without stamping the truncation header
UNSTAMPED_BUDGETS = {'search.get_search_overview': 'a count it could not read is null, never 0'}

HEADER = 'X-Omi-List-Truncated'


def read(path):
    return (ROOT / path).read_text(encoding='utf-8')


def between(source, start, end):
    """The text from ``start`` to the next ``end``; a moved anchor fails loudly."""
    assert start in source, f'{start!r} moved: point this test at its new home'
    body = source.split(start, 1)[1]
    assert end in body, f'{end!r} no longer follows {start!r}'
    return body.split(end, 1)[0]


def python_files(*folders):
    return [path for folder in folders for path in sorted((BACKEND / folder).rglob('*.py'))]


def strings(node):
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


# --- Listen events -----------------------------------------------------------


def written_events():
    events = set()
    for node in ast.walk(ast.parse(read('backend/models/message_event.py'))):
        if isinstance(node, ast.AnnAssign) and getattr(node.target, 'id', None) == 'event_type' and node.value:
            events |= strings(node.value)
    classes = set(re.findall(r'^class (\w+)\(MessageEvent\)', read('backend/models/message_event.py'), re.M))
    for path in python_files('routers', 'utils'):
        source = path.read_text(encoding='utf-8')
        if 'event_type=' not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and getattr(node.func, 'id', None) in classes:
                for keyword in node.keywords:
                    if keyword.arg != 'event_type':
                        continue
                    value = keyword.value
                    # `a if x == 'word' else b` writes a or b, never the compared word.
                    arms = [value.body, value.orelse] if isinstance(value, ast.IfExp) else [value]
                    for arm in arms:
                        events |= strings(arm)
    return events


@pytest.mark.parametrize(
    'reader,case,ignored',
    [(PHONE_EVENTS, r"case '(\w+)':", PHONE_IGNORES), (MAC_EVENTS, r'case "(\w+)":', MAC_IGNORES)],
)
def test_every_listen_event_reaches_the_client_that_shows_it(reader, case, ignored):
    written = written_events()
    assert {'memory_created', 'memory_processing_started', 'freemium_threshold_reached'} <= written
    handled = set(re.findall(case, read(reader)))
    assert written - handled - set(ignored) == set(), f'{reader} drops these events without a word'
    assert set(ignored) & handled == set(), 'handled now: remove the exemption'
    assert set(ignored) <= written, 'no longer written: remove the exemption'


# --- Sync job status ---------------------------------------------------------


def test_both_servers_and_both_apps_agree_when_a_sync_job_is_over():
    """An app that misses a final word polls for ever; one that adds a word deletes audio early."""
    python = set(TERMINAL_STATUSES)
    # The Go receipt wait returns on exactly the words that end a job.
    go = between(read(GO_JOB_ROUTE), '!held(s.Reason) && slices.Contains([]string{', '}')
    phone = between(read(PHONE_JOB), 'bool get isTerminal =>', ';')
    mac = between(read(MAC_JOB), 'var isTerminal: Bool {', '}')
    for name, words in {'go': go, 'phone': phone, 'mac': mac}.items():
        assert set(re.findall(r'''["'](\w+)["']''', words)) == python, name


def test_sync_job_writers_send_every_field_the_mac_cannot_decode_without():
    response = between(read(MAC_JOB), 'struct SyncJobStatusResponse: Codable', 'enum SyncJobFetchOutcome')
    names = dict(re.findall(r'case (\w+) = "(\w+)"', response))
    required = {names.get(field, field) for field in re.findall(r'let (\w+): \w+\n', response)}
    assert {'job_id', 'status', 'failed_segments'} <= required

    python = {
        name
        for name, field in SyncJobStatusResponse.model_fields.items()
        if type(None) not in get_args(field.annotation)
    }
    status = between(read(GO_JOB_WIRE), 'type Status struct {', '\n}')
    go = {name for name, options in re.findall(r'`json:"(\w+)([^"]*)"`', status) if 'omitempty' not in options}
    assert required - python == set(), 'Python may leave these out'
    assert required - go == set(), 'Go may leave these out'


# --- Interrupted list reads --------------------------------------------------


def test_every_budgeted_list_route_says_when_it_was_cut_short():
    """Without the header or an error, a page the server gave up on reads as the whole answer."""
    silent = set()
    seen = 0
    for path in python_files('routers'):
        source = path.read_text(encoding='utf-8')
        if 'list_read_budget_for_request(' not in source:
            continue
        for node in ast.parse(source).body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            called = {
                getattr(call.func, 'id', getattr(call.func, 'attr', None))
                for call in ast.walk(node)
                if isinstance(call, ast.Call)
            }
            if 'list_read_budget_for_request' not in called:
                continue
            seen += 1
            names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
            says_so = {'finish_list_budget', 'apply_truncation_header'} & called or 'OMI_LIST_TRUNCATED_HEADER' in names
            fails = any(
                keyword.arg == 'status_code' and isinstance(keyword.value, ast.Constant) and keyword.value.value == 503
                for call in ast.walk(node)
                if isinstance(call, ast.Call)
                for keyword in call.keywords
            )
            if not (says_so or fails):
                silent.add(f'{path.stem}.{node.name}')
    assert seen > 8
    assert silent == set(UNSTAMPED_BUDGETS)


def cut_list_routes():
    """Paths of the GET routes that can answer 200 with a cut page."""
    paths = set()
    for path in python_files('routers'):
        source = path.read_text(encoding='utf-8')
        if 'finish_list_budget' not in source:
            continue
        for node in ast.parse(source).body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not any(isinstance(n, ast.Name) and n.id == 'finish_list_budget' for n in ast.walk(node)):
                continue
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and getattr(decorator.func, 'attr', None) == 'get':
                    paths.add(decorator.args[0].value)
    return paths


def load(path, *names, **stubs):
    """Run the named top-level definitions of a client file on their own, with these stubs."""
    nodes = [node for node in ast.parse(read(path)).body if getattr(node, 'name', None) in names]
    assert {node.name for node in nodes} == set(names), f'{path} moved: point this test at its new home'
    module = ast.Module(body=nodes, type_ignores=[])
    code = compile(module, path, 'exec', flags=__future__.annotations.compiler_flag)
    namespace = dict(stubs)
    exec(code, namespace)
    return namespace


# What a server sends for ten rows when it ran out of time: some rows and the header, with or
# without the position to go on from.
CUT_PAGES = [
    pytest.param([], {}, id='no rows'),
    pytest.param([{'id': 'a'}], {}, id='rows, no position'),
    pytest.param([{'id': 'a'}], {'X-Next-Cursor': 'c', 'X-Omi-Next-Cursor': 'c'}, id='rows, always cut again'),
]


@pytest.mark.parametrize('rows,position', CUT_PAGES)
def test_mcp_never_returns_a_cut_page_as_the_whole_list(rows, position):
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(rows).encode()
    response.headers.update({HEADER: 'true', **position})
    client = SimpleNamespace(
        get=lambda *_args, **_kwargs: response, HTTPError=requests.HTTPError, Response=requests.Response
    )
    reader = load(MCP, '_response_json', 'UnfinishedRead', '_get_list', requests=client, base_url='', _MAX_LIST_READS=2)
    with pytest.raises(requests.HTTPError):
        reader['_get_list']('conversations', {'limit': 10, 'offset': 0}, 'synthetic-key')


@pytest.mark.parametrize('rows,position', CUT_PAGES)
def test_the_cli_never_returns_a_cut_page_as_the_whole_list(rows, position):
    class Refused(Exception):
        def __init__(self, message):
            super().__init__(message)

    client_class = load(CLI, 'OmiClient', CliError=Refused, ServerError=Refused, MAX_LIST_READS=2)['OmiClient']
    client = client_class.__new__(client_class)
    client._request = lambda *_args, **_kwargs: (list(rows), {HEADER: 'true', **position})
    try:
        _, unfinished = client.list_rows('/list', {'limit': 10, 'offset': 0})
    except Refused:
        return
    assert isinstance(unfinished, Refused)


def test_mcp_and_cli_read_every_cut_list_through_those_readers():
    routes = cut_list_routes()
    assert {'/v1/mcp/conversations', '/v1/dev/user/conversations', '/v1/action-items'} <= routes
    direct = re.findall(r'requests\.get\(\s*f"\{base_url\}([\w/]+)"', read(MCP))
    assert 'conversations/search' in direct, 'the MCP request style changed: update this pattern'
    assert {f'/v1/mcp/{path}' for path in direct} & routes == set()

    plain = set()
    for path in (ROOT / 'sdks/python-cli/omi_cli').rglob('*.py'):
        for path_read in re.findall(r'client\.get\(\s*"([^"]+)"', path.read_text(encoding='utf-8')):
            if path_read in routes:
                plain.add((path.name, path_read))
    # Both ask for one memory only to learn whether the key works.
    assert plain == {('key_info.py', '/v1/dev/user/memories'), ('auth.py', '/v1/dev/user/memories')}


@pytest.mark.parametrize('reader', ['app/lib/backend/http/shared.dart', WEB_PROXY])
def test_apps_that_are_sent_a_cut_page_read_the_header(reader):
    assert HEADER.lower() in read(reader).lower()


def test_both_servers_name_the_same_clients_as_reading_it():
    """Everyone else must get a 503 for a page cut before its first row."""
    python = between(read('backend/routers/conversations.py'), 'def _reads_truncation(', '\n\n\n')
    go = between(read('backend-go/internal/api/conversations/list.go'), 'func readsTruncation(', '\n}')
    named = set(re.findall(r"'(\w+)'", python))
    assert named == {'ios', 'android'} == set(re.findall(r'"(\w+)"', go))


def test_the_web_proxy_forwards_what_paging_reads():
    proxy = read(WEB_PROXY)
    client = between(read('web/app/src/lib/api.ts'), 'export async function getConversations(', '\n}')
    read_headers = set(re.findall(r"headers\.get\('(X-Omi-[\w-]+)'\)", client))
    assert len(read_headers) == 2
    assert {name for name in read_headers if f"'{name}'" not in proxy} == set()
    # The timeline goes by the server's word, not by how many rows it was sent.
    assert 'serverPage.hasMore' in read('web/app/src/hooks/useConversations.ts')
