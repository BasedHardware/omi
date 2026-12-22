"""Build one wave stage's gate observation (OBS.json) from production reads.

Reads only, at the `ro-prod` agent tier: the api.omi.me load-balancer request logs for the
wave's paths over one window, the apid pods (`kubectl get` and `kubectl top`), for a wave with
backend preconditions the drift names on every serving Cloud Run `backend` revision (only those
names; a secret reference is kept as its reference), and, for a wave
with a refusal counter (conversation reads), that counter and apid's scrape coverage from
Managed Prometheus (the chart's `prod-omi-apid` PodMonitoring). Prints the
observation `wave_plan.py gate` takes. Request URLs stay in memory; only counts are printed.

  source ~/.local/bin/gcp-agent-env.sh ro-prod
  python3 wave_observe.py --wave 2A --weight 10 --start 2026-12-15T03:00:00Z --end 2026-12-15T04:00:00Z \
      [--baseline PREVIOUS_OBS.json] > OBS.json

Parity here is status-level: load-balancer logs carry method, URL, status and latency, never
bodies or headers. Body parity is the pre-merge parity suite's job (`scripts/parity`). Per route:

  url         some request URL was answered on both arms; a status code apid returned for a
              URL that the incumbent never returned for that URL is a mismatch
  pattern     apid answered but no URL was seen on both arms; a status class (2xx..5xx) apid
              returned that the incumbent never returned for the route pattern is a mismatch
              (at 100% the incumbent classes come from --baseline)
  unpaired    apid answered and the incumbent has no answers for the pattern, even in --baseline
  unobserved  apid answered nothing in the window; reported with the incumbent's count

What it cannot see: bodies and headers, apid's own handler latency (the load balancer's latency
includes the client), memory between `kubectl top` samples (it reads the moment of collection),
and log entries not yet ingested (the window must end at least 5 minutes ago).
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import canary
import urlmap
import wave_plan

PROJECT = canary.CONTRACT['project']
HOST = canary.CONTRACT['host']
KUBE_CONTEXT = f'gke_{PROJECT}_us-central1_prod-omi-gke'
NAMESPACE = 'prod-omi-backend'
SELECTOR = 'app.kubernetes.io/name=apid,app.kubernetes.io/instance=prod-omi-apid'
FIELDS = ('httpRequest.requestMethod', 'httpRequest.status', 'httpRequest.latency',
          'httpRequest.requestUrl', 'resource.labels.backend_service_name')
LOG_LAG = timedelta(minutes=5)
PREFLIGHT = canary.CONTRACT['slo']['corsPreflight']
BACKEND_SERVICE, BACKEND_REGION = 'backend', 'us-central1'


def _pattern_re(pattern: str) -> re.Pattern:
    return re.compile('^' + re.sub(r'\\\{[^/]+?\\\}', '[^/]+', re.escape(pattern)) + '$')


def _path_re(url_path: str) -> str:
    """One URL-map path as a regex over the path: exact, a `{name}` template segment (one
    segment), or `prefix/*` (which excludes `prefix`)."""
    if url_path == urlmap.STATUS_POLL:
        return url_path[1:-1]  # log_filter and aggregate anchor the path themselves
    if url_path.endswith('/*'):
        return re.escape(url_path[:-1]) + '.*'
    return re.sub(r'\\\{[^/]+?\\\}', '[^/]+', re.escape(url_path))


def log_filter(w: dict, start: str, end: str) -> str:
    paths = '|'.join(_path_re(p) for p in wave_plan.paths(w))
    return ' AND '.join([
        'resource.type="http_load_balancer"',
        f'resource.labels.url_map_name="{canary.CONTRACT["urlMap"]}"',
        f'httpRequest.requestUrl=~"^https://{re.escape(HOST)}({paths})([?#]|$)"',
        f'timestamp>="{start}"', f'timestamp<"{end}"',
    ])


def _latency_ms(value: str) -> float | None:
    """The load balancer writes latency as a duration string, e.g. `0.012345s`."""
    m = re.fullmatch(r'(\d+(?:\.\d+)?)s', value or '')
    return float(m.group(1)) * 1000 if m else None


def _p99(latencies: list[float]) -> float:
    if not latencies:
        return 0
    ordered = sorted(latencies)
    return round(ordered[math.ceil(0.99 * len(ordered)) - 1], 1)


def _class(status: int) -> str:
    return f'{status // 100}xx'


def aggregate(w: dict, weight: int, window_minutes: int, entries, baseline: dict | None = None) -> dict:
    """The observation from (method, status, latency, url, backend_service_name) tuples.

    Pure: the tests drive it with fixtures. `entries` is any iterable, so the log stream is
    aggregated as it arrives.
    """
    routes = [(wave_plan.route_key(r), r['method'], _pattern_re(r['pattern'])) for r in w['routes']]
    heads = {rx.pattern for _, m, rx in routes if m == 'HEAD'}

    def route(method: str, path: str) -> str | None:
        # The status rule explicitly leaves HEAD on Python, even though Go accepts it.
        if w['name'] == 'status-poll' and method != 'GET':
            return None
        # Go's ServeMux answers HEAD on a GET route, so HEAD there belongs to the route.
        for k, m, rx in routes:
            if rx.match(path) and (method == m or (method == 'HEAD' and m == 'GET' and rx.pattern not in heads)):
                return k
        return None

    paths = [re.compile('^' + _path_re(p) + '$') for p in wave_plan.paths(w)]
    canary_be, incumbent_be = canary.CONTRACT['canaryBackendService'], wave_plan.incumbent(w).rsplit('/', 1)[-1]
    arms = {a: {'requests': 0, 'status_5xx': 0, 'no_status': 0, 'latencies': []} for a in ('canary', 'incumbent')}
    foreign = {'requests': 0, 'status_405': 0, 'status_404': 0, PREFLIGHT['countField']: 0}
    other_backends: dict = defaultdict(int)
    per = {k: {'canary': 0, 'incumbent': 0, 'seen': {'canary': 0, 'incumbent': 0}, 'ms': {'canary': [], 'incumbent': []}, 'classes': {'canary': set(), 'incumbent': set()},
               'urls': defaultdict(lambda: {'canary': set(), 'incumbent': set()})} for k, _, _ in routes}
    for method, status, latency, url, backend in entries:
        parts = urlsplit(url)
        if parts.hostname != HOST or not any(p.match(parts.path) for p in paths):
            continue
        # P2 and D1 share a template. A healthy poll cannot satisfy the plain-read sample.
        if w['name'] in ('P2', 'D1'):
            query = parse_qs(parts.query, keep_blank_values=True)
            poll = query.get('status_poll')
            if w['name'] == 'P2' and not poll or w['name'] == 'D1' and poll == ['1']:
                continue
            # Keep any unexpected apid refusal visible even on an invalid poll.
            if backend == incumbent_be and poll and poll != ['1']:
                continue
            if w['name'] == 'D1' and backend == incumbent_be and any(
                    g['pattern'] == parts.path or any(p['name'] in query for p in g.get('queryParameterMatches', []))
                    for g in w['beforePollGuards']):
                continue
        arm = 'canary' if backend == canary_be else 'incumbent' if backend == incumbent_be else None
        if arm is None:
            other_backends[backend or '(none)'] += 1
            continue
        code = int(status) if str(status).isdigit() else None
        key = route(method, parts.path)
        if key is None:
            if arm == 'canary':
                foreign['requests'] += 1
                if code in (405, 404):
                    foreign[f'status_{code}'] += 1
                elif method == PREFLIGHT['method'] and code in PREFLIGHT['statuses']:
                    foreign[PREFLIGHT['countField']] += 1
            continue
        a = arms[arm]
        a['requests'] += 1
        per[key]['seen'][arm] += 1  # every request, answered or not: the counts the lead reads
        ms = _latency_ms(latency)
        if ms is not None:
            a['latencies'].append(ms)
            per[key]['ms'][arm].append(ms)
        if code is None:
            a['no_status'] += 1  # e.g. the client left before any response
            continue
        a['status_5xx'] += code >= 500
        r = per[key]
        r[arm] += 1
        r['classes'][arm].add(_class(code))
        r['urls'][parts.path + ('?' + parts.query if parts.query else '')][arm].add(code)
    carried = (baseline or {}).get('parity', {}).get('routes', {})
    judged = {}
    for key, _, _ in routes:
        r = per[key]
        # A union: at 100% a few leftover Python answers must not hide the classes the baseline saw.
        carried_classes = set(carried.get(key, {}).get('incumbent_classes', []))
        incumbent_classes = r['classes']['incumbent'] | carried_classes
        # At 100% the incumbent answers only leftovers, so a URL both arms served is no sample.
        leftovers = weight == 100 and carried_classes
        paired = [] if leftovers else [u for u in r['urls'].values() if u['canary'] and u['incumbent']]
        if not r['canary']:
            level, samples, mismatches = 'unobserved', 0, 0
        elif paired:
            level, samples = 'url', len(paired)
            mismatches = sum(1 for u in paired if u['canary'] - u['incumbent'])
        elif incumbent_classes:
            level, samples = 'pattern', r['canary']
            mismatches = len(r['classes']['canary'] - incumbent_classes)
        else:
            level, samples, mismatches = 'unpaired', 0, 0
        judged[key] = {'level': level, 'samples': samples, 'mismatches': mismatches,
                       'canary_requests': r['seen']['canary'], 'incumbent_requests': r['seen']['incumbent'],
                       'canary_classes': sorted(r['classes']['canary']), 'incumbent_classes': sorted(incumbent_classes),
                       'canary_p99_ms': _p99(r['ms']['canary']), 'incumbent_p99_ms': _p99(r['ms']['incumbent'])}
    out = {'wave': w['name'], 'weight': weight, 'window_minutes': window_minutes,
           'canary': {**_arm(arms['canary']), 'non_get': foreign},
           'incumbent': _arm(arms['incumbent']),
           'parity': {'level': 'status', 'routes': judged}}
    if other_backends:
        out['other_backends'] = dict(other_backends)
    if baseline is not None:
        prior = baseline['incumbent'] if baseline['incumbent']['requests'] else None
        if baseline['weight'] == 100 or not prior:
            prior = baseline.get('baseline') or prior
        if prior:
            out['baseline'] = {k: prior[k] for k in ('requests', 'status_5xx', 'p99_ms')}
    return out


def _arm(a: dict) -> dict:
    return {'requests': a['requests'], 'status_5xx': a['status_5xx'], 'no_status': a['no_status'],
            'p99_ms': _p99(a['latencies'])}


_UNITS = {'': 1, 'Ki': 2**10, 'Mi': 2**20, 'Gi': 2**30, 'K': 10**3, 'M': 10**6, 'G': 10**9}


def _bytes(quantity: str) -> int:
    m = re.fullmatch(r'(\d+(?:\.\d+)?)(Ki|Mi|Gi|K|M|G|)', quantity)
    if not m:
        raise ValueError(f'unexpected memory quantity {quantity!r}')
    return int(float(m.group(1)) * _UNITS[m.group(2)])


def pods(pod_list: dict, top: str) -> tuple[list[str], dict]:
    """Revisions, and restarts and memory, from `kubectl get pods -o json` and `kubectl top pods --no-headers`."""
    items = pod_list['items']
    if not items:
        raise ValueError('no apid pods')
    revisions = sorted({p['metadata']['labels'].get('omi_image_revision', '') for p in items})
    restarts, limits = 0, set()
    for p in items:
        apid = [c for c in p['spec']['containers'] if c['name'] == 'apid']
        if len(apid) != 1 or 'memory' not in apid[0].get('resources', {}).get('limits', {}):
            raise ValueError('every apid pod needs one apid container with a memory limit')
        limits.add(_bytes(apid[0]['resources']['limits']['memory']))
        restarts += sum(s['restartCount'] for s in p.get('status', {}).get('containerStatuses', []))
    used = [_bytes(line.split()[2]) for line in top.splitlines() if line.strip()]
    if len(used) != len(items) or len(limits) != 1:
        raise ValueError('kubectl top must cover every apid pod, under one memory limit')
    # Creation times show a pod replaced during the window, which restarts and revisions do not
    # (2A rollback, SCA-9167: a node scale-down swapped a pod on the same revision).
    created = {p['metadata']['name']: p['metadata']['creationTimestamp'] for p in items}
    return revisions, {'pods': len(items), 'restarts': restarts, 'max_memory_bytes': max(used),
                       'memory_limit_bytes': limits.pop(), 'created': created}


def pods_by_revision(pod_list: dict) -> dict:
    """apid pods per revision label, what refusal coverage must match."""
    out = {}
    for p in pod_list['items']:
        rev = p['metadata']['labels'].get('omi_image_revision', '')
        out[rev] = out.get(rev, 0) + 1
    return out


def _run(argv: list[str]) -> str:
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout


def _entries(flt: str):
    """Stream projected log fields, one tab-separated line per request."""
    argv = ['gcloud', 'logging', 'read', flt, f'--project={PROJECT}', '--order=asc',
            '--format=value(' + ','.join(FIELDS) + ')']
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    for line in proc.stdout:
        fields = line.rstrip('\n').split('\t')
        if len(fields) == len(FIELDS):
            yield fields
    if proc.wait():
        raise RuntimeError(f'gcloud logging read exited {proc.returncode}')


PROM_QUERY = f'https://monitoring.googleapis.com/v1/projects/{PROJECT}/location/global/prometheus/api/v1/query'
PROM_JOB = 'prod-omi-apid'


def refusal_queries(counter: str, minutes: int) -> tuple[str, str, str, str]:
    """(coverage, series, sampled, counts) PromQL for one window ending at the query time, all per
    revision. Coverage is the fewest of the revision's apid /metrics targets up at any minute; the
    gate compares it with the revision's pods from kubectl, so a pod with no `up` series at all
    still counts against it (panel F3, #28725); series counts the
    counter's exported series (apid pre-initializes them, so none means the image does not export
    it); sampled counts the series with at least two samples, the least increase() needs to report
    one (a series with fewer is unknown, not zero); counts are the window's refusals."""
    if minutes < 1:
        raise ValueError('the observation window must cover at least 1 full minute')
    sel = f'job="{PROM_JOB}",namespace="{NAMESPACE}"'
    return (f'min_over_time((count by (revision) (up{{{sel}}} == 1))[{minutes}m:1m])',
            f'count by (revision) (last_over_time({counter}{{{sel}}}[{minutes}m]))',
            f'count by (revision) (count_over_time({counter}{{{sel}}}[{minutes}m]) >= 2)',
            f'sum by (revision, route, reason) (increase({counter}{{{sel}}}[{minutes}m]))')


