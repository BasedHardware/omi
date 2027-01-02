#!/usr/bin/env python3
"""omi-flags: the only writer of the Omi feature-flag store.

    python scripts/omi_flags.py list
    python scripts/omi_flags.py show KEY
    python scripts/omi_flags.py preview KEY --active --rollout 5 --platforms ios
    python scripts/omi_flags.py set KEY --rollout 25 --reason "ramp to 25%"
    python scripts/omi_flags.py set KEY --rollout 0 --reason "rollback" --dry-run
    python scripts/omi_flags.py set KEY --inactive --reason "kill"
    python scripts/omi_flags.py delete KEY --reason "hand back to PostHog"
    python scripts/omi_flags.py history KEY
    python scripts/omi_flags.py import-posthog [--keys a,b] [--apply]
    python scripts/omi_flags.py experiment-preview KEY --audience wearers --days 7
    python scripts/omi_flags.py experiment-start KEY --arms control=50 test=50 --audience wearers --reason "start"

Target: ``--project``/``--database`` or ``OMI_FLAGS_FIRESTORE_PROJECT``/``OMI_FLAGS_FIRESTORE_DATABASE``.
Writes need the flag project's writer identity (``prod-operator`` tier for prod).
Only ``kind: posthog`` registry keys can be written; registry ``surfaces`` are
copied onto the rule. ``experiment`` rows stay on PostHog unless their PostHog
role is ``readout`` (assigned here, PostHog holds the results). ``--mirror-posthog``
also patches the matching PostHog row (single unconditioned group only) so
released clients that still read PostHog agree. Runbook:
``backend/docs/runbooks/omi-flags.md``.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import socket
import sys
import time
import urllib.request
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from typing import Any

import yaml
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'scripts'))

from config.policy.kill_switches import (  # noqa: E402
    CLOUD_ADMISSION_ROLLOUT_KEY,
    parse_cloud_admission_full_rollout_percentage,
    validate_cloud_admission_payload,
)
from config.refused_flag_rules import REFUSED_FLAG_RULES, RefusedFlagRuleError, refuse_rule  # noqa: E402
from database import omi_flags as store  # noqa: E402
from scripts import flag_experiment_preview  # noqa: E402
from scripts.rollout import live_preflight  # noqa: E402
from utils import flag_experiments  # noqa: E402
from utils.omi_flags import FlagRule, evaluate  # noqa: E402
from utils.other import retention_push_config as sequence_config  # noqa: E402
from posthog_flag_sync import list_feature_flags  # noqa: E402

REGISTRY_PATH = ROOT / 'config' / 'feature-flags.yaml'
POSTHOG_HOST = 'https://us.posthog.com'
POSTHOG_PROJECT = '302298'
RULE_FIELDS = ('active', 'rollout_percentage', 'variant', 'payload', 'allow_uids', 'deny_uids', 'surfaces', 'platforms')
PREVIEW_UID_COUNT = 10_000


class FlagCliError(RuntimeError):
    pass


def load_registry(path: Path = REGISTRY_PATH) -> dict[str, dict[str, Any]]:
    source = path.read_text()
    # Both implementations use safe constructors; LibYAML avoids repeatedly
    # spending a full CPU second parsing the growing repository registry.
    data = (
        yaml.load(source, Loader=yaml.CSafeLoader)
        if getattr(yaml, '__with_libyaml__', False)
        else yaml.safe_load(source)
    )
    rows = {row['key']: row for row in data.get('flags', []) if row.get('kind') == 'posthog'}
    # A retired row that still names `surfaces` has a rule released apps read: keep it writable for a rollback.
    for row in data.get('retired') or []:
        if row.get('kind') == 'posthog' and row.get('surfaces'):
            rows[row['key']] = {**row, 'lifecycle': 'retired'}
    return rows


def registry_entry(registry: dict[str, dict[str, Any]], key: str) -> dict[str, Any]:
    # A `readout` experiment is assigned here; its PostHog row only holds the Experiment results view.
    if ((registry.get(key) or {}).get('posthog') or {}).get('role') == 'readout':
        return registry[key]
    entry = registry.get(key)
    if entry is None:
        raise FlagCliError(f'{key}: not a kind: posthog flag in config/feature-flags.yaml')
    # An experiment with a PostHog row stays there until it concludes; one registered without a row
    # (`posthog.row: absent`) only ever lived in this store, which is the only store new clients read.
    if entry.get('lifecycle') == 'experiment' and (entry.get('posthog') or {}).get('row') != 'absent':
        raise FlagCliError(f'{key}: experiments stay on PostHog until they conclude')
    return entry


def merge_rule(current: dict[str, Any] | None, entry: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    previous = {'platforms': (), **(current or {})}
    rule = {field: previous.get(field) for field in RULE_FIELDS}
    rule.update({k: v for k, v in changes.items() if v is not None})
    rule['active'] = rule.get('active') is True
    pct = float(rule.get('rollout_percentage') or 0)
    if not 0 <= pct <= 100:
        raise FlagCliError('--rollout must be within 0..100')
    rule['rollout_percentage'] = pct
    payload = rule.get('payload')
    if payload is not None:
        json.loads(payload)  # must be valid JSON text
    if previous.get('uid_payloads'):
        rule['uid_payloads'] = dict(previous['uid_payloads'])
    rule['allow_uids'] = sorted(set(rule.get('allow_uids') or ()))
    rule['deny_uids'] = sorted(set(rule.get('deny_uids') or ()))
    rule['surfaces'] = list(entry['surfaces'])
    rule['platforms'] = list(store.parse_platforms(rule['platforms']))
    if rule['platforms'] and rule['surfaces'] != ['mobile']:
        raise FlagCliError('platform targeting requires a mobile-only flag')
    return rule


def rule_from_posthog_row(row: dict[str, Any], entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """A rule equivalent to a simple PostHog row, or (None, why it needs a human)."""
    if entry.get('lifecycle') == 'experiment':
        return None, 'experiment stays on PostHog'
    if row.get('active') is not True:
        return None, 'inactive row reads as unknown, not false; leave it on PostHog'
    filters = row.get('filters') or {}
    groups = filters.get('groups') or []
    if len(groups) != 1 or (groups[0] or {}).get('properties'):
        return None, 'targeting conditions need a manual rule'
    if (filters.get('multivariate') or {}).get('variants'):
        return None, 'multivariate row needs a manual rule'
    if groups[0].get('variant'):
        return None, 'group variant override needs a manual rule'
    pct = groups[0].get('rollout_percentage')
    payload = (filters.get('payloads') or {}).get('true')
    if payload is not None and not isinstance(payload, str):
        payload = json.dumps(payload)
    rule = {
        'active': True,
        'rollout_percentage': 100.0 if pct is None else float(pct),
        'variant': None,
        'payload': payload,
        'allow_uids': [],
        'deny_uids': [],
        'surfaces': list(entry['surfaces']),
    }
    return rule, 'ok'


def posthog_mirror_body(row: dict[str, Any], rule: dict[str, Any] | None) -> dict[str, Any]:
    """PATCH body that makes a simple PostHog row serve ``rule``; refuses anything it cannot express."""
    filters = dict(row.get('filters') or {})
    groups = filters.get('groups') or []
    if len(groups) != 1 or (groups[0] or {}).get('properties') or (filters.get('multivariate') or {}).get('variants'):
        raise FlagCliError(f"{row.get('key')}: PostHog row is not a single unconditioned group; mirror by hand")
    if rule is None:
        raise FlagCliError('delete hands the key back to PostHog; there is nothing to mirror')
    if rule.get('platforms'):
        raise FlagCliError('platform targeting cannot be mirrored to PostHog')
    if rule['allow_uids'] or rule['deny_uids'] or rule['variant']:
        raise FlagCliError('allow/deny lists and variants cannot be mirrored to PostHog')
    filters['groups'] = [{**groups[0], 'properties': [], 'rollout_percentage': rule['rollout_percentage']}]
    payloads = {k: v for k, v in (filters.get('payloads') or {}).items() if k != 'true'}
    if rule.get('payload') is not None:
        payloads['true'] = rule['payload']
    filters['payloads'] = payloads
    # A kill row stays an active 0% group: an inactive PostHog row reads unknown on released clients.
    if not rule['active']:
        filters['groups'][0]['rollout_percentage'] = 0
    return {'active': True, 'filters': filters}


def _posthog_request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    token = os.getenv('POSTHOG_PERSONAL_API_KEY', '').strip()
    if not token:
        raise FlagCliError('POSTHOG_PERSONAL_API_KEY is required for PostHog reads/mirrors')
    request = urllib.request.Request(
        f'{POSTHOG_HOST}/api/projects/{POSTHOG_PROJECT}/{path}',
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read())


def posthog_rows() -> dict[str, dict[str, Any]]:
    token = os.getenv('POSTHOG_PERSONAL_API_KEY', '').strip()
    if not token:
        raise FlagCliError('POSTHOG_PERSONAL_API_KEY is required for PostHog reads/mirrors')
    return {row['key']: row for row in list_feature_flags(POSTHOG_HOST, POSTHOG_PROJECT, token)}


def _client(args: argparse.Namespace) -> Any:
    if args.project:
        os.environ['OMI_FLAGS_FIRESTORE_PROJECT'] = args.project
    if args.database:
        os.environ['OMI_FLAGS_FIRESTORE_DATABASE'] = args.database
    client = store.flags_client()
    if client is None:
        raise FlagCliError('set --project or OMI_FLAGS_FIRESTORE_PROJECT')
    return client


def _actor() -> str:
    return os.getenv('OMI_FLAGS_ACTOR') or f'{getpass.getuser()}@{socket.gethostname()}'


def _write(client: Any, key: str, rule: dict[str, Any] | None, reason: str, *, expected: dict[str, Any] | None) -> None:
    try:
        version = store.write_rule(client, key, rule, actor=_actor(), reason=reason, expected=expected)
    except store.StaleRuleError:
        raise FlagCliError(f'{key}: rule changed since it was read; nothing written, rerun to re-check it') from None
    published = store.publish_redis_version(version)
    print(f'{key}: version {version}' + ('' if published else ' (Redis not updated; pods pick it up within 60 s)'))


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, default=str))


def _print_set_receipt(
    client: Any,
    key: str,
    rule: dict[str, Any],
    reason: str,
    current: dict[str, Any] | None,
    mirror: tuple[int, dict[str, Any]] | None,
    payload_reading: dict[str, Any] | None = None,
) -> None:
    target = store.store_target()
    if target is None:
        raise FlagCliError('set --project or OMI_FLAGS_FIRESTORE_PROJECT')
    project, database = target
    try:
        plan = store.plan_rule_write(client, key, rule, actor=_actor(), reason=reason, expected=current)
    except store.StaleRuleError:
        raise FlagCliError(f'{key}: flag state changed while planning; rerun to re-check it') from None
    prefix = f'projects/{project}/databases/{database}/documents'
    writes = [
        {'operation': 'set', 'document_path': f'{prefix}/{ref.path}', 'fields': fields} for ref, fields in plan.writes
    ]
    encoded = json.dumps(writes, sort_keys=True, separators=(',', ':'), default=str, allow_nan=False).encode('utf-8')
    receipt = {
        'dry_run': True,
        'project': project,
        'database': database,
        'document_path': writes[0]['document_path'],
        'before': plan.before,
        'after': writes[0]['fields'],
        'previous_version': plan.previous_version,
        'version': plan.version,
        'writes': writes,
        'writes_sha256': hashlib.sha256(encoded).hexdigest(),
    }
    if mirror is not None:
        receipt['posthog_patch'] = {'path': f'feature_flags/{mirror[0]}/', 'body': mirror[1]}
    if payload_reading is not None:
        # A wear sequence or retention push: how its pass would read this payload, and who
        # stands where (counts only).
        from utils.other import wear_sequence_preview

        receipt['payload_reading'] = payload_reading
        switch = sequence_config.switch(key, bool(rule.get('active')), rule.get('variant'))
        if switch is not None:
            receipt['push_switch'] = switch
        receipt['next_pass'] = wear_sequence_preview.next_pass(
            key, (current or {}).get('payload'), rule.get('payload'), client, int(time.time())
        )
    _print(receipt)


def _targeting_changes(args: argparse.Namespace) -> dict[str, Any]:
    return {
        'active': True if args.active else (False if args.inactive else None),
        'rollout_percentage': args.rollout,
        'platforms': args.platforms,
    }


def cmd_preview(args: argparse.Namespace) -> None:
    entry = registry_entry(load_registry(), args.key)
    _, docs = store.read_all(_client(args))
    proposed = merge_rule(docs.get(args.key), entry, _targeting_changes(args))
    rule = FlagRule.from_doc(args.key, proposed)
    exposure = {}
    for platform in (*store.FLAG_PLATFORMS, None):
        enabled = sum(evaluate(rule, f'preview-{n}', platform).enabled for n in range(PREVIEW_UID_COUNT))
        exposure[platform or 'missing_header'] = {
            'enabled': enabled,
            'percentage': 100 * enabled / PREVIEW_UID_COUNT,
        }
    # Show rule settings without emitting stored account identifiers.
    public_rule = {
        key: value for key, value in proposed.items() if key not in ('allow_uids', 'deny_uids', 'uid_payloads')
    }
    _print(
        {
            'rule': {
                'key': rule.key,
                **public_rule,
                'allow_count': len(rule.allow_uids),
                'deny_count': len(rule.deny_uids),
                'uid_payload_count': len(rule.uid_payloads),
            },
            'synthetic_uid_count': PREVIEW_UID_COUNT,
            'exposure': exposure,
        }
    )


def _uid_payloads(entry: dict[str, Any], stored: dict[str, str], args: argparse.Namespace) -> dict[str, str]:
    given = dict(args.uid_payload or ())
    if given and entry['surfaces'] != ['mobile']:
        # A server reader takes one payload for everyone; only a phone is answered per account.
        raise FlagCliError('--uid-payload requires a mobile-only flag')
    for text in given.values():
        json.loads(text)  # must be valid JSON text
    dropped = set(args.no_uid_payload or ())
    return {uid: text for uid, text in {**stored, **given}.items() if uid not in dropped}


def cmd_set(args: argparse.Namespace) -> None:
    refuse_rule(args.key)
    entry = registry_entry(load_registry(), args.key)
    client = _client(args)
    _, docs = store.read_all(client)
    current = docs.get(args.key)
    changes = {**_targeting_changes(args), 'payload': args.payload}
    if args.boolean:
        changes['variant'] = ''
    elif args.variant is not None:
        changes['variant'] = args.variant
    if args.key == CLOUD_ADMISSION_ROLLOUT_KEY and not args.no_payload:
        payload = args.payload if args.payload is not None else (current or {}).get('payload')
        if payload is not None:
            try:
                validate_cloud_admission_payload(payload)
            except ValueError as problem:
                raise FlagCliError(f'{args.key}: {problem}') from None
    rule = merge_rule(current, entry, changes)
    rule['variant'] = rule.get('variant') or None
    if args.no_payload:
        rule['payload'] = None
    rule['allow_uids'] = sorted((set(rule['allow_uids']) | set(args.allow or ())) - set(args.unallow or ()))
    rule['deny_uids'] = sorted((set(rule['deny_uids']) | set(args.deny or ())) - set(args.undeny or ()))
    uid_payloads = _uid_payloads(entry, rule.pop('uid_payloads', {}), args)
    if uid_payloads:
        rule['uid_payloads'] = uid_payloads
    if args.key in sequence_config.SWITCH_KEYS and current is None and not (args.active or args.inactive):
        # A new rule is inactive unless told otherwise, and inactive turns this push off.
        raise FlagCliError(f'{args.key}: this rule is its push\'s switch; say --active or --inactive')
    try:
        # A wear sequence or retention push reads its payload whole or runs on its built-in
        # values: one it would refuse is not written (backend/docs/runbooks/wear-sequences.md).
        payload_reading = sequence_config.reading(args.key, rule.get('payload'))
    except sequence_config.PayloadError as problem:
        raise FlagCliError(f'{args.key}: its sequence would refuse this payload; nothing written ({problem})') from None
    if args.mirror_posthog and rule['platforms']:
        raise FlagCliError('platform targeting cannot be mirrored to PostHog')
    if args.mirror_posthog and (entry.get('posthog') or {}).get('role') == 'readout':
        raise FlagCliError(f'{args.key}: its PostHog row is a results view that stays at 0%; nothing to mirror')
    _apply_set(
        args, client, current, rule, args.reason, mirror_posthog=args.mirror_posthog, payload_reading=payload_reading
    )


def _sequence_reading(key: str, rule: dict[str, Any]) -> dict[str, Any] | None:
    """The check ``set`` runs, for ``experiment-start``: a payload the key's sequence would refuse is not written."""
    try:
        return sequence_config.reading(key, rule.get('payload'))
    except sequence_config.PayloadError as problem:
        raise FlagCliError(f'{key}: its sequence would refuse this payload; nothing written ({problem})') from None


