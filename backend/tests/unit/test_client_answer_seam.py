"""What the servers write and what the released clients read, checked against both sources.

Each side passes its own tests while the pair is broken, so this reads the real writers (Python,
Go) and the real readers (phone, Mac, web, MCP, CLI). A new status word, event or list route that a
client cannot understand fails here. An exemption names why the gap is harmless, and must be
removed once it is no longer true.
"""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / 'backend'

PHONE_EVENTS = 'app/lib/backend/schema/message_event.dart'
MAC_EVENTS = 'desktop/macos/Desktop/Sources/AppState/AppState+ListenEvents.swift'
PHONE_JOB = 'app/lib/backend/schema/conversation.dart'
MAC_JOB = 'desktop/macos/Desktop/Sources/Services/APIClient/APIClient+Messages.swift'
GO_JOB_ROUTE = 'backend-go/internal/api/synchttp/status.go'
GO_JOB_WIRE = 'backend-go/internal/api/synchttp/ports.go'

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


def terminal_words_python():
    for node in ast.parse(read('backend/database/sync_jobs.py')).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == 'TERMINAL_STATUSES':
            return strings(node.value)
    raise AssertionError('TERMINAL_STATUSES moved')


def test_both_servers_and_both_apps_agree_when_a_sync_job_is_over():
    """An app that misses a final word polls for ever; one that adds a word deletes audio early."""
    python = terminal_words_python()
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

    python = set()
    for node in ast.walk(ast.parse(read('backend/models/sync_job_status.py'))):
        if isinstance(node, ast.ClassDef) and node.name == 'SyncJobStatusResponse':
            python = {
                item.target.id
                for item in node.body
                if isinstance(item, ast.AnnAssign) and 'None' not in ast.unparse(item.annotation)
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


@pytest.mark.parametrize(
    'reader',
    [
        'app/lib/backend/http/shared.dart',
        'web/app/src/app/api/proxy/[...path]/route.ts',
        'mcp/src/mcp_server_omi/server.py',
        'sdks/python-cli/omi_cli/client.py',
    ],
)
def test_clients_that_are_sent_a_cut_page_read_the_header(reader):
    assert HEADER.lower() in read(reader).lower()


def test_both_servers_name_the_same_clients_as_reading_it():
    """Everyone else must get a 503 for a page cut before its first row."""
    python = between(read('backend/routers/conversations.py'), 'def _reads_truncation(', '\n\n\n')
    go = between(read('backend-go/internal/api/conversations/list.go'), 'func readsTruncation(', '\n}')
    named = set(re.findall(r"'(\w+)'", python))
    assert named == {'ios', 'android'} == set(re.findall(r'"(\w+)"', go))


def test_the_web_proxy_forwards_what_paging_reads():
    proxy = read('web/app/src/app/api/proxy/[...path]/route.ts')
    client = between(read('web/app/src/lib/api.ts'), 'export async function getConversations(', '\n}')
    read_headers = set(re.findall(r"headers\.get\('(X-Omi-[\w-]+)'\)", client))
    assert len(read_headers) == 2
    assert {name for name in read_headers if f"'{name}'" not in proxy} == set()
