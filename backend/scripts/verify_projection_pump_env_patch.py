#!/usr/bin/env python3
"""Prepare and verify the env-preserving backend-projection-pump activation patch (SCA-6964).

The activation starts from the *serving* dark pump revision, keeps every one of
its decoded env entries (literal values and secret references by name and
version), and writes only the named two-key payload plus the source stamp:

- ``BATCH_PIPELINE_PROJECTION_PUMP_ENABLED`` (activation) or its rollback value,
- ``AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT`` at the admitted #27192 value,
- ``OMI_BACKEND_RELEASE_SHA``, which stays under the existing pinned-SHA
  provenance contract and is reported separately from the payload.

``prepare`` reads the live serving revision and the admitted rendered manifest,
refuses when the deploy's merge base is not that revision, and writes the
prepared Cloud Run env state plus a receipt. ``verify`` reads the deployed
candidate revision and compares it to the prepared state key by key. It never
calls a cloud API and never reads a secret payload.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

try:  # imported as scripts.verify_projection_pump_env_patch by tests
    from scripts import verify_projection_pump_guard as pump_guard
    from scripts.verify_projection_pump_shape import SERVICE, _application
except ModuleNotFoundError:  # direct execution: the script directory is on sys.path
    import verify_projection_pump_guard as pump_guard
    from verify_projection_pump_shape import SERVICE, _application

PUMP_FLAG = 'BATCH_PIPELINE_PROJECTION_PUMP_ENABLED'
CACHE_PERCENT = 'AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT'
SOURCE_STAMP = 'OMI_BACKEND_RELEASE_SHA'
PAYLOAD_KEYS = (PUMP_FLAG, CACHE_PERCENT)
EXPECTED_CACHE_PERCENT = '100'
# Preserved on every deploy; the shape readback owns the same three invariants.
FIXED_ENV = {
    'BATCH_PIPELINE_SERVING_ENABLED': 'false',
    'FIRESTORE_READ_LEDGER_SERVICE': SERVICE,
    'OMI_PROCESS_ROLE': 'projection_pump',
}
IMAGE_REPOSITORY = 'gcr.io/based-hardware/backend'
GUARD_ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,62}')
SHA_RE = re.compile(r'[0-9a-f]{40}')
IMAGE_RE = re.compile(rf'{re.escape(IMAGE_REPOSITORY)}@sha256:[0-9a-f]{{64}}')
DIGEST_RE = re.compile(r'[0-9a-f]{64}')


class PatchError(ValueError):
    """A contract violation that must stop the deploy before or after mutation."""


@dataclass(frozen=True)
class DecodedEnv:
    """One env entry decoded without reading a secret payload."""

    kind: str  # 'value' | 'secret'
    value: str = ''
    secret: str = ''
    version: str = ''

    def as_json(self) -> list[str]:
        return [self.kind, self.value, self.secret, self.version]


@dataclass(frozen=True)
class GuardBinding:
    guard_id: str
    pattern: str
    source: str
    image: str


def canonical_revision_pattern(source: str) -> str:
    """The final sidecar revision the deploy creates for this source."""
    return rf'^backend-projection-pump-{source[:7]}-[0-9]+-[0-9]+$'


def parse_guard_binding(raw: str, *, source: str, image: str) -> GuardBinding:
    fields = raw.split()
    if len(fields) != 4:
        raise PatchError(
            'pump_guard_binding must be "<guard-id> <revision-pattern> <source-sha> <image@sha256:digest>"'
        )
    guard_id, pattern, binding_source, binding_image = fields
    if not GUARD_ID_RE.fullmatch(guard_id):
        raise PatchError('pump_guard_binding has an invalid guard id')
    expected_pattern = canonical_revision_pattern(source)
    if pattern != expected_pattern:
        raise PatchError(
            f'guard revision pattern must be the generated candidate {expected_pattern!r}, found {pattern!r}'
        )
    if binding_source != source:
        raise PatchError('guard binding source does not match the admitted source')
    if not IMAGE_RE.fullmatch(binding_image) or binding_image != image:
        raise PatchError('guard binding image does not match the resolved digest')
    return GuardBinding(guard_id, pattern, binding_source, binding_image)


def decode_env(entries: object) -> dict[str, DecodedEnv]:
    """Decode a Cloud Run container env list; duplicate or malformed keys fail closed."""
    if not isinstance(entries, list):
        raise PatchError('container env is not a list')
    decoded: dict[str, DecodedEnv] = {}
    for entry in entries:
        if not isinstance(entry, Mapping) or not isinstance(entry.get('name'), str):
            raise PatchError('container env has an invalid entry')
        name = entry['name']
        if name in decoded:
            raise PatchError(f'container env repeats {name}')
        if 'valueFrom' in entry:
            secret_ref = (
                (entry.get('valueFrom') or {}).get('secretKeyRef')
                if isinstance(entry.get('valueFrom'), Mapping)
                else None
            )
            if not isinstance(secret_ref, Mapping):
                raise PatchError(f'container env {name} has an unsupported valueFrom shape')
            secret = secret_ref.get('name')
            version = secret_ref.get('key')
            if not isinstance(secret, str) or not secret or not isinstance(version, str) or not version:
                raise PatchError(f'container env {name} secret reference is incomplete')
            decoded[name] = DecodedEnv('secret', secret=secret, version=version)
            continue
        value = entry.get('value')
        if not isinstance(value, str):
            raise PatchError(f'container env {name} is neither a literal nor a secret reference')
        decoded[name] = DecodedEnv('value', value=value)
    return decoded


def _env_list(decoded: Mapping[str, DecodedEnv]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for name in decoded:
        item = decoded[name]
        if item.kind == 'value':
            entries.append({'name': name, 'value': item.value})
        else:
            entries.append({'name': name, 'valueFrom': {'secretKeyRef': {'name': item.secret, 'key': item.version}}})
    return entries


def env_sha256(decoded: Mapping[str, DecodedEnv]) -> str:
    canonical = [[name, *decoded[name].as_json()] for name in sorted(decoded)]
    return hashlib.sha256(json.dumps(canonical, separators=(',', ':')).encode('utf-8')).hexdigest()


def _literal(decoded: Mapping[str, DecodedEnv], name: str, *, source: str) -> str:
    entry = decoded.get(name)
    if entry is None:
        raise PatchError(f'{source} has no {name}')
    if entry.kind != 'value':
        raise PatchError(f'{source} {name} is a secret reference, not a literal')
    return entry.value


def _container_env(document: Mapping[str, Any], *, source: str) -> Mapping[str, Any]:
    spec = document.get('spec')
    if not isinstance(spec, Mapping):
        raise PatchError(f'{source} has no spec')
    app = _application(spec)
    if not app:
        raise PatchError(f'{source} has no unambiguous application container')
    return app


def _ready(document: Mapping[str, Any], *, source: str) -> None:
    conditions = (
        ((document.get('status') or {}).get('conditions') or []) if isinstance(document.get('status'), Mapping) else []
    )
    ready = [
        condition.get('status')
        for condition in conditions
        if isinstance(condition, Mapping) and condition.get('type') == 'Ready'
    ]
    if ready != ['True']:
        raise PatchError(f'{source} is not Ready')


def _service_env(document: Mapping[str, Any]) -> Mapping[str, Any]:
    template = (document.get('spec') or {}).get('template') if isinstance(document.get('spec'), Mapping) else None
    if not isinstance(template, Mapping):
        raise PatchError('live service has no template')
    return _container_env(template, source='live service template')


def prepare(
    live_service: Mapping[str, Any],
    live_revision: Mapping[str, Any],
    manifest_state: Mapping[str, Any],
    *,
    expected_revision: str,
    admitted_sha: str,
    control_sha: str,
    image: str,
    pump_enabled: str,
    cache_percent: str,
    guard_binding: str,
    now: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the prepared Cloud Run env state and its receipt."""
    if pump_enabled not in {'true', 'false'}:
        raise PatchError('pump_enabled must be true or false')
    if cache_percent != EXPECTED_CACHE_PERCENT:
        raise PatchError(
            f'cache-only activation requires the admitted #27192 cache percent {EXPECTED_CACHE_PERCENT!r}, '
            f'found {cache_percent!r}'
        )
    if not SHA_RE.fullmatch(admitted_sha) or not SHA_RE.fullmatch(control_sha):
        raise PatchError('admitted and control SHAs must be full 40-hex')
    if not IMAGE_RE.fullmatch(image):
        raise PatchError('image must be an immutable fat backend digest')
    guard = parse_guard_binding(guard_binding, source=admitted_sha, image=image)
    # SCA-6964 F1: the dispatch only names the guard. Read the armed record from
    # the target service itself before writing any prepared state, so a guard
    # that was never armed, tripped or expired creates no revision.
    try:
        guard_record_sha256 = pump_guard.verify(
            live_service,
            guard_id=guard.guard_id,
            revision_pattern=guard.pattern,
            source=guard.source,
            image=guard.image,
            now=now or datetime.now(timezone.utc),
        )
    except pump_guard.GuardRecordError as error:
        raise PatchError(str(error)) from error

    metadata = live_revision.get('metadata') if isinstance(live_revision.get('metadata'), Mapping) else {}
    if metadata.get('name') != expected_revision:
        raise PatchError(f'live revision is not the named serving inverse {expected_revision!r}')
    if (metadata.get('labels') or {}).get('serving.knative.dev/service') != SERVICE:
        raise PatchError(f'live revision is not a {SERVICE} revision')
    _ready(live_revision, source='live serving revision')

    live_env_entries = _container_env(live_revision, source='live serving revision').get('env')
    live = decode_env(live_env_entries)
    template = decode_env(_service_env(live_service).get('env'))
    if template != live:
        raise PatchError(
            'the live service template env differs from the serving dark successor; a merge from this '
            'template would not preserve the serving env'
        )

    for name, value in FIXED_ENV.items():
        if _literal(live, name, source='live serving revision') != value:
            raise PatchError(f'live serving revision {name} is not the required {value!r}')
    for name in PAYLOAD_KEYS:
        _literal(live, name, source='live serving revision')
    previous_stamp = _literal(live, SOURCE_STAMP, source='live serving revision')
    if not SHA_RE.fullmatch(previous_stamp):
        raise PatchError('live serving revision source stamp is not a full 40-hex SHA')

    services = manifest_state.get('services') if isinstance(manifest_state.get('services'), Mapping) else {}
    manifest_service = services.get(SERVICE) if isinstance(services, Mapping) else None
    if not isinstance(manifest_service, Mapping) or not isinstance(manifest_service.get('env'), list):
        raise PatchError(f'rendered manifest state has no env for {SERVICE}')
    manifest = decode_env(manifest_service['env'])
    admitted_cache = _literal(manifest, CACHE_PERCENT, source='admitted manifest')
    if admitted_cache != cache_percent:
        raise PatchError(
            'conflict with the two-key activation diff: the admitted manifest renders '
            f'{CACHE_PERCENT}={admitted_cache!r} but the activation carries {cache_percent!r}'
        )

    desired = dict(live)
    desired[PUMP_FLAG] = DecodedEnv('value', value=pump_enabled)
    desired[CACHE_PERCENT] = DecodedEnv('value', value=cache_percent)
    desired[SOURCE_STAMP] = DecodedEnv('value', value=admitted_sha)
    changed = sorted(name for name in live if live[name] != desired[name])
    unexpected = sorted(set(changed) - set(PAYLOAD_KEYS) - {SOURCE_STAMP})
    if unexpected:
        raise PatchError(f'prepared env changes unexpected keys: {unexpected}')
    payload_changed = [name for name in PAYLOAD_KEYS if name in changed]
    if not payload_changed:
        raise PatchError('prepared env patch changes no payload key; there is nothing to activate or roll back')

    prepared_state = json.loads(json.dumps(manifest_state))
    prepared_state.setdefault('services', {}).setdefault(SERVICE, {})['env'] = _env_list(desired)
    template_metadata = ((live_service.get('spec') or {}).get('template') or {}).get('metadata') or {}
    receipt: dict[str, Any] = {
        'schema': 1,
        'service': SERVICE,
        'scope': 'cache-only',
        'base_revision': expected_revision,
        'base_template_revision': str(template_metadata.get('name') or ''),
        'base_env_sha256': env_sha256(live),
        'prepared_env_sha256': env_sha256(desired),
        'manifest_state_env_sha256': env_sha256(manifest),
        'admitted_sha': admitted_sha,
        'control_sha': control_sha,
        'image': image,
        'payload': {
            name: {'before': live[name].value, 'after': desired[name].value} for name in PAYLOAD_KEYS if name in changed
        },
        'source_stamp': {
            'name': SOURCE_STAMP,
            'before': previous_stamp,
            'after': admitted_sha,
            'changed': SOURCE_STAMP in changed,
        },
        'changed_keys': changed,
        'secret_refs': [
            {'name': name, 'secret': entry.secret, 'version': entry.version}
            for name, entry in sorted(desired.items())
            if entry.kind == 'secret'
        ],
        'guard': {
            'id': guard.guard_id,
            'revision_pattern': guard.pattern,
            'source': guard.source,
            'image': guard.image,
            'record_sha256': guard_record_sha256,
        },
    }
    receipt['receipt_sha256'] = receipt_sha256(receipt)
    return prepared_state, receipt


