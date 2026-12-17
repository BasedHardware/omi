"""Owner-invoked Multica incident recording stays fixed-metadata and idempotent."""

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / 'backend/scripts/record_census_snapshot_incident.py'


def test_missing_stale_and_repeat_firings_record_once_per_incident(tmp_path):
    state_file = tmp_path / 'records.json'
    fake_cli = tmp_path / 'multica-fixture'
    fake_cli.write_text(
        f'''#!{sys.executable}
import json
import os
from pathlib import Path
import sys
args = sys.argv[1:]
assert args[:4] == ['issue', 'comment', 'add', 'SCA-2119']
key = args[args.index('--idempotency-key') + 1]
body = Path(args[args.index('--content-file') + 1]).read_text()
store = Path(os.environ['FAKE_MULTICA_RECORDS'])
records = json.loads(store.read_text()) if store.exists() else {{}}
records.setdefault(key, body)
store.write_text(json.dumps(records))
''',
        encoding='utf-8',
    )
    fake_cli.chmod(0o755)
    env = os.environ | {
        'MULTICA_CLI_PATH': str(fake_cli),
        'FAKE_MULTICA_RECORDS': str(state_file),
    }

    def invoke(*arguments):
        subprocess.run([sys.executable, str(SCRIPT), *arguments], check=True, capture_output=True, text=True, env=env)

    invoke('--state', 'missing', '--window-start', '2026-12-17T06:00:00Z')
    invoke('--state', 'stale', '--age-seconds', '901', '--window-start', '2026-12-17T06:15:00Z')
    # Same alert startsAt means the repeat is the same incident, even if a later
    # notification has a newer age or a resolved end time.
    invoke(
        '--state',
        'stale',
        '--age-seconds',
        '1501',
        '--window-start',
        '2026-12-17T06:15:00Z',
        '--window-end',
        '2026-12-17T06:40:00Z',
    )

    records = json.loads(state_file.read_text())
    assert len(records) == 2
    assert set(records.values()) == {
        'Rule UID: omi-census-snapshot-blind\n'
        'Snapshot state: missing\n'
        'Snapshot age seconds: unknown\n'
        'Incident window: 2026-12-17T06:00:00Z/ongoing\n',
        'Rule UID: omi-census-snapshot-blind\n'
        'Snapshot state: stale\n'
        'Snapshot age seconds: 901\n'
        'Incident window: 2026-12-17T06:15:00Z/ongoing\n',
    }
    assert all(len(body.splitlines()) == 4 for body in records.values())
