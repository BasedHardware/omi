#!/usr/bin/env python3
"""PostHog ingestion config guard (SCA-3665); stdlib only, no network.

contracts/analytics/posthog.json is the single source of truth for PostHog
sampling and warehouse syncs. This check fails when:
  - an active typed event is missing a config row and was not already missing at the merge base;
  - an event the config keeps at 100% has no measured est_events_per_day or no reader;
  - a PR lowers effective sampling coverage or removes protection for an event
    marked preserve_coverage at the merge base;
  - a debug/ops event (by purpose or by name) is kept above 2% without an
    unexpired waiver signed by David Zhang;
  - the estimated monthly cost exceeds budget.monthly_usd, or the higher
    budget.waiver.monthly_usd while that waiver is unexpired and signed by
    David Zhang;
  - a warehouse schema full-refreshes more than 1M rows per run;
  - a later sampling stage would overwrite omi_sample_pct with a looser rate
    than an earlier stage applied, so reweighting readers would read wrong.
  - a managed Hog source differs from the digest recorded with its coverage and
    cost assessment, or a source revision reuses the previous assessment.
It prints `PostHog estimate: $X/mo (base $Y/mo, delta $Z)` against the
merge-base copy of the file, so every PR's cost is visible in its CI log.
When the diff does not touch the config or this guard, findings are printed as
warnings: an expiring waiver must not block unrelated mobile PRs.
"""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SOURCE = 'contracts/analytics/posthog.json'
EVENT_REGISTRY = 'contracts/analytics/events.json'
OWNED_PATHS = (SOURCE, 'contracts/analytics/posthog', 'scripts/check_posthog_config.py',
               'scripts/test_check_posthog_config.py', 'scripts/posthog')
SAMPLE_CEILING = 2.0
WAIVER_SIGNER = 'David Zhang'
FULL_REFRESH_ROW_LIMIT = 1_000_000
PURPOSES = ('product', 'debug', 'ops')
KINDS = ('keep_list', 'sample', 'drop', 'unmanaged')
# Matched against whole name tokens (split on spaces, _ and -), ignoring case.
# Sample and Daily only as the last token: periodic telemetry is named
# "Phone Battery Sample" or "Mobile Device Health Daily", while
# "Daily Summary Detail Viewed" is a product feature.
DEBUG_TOKENS = frozenset(t.lower() for t in (
    'Failed', 'Error', 'Health', 'Wedge', 'Stuck', 'Diagnostic', 'Retry',
    'Throttled', '401', 'Observation', 'Coverage', 'fallback'))
DEBUG_SUFFIXES = frozenset(('sample', 'daily'))
# Mirrors the keep-list function's hog source: these names pass the default
# sample without being listed. They are not editable through inputs.
HOG_MARKERS = ('onboard', 'paywall', 'subscri', 'purchase', 'checkout', 'trial', 'plan',
               'pricing', 'upgrade', 'signup', 'sign up', 'sign in', 'login', 'experiment')


def debug_name(name):
    tokens = [t.lower() for t in re.split(r'[^A-Za-z0-9]+', name) if t]
    return any(t in DEBUG_TOKENS for t in tokens) or bool(tokens and tokens[-1] in DEBUG_SUFFIXES)


def parse_hog_markers(source):
    """Parse `let markers := ['a', 'b', ...]` from a keep-list Hog file."""
    match = re.search(r"^\s*let\s+markers\s*:=\s*\[([^\]]*)\]", source, re.MULTILINE)
    if not match:
        return None
    items = re.findall(r"'([^']*)'", match.group(1))
    return tuple(items) if items else None


def parse_hog_canary_events(source):
    """Parse the `name == '...'` event guards on a keep-list canaryBuilds branch."""
    match = re.search(r"^\s*if\s*\(([^)\n]*)\)\s*and\s*not\s+empty\(trim\(inputs\.canaryBuilds\)\)", source, re.MULTILINE)
    if not match:
        match = re.search(r"^\s*if\s*\(\(([^)\n]*)\)\s*and\s*not\s+empty\(trim\(inputs\.canaryBuilds\)\)\)", source, re.MULTILINE)
    if not match:
        return None
    items = re.findall(r"name\s*==\s*'([^']+)'", match.group(1))
    return tuple(items) if items else None


