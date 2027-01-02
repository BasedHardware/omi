#!/usr/bin/env python3
"""Find Grafana panels that are broken, empty or slow. Read-only.

Offline lint, for CI:
    audit_grafana_panels.py --lint-only backend/charts/monitoring/dashboards
Live audit, which runs every panel's queries once the way a browser would:
    audit_grafana_panels.py --url https://monitor.omi.me --token-file PATH --expect-org 1

Only GET and POST /api/ds/query are ever sent. Reports hold counts, timings and
redacted error text, never the token, a metric value or a log line.

Exit codes: 0 clean, 1 findings (or an expired baseline entry), 2 bad usage,
3 auth failure, wrong org or an unreadable board, 4 stopped because Grafana was unhealthy.
"""

from __future__ import annotations

import argparse
import collections
import http.client
import itertools
import json
import math
import re
import string
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

LOGGING = 'googlecloud-logging-datasource'
DATASOURCES = {
    'prometheus',
    'gmp-cloud-run',
    'beuxmaq8oxhq8e',  # Google Cloud Monitoring
    'deuxlwt1d569sb',  # Google Cloud Logging
    'aet29e27cgmwwc',  # Loki
    'cg2a731fc60hsa',  # PostHog HogQL
    'alertmanager',
    'omi-admin-api',  # Business org
}
BUILT_IN = {'grafana', '-- Grafana --', '-- Mixed --', '-- Dashboard --', '__expr__'}
FAILING = {'ERROR', 'NO_DATA', 'UNKNOWN_DATASOURCE'}
MAX_CONCURRENCY = 3
MAX_CONSECUTIVE_FAILURES = 5
MAX_BASELINE_DAYS = 30
UNIT_SECONDS = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400, 'w': 604800}
STEPS = (1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600, 900, 1200, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 604800)
VARIABLE = re.compile(r'\$\{(\w+)(?::[^}]*)?\}|\[\[(\w+)\]\]|\$(\w+)')


class AuditStopped(Exception):
    code = 1


class UsageError(AuditStopped):
    code = 2


class AccessError(AuditStopped):
    code = 3


class Unhealthy(AuditStopped):
    code = 4


def walk(panels):
    for panel in panels:
        yield panel
        yield from walk(panel.get('panels') or [])


def sections(board):
    """Yield (section, panel); a row starts a new section."""
    section = 0
    for number, panel in enumerate(board.get('panels') or [], 1):
        if panel.get('type') != 'row':
            yield section, panel
            continue
        section = number
        for child in panel.get('panels') or []:
            yield section, child


def datasource_of(target, panel):
    source = target.get('datasource') or panel.get('datasource') or {}
    return source if isinstance(source, dict) else {'uid': source}


# --- offline lint


def lint_target(target, panel, variables):
    source = datasource_of(target, panel)
    uid = source.get('uid')
    if isinstance(uid, str) and uid.startswith('$'):
        if uid.strip('${}') not in variables:
            yield f'datasource variable {uid} is not defined'
    elif uid is not None and uid not in DATASOURCES | BUILT_IN:
        yield f'unknown datasource {uid!r}'
    if source.get('type') == LOGGING and not target.get('projectId'):
        yield 'Cloud Logging query has no projectId, so it returns nothing without an error'
    query = target.get('timeSeriesList') or {}
    # Grafana picks a valid aligner itself when the query is preprocessed as a rate or delta.
    if (
        query.get('perSeriesAligner') == 'ALIGN_NONE'
        and query.get('crossSeriesReducer', 'REDUCE_NONE') != 'REDUCE_NONE'
        and query.get('preprocessor') not in ('rate', 'delta')
    ):
        yield 'ALIGN_NONE with a cross-series reducer is rejected by Cloud Monitoring'