def _apply_set(
    args: argparse.Namespace,
    client: Any,
    current: dict[str, Any] | None,
    rule: dict[str, Any],
    reason: str,
    *,
    mirror_posthog: bool = False,
    payload_reading: dict[str, Any] | None = None,
) -> None:
    """The write boundary of ``set`` and ``experiment-start``: live preflight on a raise, then the receipt or the write."""
    raise_to = rule['rollout_percentage']
    if args.key == CLOUD_ADMISSION_ROLLOUT_KEY:
        # Classify both ramps together, including mixed writes, without storing extra fields.
        before = current or {}
        old = parse_cloud_admission_full_rollout_percentage(before.get('payload'))
        new = parse_cloud_admission_full_rollout_percentage(rule.get('payload'))
        widening = live_preflight.widens_exposure(
            {**before, 'percents': {'full': old}}, {**rule, 'percents': {'full': new}}
        )
        if new > old:
            raise_to = new if raise_to == before.get('rollout_percentage', 0) else max(new, raise_to)
    else:
        widening = live_preflight.widens_exposure(current, rule)
    reason = live_preflight.override_reason(reason, args.accept_not_live)
    if widening:
        with redirect_stdout(sys.stderr) if args.dry_run else nullcontext():
            live_preflight.require(args.key, raise_to, args.accept_not_live)
    if not args.dry_run:
        _print({'before': current, 'after': rule})
    mirror = None
    if mirror_posthog:
        row = posthog_rows().get(args.key)
        if row is None:
            raise FlagCliError(f'{args.key}: no PostHog row to mirror')
        mirror = (row['id'], posthog_mirror_body(row, rule))
        if not args.dry_run:
            _print({'posthog_patch': mirror[1]})
    if args.dry_run:
        _print_set_receipt(client, args.key, rule, reason, current, mirror, payload_reading)
        return
    if not args.yes and input('write? [y/N] ').strip().lower() != 'y':
        print('aborted')
        return
    _write(client, args.key, rule, reason, expected=current)
    if mirror is not None:
        _posthog_request('PATCH', f'feature_flags/{mirror[0]}/', mirror[1])
        print(f'{args.key}: PostHog row mirrored')