def receipt_sha256(receipt: Mapping[str, Any]) -> str:
    body = {key: value for key, value in receipt.items() if key != 'receipt_sha256'}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def verify(
    candidate_revision: Mapping[str, Any],
    prepared_state: Mapping[str, Any],
    receipt: Mapping[str, Any],
    *,
    admitted_sha: str,
    control_sha: str,
    image: str,
) -> None:
    """Compare the deployed candidate revision to the prepared state, key by key."""
    if receipt.get('schema') != 1 or receipt.get('service') != SERVICE or receipt.get('scope') != 'cache-only':
        raise PatchError('env patch receipt is not a cache-only pump receipt')
    if receipt.get('receipt_sha256') != receipt_sha256(receipt):
        raise PatchError('env patch receipt hash does not match its body')
    if receipt.get('admitted_sha') != admitted_sha or receipt.get('control_sha') != control_sha:
        raise PatchError('env patch receipt does not bind the admitted source and control SHA')
    if receipt.get('image') != image:
        raise PatchError('env patch receipt does not bind the resolved image digest')
    guard = receipt.get('guard') if isinstance(receipt.get('guard'), Mapping) else {}
    pattern = guard.get('revision_pattern')
    if not isinstance(pattern, str) or pattern != canonical_revision_pattern(admitted_sha):
        raise PatchError('env patch receipt does not carry the canonical guard revision pattern')
    record_sha256 = guard.get('record_sha256')
    if not isinstance(record_sha256, str) or not DIGEST_RE.fullmatch(record_sha256):
        raise PatchError('env patch receipt does not bind the armed guard record')

    metadata = candidate_revision.get('metadata') if isinstance(candidate_revision.get('metadata'), Mapping) else {}
    name = metadata.get('name')
    if not isinstance(name, str) or not re.fullmatch(pattern, name):
        raise PatchError(f'candidate revision {name!r} does not satisfy the guard binding pattern')
    if (metadata.get('labels') or {}).get('serving.knative.dev/service') != SERVICE:
        raise PatchError('candidate revision is not a projection pump revision')
    _ready(candidate_revision, source='candidate revision')

    candidate = decode_env(_container_env(candidate_revision, source='candidate revision').get('env'))
    services = prepared_state.get('services') if isinstance(prepared_state.get('services'), Mapping) else {}
    prepared_service = services.get(SERVICE) if isinstance(services, Mapping) else None
    if not isinstance(prepared_service, Mapping) or not isinstance(prepared_service.get('env'), list):
        raise PatchError(f'prepared state has no env for {SERVICE}')
    prepared = decode_env(prepared_service['env'])

    if env_sha256(prepared) != receipt.get('prepared_env_sha256'):
        raise PatchError('prepared state hash does not match the env patch receipt')
    missing = sorted(set(prepared) - set(candidate))
    extra = sorted(set(candidate) - set(prepared))
    if missing:
        raise PatchError(f'candidate revision is missing prepared env keys: {missing}')
    if extra:
        raise PatchError(f'candidate revision carries unexpected env keys: {extra}')
    mismatched = sorted(key for key in prepared if prepared[key] != candidate[key])
    if mismatched:
        raise PatchError(f'candidate revision env differs from the prepared state at: {mismatched}')
    if candidate[SOURCE_STAMP].value != admitted_sha:
        raise PatchError('candidate revision source stamp does not match the admitted SHA')


