#!/usr/bin/env python3
"""PostHog ingestion config guard (SCA-3665); stdlib only, no network.

contracts/analytics/posthog.json is the single source of truth for PostHog
sampling and warehouse syncs. This check fails when:
  - an active typed event is missing a config row and was not already missing at the merge base;
  - an event the config keeps at 100% has no est_events_per_day or no reader;
  - an event that counts users, sign-ins, onboarding or subscriptions, or any event kept
    at 100%, publishes its own count: this file is public, so those entries carry one of
    the two group averages in measured.private_counts, which keep the cost estimate right;
  - a PR lowers effective sampling coverage or removes protection for an event
    marked preserve_coverage at the merge base;
  - a debug/ops event (by purpose or by name) is kept above 2% without an
    unexpired waiver signed by David Zhang;
  - the estimated monthly cost exceeds budget.target_monthly_usd (the $500 SCA-3665
    target) or the standing vendor ceiling, budget.monthly_usd;
  - an event is both kept and dropped, or a PR adds an event to the keep list without
    est_events_per_day, a reader and a waiver signed by David Zhang (no expiry: once
    merged the event is no longer new against the merge base);
  - code outside the approved adapters calls the PostHog SDK capture directly;
  - a warehouse schema full-refreshes more than 1M rows per run;
  - a later sampling stage would overwrite omi_sample_pct with a looser rate
    than an earlier stage applied, so reweighting readers would read wrong.
  - a managed Hog source differs from the digest recorded with its coverage and
    cost assessment, or a source revision reuses the previous assessment;
  - a Hog source grants a canaryBuilds exemption outside the keep-list
    denominators, or without the 2-per-platform cap.
It prints `PostHog estimate: $X/mo (base $Y/mo, delta $Z)` against the
merge-base copy of the file, so every PR's cost is visible in its CI log.
Every finding fails the check on every PR (SCA-3665): spend drift usually comes
from emitter PRs that never touch this config. The one exception is a signed
debug/ops waiver that has passed its expiry date: it fails only PRs that touch
PostHog-owned paths (OWNED_PATHS) and is a warning elsewhere, so a calendar date
cannot turn every PR in the monorepo red.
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
SAMPLE_CEILING = 2.0
WAIVER_SIGNER = 'David Zhang'
FULL_REFRESH_ROW_LIMIT = 1_000_000
# PostHog warehouse cadences scripts/posthog/apply.py may set, as runs per 30-day month.
SYNC_FREQUENCY_RUNS = {'1hour': 720, '6hour': 120, '12hour': 60, '24hour': 30, '7day': 4.3, '30day': 1}
# An expired debug/ops waiver fails only PRs that change one of these paths.
OWNED_PATHS = ('contracts/analytics/posthog', 'scripts/check_posthog_config.py', 'scripts/posthog/')
PURPOSES = ('product', 'debug', 'ops')
# These events count people or money. The repository is public, so their entries carry a
# group average, never the event's own number.
PRIVATE_COUNT = re.compile(
    r'billing|subscri|checkout|paywall|trial|upgrade|upsell|onboarding|sign ?(?:in|up|out)\b|signup|login'
    r'|account|purchase|payment|\bplan\b|referral|retention offer|\buser\b|mcp active', re.IGNORECASE)
KINDS = ('keep_list', 'sample', 'drop', 'unmanaged')
# Matched against whole name tokens (split on spaces, _ and -), ignoring case.
# Sample and Daily only as the last token: periodic telemetry is named
# "Phone Battery Sample" or "Mobile Device Health Daily", while
# "Daily Summary Detail Viewed" is a product feature.
DEBUG_TOKENS = frozenset(t.lower() for t in (
    'Failed', 'Error', 'Health', 'Wedge', 'Stuck', 'Diagnostic', 'Retry',
    'Throttled', '401', 'Observation', 'Coverage', 'fallback'))
DEBUG_SUFFIXES = frozenset(('sample', 'daily'))
# Mirrors `let systemKeep` / `let systemDrop` in the keep-list Hog source: these
# names pass or are dropped without being listed in inputs. Nothing else is
# kept by name shape: no $-prefix or substring auto-keep.
HOG_SYSTEM_KEEP = ('$identify', '$set', '$feature_flag_called')
HOG_SYSTEM_DROP = ('$autocapture', '$pageview', '$pageleave', '$rageclick')
HOG_CANARY_CAP = 'iosCount <= 2 and androidCount <= 2'
# Direct SDK capture calls are allowed only in these adapters (plus tests and
# scripts), so every event passes the adapter's debug-event cap.
RAW_CAPTURE = ('Posthog().capture', 'posthog.capture(', 'PostHogSDK.shared.capture')
RAW_CAPTURE_PATHS = ('app/lib', 'backend', 'desktop', 'web')
RAW_CAPTURE_ALLOWED = (
    'app/lib/utils/analytics/adapters/posthog_adapter.dart',
    'backend/utils/product_telemetry.py',
    'web/app/src/lib/analytics/posthog.ts',
    'desktop/macos/Desktop/Sources/PostHogManager.swift',
)


def debug_name(name):
    tokens = [t.lower() for t in re.split(r'[^A-Za-z0-9]+', name) if t]
    return any(t in DEBUG_TOKENS for t in tokens) or bool(tokens and tokens[-1] in DEBUG_SUFFIXES)


def parse_hog_list(source, var):
    """Parse `let <var> := ['a', 'b', ...]` from a Hog file."""
    match = re.search(rf"^\s*let\s+{var}\s*:=\s*\[([^\]]*)\]", source, re.MULTILINE)
    return tuple(re.findall(r"'([^']*)'", match.group(1))) if match else None


def parse_hog_canary_events(source):
    """Parse the `name == '...'` event guards on a keep-list canaryBuilds branch."""
    match = re.search(r"^\s*if\s*\(([^)\n]*)\)\s*and\s*not\s+empty\(trim\(inputs\.canaryBuilds\)\)", source, re.MULTILINE)
    if not match:
        match = re.search(r"^\s*if\s*\(\(([^)\n]*)\)\s*and\s*not\s+empty\(trim\(inputs\.canaryBuilds\)\)\)", source, re.MULTILINE)
    if not match:
        return None
    items = re.findall(r"name\s*==\s*'([^']+)'", match.group(1))
    return tuple(items) if items else None


def stages(doc):
    return [f for f in sorted(doc['functions'], key=lambda f: f['execution_order'])
            if f.get('enabled', True) and f['kind'] != 'unmanaged']


def effective(doc, name):
    """(effective pct, omi_sample_pct tag a reader sees, list of (stage id, pct)) for one event."""
    pct, tag, applied = 100.0, None, []
    for f in stages(doc):
        if f['kind'] == 'keep_list':
            if name in HOG_SYSTEM_DROP:
                applied.append((f['id'], 0.0))
                pct = 0.0
                continue
            if name in f['events'] or name in HOG_SYSTEM_KEEP:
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


def estimate(doc, with_planned=False, flags_per_day=None):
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
        stored = est * effective(doc, name)[0] / 100 * days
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
        'warehouse': (tiered(rows, tiers['warehouse_rows']) if 'warehouse_rows' in tiers
                      else rows * budget['warehouse_usd_per_row']),
        'other': sum(budget.get('other_monthly_usd', {}).values()),
    }
    parts['total'] = sum(parts.values())
    parts['events_per_month'] = events
    parts['identified_per_month'] = identified
    parts['warehouse_rows_per_month'] = rows
    parts['flag_requests_per_month'] = flags * days
    return parts


def waiver_signed(waiver):
    """Signed by David with a reason and a valid date; expiry is not checked."""
    if not isinstance(waiver, dict) or waiver.get('by') != WAIVER_SIGNER or not waiver.get('reason'):
        return False
    try:
        dt.date.fromisoformat(waiver['date'])
    except (KeyError, TypeError, ValueError):
        return False
    return True


def waiver_expiry(waiver):
    try:
        return dt.date.fromisoformat(waiver['expires'])
    except (KeyError, TypeError, ValueError):
        return None


def waiver_ok(waiver, today):
    expires = waiver_expiry(waiver) if waiver_signed(waiver) else None
    return expires is not None and expires >= today


def waiver_expired(waiver, today):
    """Signed with a valid expiry that has passed: owned-path PRs fail, others warn."""
    expires = waiver_expiry(waiver) if waiver_signed(waiver) else None
    return expires is not None and expires < today


def above_ceiling_needs_waiver(doc, name, entry):
    purpose = entry.get('purpose')
    return effective(doc, name)[0] > SAMPLE_CEILING and (purpose != 'product' or bool(debug_name(name)))


def expired_waiver_findings(doc, today):
    return [f'{name}: waiver signed by {WAIVER_SIGNER} expired {entry["waiver"]["expires"]}; renew it or sample the event at {SAMPLE_CEILING:g}%'
            for name, entry in sorted(doc['events'].items())
            if entry.get('purpose') in PURPOSES and above_ceiling_needs_waiver(doc, name, entry)
            and waiver_expired(entry.get('waiver'), today)]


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
    averages = set(doc.get('measured', {}).get('private_counts', {}).get('averages', ()))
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
        if averages and est is not None and est not in averages and (pct >= 100 or PRIVATE_COUNT.search(name.replace('_', ' '))):
            errors.append(f'{name}: est_events_per_day would publish a company metric; use the group average {min(averages)}, or {max(averages)} above 2,500 a day (measured.private_counts), and keep the real count out of the note and the PR')
        if entry is None:
            continue
        if pct > 0 and tag is not None and tag != pct:
            errors.append(f'{name}: omi_sample_pct would read {tag:g} but the event is kept at {pct:g}% ({applied}); a later stage must not loosen an earlier one. List it in the keep-list so only its own sampler applies')
        if pct >= 100 and listed and not entry.get('reader'):
            errors.append(f'{name}: kept at 100% with no reader (insight short_id, file path or alert uid)')
        if pct <= SAMPLE_CEILING:
            continue
        purpose = entry.get('purpose')
        if purpose not in PURPOSES:
            errors.append(f'{name}: kept at {pct:g}% needs purpose product | debug | ops')
        elif (purpose != 'product' or debug_name(name)) and not waiver_ok(entry.get('waiver'), today) \
                and not waiver_expired(entry.get('waiver'), today):
            errors.append(f'{name}: {purpose if purpose != "product" else "debug-named"} event kept at {pct:g}% (> {SAMPLE_CEILING:g}%) needs an unexpired waiver signed by {WAIVER_SIGNER}; PostHog is for product analytics only, send debugging signals to the client collector')
    for schema in doc['warehouse']['schemas']:
        if 'sync_frequency' in schema:
            runs = SYNC_FREQUENCY_RUNS.get(schema['sync_frequency'])
            if runs is None:
                errors.append(f"warehouse {schema['name']}: sync_frequency {schema['sync_frequency']!r} is not one of {sorted(SYNC_FREQUENCY_RUNS)}")
            elif schema.get('runs_per_month') != runs:
                errors.append(f"warehouse {schema['name']}: runs_per_month must be {runs:g} for sync_frequency {schema['sync_frequency']} so the estimate prices the cadence")
        if schema.get('should_sync') and schema.get('sync_type') == 'full_refresh' and schema.get('est_rows_per_run', 0) > FULL_REFRESH_ROW_LIMIT:
            errors.append(f"warehouse {schema['name']}: full_refresh re-bills {schema['est_rows_per_run']:,} rows every run; use incremental/append or a smaller view")
    kept = set(keep[0]['events']) | set(HOG_SYSTEM_KEEP)
    for f in doc['functions']:
        if f['kind'] == 'drop':
            for name in sorted(kept & set(f['events'])):
                errors.append(f"{name}: both kept and dropped ({f['id']}); an event is in at most one of keep or drop")
    for name in sorted(set(keep[0]['events']) & set(HOG_SYSTEM_DROP)):
        errors.append(f'{name}: listed in the keep list but dropped by the keep-list Hog source')
    total = estimate(doc)['total']
    for key in ('target_monthly_usd', 'monthly_usd'):
        limit = doc['budget'].get(key)
        if isinstance(limit, (int, float)) and total > limit:
            errors.append(f"budget: estimated ${total:,.2f}/mo exceeds budget.{key} ${limit:,}")
    return errors


def new_keep_errors(prior, doc, today):
    """A name added to the keep list since the merge base needs a measured est, a reader and David's signature."""
    def listed(d):
        return {n for f in (d or {}).get('functions', []) if f.get('kind') == 'keep_list' for n in f.get('events', [])}
    errors = []
    for name in sorted(listed(doc) - listed(prior)):
        entry = doc['events'].get(name) or {}
        if not isinstance(entry.get('est_events_per_day'), int) or not entry.get('reader') or not waiver_signed(entry.get('waiver')):
            errors.append(f'{name}: added to the keep list (100%) needs est_events_per_day, a reader and a waiver signed by {WAIVER_SIGNER}; the default is the 2% sample')
    return errors