def _resolve_hog_path(fn, root=ROOT):
    source = fn.get('hog_file')
    if not isinstance(source, str) or not source:
        return None
    rel = Path(source)
    if rel.is_absolute():
        return None
    path = (root / rel).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        return None
    return path


def keep_list_markers(doc, *, root=ROOT):
    """Return markers from the active keep_list hog_file when present, else HOG_MARKERS."""
    for fn in doc.get('functions', []):
        if fn.get('kind') == 'keep_list' and fn.get('enabled', True) and 'hog_file' in fn:
            path = _resolve_hog_path(fn, root)
            if path is not None:
                parsed = parse_hog_markers(path.read_text())
                if parsed is not None:
                    return parsed
    return HOG_MARKERS


def rule_kept(name, *, markers=HOG_MARKERS):
    """True when the keep-list hog source keeps the name without listing it."""
    return (name.startswith('$') and name != '$rageclick') or any(m in name.lower() for m in markers)


def stages(doc):
    return [f for f in sorted(doc['functions'], key=lambda f: f['execution_order'])
            if f.get('enabled', True) and f['kind'] != 'unmanaged']


def effective(doc, name, *, root=ROOT):
    """(effective pct, omi_sample_pct tag a reader sees, list of (stage id, pct)) for one event."""
    markers = keep_list_markers(doc, root=root)
    pct, tag, applied = 100.0, None, []
    for f in stages(doc):
        if f['kind'] == 'keep_list':
            if name in f['events'] or rule_kept(name, markers=markers):
                continue
        elif name not in f['events']:
            continue
        p = float(f['pct'])
        applied.append((f['id'], p))
        pct = min(pct, p)
        if 0 < p < 100:
            tag = p
    return pct, tag, applied


def tiered(units, tiers):
    cost, floor = 0.0, 0
    for upper, price in tiers:
        top = units if upper is None else min(units, upper)
        if top > floor:
            cost += (top - floor) * price
        if upper is None or units <= upper:
            break
        floor = upper
    return cost


def flag_requests_per_day(doc):
    value = doc.get('feature_flags', {}).get('measured_requests_per_day', 0)
    return value if isinstance(value, (int, float)) and value > 0 else 0  # validate() reports bad values


def estimate(doc, with_planned=False, flags_per_day=None, *, root=ROOT):
    """Monthly cost. with_planned applies budget.planned savings (changes not yet made);
    flags_per_day overrides feature_flags.measured_requests_per_day."""
    budget = doc['budget']
    days = budget.get('days_per_month', 30)
    planned = budget.get('planned', []) if with_planned else []
    flags = flag_requests_per_day(doc) if flags_per_day is None else flags_per_day
    event_saving = {}
    for item in planned:
        saving = item.get('saving', {})
        for name, per_day in saving.get('events_per_day', {}).items():
            event_saving[name] = event_saving.get(name, 0) + per_day
        if saving.get('feature_flag_requests') == 'all':
            flags = 0
    events = identified = 0.0
    for name, entry in doc['events'].items():
        est = entry.get('est_events_per_day')
        est = est if isinstance(est, (int, float)) and est > 0 else 0  # validate() reports bad values
        est = max(0, est - event_saving.get(name, 0))
        stored = est * effective(doc, name, root=root)[0] / 100 * days
        events += stored
        if entry.get('identified'):
            identified += stored
    rows = sum(s['est_rows_per_run'] * s.get('runs_per_month', 1)
               for s in doc['warehouse']['schemas'] if s.get('should_sync'))
    rows += doc['warehouse'].get('unmanaged', {}).get('est_rows_per_month', 0)
    tiers = budget['tiers']
    parts = {
        'events': tiered(events, tiers['events']),
        'identified': tiered(identified, tiers['identified_events']),
        'flags': tiered(flags * days, tiers['feature_flag_requests']),
        'warehouse': rows * budget['warehouse_usd_per_row'],
        'other': sum(budget.get('other_monthly_usd', {}).values()),
    }
    parts['total'] = sum(parts.values())
    parts['events_per_month'] = events
    parts['identified_per_month'] = identified
    parts['warehouse_rows_per_month'] = rows
    parts['flag_requests_per_month'] = flags * days
    return parts