def lint(directory):
    files = sorted(Path(directory).rglob('*.json'))
    if not files:
        raise UsageError(f'no dashboard JSON under {directory}')
    problems, uids, titles = [], {}, {}
    for path in files:
        name = path.relative_to(directory).as_posix()
        try:
            board = json.loads(path.read_text(encoding='utf-8'))
        except ValueError as error:
            problems.append(f'{name}: invalid JSON: {error}')
            continue
        if not isinstance(board, dict) or not isinstance(board.get('uid'), str) or not board['uid']:
            problems.append(f'{name}: dashboard has no uid')
            continue
        for kind, seen, value in (('uid', uids, board['uid']), ('title', titles, board.get('title'))):
            if value in seen:
                problems.append(f'{name}: dashboard {kind} {value!r} is already used by {seen[value]}')
            seen.setdefault(value, name)
        variables = {item.get('name') for item in (board.get('templating') or {}).get('list') or []}
        placed = {}
        for section, panel in sections(board):
            where = f'{name}: panel {panel.get("id")} {panel.get("title")!r}'
            # Side-by-side columns may repeat a heading on purpose; the same column may not.
            place = (section, (panel.get('gridPos') or {}).get('x'), panel.get('title'))
            if panel.get('title') and place in placed:
                problems.append(f'{where}: same title as panel {placed[place]} in the same column')
            placed.setdefault(place, panel.get('id'))
            for target in panel.get('targets') or []:
                problems += [f'{where}: {problem}' for problem in lint_target(target, panel, variables)]
    return problems


# --- live audit


def duration(text):
    match = re.fullmatch(r'>?(\d+)(ms|[smhdw])', str(text).strip())
    if not match:
        raise ValueError(f'unsupported duration {text!r}')
    return int(match[1]) * (0.001 if match[2] == 'ms' else UNIT_SECONDS[match[2]])


def parse_time(text, now):
    match = re.fullmatch(r'now(?:-(\d+[smhdw]))?(?:/([hdw]))?', str(text))
    if not match:
        raise ValueError(f'unsupported time {text!r}')
    value = now - (duration(match[1]) if match[1] else 0)
    return value - value % UNIT_SECONDS[match[2]] if match[2] else value


def time_range(board, panel, now):
    if panel.get('timeFrom'):
        text = panel['timeFrom']
        return parse_time(text if text.startswith('now') else f'now-{text}', now), now
    chosen = board.get('time') or {}
    return parse_time(chosen.get('from', 'now-6h'), now), parse_time(chosen.get('to', 'now'), now)


def variable_values(board):
    values = {}
    for item in (board.get('templating') or {}).get('list') or []:
        value = (item.get('current') or {}).get('value', '')
        chosen = value if isinstance(value, list) else [value]
        if '$__all' in chosen:
            values[item['name']] = item.get('allValue') or '.*'
        else:
            values[item['name']] = str(chosen[0]) if len(chosen) == 1 else '(' + '|'.join(map(str, chosen)) + ')'
    return values


def substitute(node, values):
    if isinstance(node, str):
        return VARIABLE.sub(lambda m: values.get(m[1] or m[2] or m[3], m[0]), node)
    if isinstance(node, list):
        return [substitute(child, values) for child in node]
    if isinstance(node, dict):
        return {k: v if k in ('legendFormat', 'aliasBy') else substitute(v, values) for k, v in node.items()}
    return node


def panel_request(board, panel, now):
    """Build the /api/ds/query body a browser would send, or None for a panel without queries."""
    targets = panel.get('targets') or []
    if not any(datasource_of(target, panel).get('uid') == '__expr__' for target in targets):
        targets = [target for target in targets if not target.get('hide')]
    if not targets:
        return None
    start, end = time_range(board, panel, now)
    points = int(panel.get('maxDataPoints') or 800)
    step = next((s for s in STEPS if s >= (end - start) / points), STEPS[-1])
    if panel.get('interval') and not str(panel['interval']).startswith('$'):
        step = max(step, duration(panel['interval']))
    seconds = int(end - start)
    values = variable_values(board) | {
        '__range': f'{seconds}s',
        '__range_s': str(seconds),
        '__range_ms': str(seconds * 1000),
    }
    intervals = {
        '__interval': f'{int(step)}s',
        '__interval_ms': str(int(step * 1000)),
        '__rate_interval': f'{int(max(step, 240))}s',
    }
    used = {target.get('refId') for target in targets}
    letters = (''.join(pair) for size in (1, 2) for pair in itertools.product(string.ascii_uppercase, repeat=size))
    free = (letter for letter in letters if letter not in used)
    queries = []
    for target in targets:
        source = substitute(datasource_of(target, panel), values)
        # The Prometheus backend expands its own interval macros.
        query = substitute(target, values if source.get('type') == 'prometheus' else values | intervals)
        query['refId'] = target.get('refId') or next(free)
        query.update(datasource=source, intervalMs=int(step * 1000), maxDataPoints=points)
        if source.get('type') == 'prometheus' and panel.get('interval'):
            query.setdefault('interval', panel['interval'])
        queries.append(query)
    return {'from': str(int(start * 1000)), 'to': str(int(end * 1000)), 'queries': queries}