def raw_capture_errors(root=ROOT):
    """Direct PostHog SDK capture outside the approved adapters skips the debug-event cap."""
    patterns = [arg for text in RAW_CAPTURE for arg in ('-e', text)]
    found = subprocess.run(['git', 'grep', '-n', '-F', *patterns, '--', *RAW_CAPTURE_PATHS],
                           cwd=root, capture_output=True, text=True)
    errors = []
    for line in found.stdout.splitlines():
        path = line.split(':', 1)[0]
        lowered = path.lower()
        if path in RAW_CAPTURE_ALLOWED or '/test' in lowered or 'tests/' in lowered or '.test.' in lowered \
                or '_test.' in lowered or '/scripts/' in path or path.startswith('scripts/'):
            continue
        errors.append(f'{line.strip()}: call PostHog through the approved adapter ({", ".join(RAW_CAPTURE_ALLOWED)})')
    return errors


def merge_base(base):
    found = subprocess.run(['git', 'merge-base', 'HEAD', base], cwd=ROOT, capture_output=True, text=True)
    return found.stdout.strip() if found.returncode == 0 else base


def changed_paths(ref):
    """Paths this branch changed since ref, or None when git cannot tell."""
    found = subprocess.run(['git', 'diff', '--name-only', ref, 'HEAD'], cwd=ROOT, capture_output=True, text=True)
    return found.stdout.split() if found.returncode == 0 else None