# ------------------------------------------------------------------ experiments (utils/flag_experiments.py)

AUDIENCES = ('all', 'owners', 'wearers', 'new-owners')
DEFAULT_AUDIENCE_DAYS = 7


def _pairs(values: list[str] | None, option: str) -> dict[str, str]:
    pairs = {}
    for value in values or ():
        name, separator, rest = value.partition('=')
        if not separator or not name or not rest:
            raise FlagCliError(f'{option} takes NAME=VALUE, got {value!r}')
        pairs[name] = rest
    return pairs


def _number(text: str, option: str) -> float:
    try:
        return float(text)
    except ValueError:
        raise FlagCliError(f'{option}: {text!r} is not a number') from None


def experiment_config(stored_payload: str | None, args: argparse.Namespace, now: datetime) -> dict[str, Any]:
    """The rule's ``experiment`` object with this command's options applied; options not given keep the stored value."""
    payload = json.loads(stored_payload) if stored_payload else {}
    stored = payload.get(flag_experiments.CONFIG_FIELD) if isinstance(payload, dict) else None
    config: dict[str, Any] = dict(stored) if isinstance(stored, dict) else {}
    if args.arms:
        config['arms'] = {arm: _number(weight, '--arms') for arm, weight in _pairs(args.arms, '--arms').items()}
        if len(config['arms']) != len(args.arms):
            raise FlagCliError('--arms names an arm twice')
    if args.arm_payload:
        try:
            given = {arm: json.loads(text) for arm, text in _pairs(args.arm_payload, '--arm-payload').items()}
        except ValueError:
            raise FlagCliError('--arm-payload takes ARM=JSON') from None
        config['payloads'] = {**(config.get('payloads') or {}), **given}
    audience: dict[str, Any] = dict(config.get('audience') or {})
    if args.days is not None and (args.audience not in ('wearers', 'new-owners') or args.days < 1):
        raise FlagCliError('--days is a number of days, 1 or more, with --audience wearers or new-owners')
    if args.audience is not None:
        for condition in ('owner', 'wore_within_days', 'first_connection_within_days'):
            audience.pop(condition, None)
        days = args.days if args.days is not None else DEFAULT_AUDIENCE_DAYS
        if args.audience == 'owners':
            audience['owner'] = True
        elif args.audience == 'wearers':
            audience['wore_within_days'] = days
        elif args.audience == 'new-owners':
            audience['first_connection_within_days'] = days
    if args.plans is not None:
        audience['plans'] = args.plans
    if args.min_build is not None:
        audience['min_build'] = {
            platform: int(_number(build, '--min-build'))
            for platform, build in _pairs(args.min_build, '--min-build').items()
        }
    if args.outside_paywall_test is not None:
        audience['outside_paywall_tests'] = _pairs(args.outside_paywall_test, '--outside-paywall-test')
    config['audience'] = {name: value for name, value in audience.items() if value not in (None, [], {}, False)}
    if args.start is not None:
        config['start'] = now.replace(microsecond=0).isoformat() if args.start == 'now' else args.start
    if args.override:
        config['overrides'] = {**(config.get('overrides') or {}), **_pairs(args.override, '--override')}
    try:
        parsed = flag_experiments.config_from(config)
    except flag_experiments.InvalidExperimentConfig as error:
        raise FlagCliError(f'experiment: {error}') from None
    if args.command == 'experiment-start':
        weights = [weight for _, weight in parsed.arms]
        total = sum(weights)
        if min(weights) < total / 4:
            # Mean pairwise variance relative to equal allocation, assuming equal arm variances.
            multiplier = sum(total / weight for weight in weights) / len(weights) ** 2
            print(
                f'Warning: smallest arm below 25%. Mean pairwise variance is {multiplier:.2f}x '
                'that of an equal split at equal arm variances. A/B tests default to 50/50.',
                file=sys.stderr,
            )
    for test, until in parsed.audience.outside_paywall_tests.items():
        if until <= now:
            print(f'Warning: --outside-paywall-test for {test} has expired and excludes nobody.', file=sys.stderr)
    return config


