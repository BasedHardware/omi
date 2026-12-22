"""Every prod upload host keeps the exact-original WAL handoff switches pinned.

SCA-7232: backend serves POST /v2/capture-receipts/upload but was missing the
pin that backend-sync carries, so the code default (on) answered 503 before
the coverage check on every attempt. Every host must carry an explicit value
for both switches.

SCA-9435: ``RECORD_WAL_HANDOFF_SETTLE_ENABLED`` is now allowed to flip ``true``
on backend-sync alone while ``RECORD_WAL_HANDOFF_ENABLED`` stays ``false`` on
every host. The 5% ``SYNC_RECORD_COVERAGE_RECOVERY_PERCENT`` cohort is the only
grant path for the fenced recovery handoff; without phase-2 settle on that
host every accepted recovery receipt would hold its reservation forever until
the 4 GiB / 10,000-file global cap filled. Rollback: set
``RECORD_WAL_HANDOFF_SETTLE_ENABLED=false`` on backend-sync (originals stay
held phase-1; no audio loss) and set
``SYNC_RECORD_COVERAGE_RECOVERY_PERCENT=0`` to close new admissions.
"""

from functools import lru_cache
from pathlib import Path

import yaml

from config.batch_pipeline_record_wal_handoff import CLOSED_SETTLE_PERCENT

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

RUNTIME_ENV = Path(__file__).resolve().parents[2] / 'deploy' / 'runtime_env.yaml'
HANDOFF_SWITCH = 'RECORD_WAL_HANDOFF_ENABLED'
SETTLE_SWITCH = 'RECORD_WAL_HANDOFF_SETTLE_ENABLED'
RECOVERY_SWITCH = 'SYNC_RECORD_COVERAGE_RECOVERY_PERCENT'
# backend-integration runs the same image and main:app, so it serves the handler too.
UPLOAD_HOSTS = ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration')


@lru_cache(maxsize=1)
def _services():
    return yaml.load(RUNTIME_ENV.read_text(), Loader=_YAML_LOADER)['environments']['prod']['cloud_run']['services']


def test_prod_upload_hosts_pin_every_handoff_switch():
    services = _services()
    for switch in (HANDOFF_SWITCH, SETTLE_SWITCH):
        values = {host: (services[host]['env'].get(switch) or {}).get('value') for host in UPLOAD_HOSTS}
        # An unset value means the code default (on), which is how backend drifted.
        assert None not in values.values(), (switch, values)


def test_prod_general_handoff_is_dark_everywhere():
    services = _services()
    values = {host: (services[host]['env'].get(HANDOFF_SWITCH) or {}).get('value') for host in UPLOAD_HOSTS}
    assert set(values.values()) == {'false'}, values


def test_prod_settle_follows_the_recovery_cohort_on_the_same_host():
    """Phase-2 settle is only grantable where a recovery cohort may admit."""
    services = _services()
    for host in UPLOAD_HOSTS:
        env = services[host]['env']
        settle = (env.get(SETTLE_SWITCH) or {}).get('value')
        recovery = int((env.get(RECOVERY_SWITCH) or {}).get('value') or '0')
        if settle == 'true':
            assert recovery > 0, (host, settle, recovery)
        else:
            assert settle == 'false', (host, settle)


def test_late_upload_identity_and_settlement_ship_on_inside_their_shares():
    """SCA-9435: both are live on deploy, bounded by the 5% recovery cohort and the 1% settlement share."""
    pins = {name: row.get('value') for name, row in _services()['backend-sync']['env'].items()}
    assert 'RECORD_WAL_ROLLOVER_IDENTITY_ENABLED' not in pins and 'RECORD_WAL_CLOSED_SETTLE_ENABLED' not in pins
    assert pins['SYNC_RECORD_COVERAGE_RECOVERY_PERCENT'] == '5' and CLOSED_SETTLE_PERCENT == 1
