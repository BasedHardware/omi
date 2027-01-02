"""Exercise the Grafana panel audit offline: lint rules, query building, throttling and redaction."""

import json
import threading
from datetime import date, timedelta
from pathlib import Path

import pytest

from scripts import audit_grafana_panels as audit

REPO = Path(__file__).resolve().parents[3]
DASHBOARDS = REPO / 'backend/charts/monitoring/dashboards'
TOKEN = 'glsa_secret_value'
PROMETHEUS = {'type': 'prometheus', 'uid': 'prometheus'}
CLOUD = {'type': 'stackdriver', 'uid': 'beuxmaq8oxhq8e'}
LOGS = {'type': audit.LOGGING, 'uid': 'deuxlwt1d569sb'}


def panel(panel_id=1, *, title='Requests', source=PROMETHEUS, target=None, **extra):
    query = {'refId': 'A', 'expr': 'up'} if target is None else target
    return {'id': panel_id, 'type': 'timeseries', 'title': title, 'datasource': source, 'targets': [query], **extra}


def board(*panels, uid='board', title='Board', **extra):
    return {'uid': uid, 'title': title, 'panels': list(panels), **extra}


def lint(tmp_path, *boards):
    for number, item in enumerate(boards):
        text = item if isinstance(item, str) else json.dumps(item)
        (tmp_path / f'{number}.json').write_text(text)
    return audit.lint(tmp_path)


# --- lint


def test_repository_dashboards_pass_lint(capsys):
    assert audit.main(['--lint-only', str(DASHBOARDS)]) == 0
    assert 'passed' in capsys.readouterr().out


@pytest.mark.parametrize('preprocessor, problems', [('none', 1), (None, 1), ('rate', 0), ('delta', 0)])
def test_align_none_is_rejected_only_where_cloud_monitoring_rejects_it(tmp_path, preprocessor, problems):
    """`rate` with ALIGN_NONE renders on dozens of live panels; without it the API answers HTTP 400."""
    query = {'perSeriesAligner': 'ALIGN_NONE', 'crossSeriesReducer': 'REDUCE_SUM', 'preprocessor': preprocessor}
    found = lint(tmp_path, board(panel(source=CLOUD, target={'refId': 'A', 'timeSeriesList': query})))
    assert len(found) == problems and all('ALIGN_NONE' in line for line in found)


def test_logging_query_without_project_is_rejected_inside_a_collapsed_row(tmp_path):
    row = {'id': 9, 'type': 'row', 'title': 'Logs', 'panels': [panel(source=LOGS, target={'queryText': 'x'})]}
    assert 'no projectId' in lint(tmp_path, board(row))[0]
    row['panels'][0]['targets'][0]['projectId'] = 'project'
    assert lint(tmp_path, board(row)) == []


@pytest.mark.parametrize(
    'content, expected',
    [
        ('{', 'invalid JSON'),
        ('[]', 'no uid'),
        ({'title': 'Board', 'panels': []}, 'no uid'),
        (board(panel(source={'type': 'prometheus', 'uid': 'typo'})), "unknown datasource 'typo'"),
        (board(panel(source={'type': 'prometheus', 'uid': '${ds}'})), 'variable ${ds} is not defined'),
    ],
)
def test_malformed_dashboards_are_named(tmp_path, content, expected):
    found = lint(tmp_path, content)
    assert len(found) == 1 and found[0].startswith('0.json') and expected in found[0]


def test_duplicate_identity_and_titles(tmp_path):
    found = lint(tmp_path, board(), board())
    assert [line.split(' is ')[0] for line in found] == [
        "1.json: dashboard uid 'board'",
        "1.json: dashboard title 'Board'",
    ]

    left, right = {'gridPos': {'x': 0}}, {'gridPos': {'x': 12}}
    row = {'id': 5, 'type': 'row', 'title': 'Next'}
    (tmp_path / '1.json').unlink()
    allowed = board(panel(1, **left), panel(2, **right), row, panel(3, **left), panel(4, title='', **left))
    assert lint(tmp_path, allowed) == []
    assert 'same title as panel 1' in lint(tmp_path, board(panel(1, **left), panel(2, **left)))[0]


def test_lint_of_an_empty_directory_is_a_usage_error(tmp_path, capsys):
    assert audit.main(['--lint-only', str(tmp_path)]) == 2
    assert 'no dashboard JSON' in capsys.readouterr().err


# --- query building

NOW = 1_800_000_000


