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
    calls_file = tmp_path / 'calls.json'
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
parent = args[args.index('--parent') + 1] if '--parent' in args else None
store = Path(os.environ['FAKE_MULTICA_RECORDS'])
records = json.loads(store.read_text()) if store.exists() else {{}}
records.setdefault(key, body)
store.write_text(json.dumps(records))
calls_path = Path(os.environ['FAKE_MULTICA_CALLS'])
calls = json.loads(calls_path.read_text()) if calls_path.exists() else []
calls.append(parent)
calls_path.write_text(json.dumps(calls))
''',
        encoding='utf-8',
    )
    fake_cli.chmod(0o755)
    env = os.environ | {
        'MULTICA_CLI_PATH': str(fake_cli),
        'FAKE_MULTICA_RECORDS': str(state_file),
        'FAKE_MULTICA_CALLS': str(calls_file),
    }

    def invoke(*arguments, parent=None):
        if parent is not None:
            arguments = (*arguments, '--parent', parent)
        subprocess.run([sys.executable, str(SCRIPT), *arguments], check=True, capture_output=True, text=True, env=env)

    invoke(
        '--state',
        'missing',
        '--window-start',
        '2026-12-17T06:00:00Z',
        parent='01a282d4-3a3b-7a1e-a4cc-4777198ef291',
    )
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
    assert json.loads(calls_file.read_text()) == [
        '01a282d4-3a3b-7a1e-a4cc-4777198ef291',
        None,
        None,
    ]


def test_cli_rejection_reports_last_stderr_line_with_credentials_redacted(tmp_path):
    fake_cli = tmp_path / 'multica-reject'
    fake_cli.write_text(
        f'''#!{sys.executable}
import sys
sys.stderr.write('intermediate diagnostic should not be shown\\n')
sys.stderr.write(
    'Request conflict: comment-triggered tasks cannot create top-level comments; '
    'set parent_id to the triggering comment. Authorization: secret-value\\n'
)
raise SystemExit(1)
''',
        encoding='utf-8',
    )
    fake_cli.chmod(0o755)
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            '--state',
            'missing',
            '--window-start',
            '2026-12-17T06:00:00Z',
        ],
        check=False,
        capture_output=True,
        text=True,
        env=os.environ | {'MULTICA_CLI_PATH': str(fake_cli)},
    )

    assert result.returncode != 0
    assert 'comment-triggered tasks cannot create top-level comments' in result.stderr
    assert '--parent with a comment ID on SCA-2119' in result.stderr
    assert 'Authorization: [REDACTED]' in result.stderr
    assert 'intermediate diagnostic should not be shown' not in result.stderr
    assert 'secret-value' not in result.stderr


def test_cross_issue_parent_rejection_explains_sca_2119_scope(tmp_path):
    fake_cli = tmp_path / 'multica-reject-parent'
    fake_cli.write_text(
        f'''#!{sys.executable}
import sys
sys.stderr.write('Invalid request: invalid parent comment\\n')
raise SystemExit(1)
''',
        encoding='utf-8',
    )
    fake_cli.chmod(0o755)
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            '--state',
            'missing',
            '--window-start',
            '2026-12-17T06:00:00Z',
            '--parent',
            'comment-on-another-issue',
        ],
        check=False,
        capture_output=True,
        text=True,
        env=os.environ | {'MULTICA_CLI_PATH': str(fake_cli)},
    )

    assert result.returncode != 0
    assert 'invalid parent comment' in result.stderr
    assert '--parent must be a comment on SCA-2119' in result.stderr
    assert 'Run from an SCA-2119 thread' in result.stderr
    assert 'standalone/untriggered run without --parent' in result.stderr


def test_finds_multica_on_path_when_runtime_path_is_unset(tmp_path):
    calls_file = tmp_path / 'fallback-call.json'
    fake_cli = tmp_path / 'multica'
    fake_cli.write_text(
        f'''#!{sys.executable}
import json
import os
from pathlib import Path
import sys
Path(os.environ['FAKE_MULTICA_CALL']).write_text(json.dumps(sys.argv[1:]))
''',
        encoding='utf-8',
    )
    fake_cli.chmod(0o755)
    env = os.environ | {'PATH': f'{tmp_path}:{os.environ.get("PATH", "")}', 'FAKE_MULTICA_CALL': str(calls_file)}
    env.pop('MULTICA_CLI_PATH', None)
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            '--state',
            'missing',
            '--window-start',
            '2026-12-17T06:00:00Z',
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.stdout == 'Incident recorded or already present on SCA-2119.\n'
    assert json.loads(calls_file.read_text())[:4] == ['issue', 'comment', 'add', 'SCA-2119']
    assert '--parent' not in json.loads(calls_file.read_text())
