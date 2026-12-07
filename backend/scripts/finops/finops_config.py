"""Load private FinOps runtime configuration from FINOPS_CONFIG_DIR or GCS.

Public ``BasedHardware/omi`` contains only generic FinOps calculation logic and
synthetic test fixtures. Company-specific runtime configuration (vendor maps,
spend basis shares/one-time charges, GCP billing export table IDs, one-time GCP
rules, and pricing cards) is stored in a private GCS bucket as an immutable
SHA256-addressed bundle (format ``omi.finops.config.v1``) pointed to by
``active.json``.

Resolution order:
  1. ``FINOPS_CONFIG_DIR`` — directory containing the unpacked JSON files
     (set by ``cloudrun_entry.py`` after fetching the GCS bundle, or by tests
     pointing at synthetic fixtures).
  2. ``FINOPS_GCP_BILLING_TABLE`` / ``FINOPS_GCP_PREDECESSOR_BILLING_TABLE`` —
     explicit env overrides for GCP billing table coordinates.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re

from google.cloud import storage

BUNDLE_FORMAT = 'omi.finops.config.v1'
REQUIRED_FILES = (
    'mercury_vendor_map.json',
    'spend_basis.json',
    'one_time_events.json',
    'modulate_prices.json',
    'gcp_billing.json',
)
DEFAULT_POINTER_OBJECT = 'config/finops/active.json'


class ConfigError(RuntimeError):
    """Sanitized configuration error (never includes credentials or raw vendor data)."""


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def digest(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def config_dir() -> pathlib.Path | None:
    raw = os.environ.get('FINOPS_CONFIG_DIR', '').strip()
    return pathlib.Path(raw) if raw else None


def resolve(filename: str) -> pathlib.Path:
    """Resolve a required FinOps config filename inside FINOPS_CONFIG_DIR."""
    if '/' in filename or '\\' in filename or '..' in filename or not filename:
        raise ConfigError('invalid finops config filename')
    base = config_dir()
    if base is None:
        raise ConfigError(
            'FINOPS_CONFIG_DIR is not set; fetch the private config bundle via cloudrun_entry.py or set FINOPS_CONFIG_DIR'
        )
    path = base / filename
    if not path.is_file():
        raise ConfigError('missing finops config file: %s' % filename)
    return path


def load_json(filename: str) -> dict:
    path = resolve(filename)
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise ConfigError('unreadable finops config file: %s' % filename) from None
    if not isinstance(doc, dict):
        raise ConfigError('finops config file must be a JSON object: %s' % filename)
    return doc


def billing_export_table() -> str:
    """Return the active BigQuery GCP billing export table (env override or gcp_billing.json)."""
    env_val = os.environ.get('FINOPS_GCP_BILLING_TABLE', '').strip()
    if env_val:
        return env_val
    doc = load_json('gcp_billing.json')
    table = doc.get('billing_export_table')
    if not isinstance(table, str) or not table.strip():
        raise ConfigError('gcp_billing.json missing billing_export_table')
    return table.strip()


def predecessor_billing_table() -> str | None:
    """Return the optional predecessor GCP billing export table to exclude."""
    env_val = os.environ.get('FINOPS_GCP_PREDECESSOR_BILLING_TABLE', '').strip()
    if env_val:
        return env_val
    if config_dir() is None:
        return None
    path = config_dir() / 'gcp_billing.json'
    if not path.is_file():
        return None
    doc = load_json('gcp_billing.json')  # present but unreadable/invalid raises ConfigError
    val = doc.get('predecessor_billing_table')
    if val is None:
        return None
    if not isinstance(val, str):
        raise ConfigError('gcp_billing.json predecessor_billing_table must be a string')
    return val.strip() or None


def checked_billing_export_table() -> str:
    """The active billing export table, refused when it equals the predecessor table."""
    table = billing_export_table()
    if table == predecessor_billing_table():
        raise ConfigError('refusing to read the predecessor billing export table')
    return table


def parse_gs_uri(uri: str) -> tuple[str, str]:
    if not uri.startswith('gs://'):
        raise ConfigError('FINOPS_CONFIG_URI must start with gs://')
    rest = uri[len('gs://') :]
    if '/' not in rest:
        raise ConfigError('FINOPS_CONFIG_URI must include bucket and object path')
    bucket, obj = rest.split('/', 1)
    if not bucket or not obj or '..' in obj.split('/'):
        raise ConfigError('invalid FINOPS_CONFIG_URI')
    return bucket, obj


def validate_bundle(document: dict, *, expected_sha256: str | None = None) -> dict:
    if not isinstance(document, dict) or set(document) != {'format', 'sha256', 'payload'}:
        raise ConfigError('unsupported finops config bundle envelope')
    if document['format'] != BUNDLE_FORMAT:
        raise ConfigError('unsupported finops config bundle format')
    sha = document['sha256']
    if not isinstance(sha, str) or not re.fullmatch(r'[a-f0-9]{64}', sha):
        raise ConfigError('invalid finops config bundle sha256')
    if expected_sha256 is not None and sha != expected_sha256:
        raise ConfigError('finops config bundle sha256 mismatch against pointer')
    payload = document['payload']
    try:
        payload_sha = digest(payload)
    except (TypeError, ValueError, UnicodeError):
        raise ConfigError('finops config bundle integrity verification failed') from None
    if (
        not isinstance(payload, dict)
        or set(payload) != {'kb_sha', 'files'}
        or not isinstance(payload['kb_sha'], str)
        or not re.fullmatch(r'[a-f0-9]{40}', payload['kb_sha'])
        or payload_sha != sha
    ):
        raise ConfigError('finops config bundle integrity verification failed')
    files = payload['files']
    if not isinstance(files, dict) or set(files) != set(REQUIRED_FILES):
        raise ConfigError('finops config bundle missing required files')
    for name, content in files.items():
        if '/' in name or '\\' in name or '..' in name or not isinstance(content, dict):
            raise ConfigError('invalid file entry in finops config bundle')
    return payload


def unpack_bundle(document: dict, target_dir: pathlib.Path, *, expected_sha256: str | None = None) -> dict:
    """Validate an immutable config bundle and write its JSON files into target_dir."""
    payload = validate_bundle(document, expected_sha256=expected_sha256)
    target_dir.mkdir(parents=True, exist_ok=True)
    for name, content in payload['files'].items():
        (target_dir / name).write_text(json.dumps(content, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return {
        'format': BUNDLE_FORMAT,
        'config_sha256': document['sha256'],
        'kb_sha': payload['kb_sha'],
        'config_dir': str(target_dir),
    }


def fetch_gcs_bundle(
    target_dir: pathlib.Path,
    *,
    pointer_uri: str | None = None,
    bucket: str | None = None,
    project: str | None = None,
) -> dict:
    """Download active.json and its immutable SHA256 bundle from GCS into target_dir.

    The pointer/bundle SHA check detects corruption and a stale or mismatched pointer.
    It is not tamper resistance: access to the bucket (uniform IAM, public access
    prevention) is the control on who can change the active configuration.
    """
    uri = (pointer_uri or os.environ.get('FINOPS_CONFIG_URI', '')).strip()
    if not uri:
        bkt = (bucket or os.environ.get('FINOPS_LOCK_BUCKET', '')).strip()
        if not bkt:
            raise ConfigError('FINOPS_CONFIG_URI or FINOPS_LOCK_BUCKET is required to fetch finops config')
        uri = f'gs://{bkt}/{DEFAULT_POINTER_OBJECT}'
    bkt_name, ptr_obj = parse_gs_uri(uri)

    client = storage.Client(project=project) if project else storage.Client()
    bkt = client.bucket(bkt_name)
    try:
        pointer_raw = bkt.blob(ptr_obj).download_as_bytes()
        pointer = json.loads(pointer_raw.decode('utf-8'))
    except Exception as exc:  # noqa: BLE001
        raise ConfigError('failed to fetch finops config pointer (%s)' % type(exc).__name__) from None

    if (
        not isinstance(pointer, dict)
        or pointer.get('format') != BUNDLE_FORMAT
        or not isinstance(pointer.get('object'), str)
        or not pointer['object']
        or '..' in pointer['object'].split('/')
        or not isinstance(pointer.get('config_sha256'), str)
        or not re.fullmatch(r'[a-f0-9]{64}', pointer['config_sha256'])
    ):
        raise ConfigError('invalid finops config pointer document')

    try:
        bundle_raw = bkt.blob(pointer['object']).download_as_bytes()
        document = json.loads(bundle_raw.decode('utf-8'))
    except Exception as exc:  # noqa: BLE001
        raise ConfigError('failed to fetch finops config bundle (%s)' % type(exc).__name__) from None

    meta = unpack_bundle(document, target_dir, expected_sha256=pointer['config_sha256'])
    os.environ['FINOPS_CONFIG_DIR'] = str(target_dir)
    meta['pointer_uri'] = uri
    meta['object'] = pointer['object']
    return meta