def refusals(counter: str, coverage: list, series: list, sampled: list, counts: list,
             pods_by_revision: dict | None = None) -> dict:
    """The gate's `refusals` from four PromQL vector results and kubectl's pods per revision. A
    revision with no coverage or series sample is absent (unknown); increase() extrapolates, so any
    positive count rounds up."""
    out = {'counter': counter, 'pods': dict(pods_by_revision or {}), 'scraped_targets': {}, 'series': {},
           'sampled': {}, 'counts': {}}
    for s in coverage:
        out['scraped_targets'][s['metric'].get('revision', '')] = int(float(s['value'][1]))
    for s in series:
        out['series'][s['metric'].get('revision', '')] = int(float(s['value'][1]))
    for s in sampled:
        out['sampled'][s['metric'].get('revision', '')] = int(float(s['value'][1]))
    for s in counts:
        m, n = s['metric'], math.ceil(float(s['value'][1]))
        out['counts'].setdefault(m.get('revision', ''), {})[f'{m.get("route", "")} {m.get("reason", "")}'] = n
    return out


def _prom(query: str, at: str) -> list:
    token = _run(['gcloud', 'auth', 'print-access-token']).strip()
    # Keep the credential out of process listings and CalledProcessError.cmd.
    body = subprocess.run(
        ['curl', '-q', '-sfG', '-H', '@-', PROM_QUERY,
         '--data-urlencode', f'query={query}', '--data-urlencode', f'time={at}'],
        input=f'Authorization: Bearer {token}\n', check=True, capture_output=True, text=True,
    ).stdout
    data = json.loads(body)
    if data.get('status') != 'success' or data['data']['resultType'] != 'vector':
        raise RuntimeError('Managed Prometheus query failed')
    return data['data']['result']


