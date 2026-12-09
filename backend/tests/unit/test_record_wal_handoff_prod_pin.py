"""Every prod upload host keeps the exact-original WAL handoff switches in step.

SCA-7232: backend serves POST /v2/capture-receipts/upload but was missing the
pin that backend-sync carries, so the code default (on) answered 503 before
the coverage check on every attempt. A ramp flips all three together.
"""

from pathlib import Path

import yaml

RUNTIME_ENV = Path(__file__).resolve().parents[2] / 'deploy' / 'runtime_env.yaml'
SWITCHES = ('RECORD_WAL_HANDOFF_ENABLED', 'RECORD_WAL_HANDOFF_SETTLE_ENABLED')
# backend-integration runs the same image and main:app, so it serves the handler too.
UPLOAD_HOSTS = ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration')


def test_prod_upload_hosts_pin_the_same_handoff_switches():
    services = yaml.safe_load(RUNTIME_ENV.read_text())['environments']['prod']['cloud_run']['services']
    for switch in SWITCHES:
        values = {host: (services[host]['env'].get(switch) or {}).get('value') for host in UPLOAD_HOSTS}
        # An unset value means the code default (on), which is how backend drifted.
        assert None not in values.values(), (switch, values)
        assert len(set(values.values())) == 1, (switch, values)