def _experiment_rule(
    current: dict[str, Any] | None, surfaces: list[str], args: argparse.Namespace, now: datetime
) -> dict[str, Any]:
    config = experiment_config((current or {}).get('payload'), args, now)
    stored_payload = json.loads(current['payload']) if current and current.get('payload') else {}
    payload = {**(stored_payload if isinstance(stored_payload, dict) else {}), flag_experiments.CONFIG_FIELD: config}
    rollout = args.rollout if args.rollout is not None else (current or {}).get('rollout_percentage', 100.0)
    changes = {
        'active': not args.inactive,
        'rollout_percentage': rollout,
        'platforms': args.platforms,
        'payload': json.dumps(payload, sort_keys=True),
    }
    rule = merge_rule(current, {'surfaces': surfaces}, changes)
    rule['variant'] = None
    return rule


def _data_store(args: argparse.Namespace) -> None:
    """Point the account reads of the enrolment preview at the customer database."""
    if args.data_project:
        os.environ['GOOGLE_CLOUD_PROJECT'] = args.data_project
    if args.data_database:
        os.environ['FIRESTORE_DATABASE_ID'] = args.data_database


def _enrolment(key: str, rule: dict[str, Any], args: argparse.Namespace, now: datetime) -> dict[str, Any]:
    _data_store(args)
    parsed = FlagRule.from_doc(key, rule)
    config = flag_experiments.parse_payload(parsed.payload)
    assert config is not None
    return flag_experiment_preview.estimate(parsed, config, now=now, sample=args.sample)