def waiver_ok(waiver, today):
    if not isinstance(waiver, dict) or waiver.get('by') != WAIVER_SIGNER or not waiver.get('reason'):
        return False
    try:
        dt.date.fromisoformat(waiver['date'])
        return dt.date.fromisoformat(waiver['expires']) >= today
    except (KeyError, TypeError, ValueError):
        return False


def budget_errors(doc, today, cost):
    """Over budget fails. budget.waiver raises the limit to its monthly_usd only while it is
    signed by David Zhang (by, date, reason) and unexpired."""
    budget = doc['budget']
    waiver = budget.get('waiver')
    limit, errors = budget['monthly_usd'], []
    if waiver is not None:
        usd = waiver.get('monthly_usd') if isinstance(waiver, dict) else None
        if not isinstance(usd, (int, float)) or isinstance(usd, bool) or usd <= 0:
            errors.append('budget.waiver: needs monthly_usd, by, date, reason and expires (YYYY-MM-DD)')
        elif not waiver_ok(waiver, today):
            errors.append(f'budget.waiver: needs an unexpired waiver signed by {WAIVER_SIGNER}')
        else:
            limit = max(limit, usd)
    if cost['total'] > limit:
        over = 'budget.monthly_usd' if limit == budget['monthly_usd'] else 'budget.waiver.monthly_usd'
        errors.append(f"budget: estimated ${cost['total']:,.0f}/mo exceeds {over} ${limit:,}")
    return errors


def validate(doc, today):
    errors = []
    ids = [f['id'] for f in doc['functions']]
    if len(set(ids)) != len(ids):
        errors.append('functions: ids must be unique')
    keep = [f for f in doc['functions'] if f['kind'] == 'keep_list']
    if len(keep) != 1:
        errors.append('functions: exactly one keep_list function is required')
    for f in doc['functions']:
        if f['kind'] not in KINDS:
            errors.append(f"{f['id']}: kind must be one of {', '.join(KINDS)}")
        elif f['kind'] != 'unmanaged' and not 0 <= float(f['pct']) <= 100:
            errors.append(f"{f['id']}: pct must be within 0..100")
        elif f['kind'] == 'drop' and float(f['pct']) != 0:
            errors.append(f"{f['id']}: a drop function has pct 0")
        elif f['kind'] != 'unmanaged' and not isinstance(f.get('enabled'), bool):
            errors.append(f"{f['id']}: enabled must be a boolean")
        elif f['kind'] in ('sample', 'drop') and not isinstance(f.get('randomSampling'), bool):
            errors.append(f"{f['id']}: randomSampling must be a boolean")
    flags = doc.get('feature_flags', {}).get('measured_requests_per_day')
    if not isinstance(flags, int) or isinstance(flags, bool) or flags < 0:
        errors.append('feature_flags.measured_requests_per_day: a non-negative integer from a billing measurement is required')
    if errors:
        return errors
    events = doc['events']
    named = set(events)
    for f in stages(doc):
        named.update(f['events'])
    for name in sorted(named):
        pct, tag, applied = effective(doc, name)
        entry = events.get(name)
        listed = name in keep[0]['events']
        est = (entry or {}).get('est_events_per_day')
        if entry is not None and est is not None and (not isinstance(est, int) or isinstance(est, bool) or est < 0):
            errors.append(f'{name}: est_events_per_day must be a non-negative integer')
            continue
        if pct > SAMPLE_CEILING and not isinstance(est, int):
            errors.append(f'{name}: kept at {pct:g}% without a measured est_events_per_day (7-day HogQL count reweighted by omi_sample_pct)')
            continue
        if entry is None:
            continue
        if pct > 0 and tag is not None and tag != pct:
            errors.append(f'{name}: omi_sample_pct would read {tag:g} but the event is kept at {pct:g}% ({applied}); a later stage must not loosen an earlier one. List it in the keep-list so only its own sampler applies')
        if pct >= 100 and listed and not entry.get('reader'):
            errors.append(f'{name}: kept at 100% with no reader (insight short_id, file path or alert uid)')
        if pct <= SAMPLE_CEILING or (rule_kept(name) and not listed):
            continue
        purpose = entry.get('purpose')
        if purpose not in PURPOSES:
            errors.append(f'{name}: kept at {pct:g}% needs purpose product | debug | ops')
        elif (purpose != 'product' or debug_name(name)) and not waiver_ok(entry.get('waiver'), today):
            errors.append(f'{name}: {purpose if purpose != "product" else "debug-named"} event kept at {pct:g}% (> {SAMPLE_CEILING:g}%) needs an unexpired waiver signed by {WAIVER_SIGNER}; PostHog is for product analytics only, send debugging signals to the client collector')
    for schema in doc['warehouse']['schemas']:
        if schema.get('should_sync') and schema.get('sync_type') == 'full_refresh' and schema.get('est_rows_per_run', 0) > FULL_REFRESH_ROW_LIMIT:
            errors.append(f"warehouse {schema['name']}: full_refresh re-bills {schema['est_rows_per_run']:,} rows every run; use incremental/append or a smaller view")
    return errors + budget_errors(doc, today, estimate(doc))