def touches_owned_paths(paths):
    return paths is None or any(p.startswith(OWNED_PATHS) for p in paths)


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
            for var, want in (('systemKeep', HOG_SYSTEM_KEEP), ('systemDrop', HOG_SYSTEM_DROP)):
                if parse_hog_list(text, var) != want:
                    errors.append(f'{fn_id}: {source} `let {var}` must be exactly {list(want)} (scripts/check_posthog_config.py)')
            if "substring(name, 1, 1) == '$'" in text or 'markers' in text:
                errors.append(f'{fn_id}: {source} must not keep events by name prefix or substring')
        has_canary = 'inputs.canaryBuilds' in text
        if has_canary and kind != 'keep_list':
            errors.append(f'{fn_id}: {source} uses inputs.canaryBuilds; only the keep-list denominators may have a canary exemption')
        if has_canary and kind == 'keep_list' and HOG_CANARY_CAP not in text:
            errors.append(f'{fn_id}: {source} must ignore canaryBuilds above 2 ios: and 2 android: entries ({HOG_CANARY_CAP})')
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


def run(path, base, today):
    """Print the estimate and findings; return the findings that fail the check."""
    doc = json.loads(Path(path).read_text())
    ref = merge_base(base) if base else None
    prior = base_doc(ref) if ref else None
    errors = validate(doc, today)
    errors.extend(hog_source_errors(doc, prior))
    if prior:
        errors.extend(protected_coverage_errors(prior, doc))
        errors.extend(new_keep_errors(prior, doc, today))
    errors.extend(raw_capture_errors())
    expired = expired_waiver_findings(doc, today)
    if expired and not touches_owned_paths(changed_paths(ref) if ref else None):
        warnings, expired = expired, []
    else:
        warnings = []
    errors.extend(expired)
    cost = estimate(doc)
    old = estimate(prior)['total'] if prior else 0.0
    coverage_errors = []
    if ref:
        registry = json.loads((ROOT / EVENT_REGISTRY).read_text())
        missing = missing_active_events(registry, doc) - missing_active_events(base_doc(ref, EVENT_REGISTRY), prior)
        coverage_errors = [f'{name}: active typed event needs an events row in {SOURCE}' for name in sorted(missing)]
    print(f"PostHog estimate: ${cost['total']:,.0f}/mo (base ${old:,.0f}/mo, delta ${cost['total'] - old:+,.0f})")
    print(f"  fail line ${doc['budget'].get('target_monthly_usd', doc['budget']['monthly_usd']):,}/mo (budget.target_monthly_usd); "
          f"standing ceiling ${doc['budget']['monthly_usd']:,}/mo")
    print(f"  events {cost['events_per_month'] / 1e6:.2f}M/mo ${cost['events']:,.0f}; identified {cost['identified_per_month'] / 1e6:.2f}M/mo ${cost['identified']:,.0f}; "
          f"flags ${cost['flags']:,.0f}; warehouse {cost['warehouse_rows_per_month'] / 1e6:.2f}M rows ${cost['warehouse']:,.0f}; other ${cost['other']:,.0f}")
    print(f"  flags {flag_requests_per_day(doc):,.0f} requests/day (feature_flags.measured_requests_per_day); "
          f"at flags = 0: ${estimate(doc, flags_per_day=0)['total']:,.0f}/mo")
    for item in doc['budget'].get('planned', []):
        alone = dict(doc, budget=dict(doc['budget'], planned=[item]))
        print(f"  planned {item['id']} alone: ${estimate(alone, with_planned=True)['total']:,.0f}/mo")
    if len(doc['budget'].get('planned', [])) > 1:
        print(f"  all planned changes: ${estimate(doc, with_planned=True)['total']:,.0f}/mo")
    for warning in warnings:
        print(f'warning: {warning} (fails only PRs that change {", ".join(OWNED_PATHS)})')
    for error in errors + coverage_errors:
        print(error)
    return coverage_errors + errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', default='origin/main')
    parser.add_argument('--file', default=str(ROOT / SOURCE))
    parser.add_argument('--today', help='UTC date for event waiver expiry (default: today)')
    args = parser.parse_args(argv)
    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(dt.timezone.utc).date()
    return bool(run(args.file, args.base, today))


if __name__ == '__main__':
    raise SystemExit(main())