def _public_rule(rule: dict[str, Any]) -> dict[str, Any]:
    shown = {
        name: value
        for name, value in rule.items()
        if name not in ('allow_uids', 'deny_uids', 'payload', 'uid_payloads')
    }
    experiment = dict(json.loads(rule['payload'])[flag_experiments.CONFIG_FIELD])
    experiment['overrides'] = len(experiment.get('overrides') or {})
    return {
        **shown,
        'experiment': experiment,
        'allow_count': len(rule['allow_uids']),
        'deny_count': len(rule['deny_uids']),
    }


def cmd_experiment_preview(args: argparse.Namespace) -> None:
    now = datetime.now(timezone.utc)
    current = store.read_all(_client(args))[1].get(args.key)
    rule = _experiment_rule(current, list((current or {}).get('surfaces') or ['backend']), args, now)
    # Account ids never leave the store: the preview shows counts.
    _print({'rule': _public_rule(rule), 'enrolment': _enrolment(args.key, rule, args, now)})


def _enrols_differently(current: dict[str, Any] | None, rule: dict[str, Any]) -> bool:
    """Whether this write can change who is enrolled: a first start, or another audience, rollout or platform."""
    if not current or current.get('active') is not True:
        return True

    def enrolment(doc: dict[str, Any]) -> tuple[Any, ...]:
        try:
            config = flag_experiments.parse_payload(doc.get('payload'))
        except flag_experiments.InvalidExperimentConfig:
            config = None
        return (config and config.audience, doc.get('rollout_percentage'), tuple(doc.get('platforms') or ()))

    return enrolment(current) != enrolment(rule)