def serving_revisions(service: dict) -> list[str]:
    """The Cloud Run revisions with positive traffic, from `gcloud run services describe -o json`."""
    revisions = sorted({t['revisionName'] for t in service.get('status', {}).get('traffic', [])
                        if t.get('percent', 0) > 0 and t.get('revisionName')})
    if not revisions:
        raise ValueError('backend has no revision with positive traffic')
    return revisions


def drift_entries(revision: dict, names: list[str], secret_names: tuple = ()) -> list[dict]:
    """Only the drift names of one revision's env, as wave_plan.backend_drift takes them: a plain
    {name, value} (Cloud Run omits an empty value) or the {name, valueFrom} reference. No other
    variable is kept, and no secret is read: a secret_names entry set as a plain value keeps its
    name only (panel F2, #28730), which backend_drift reports as drift."""
    out = []
    for e in revision['spec']['containers'][0].get('env', []):
        if e['name'] in names:
            keys = ('name', 'valueFrom') if e['name'] in secret_names or e['name'] == 'SYNC_CONTENT_ID_SECRET' else ('name', 'value', 'valueFrom')
            out.append({k: e[k] for k in keys if k in e})
    return out


def backend_service(w: dict) -> str:
    if w.get('incumbentBackendService') == 'prod-omi-backend-integration':
        return 'backend-integration'
    return 'backend-sync' if w.get('incumbentBackendService') == 'custom-domains-api-omi-me-backend-sync-49a4-be' else BACKEND_SERVICE