def count_series(result):
    """Count value fields with at least one real sample; the samples themselves are dropped here."""
    total = 0
    for frame in result.get('frames') or []:
        fields = (frame.get('schema') or {}).get('fields') or []
        columns = (frame.get('data') or {}).get('values') or []
        for field, column in zip(fields, columns):
            if field.get('type') != 'time':
                total += any(v is not None and not (isinstance(v, float) and math.isnan(v)) for v in column)
    return total


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Grafana:
    """Read-only client. Counts consecutive failures so a sick Grafana is left alone."""

    def __init__(self, url, token, timeout):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != 'https' or not parts.hostname or parts.username or parts.query or parts.path.strip('/'):
            raise UsageError('--url must be a plain https origin')
        self.base, self.token, self.timeout = f'https://{parts.netloc}', token, timeout
        self.opener = urllib.request.build_opener(NoRedirect())
        self.failures, self.stopped, self.lock = 0, threading.Event(), threading.Lock()

    def redact(self, text):
        # Label sets can name a customer; a JSON error body, whose keys are quoted, is kept.
        text = re.sub(r'\{\s*\w+\s*[=!:][^{}]*\}', '{…}', str(text).replace(self.token, '[token]'))
        return ' '.join(text.split())[:200]

    def send(self, method, path, data):
        """Return (status, body bytes, Retry-After); status 0 means timeout or connection failure."""
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header('Authorization', 'Bearer ' + self.token)
        request.add_header('Content-Type', 'application/json')
        request.add_header('User-Agent', 'grafana-panel-audit')
        try:
            try:
                response = self.opener.open(request, timeout=self.timeout)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                return response.status, response.read(), response.headers.get('Retry-After')
        except (OSError, http.client.HTTPException):
            return 0, b'', None

    def call(self, method, path, body=None):
        if method != 'GET' and (method, path) != ('POST', '/api/ds/query'):
            raise AssertionError(f'refusing {method} {path}: this tool is read-only')
        if self.stopped.is_set():
            raise Unhealthy(f'{MAX_CONSECUTIVE_FAILURES} consecutive server errors or timeouts')
        status, raw, wait = self.send(method, path, None if body is None else json.dumps(body).encode())
        with self.lock:
            self.failures = self.failures + 1 if status == 0 or status >= 500 else 0
            if self.failures >= MAX_CONSECUTIVE_FAILURES:
                self.stopped.set()
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {}
        return status, payload, wait

    def get(self, path):
        for _ in range(2):
            status, payload, _ = self.call('GET', path)
            if status == 200:
                return payload
            if 0 < status < 500:
                break
        if status and status < 500:
            raise AccessError(f'GET {path}: HTTP {status}')
        raise Unhealthy(f'GET {path}: {f"HTTP {status}" if status else "timeout or connection failure"}')


def load_boards(api, expect_org, selected):
    if api.get('/api/org').get('id') != expect_org:
        raise AccessError(f'the token is not for organization {expect_org}')
    uids = list(dict.fromkeys(selected))
    page = 1
    while not selected:
        hits = api.get(f'/api/search?type=dash-db&limit=500&page={page}')
        if not hits:
            break
        uids += [hit['uid'] for hit in hits if hit['uid'] not in uids]
        page += 1
    if not uids:
        raise AccessError('the token can see no dashboard')
    return [api.get('/api/dashboards/uid/' + urllib.parse.quote(uid, safe=''))['dashboard'] for uid in uids]