def _write_outputs(path: Path, values: Mapping[str, str]) -> None:
    with path.open('a', encoding='utf-8') as handle:
        for name, value in values.items():
            if '\n' in value:
                delimiter = f'PUMP_ENV_{name.upper()}_{hashlib.sha256(value.encode()).hexdigest()[:12]}'
                handle.write(f'{name}<<{delimiter}\n{value}\n{delimiter}\n')
            else:
                handle.write(f'{name}={value}\n')


def _load(path: Path, *, label: str) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as error:
        raise PatchError(f'could not read {label} {path}: {error}') from error
    if not isinstance(document, dict):
        raise PatchError(f'{label} {path} is not a JSON object')
    return document


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest='command', required=True)

    prepare_parser = subparsers.add_parser('prepare')
    prepare_parser.add_argument('--live-service', type=Path, required=True)
    prepare_parser.add_argument('--live-revision', type=Path, required=True)
    prepare_parser.add_argument('--expected-revision', required=True)
    prepare_parser.add_argument('--manifest-state', type=Path, required=True)
    prepare_parser.add_argument('--admitted-sha', required=True)
    prepare_parser.add_argument('--control-sha', required=True)
    prepare_parser.add_argument('--image', required=True)
    prepare_parser.add_argument('--pump-enabled', choices=('true', 'false'), required=True)
    prepare_parser.add_argument('--cache-percent', default=EXPECTED_CACHE_PERCENT)
    prepare_parser.add_argument('--guard-binding', required=True)
    prepare_parser.add_argument('--now', help='RFC3339 UTC instant for the guard window; defaults to now')
    prepare_parser.add_argument('--prepared-state', type=Path, required=True)
    prepare_parser.add_argument('--receipt', type=Path, required=True)
    prepare_parser.add_argument('--github-output', type=Path)

    verify_parser = subparsers.add_parser('verify')
    verify_parser.add_argument('--candidate-revision', type=Path, required=True)
    verify_parser.add_argument('--prepared-state', type=Path, required=True)
    verify_parser.add_argument('--receipt', type=Path, required=True)
    verify_parser.add_argument('--admitted-sha', required=True)
    verify_parser.add_argument('--control-sha', required=True)
    verify_parser.add_argument('--image', required=True)
    verify_parser.add_argument('--github-output', type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == 'prepare':
            state, receipt = prepare(
                _load(args.live_service, label='live service'),
                _load(args.live_revision, label='live revision'),
                _load(args.manifest_state, label='manifest state'),
                expected_revision=args.expected_revision,
                admitted_sha=args.admitted_sha,
                control_sha=args.control_sha,
                image=args.image,
                pump_enabled=args.pump_enabled,
                cache_percent=args.cache_percent,
                guard_binding=args.guard_binding,
                now=(
                    datetime.strptime(args.now, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc) if args.now else None
                ),
            )
            args.prepared_state.write_text(json.dumps(state, indent=2, sort_keys=True) + '\n', encoding='utf-8')
            args.receipt.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n', encoding='utf-8')
            prepared = decode_env(state['services'][SERVICE]['env'])
            payload_lines = [f'{name}={prepared[name].value}' for name in (*PAYLOAD_KEYS, SOURCE_STAMP)]
            env_vars = '\n'.join(payload_lines)
            if args.github_output is not None:
                _write_outputs(
                    args.github_output,
                    {
                        'env_vars': env_vars,
                        'secrets': '',
                        'prepared_env_state': str(args.prepared_state),
                        'remove_env_flags': '',
                        'identity_flags': '',
                    },
                )
            guard = receipt['guard']
            print(
                f'{SERVICE}: prepared cache-only activation from {receipt["base_revision"]} '
                f'({receipt["base_env_sha256"][:12]}); payload '
                + ', '.join(
                    f'{name}={receipt["payload"][name]["after"]}' for name in PAYLOAD_KEYS if name in receipt['payload']
                )
                + f'; guard {guard["id"]} pattern {guard["revision_pattern"]}; receipt {receipt["receipt_sha256"]}'
            )
        else:
            verify(
                _load(args.candidate_revision, label='candidate revision'),
                _load(args.prepared_state, label='prepared state'),
                _load(args.receipt, label='env patch receipt'),
                admitted_sha=args.admitted_sha,
                control_sha=args.control_sha,
                image=args.image,
            )
            if args.github_output is not None:
                _write_outputs(args.github_output, {'verified': 'true'})
            print(f'{SERVICE}: candidate revision matches the prepared env patch key by key')
    except PatchError as error:
        print(f'ERROR [{SERVICE}]: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