def backend_env(names: list[str], secret_names: tuple = (), service_name: str = BACKEND_SERVICE) -> dict:
    """{revision: drift entries} for every serving `backend` revision, read now."""
    gcloud = ['gcloud', 'run', '--project', PROJECT, '--region', BACKEND_REGION, '--format=json']
    service = json.loads(_run([*gcloud[:2], 'services', 'describe', service_name, *gcloud[2:]]))
    return {rev: drift_entries(json.loads(_run([*gcloud[:2], 'revisions', 'describe', rev, *gcloud[2:]])), names,
                                 secret_names)
            for rev in serving_revisions(service)}


def _utc(value: str) -> datetime:
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError('give times in UTC, e.g. 2026-12-15T03:00:00Z')
    return t.astimezone(timezone.utc)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--wave', required=True)
    parser.add_argument('--weight', type=int, required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--baseline', type=Path, help="the previous stage's observation (incumbent and its classes)")
    parser.add_argument('--context', default=KUBE_CONTEXT)
    args = parser.parse_args(argv)
    try:
        w = wave_plan.wave(args.wave)
        start, end = _utc(args.start), _utc(args.end)
        minutes = (end - start) // timedelta(minutes=1)
        if minutes < 1:
            raise ValueError('the observation window must cover at least 1 full minute')
        if end > datetime.now(timezone.utc) - LOG_LAG:
            raise ValueError('the window must end at least 5 minutes ago (log ingestion lag)')
        baseline = json.loads(args.baseline.read_text()) if args.baseline else None
        iso = lambda t: t.strftime('%Y-%m-%dT%H:%M:%SZ')
        obs = aggregate(w, args.weight, minutes,
                        _entries(log_filter(w, iso(start), iso(end))), baseline)
        kube = ['kubectl', f'--context={args.context}', '-n', NAMESPACE]
        pod_list = json.loads(_run([*kube, 'get', 'pods', '-l', SELECTOR, '-o', 'json']))
        revisions, pod_health = pods(pod_list, _run([*kube, 'top', 'pods', '-l', SELECTOR, '--no-headers']))
        obs.update(revisions=revisions, pods=pod_health, window={'start': iso(start), 'end': iso(end)})
        names = wave_plan.backend_env_names(w)
        if names:
            # Read at collection time: a backend roll during the window shows as its new revision.
            secret_names = {n for _, pre in wave_plan.route_preconditions(w) for n in pre['backendEnv'].get('secretRefs', [])}
            obs['backend_env'] = backend_env(names, tuple(secret_names), backend_service(w))
        counters = {pre['refusalCounter'] for _, pre in wave_plan.route_preconditions(w) if pre.get('refusalCounter')}
        if len(counters) > 1:
            raise ValueError(f'wave {args.wave} names more than one refusal counter: {sorted(counters)}')
        for counter in counters:
            obs['refusals'] = refusals(counter, *(_prom(q, iso(end)) for q in refusal_queries(counter, minutes)),
                                       pods_by_revision=pods_by_revision(pod_list))
    except subprocess.CalledProcessError as exc:
        print(f'error: collector command exited {exc.returncode}', file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        message = str(exc)
        if re.search(r'authorization|bearer|ya29\.', message, re.IGNORECASE):
            message = 'collector error (details redacted)'
        print(f'error: {message}', file=sys.stderr)
        return 2
    json.dump(obs, sys.stdout, indent=2, sort_keys=True)
    print()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