def live_datasources(api):
    try:
        return {source['uid'] for source in api.get('/api/datasources')}
    except AccessError:  # a Viewer token may not list them
        return DATASOURCES


def classify(api, body, slow_ms):
    started = time.monotonic()
    status, payload, wait = api.call('POST', '/api/ds/query', body)
    latency = int((time.monotonic() - started) * 1000)
    results = payload.get('results') if isinstance(payload, dict) else None
    results = results if isinstance(results, dict) else {}
    counts, errors = {}, []
    for query in body['queries']:
        result = results.get(query['refId']) or {}
        counts[query['refId']] = count_series(result)
        if result.get('error'):
            errors.append(f'{query["refId"]}: {api.redact(result["error"])}')
    if not errors and (status not in (200, 207) or not results):
        message = payload.get('message', '') if isinstance(payload, dict) else ''
        errors.append(f'HTTP {status} {api.redact(message)}'.strip() if status else 'timeout or connection failure')
    series = sum(counts.values())
    outcome = 'ERROR' if errors else 'NO_DATA' if not series else 'SLOW' if latency > slow_ms else 'LIVE'
    found = {'status': outcome, 'series': series, 'latency_ms': latency, 'error': '; '.join(errors) or None}
    found['empty_refs'] = [ref for ref, count in counts.items() if not count] if series else []
    return found, wait


def audit_panel(api, board, panel, known, now, slow_ms):
    row = {
        'uid': board['uid'],
        'dashboard': board.get('title'),
        'panel_id': panel.get('id'),
        'panel': panel.get('title') or '',
        'series': 0,
        'latency_ms': 0,
        'error': None,
        'empty_refs': [],
    }
    try:
        body = panel_request(board, panel, now)
    except ValueError as error:
        return row | {'status': 'ERROR', 'error': api.redact(error)}
    if body is None:
        return row | {'status': 'STATIC'}
    unknown = {str(query['datasource'].get('uid') or 'prometheus') for query in body['queries']} - known - BUILT_IN
    if unknown:
        return row | {'status': 'UNKNOWN_DATASOURCE', 'error': ', '.join(sorted(unknown))}
    found, wait = classify(api, body, slow_ms)
    if found['status'] in ('ERROR', 'SLOW'):
        time.sleep(min(int(wait), 30) if wait and wait.isdigit() else 1)
        found, _ = classify(api, body, slow_ms)
    return row | found


def audit(api, boards, known, *, concurrency, slow_ms, now=None):
    now = int(now or time.time())
    jobs = [(board, panel) for board in boards for panel in walk(board.get('panels') or []) if panel['type'] != 'row']
    with ThreadPoolExecutor(min(concurrency, MAX_CONCURRENCY)) as pool:
        return list(pool.map(lambda job: audit_panel(api, *job, known, now, slow_ms), jobs))


def load_baseline(path, today):
    """Return accepted failures {(uid, panel_id, status)} and the entries that have expired."""
    if path is None:
        return set(), []
    accepted, expired = set(), []
    try:
        entries = json.loads(path.read_text(encoding='utf-8'))
        for entry in entries:
            expires = date.fromisoformat(entry['expires'])
            if not entry['reason'] or not entry['issue'] or entry['status'] not in FAILING:
                raise ValueError('needs a reason, an issue and a failing status')
            if expires > today + timedelta(days=MAX_BASELINE_DAYS):
                raise ValueError(f'expires more than {MAX_BASELINE_DAYS} days ahead')
            if expires < today:
                expired.append(f'{entry["uid"]} panel {entry["panel_id"]}: baseline expired {expires}')
            else:
                accepted.add((entry['uid'], entry['panel_id'], entry['status']))
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise UsageError(f'invalid baseline: {error!r}') from None
    return accepted, expired


