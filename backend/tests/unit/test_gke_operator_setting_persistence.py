"""Production operator pins must survive composition and actual Helm rendering."""

from datetime import date
from pathlib import Path
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[3]
SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
PINS = {
    'AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED': 'false',
    'NOTES_SHORT_CLIP_FLOOR': 'true',
}


def test_operator_pins_survive_actual_helm_render_and_composition():
    chart = ROOT / 'backend/charts/pusher'
    values = chart / 'prod_omi_pusher_values.yaml'
    result = subprocess.run(
        [
            'helm',
            'template',
            'prod-omi-pusher',
            str(chart),
            '-f',
            str(values),
            '--set-string',
            'image.repository=test.invalid/backend',
            '--set-string',
            'image.tag=test',
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    deployment = next(
        doc for doc in yaml.load_all(result.stdout, Loader=SAFE_LOADER) if doc and doc['kind'] == 'Deployment'
    )
    entries = deployment['spec']['template']['spec']['containers'][0]['env']
    env = {e['name']: e for e in entries}
    assert len(entries) == len(env), 'Duplicate env entries break Helm strategic merge'
    registry = yaml.load((ROOT / 'config/feature-flags.yaml').read_text(), Loader=SAFE_LOADER)
    retired = {row['key'] for row in registry['retired'] if row.get('retired') in ('2026-11-09', date(2026, 11, 9))}
    assert retired.isdisjoint(env), 'A stale production binding must not restore a retired chart control'
    manifest = yaml.load((ROOT / 'backend/deploy/runtime_env.yaml').read_text(), Loader=SAFE_LOADER)
    composed = manifest['environments']['prod']['gke']['pusher']['env']
    for key, value in PINS.items():
        assert env[key]['value'] == value
        assert composed[key]['value'] == value
    assert env['FSR_USAGE_MONTH_TOTAL_EPOCH']['value'] == 'c2fs_20261026_r1'
    for key in (
        'RECORD_TOKEN_LEASE_MODE',
        'RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT',
        'RECORD_TOKEN_LEASE_SECONDS',
        'RECORD_TOKEN_LEASE_DEPLOYED_AT',
    ):
        assert env[key]['valueFrom']['configMapKeyRef'] == {'name': 'prod-omi-backend-config', 'key': key}
    assert env['PRERECORDED_SONIOX_FAILOVER_ENABLED']['value'] == 'true'