def merge_base(base):
    found = subprocess.run(['git', 'merge-base', 'HEAD', base], cwd=ROOT, capture_output=True, text=True)
    return found.stdout.strip() if found.returncode == 0 else base


def base_doc(ref, path=SOURCE):
    """The file at ref, or None when it did not exist there."""
    shown = subprocess.run(['git', 'show', f'{ref}:{path}'], cwd=ROOT, capture_output=True, text=True)
    return json.loads(shown.stdout) if shown.returncode == 0 else None


def missing_active_events(registry, config):
    events = (config or {}).get('events', {})
    return {event['wire_name'] for event in (registry or {}).get('events', [])
            if event['status'] == 'active' and event['wire_name'] not in events}


def protected_coverage_errors(prior, doc):
    errors = []
    for name, entry in prior['events'].items():
        if entry.get('preserve_coverage') is not True:
            continue
        if doc['events'].get(name, {}).get('preserve_coverage') is not True:
            errors.append(f'{name}: preserve_coverage was removed. Review the affected readers {entry.get("reader", [])}')
            continue
        before, after = effective(prior, name)[0], effective(doc, name)[0]
        if after < before:
            errors.append(f'{name}: effective coverage fell from {before:g}% to {after:g}% for readers {entry.get("reader", [])}')
    return errors


def hog_source_errors(doc, prior, *, root=ROOT):
    errors = []
    previous = {fn['id']: fn for fn in (prior or {}).get('functions', [])}
    for fn in doc['functions']:
        if 'hog_file' not in fn:
            continue
        fn_id = fn['id']
        source = Path(fn['hog_file'])
        path = (root / source).resolve()
        if source.is_absolute() or not path.is_relative_to(root.resolve()) or not path.is_file():
            errors.append(f'{fn_id}: hog_file must name an existing file relative to the repository')
            continue
        raw_bytes = path.read_bytes()
        text = raw_bytes.decode('utf-8')
        digest = hashlib.sha256(raw_bytes).hexdigest()
        if fn.get('hog_sha256') != digest:
            errors.append(f'{fn_id}: hog_sha256 differs from {source}; review coverage and cost before updating the digest')
        basis = fn.get('hog_cost_basis')
        if not isinstance(basis, str) or not basis.strip():
            errors.append(f'{fn_id}: hog_cost_basis must record the measured coverage and cost impact or explain why there is no change')
        else:
            old = previous.get(fn_id, {})
            if old.get('hog_sha256') != digest and str(old.get('hog_cost_basis', '')).strip() == basis.strip():
                errors.append(f'{fn_id}: update hog_cost_basis for the new Hog source')

        # Enforce sampling and exemption semantics in the Hog source so edits
        # cannot silently bypass posthog.json rates or keep-list markers.
        kind = fn.get('kind')
        if kind in ('keep_list', 'sample'):
            if '(acc / maxAcc) <= (inputs.percentage / 100)' not in text:
                errors.append(f'{fn_id}: {source} must preserve the inputs.percentage hash sampling gate')
            if "tagged.properties['omi_sample_pct'] := inputs.percentage" not in text:
                errors.append(f'{fn_id}: {source} must tag sampled events with omi_sample_pct := inputs.percentage')
        if kind == 'keep_list':
            markers = parse_hog_markers(text)
            if markers is None:
                errors.append(f'{fn_id}: {source} must declare parseable `let markers := [...]`')
            elif markers != HOG_MARKERS:
                errors.append(f'{fn_id}: {source} markers {markers!r} differ from HOG_MARKERS in scripts/check_posthog_config.py')
        has_canary = 'inputs.canaryBuilds' in text
        if has_canary and fn.get('hog_canary_exempt') is not True:
            errors.append(f'{fn_id}: {source} uses inputs.canaryBuilds without hog_canary_exempt=true in {SOURCE}')
        if not has_canary and fn.get('hog_canary_exempt') is True:
            errors.append(f'{fn_id}: hog_canary_exempt=true declared but {source} does not reference inputs.canaryBuilds')
        if kind == 'keep_list' and has_canary:
            declared = tuple(fn.get('hog_canary_events') or ())
            parsed_events = parse_hog_canary_events(text)
            if not declared or parsed_events != declared:
                errors.append(f'{fn_id}: {source} canaryBuilds events {parsed_events!r} differ from hog_canary_events {declared!r}')
    return errors