def test_request_matches_what_the_browser_sends():
    targets = [
        {'expr': 'sum(rate(x{lang=~"$lang"}[$__rate_interval]))', 'legendFormat': '$lang'},
        {'refId': 'A', 'expr': 'vector(${__range_s})'},
        {'refId': 'H', 'expr': 'hidden', 'hide': True},
    ]
    item = panel(interval='1h', source={'type': 'prometheus', 'uid': '${ds}'})
    item['targets'] = targets
    variables = [
        {'name': 'ds', 'current': {'value': 'prometheus'}},
        {'name': 'lang', 'current': {'value': ['$__all']}},
    ]
    body = audit.panel_request(
        board(item, time={'from': 'now-7d', 'to': 'now'}, templating={'list': variables}), item, NOW
    )
    first, second = body['queries']
    assert int(body['to']) - int(body['from']) == 7 * 86400 * 1000
    assert (first['refId'], second['refId']) == ('B', 'A')  # the missing refId is filled without a clash
    assert first['expr'] == 'sum(rate(x{lang=~".*"}[$__rate_interval]))' and first['legendFormat'] == '$lang'
    assert second['expr'] == 'vector(604800)'
    assert first['datasource'] == PROMETHEUS and first['intervalMs'] == 3_600_000


def test_panel_time_override_and_unsupported_time():
    item = panel(timeFrom='now-2d/d')
    start, end = audit.time_range(board(), item, NOW)
    assert start % 86400 == 0 and end == NOW and 2 * 86400 <= end - start < 3 * 86400
    with pytest.raises(ValueError, match='unsupported time'):
        audit.time_range(board(time={'from': '2027-01-01', 'to': 'now'}), panel(), NOW)


# --- live audit against an in-memory Grafana


def frame(*samples):
    fields = [{'name': 'time', 'type': 'time'}, {'name': 'value', 'type': 'number'}]
    return {'schema': {'fields': fields}, 'data': {'values': [list(range(len(samples))), list(samples)]}}


def answer(*frames, error=None, status=200):
    result = {'frames': list(frames)} | ({'error': error} if error else {})
    return status, {'results': {'A': result}}


class FakeGrafana(audit.Grafana):
    """Replaces only the network call, so the read-only guard and failure counter stay real."""

    def __init__(self, replies=(), boards=(), org=1, hidden=()):
        super().__init__('https://grafana.example', TOKEN, 1)
        self.replies, self.org, self.hidden = list(replies), org, hidden
        self.boards = {item['uid']: item for item in boards}
        self.sent, self.active, self.peak, self.guard = [], 0, 0, threading.Lock()

    def reply(self, method, path):
        if method == 'POST':
            return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if path == '/api/org':
            return 200, {'id': self.org}
        if path == '/api/datasources':
            return 403, {}
        if path.startswith('/api/search'):
            visible = [{'uid': uid} for uid in self.boards if uid not in self.hidden]
            return 200, visible if path.endswith('page=1') else []
        uid = path.rsplit('/', 1)[1]
        return (403, {}) if uid in self.hidden else (200, {'dashboard': self.boards[uid]})

    def send(self, method, path, data):
        with self.guard:
            self.sent.append((method, path))
            self.active += 1
            self.peak = max(self.peak, self.active)
            status, payload = self.reply(method, path)
        with self.guard:
            self.active -= 1
        return status, json.dumps(payload).encode(), None


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(audit.time, 'sleep', lambda seconds: None)


def audit_one(api, item=None, slow_ms=5000):
    item = item or panel()
    return audit.audit(api, [board(item)], audit.DATASOURCES, concurrency=1, slow_ms=slow_ms, now=NOW)[0]


@pytest.mark.parametrize(
    'reply, status',
    [
        (answer(frame(1.5, 2.5)), 'LIVE'),
        (answer(frame(0, 0)), 'LIVE'),
        (answer(frame(None, None)), 'NO_DATA'),
        (answer(), 'NO_DATA'),
        (answer(error='bad query', status=400), 'ERROR'),
        ((400, {'message': 'nope'}), 'ERROR'),
    ],
)
def test_panel_status(reply, status):
    assert audit_one(FakeGrafana([reply]))['status'] == status


def test_error_is_retried_once_and_recovers():
    api = FakeGrafana([(502, {}), answer(frame(1))])
    assert audit_one(api)['status'] == 'LIVE'
    assert len(api.sent) == 2
    api = FakeGrafana([answer(error='bad', status=400)])
    audit_one(api)
    assert len(api.sent) == 2


def test_slow_panel_is_reported_with_its_empty_queries(monkeypatch):
    item = panel()
    item['targets'].append({'refId': 'B', 'expr': 'absent'})
    row = audit_one(FakeGrafana([answer(frame(1))]), item, slow_ms=-1)
    assert (row['status'], row['empty_refs']) == ('SLOW', ['B'])


def test_static_and_unknown_datasource_panels_send_nothing():
    api = FakeGrafana()
    assert audit_one(api, {'id': 1, 'type': 'text', 'title': 'Note'})['status'] == 'STATIC'
    assert audit_one(api, panel(source={'type': 'x', 'uid': 'gone'}))['status'] == 'UNKNOWN_DATASOURCE'
    assert api.sent == []