def cmd_experiment_start(args: argparse.Namespace) -> None:
    refuse_rule(args.key)
    entry = registry_entry(load_registry(), args.key)
    now = datetime.now(timezone.utc)
    client = _client(args)
    current = store.read_all(client)[1].get(args.key)
    rule = _experiment_rule(current, list(entry['surfaces']), args, now)
    reason = args.reason
    if args.accept_low_enrolment is not None:
        if len(args.accept_low_enrolment.strip()) < 15:
            raise FlagCliError('--accept-low-enrolment needs the reason, at least 15 characters')
        reason += ' accept_low_enrolment:' + args.accept_low_enrolment.strip()
    elif rule['active'] and rule['rollout_percentage'] > 0 and _enrols_differently(current, rule):
        with redirect_stdout(sys.stderr) if args.dry_run else nullcontext():
            found = _enrolment(args.key, rule, args, now)
            _print({'enrolment': found})
        per_day = found['expected']['per_day']
        if per_day < flag_experiment_preview.MIN_PER_DAY:
            raise FlagCliError(
                f'{args.key}: about {per_day} people a day would be enrolled, under '
                f'{flag_experiment_preview.MIN_PER_DAY}; widen the audience, or pass '
                '--accept-low-enrolment "<why this size is enough>"'
            )
    _apply_set(args, client, current, rule, reason, payload_reading=_sequence_reading(args.key, rule))