def owned_change(ref):
    diff = subprocess.run(['git', 'diff', '--name-only', ref, '--', *OWNED_PATHS], cwd=ROOT, capture_output=True, text=True)
    new = subprocess.run(['git', 'ls-files', '--others', '--exclude-standard', '--', *OWNED_PATHS], cwd=ROOT, capture_output=True, text=True)
    return diff.returncode != 0 or bool(diff.stdout.strip() or new.stdout.strip())


def run(path, base, today, enforce=None):
    """Print the estimate and findings; return the findings that fail the check."""
    doc = json.loads(Path(path).read_text())
    ref = merge_base(base) if base else None
    prior = base_doc(ref) if ref else None
    errors = validate(doc, today)
    errors.extend(hog_source_errors(doc, prior))
    if prior:
        errors.extend(protected_coverage_errors(prior, doc))
    cost = estimate(doc)
    old = estimate(prior)['total'] if prior else 0.0
    if enforce is None:
        enforce = ref is None or owned_change(ref)
    coverage_errors = []
    if ref:
        registry = json.loads((ROOT / EVENT_REGISTRY).read_text())
        missing = missing_active_events(registry, doc) - missing_active_events(base_doc(ref, EVENT_REGISTRY), prior)
        coverage_errors = [f'{name}: active typed event needs an events row in {SOURCE}' for name in sorted(missing)]
    print(f"PostHog estimate: ${cost['total']:,.0f}/mo (base ${old:,.0f}/mo, delta ${cost['total'] - old:+,.0f})")
    print(f"  events {cost['events_per_month'] / 1e6:.2f}M/mo ${cost['events']:,.0f}; identified {cost['identified_per_month'] / 1e6:.2f}M/mo ${cost['identified']:,.0f}; "
          f"flags ${cost['flags']:,.0f}; warehouse {cost['warehouse_rows_per_month'] / 1e6:.2f}M rows ${cost['warehouse']:,.0f}; other ${cost['other']:,.0f}")
    print(f"  flags {flag_requests_per_day(doc):,.0f} requests/day (feature_flags.measured_requests_per_day); "
          f"at flags = 0: ${estimate(doc, flags_per_day=0)['total']:,.0f}/mo")
    for item in doc['budget'].get('planned', []):
        alone = dict(doc, budget=dict(doc['budget'], planned=[item]))
        print(f"  planned {item['id']} alone: ${estimate(alone, with_planned=True)['total']:,.0f}/mo")
    if len(doc['budget'].get('planned', [])) > 1:
        print(f"  all planned changes: ${estimate(doc, with_planned=True)['total']:,.0f}/mo")
    for error in errors:
        print(error if enforce else f'warning (PostHog config unchanged in this diff): {error}')
    for error in coverage_errors:
        print(error)
    return coverage_errors + (errors if enforce else [])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', default='origin/main')
    parser.add_argument('--file', default=str(ROOT / SOURCE))
    parser.add_argument('--today', help='UTC date for waiver expiry (default: today)')
    args = parser.parse_args(argv)
    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(dt.timezone.utc).date()
    return bool(run(args.file, args.base, today))


if __name__ == '__main__':
    raise SystemExit(main())
