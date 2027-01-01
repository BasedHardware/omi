#!/usr/bin/env python3
"""Plan, apply or detect drift between contracts/analytics/posthog.json and PostHog.

  plan   print the differences; exit 0
  drift  print the differences; exit 1 when there are any (run daily)
  apply  snapshot live state and require sampler enablement to match the plan
         before any PATCH. Reconcile differing Hog source, inputs, names and warehouse
         should_sync and (where the file sets it) sync_frequency. Execution order and untracked functions require manual repair.

canaryBuilds is written by the mobile release train. A legal live value (at most
2 ios:<build> and 2 android:<build> entries, on the keep-list function only) is left
alone; anything else is drift and is cleared to "" (SCA-3665).

Stdlib only. The key comes from POSTHOG_PERSONAL_API_KEY and is never printed.
Hog function inputs are read from the detail endpoint; the list endpoint omits them.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'contracts/analytics/posthog.json'
DEFAULT_HOST = 'https://us.posthog.com'
CANARY_KEY = 'canaryBuilds'
CANARY_CAP = 2
CANARY_ENTRY = re.compile(r'^(ios|android):[1-9][0-9]*$')


class Client:
    def __init__(self, host, key, project):
        self.host, self.key, self.project = host.rstrip('/'), key, project

    def request(self, method, path, body=None):
        url = path if path.startswith('http') else f'{self.host}{path}'
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={
            'Authorization': f'Bearer {self.key}', 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read() or b'null')
        except urllib.error.HTTPError as error:
            # The body names the failing field; it never echoes the bearer key.
            raise SystemExit(f'PostHog {method} {path}: HTTP {error.code} {error.read()[:300]!r}') from None

    def get(self, path):
        return self.request('GET', path)

    def patch(self, path, body):
        return self.request('PATCH', path, body)

    def paged(self, path):
        out, page = [], self.get(path)
        while True:
            out += page.get('results', [])
            if not page.get('next'):
                return out
            page = self.get(page['next'])


def names(value):
    if isinstance(value, list):
        return sorted(str(v).strip() for v in value if str(v).strip())
    return sorted(n.strip() for n in str(value or '').split(',') if n.strip())


def desired_inputs(fn):
    if fn['kind'] == 'keep_list':
        return {'keep': names(fn['events']), 'percentage': fn['pct']}
    return {'percentage': fn['pct'], 'triggeringEvents': names(fn['events']),
            'randomSampling': fn['randomSampling']}


def live_value(live, key):
    value = ((live.get('inputs') or {}).get(key) or {}).get('value')
    return names(value) if key in ('keep', 'triggeringEvents') else value


def same_number(a, b):
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return a == b


def canary_legal(value, allowed):
    """True when a live canaryBuilds value is one the Hog would honour, or empty."""
    entries = [e.strip().lower() for e in str(value or '').split(',') if e.strip()]
    if not entries:
        return True
    if not allowed or not all(CANARY_ENTRY.fullmatch(e) for e in entries):
        return False
    return all(sum(e.startswith(f'{p}:') for e in entries) <= CANARY_CAP for p in ('ios', 'android'))


def canary_change(fn, live):
    """A change clearing an illegal live canaryBuilds, or None."""
    if CANARY_KEY not in (live.get('inputs') or {}):
        return None
    have = live_value(live, CANARY_KEY)
    allowed = fn['kind'] == 'keep_list' and fn.get('hog_canary_exempt') is True
    if canary_legal(have, allowed):
        return None
    return {'target': fn['id'], 'field': f'inputs.{CANARY_KEY}', 'live': have, 'desired': ''}


def diff(config, live_functions, live_list, live_schemas):
    """Return [{target, field, live, desired}] between config and fetched live state."""
    changes = []
    managed = {f['id'] for f in config['functions']}
    for fn in config['functions']:
        if fn['kind'] == 'unmanaged':
            continue
        live = live_functions.get(fn['id'])
        if live is None:
            changes.append({'target': fn['id'], 'field': 'exists', 'live': None, 'desired': fn['name']})
            continue
        if live.get('name') != fn['name']:
            changes.append({'target': fn['id'], 'field': 'name', 'live': live.get('name'), 'desired': fn['name']})
        # Require a boolean enablement readback for every managed sampler.
        if live.get('enabled') is not fn['enabled']:
            changes.append({'target': fn['id'], 'field': 'enabled', 'live': live.get('enabled'), 'desired': fn['enabled']})
        if 'execution_order' in fn and 'execution_order' in live and live['execution_order'] != fn['execution_order']:
            changes.append({'target': fn['id'], 'field': 'execution_order', 'live': live['execution_order'], 'desired': fn['execution_order']})
        if 'hog_file' in fn:
            hog = (ROOT / fn['hog_file']).read_bytes().decode('utf-8')
            if live.get('hog') != hog:
                changes.append({'target': fn['id'], 'field': 'hog', 'live': live.get('hog'), 'desired': hog})
        for key, want in desired_inputs(fn).items():
            have = live_value(live, key)
            if key == 'randomSampling':
                equal = have is want
            else:
                equal = same_number(have, want) if key == 'percentage' else have == want
            if not equal:
                changes.append({'target': fn['id'], 'field': f'inputs.{key}', 'live': have, 'desired': want})
        canary = canary_change(fn, live)
        if canary:
            changes.append(canary)
    for live in live_list:
        if live.get('type', 'transformation') == 'transformation' and live['id'] not in managed and not live.get('deleted'):
            changes.append({'target': live['id'], 'field': 'untracked', 'live': live.get('name'), 'desired': None})
    for schema in config['warehouse']['schemas']:
        if not schema.get('schema_id'):
            continue
        live = live_schemas.get(schema['schema_id'])
        if live is None:
            changes.append({'target': schema['name'], 'field': 'exists', 'live': None, 'desired': schema['schema_id']})
        else:
            if bool(live.get('should_sync')) != bool(schema['should_sync']):
                changes.append({'target': schema['schema_id'], 'field': 'should_sync', 'live': live.get('should_sync'), 'desired': schema['should_sync']})
            # Only schemas that pin a cadence manage it; the rest keep PostHog's value.
            if 'sync_frequency' in schema and live.get('sync_frequency') != schema['sync_frequency']:
                changes.append({'target': schema['schema_id'], 'field': 'sync_frequency', 'live': live.get('sync_frequency'), 'desired': schema['sync_frequency']})
    return changes


def describe(change):
    live, want = change['live'], change['desired']
    if isinstance(live, list) and isinstance(want, list):
        removed = sorted(set(live) - set(want))
        added = sorted(set(want) - set(live))
        return f"{change['target']} {change['field']}: -{len(removed)} {removed} +{len(added)} {added}"
    if change['field'] == 'untracked':
        return f"{change['target']} untracked live transformation {live!r}: add it to posthog.json or delete it"
    if change['field'] == 'hog':
        return f"{change['target']} hog: live source differs from the committed file"
    detail = f"{change['target']} {change['field']}: {live!r} -> {want!r}"
    if change['field'] == 'enabled':
        return f'{detail} (manual release gate: verify and reconcile in PostHog, then rerun plan)'
    return detail


def fetch(client, config):
    project = config['project_id']
    live_functions = {}
    for fn in config['functions']:
        if fn['kind'] != 'unmanaged':
            try:
                live_functions[fn['id']] = client.get(f"/api/projects/{project}/hog_functions/{fn['id']}/")
            except SystemExit as error:
                if 'HTTP 404' not in str(error):
                    raise
    live_list = client.paged(f'/api/projects/{project}/hog_functions/?type=transformation&limit=200')
    sources = client.paged(f'/api/projects/{project}/external_data_sources/?limit=200')
    live_schemas = {s['id']: dict(s, source_id=src['id']) for src in sources for s in src.get('schemas', [])}
    return live_functions, live_list, live_schemas


def patch_bodies(config, live_functions, changes):
    """Group changes into one PATCH per target, omitting inputs on source-only updates."""
    bodies = {}
    functions = {f['id']: f for f in config['functions']}
    for change in changes:
        target, field = change['target'], change['field']
        if target in functions and field in ('name', 'hog'):
            bodies.setdefault(('fn', target), {})[field] = change['desired']
        elif target in functions and field.startswith('inputs.'):
            key = field.split('.', 1)[1]
            want = change['desired']
            if key == 'triggeringEvents':
                want = ','.join(want)
            # PostHog replaces the inputs object, so carry the unchanged inputs along whole.
            # A changed input keeps its order but drops compiled bytecode; the server recompiles it.
            body = bodies.setdefault(('fn', target), {})
            live_inputs = live_functions[target].get('inputs') or {}
            inputs = body.setdefault('inputs', {k: dict(v) for k, v in live_inputs.items()})
            kept = {k: v for k, v in (live_inputs.get(key) or {}).items() if k not in ('value', 'bytecode', 'bytecode_contract')}
            inputs[key] = dict(kept, value=want)
        elif field in ('should_sync', 'sync_frequency'):
            bodies.setdefault(('schema', target), {})[field] = change['desired']
    return bodies


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('mode', choices=('plan', 'apply', 'drift'))
    parser.add_argument('--config', default=str(SOURCE))
    parser.add_argument('--snapshot-dir', help='required for apply: where the live before-state is written')
    args = parser.parse_args(argv)
    key = os.environ.get('POSTHOG_PERSONAL_API_KEY')
    if not key:
        print('POSTHOG_PERSONAL_API_KEY is not set', file=sys.stderr)
        return 2
    if args.mode == 'apply' and not args.snapshot_dir:
        print('apply needs --snapshot-dir', file=sys.stderr)
        return 2
    config = json.loads(Path(args.config).read_text())
    client = Client(os.environ.get('POSTHOG_HOST', DEFAULT_HOST), key, config['project_id'])
    live_functions, live_list, live_schemas = fetch(client, config)
    changes = diff(config, live_functions, live_list, live_schemas)
    for change in changes:
        print(describe(change))
    print(f'{len(changes)} difference(s) between {Path(args.config).name} and PostHog project {config["project_id"]}')
    for schema in config['warehouse']['schemas']:
        if not schema.get('schema_id'):
            print(f"note: warehouse {schema['name']} is {schema.get('status', 'pending')}; not applied")
    if args.mode == 'drift':
        return 1 if changes else 0
    if args.mode == 'plan' or not changes:
        return 0
    stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    snap = Path(args.snapshot_dir) / f'posthog-before-{stamp}'
    snap.mkdir(parents=True, exist_ok=False)
    for fid, live in live_functions.items():
        (snap / f'hog_function-{fid}.json').write_text(json.dumps(live, indent=1) + '\n')
    (snap / 'warehouse-schemas.json').write_text(json.dumps(live_schemas, indent=1) + '\n')
    print(f'before-state written to {snap}')
    managed_ids = {fn['id'] for fn in config['functions'] if fn['kind'] != 'unmanaged'}
    if any(c['target'] in managed_ids and c['field'] in ('enabled', 'exists') for c in changes):
        print('apply blocked before PATCH: verify all managed samplers and reconcile enablement, then rerun plan', file=sys.stderr)
        return 1
    project = config['project_id']
    source_managed_ids = {fn['id'] for fn in config['functions'] if 'hog_file' in fn}
    for (kind, target), body in patch_bodies(config, live_functions, changes).items():
        if kind == 'fn':
            path = f'/api/projects/{project}/hog_functions/{target}/'
            if target in source_managed_ids and 'inputs' in body:
                # The inputs PATCH replaces the entire object. Read the dynamic
                # canaryBuilds value again immediately before writing.
                latest = client.get(path)
                fn_changes = [change for change in changes
                              if change['target'] == target and change['field'] != f'inputs.{CANARY_KEY}']
                canary = canary_change(next(f for f in config['functions'] if f['id'] == target), latest)
                fn_changes += [canary] if canary else []
                if not fn_changes:
                    continue
                body = patch_bodies(config, {target: latest}, fn_changes)[(kind, target)]
        else:
            path = f'/api/projects/{project}/external_data_schemas/{target}/'
        client.patch(path, body)
        print(f'patched {kind} {target}: {sorted(body)}')
    after = diff(config, *fetch(client, config))
    print(f'{len(after)} difference(s) remain after apply')
    for change in after:
        if change['field'] in ('enabled', 'execution_order', 'untracked', 'exists'):
            print(f'not applied by this tool, fix in PostHog or in the file: {describe(change)}')
        elif change['field'] == 'hog':
            print(describe(change))
    return 1 if after else 0


if __name__ == '__main__':
    raise SystemExit(main())