def cmd_delete(args: argparse.Namespace) -> None:
    client = _client(args)
    _, docs = store.read_all(client)
    if args.key not in docs:
        raise FlagCliError(f'{args.key}: no rule in the Omi store')
    # No rule is the only safe state of a refused key, so removing one needs no live evidence.
    if args.key not in REFUSED_FLAG_RULES and live_preflight.widens_exposure(docs[args.key], None):
        live_preflight.require(args.key, 100)
    _print({'before': docs[args.key], 'after': None})
    if not args.yes and input('delete (key returns to PostHog)? [y/N] ').strip().lower() != 'y':
        print('aborted')
        return
    _write(client, args.key, None, args.reason, expected=docs[args.key])


def cmd_import(args: argparse.Namespace) -> None:
    registry = load_registry()
    rows = posthog_rows()
    registry = {key: row for key, row in registry.items() if row.get('lifecycle') != 'retired'}
    requested = args.keys.split(',') if args.keys else sorted(set(rows) & set(registry))
    keys = []
    for key in requested:
        try:
            refuse_rule(key)
            keys.append(key)
        except RefusedFlagRuleError as refusal:
            print(f'left out {refusal}', file=sys.stderr)
    if requested and not keys:
        raise FlagCliError('every requested key is refused; nothing imported')
    client = _client(args)
    _, docs = store.read_all(client)
    planned = []
    for key in keys:
        if key not in registry or key not in rows:
            print(f'skip {key}: needs a registry kind: posthog row and a PostHog row')
            continue
        if key in docs:
            print(f'skip {key}: already in the Omi store')
            continue
        rule, why = rule_from_posthog_row(rows[key], registry[key])
        if rule is None:
            print(f'skip {key}: {why}')
            continue
        planned.append((key, rule))
        print(f"import {key}: active={rule['active']} rollout={rule['rollout_percentage']}")
    if not args.apply:
        print(f'dry run: {len(planned)} rule(s); pass --apply to write')
        return
    reason = live_preflight.override_reason(args.reason or 'import from PostHog', args.accept_not_live)
    # Classify every planned rule before any imported raise reads live evidence.
    raises = [(key, rule) for key, rule in planned if live_preflight.widens_exposure(None, rule)]
    for key, rule in raises:
        live_preflight.require(key, rule['rollout_percentage'], args.accept_not_live)
    for key, rule in planned:
        _write(client, key, rule, reason, expected=None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project')
    parser.add_argument('--database')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    for name in ('show', 'history'):
        sub.add_parser(name).add_argument('key')
    p_set = sub.add_parser('set')
    p_preview = sub.add_parser('preview', help='show proposed targeting over synthetic UIDs without writing')
    for command in (p_set, p_preview):
        command.add_argument('key')
        state = command.add_mutually_exclusive_group()
        state.add_argument('--active', action='store_true')
        state.add_argument('--inactive', action='store_true')
        command.add_argument('--rollout', type=float)
        platforms = command.add_mutually_exclusive_group()
        platforms.add_argument('--platforms', nargs='+', choices=store.FLAG_PLATFORMS)
        platforms.add_argument('--all-platforms', dest='platforms', action='store_const', const=[])
    variant = p_set.add_mutually_exclusive_group()
    variant.add_argument('--variant')
    variant.add_argument('--boolean', action='store_true')
    payload = p_set.add_mutually_exclusive_group()
    payload.add_argument('--payload', help='JSON text served with the flag when it is on')
    payload.add_argument('--no-payload', action='store_true')
    p_set.add_argument(
        '--uid-payload', nargs=2, action='append', metavar=('UID', 'JSON'), help='payload for one admitted account'
    )
    p_set.add_argument('--no-uid-payload', nargs='+', metavar='UID')
    for name in ('allow', 'unallow', 'deny', 'undeny'):
        p_set.add_argument(f'--{name}', nargs='+', metavar='UID')
    p_set.add_argument('--mirror-posthog', action='store_true')
    p_set.add_argument('--accept-not-live')
    p_set.add_argument('--reason', required=True)
    p_set.add_argument('--yes', action='store_true')
    p_set.add_argument('--dry-run', action='store_true', help='print a JSON write receipt without writing or prompting')
    p_start = sub.add_parser('experiment-start', help='start or change a server-assigned experiment')
    p_look = sub.add_parser('experiment-preview', help='expected enrolment a day for an audience; writes nothing')
    for command in (p_start, p_look):
        command.add_argument('key')
        command.add_argument('--arms', nargs='+', metavar='ARM=WEIGHT', help='default control=50 test=50')
        command.add_argument('--arm-payload', action='append', metavar='ARM=JSON', help='served with that arm')
        command.add_argument('--audience', choices=AUDIENCES, help='default all: every account that asks')
        command.add_argument('--days', type=int, help='wearers: recorded within N days; new-owners: first N days')
        command.add_argument('--plans', nargs='*', choices=flag_experiments.PLANS)
        command.add_argument('--min-build', nargs='*', metavar='PLATFORM=BUILD')
        command.add_argument(
            '--outside-paywall-test',
            nargs='*',
            metavar='TEST=UNTIL',
            help='leave out accounts of that onboarding paywall test, and accounts still in onboarding, until a time',
        )
        command.add_argument('--start', metavar='now|ISO-8601', help='nobody is enrolled before it')
        command.add_argument('--override', nargs='+', metavar='UID=ARM', help='QA: shown that arm, never counted')
        command.add_argument('--rollout', type=float, help='share of the audience enrolled; default 100')
        platforms = command.add_mutually_exclusive_group()
        platforms.add_argument('--platforms', nargs='+', choices=store.FLAG_PLATFORMS)
        platforms.add_argument('--all-platforms', dest='platforms', action='store_const', const=[])
        command.add_argument('--data-project', help='customer Firestore project the enrolment is counted in')
        command.add_argument('--data-database')
        command.add_argument('--sample', type=int, default=flag_experiment_preview.DEFAULT_SAMPLE)
    p_look.set_defaults(inactive=False)
    p_start.add_argument('--inactive', action='store_true', help='write the experiment switched off')
    p_start.add_argument('--accept-low-enrolment', metavar='WHY')
    p_start.add_argument('--accept-not-live')
    p_start.add_argument('--reason', required=True)
    p_start.add_argument('--yes', action='store_true')
    p_start.add_argument('--dry-run', action='store_true', help='print a JSON write receipt without writing')
    p_del = sub.add_parser('delete')
    p_del.add_argument('key')
    p_del.add_argument('--reason', required=True)
    p_del.add_argument('--yes', action='store_true')
    p_imp = sub.add_parser('import-posthog')
    p_imp.add_argument('--keys')
    p_imp.add_argument('--apply', action='store_true')
    p_imp.add_argument('--reason')
    p_imp.add_argument('--accept-not-live')
    args = parser.parse_args(argv)
    try:
        if args.command == 'list':
            _print(store.read_all(_client(args)))
        elif args.command == 'show':
            _print(store.read_all(_client(args))[1].get(args.key))
        elif args.command == 'history':
            _print(store.read_audit(_client(args), args.key))
        elif args.command == 'preview':
            cmd_preview(args)
        elif args.command == 'set':
            cmd_set(args)
        elif args.command == 'experiment-preview':
            cmd_experiment_preview(args)
        elif args.command == 'experiment-start':
            cmd_experiment_start(args)
        elif args.command == 'delete':
            cmd_delete(args)
        else:
            cmd_import(args)
    except (FlagCliError, ValueError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