def markdown(report):
    def cell(value):
        return str(value if value is not None else '').replace('|', '\\|').replace('\n', ' ')

    lines = ['# Grafana panel audit', '', f'{report["generated_at"]}, organization {report["org"]}', '']
    lines += ['| Status | Panels |', '|---|---|']
    lines += [f'| {status} | {count} |' for status, count in sorted(report['counts'].items())]
    lines += ['', '| Dashboard | Panel | Status | Latency (ms) | Baseline | Detail |', '|---|---|---|---|---|---|']
    for row in report['panels']:
        if row['status'] in ('LIVE', 'STATIC') and not row['empty_refs']:
            continue
        detail = row['error'] or ('empty queries: ' + ', '.join(row['empty_refs']) if row['empty_refs'] else '')
        panel = f'#{row["panel_id"]} {row["panel"]}'
        known = 'yes' if row['baseline'] else ''
        values = (row['dashboard'], panel, row['status'], row['latency_ms'], known, detail)
        lines.append('| ' + ' | '.join(map(cell, values)) + ' |')
    return '\n'.join(lines + [f'- {line}' for line in report['expired_baseline']]) + '\n'


def run_live(args):
    accepted, expired = load_baseline(args.baseline, datetime.now(timezone.utc).date())
    try:
        token = args.token_file.read_text(encoding='utf-8').strip()
    except OSError as error:
        raise UsageError(f'cannot read --token-file: {error.strerror}') from None
    if not token or len(token.split()) != 1:
        raise UsageError('--token-file must hold exactly one token')
    api = Grafana(args.url, token, args.timeout)
    boards = load_boards(api, args.expect_org, args.dashboard)
    rows = audit(api, boards, live_datasources(api), concurrency=args.concurrency, slow_ms=args.slow_ms)
    for row in rows:
        row['baseline'] = (row['uid'], row['panel_id'], row['status']) in accepted
    report = {
        'generated_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'org': args.expect_org,
        'dashboards': len(boards),
        'counts': dict(collections.Counter(row['status'] for row in rows)),
        'expired_baseline': expired,
        'panels': rows,
    }
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    if args.markdown_out:
        args.markdown_out.write_text(markdown(report), encoding='utf-8')
    failures = [row for row in rows if row['status'] in FAILING and not row['baseline']]
    for row in failures:
        print(f'{row["status"]} {row["dashboard"]} #{row["panel_id"]} {row["panel"]!r}: {row["error"] or "no series"}')
    for line in expired:
        print(line)
    print(f'{len(boards)} dashboards: ' + ', '.join(f'{v} {k}' for k, v in sorted(report['counts'].items())))
    return int(bool(failures or expired))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--lint-only', type=Path, metavar='DIR', help='check dashboard JSON offline and exit')
    parser.add_argument('--url', help='Grafana origin')
    parser.add_argument('--token-file', type=Path, help='file holding a Viewer token; a token is never an argument')
    parser.add_argument('--expect-org', type=int, help='organization ID the token must belong to')
    parser.add_argument(
        '--dashboard', action='append', default=[], metavar='UID', help='audit only this board; repeatable'
    )
    parser.add_argument('--concurrency', type=int, choices=range(1, MAX_CONCURRENCY + 1), default=2)
    parser.add_argument('--timeout', type=float, default=15, help='seconds per request')
    parser.add_argument('--slow-ms', type=int, default=5000, help='report slower panels as SLOW; never a failure')
    parser.add_argument('--baseline', type=Path, help='JSON list of accepted failures, each with an expiry')
    parser.add_argument('--json-out', type=Path)
    parser.add_argument('--markdown-out', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.lint_only:
            problems = lint(args.lint_only)
            print('\n'.join(problems) if problems else 'dashboard lint passed')
            return int(bool(problems))
        if not args.url or not args.token_file or args.expect_org is None:
            raise UsageError('a live audit needs --url, --token-file and --expect-org')
        return run_live(args)
    except AuditStopped as error:
        print(f'FAIL: {error}', file=sys.stderr)
        return error.code


if __name__ == '__main__':
    raise SystemExit(main())
