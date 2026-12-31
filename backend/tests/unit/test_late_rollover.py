import hashlib
from pathlib import Path
import re
import yaml


from utils.batch_pipeline import go_session, late_rollover, record_wal_metrics


def test_the_name_of_a_successor_is_the_one_go_gives_it():
    source = Path(__file__).resolve().parents[3] / 'backend-go/internal/session/session.go'
    assert '[]byte("session-successor\\x00" + id)' in source.read_text()
    assert go_session.successor_id('x') == 'bss_' + hashlib.sha256(b'session-successor\x00x').hexdigest()


def test_the_metrics_are_collected():
    for profile in ('cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml'):
        config = yaml.safe_load((Path(__file__).resolve().parents[2] / 'deploy' / profile).read_text())
        names = [counter._name + '_total' for counter in (late_rollover.uploads, late_rollover.seconds)]
        names += [record_wal_metrics.phone_clock_seconds._name + part for part in ('_bucket', '_count', '_sum')]
        for name in names:
            for rule in config['spec']['endpoints'][0]['metricRelabeling']:
                if rule['sourceLabels'] == ['__name__']:
                    assert bool(re.fullmatch(rule['regex'], name)) == (rule['action'] == 'keep')