def test_stops_after_five_consecutive_server_errors():
    api = FakeGrafana([(503, {})])
    boards = [board(*(panel(number) for number in range(50)))]
    with pytest.raises(audit.Unhealthy):
        audit.audit(api, boards, audit.DATASOURCES, concurrency=1, slow_ms=5000, now=NOW)
    assert len(api.sent) == audit.MAX_CONSECUTIVE_FAILURES


def test_a_success_resets_the_failure_count():
    api = FakeGrafana([(0, {}), (0, {}), answer(frame(1))] * 3)
    for status in (0, 0, 200, 0, 0, 200):
        assert api.call('POST', '/api/ds/query', {})[0] == status
    assert not api.stopped.is_set()


def test_concurrency_is_capped():
    with pytest.raises(SystemExit):
        audit.main(['--concurrency', '4'])
    api = FakeGrafana([answer(frame(1))])
    audit.audit(api, [board(*(panel(n) for n in range(20)))], audit.DATASOURCES, concurrency=99, slow_ms=5000)
    assert api.peak <= audit.MAX_CONCURRENCY


@pytest.mark.parametrize(
    'method, path', [('DELETE', '/api/dashboards/uid/x'), ('POST', '/api/dashboards/db'), ('PUT', '/api/ds/query')]
)
def test_client_refuses_writes(method, path):
    api = FakeGrafana()
    with pytest.raises(AssertionError, match='read-only'):
        api.call(method, path)
    assert api.sent == []


@pytest.mark.parametrize('url', ['http://grafana.example', 'https://user@grafana.example', 'https://grafana.example/x'])
def test_token_is_only_sent_to_a_plain_https_origin(url):
    with pytest.raises(audit.UsageError):
        audit.Grafana(url, TOKEN, 1)


def run_cli(monkeypatch, tmp_path, api, *extra):
    (tmp_path / 'token').write_text(TOKEN + '\n')
    monkeypatch.setattr(audit, 'Grafana', lambda url, token, timeout: api)
    paths = ['--json-out', str(tmp_path / 'out.json'), '--markdown-out', str(tmp_path / 'out.md')]
    base = ['--url', 'https://grafana.example', '--token-file', str(tmp_path / 'token'), '--expect-org', '1']
    return audit.main([*base, *paths, *extra])


def test_reports_carry_no_token_value_or_label(monkeypatch, tmp_path, capsys):
    message = f'duplicate series {{uid="customer-7"}} for {TOKEN}'
    replies = [answer(frame(987654.25)), answer(error=message, status=400)]
    api = FakeGrafana(replies, [board(panel(1), panel(2, title='Broken | panel'))])
    assert run_cli(monkeypatch, tmp_path, api, '--concurrency', '1') == 1
    captured = capsys.readouterr()
    with open(tmp_path / 'out.json') as report, open(tmp_path / 'out.md') as table:
        panels, rows = report.read(), table.read()
    written = panels + rows + captured.out + captured.err
    for secret in (TOKEN, '987654', 'customer-7'):
        assert secret not in written
    assert 'duplicate series' in written and 'Broken \\| panel' in rows
    assert json.loads(panels)['counts'] == {'LIVE': 1, 'ERROR': 1}


def test_cloud_monitoring_error_text_survives_redaction():
    text = 'query failed: { "error": { "code": 400, "message": "Request was missing field aggregation" } }'
    assert FakeGrafana().redact(text) == text


def test_baseline_accepts_a_known_failure_until_it_expires(monkeypatch, tmp_path):
    def entry(days, **change):
        expires = (date.today() + timedelta(days=days)).isoformat()
        known = {'uid': 'board', 'panel_id': 1, 'status': 'NO_DATA', 'reason': 'quiet', 'issue': '#1'}
        (tmp_path / 'baseline.json').write_text(json.dumps([known | {'expires': expires} | change]))
        api = FakeGrafana([answer()], [board(panel(1))])
        return run_cli(monkeypatch, tmp_path, api, '--baseline', str(tmp_path / 'baseline.json'))

    assert entry(7) == 0
    assert entry(7, status='ERROR') == 1  # a different failure is new
    assert entry(-2) == 1
    assert entry(90) == 2
    assert entry(7, reason='') == 2


def test_exit_codes_for_access_and_health(monkeypatch, tmp_path, capsys):
    boards = [board(panel(1))]
    assert run_cli(monkeypatch, tmp_path, FakeGrafana([answer(frame(1))], boards)) == 0
    assert run_cli(monkeypatch, tmp_path, FakeGrafana(boards=boards, org=2)) == 3
    hidden = FakeGrafana(boards=boards, hidden=('board',))
    assert run_cli(monkeypatch, tmp_path, hidden, '--dashboard', 'board') == 3
    sick = FakeGrafana([(500, {})], [board(*(panel(n) for n in range(9)))])
    assert run_cli(monkeypatch, tmp_path, sick) == 4
    assert audit.main(['--url', 'https://grafana.example']) == 2
    assert TOKEN not in capsys.readouterr().err
