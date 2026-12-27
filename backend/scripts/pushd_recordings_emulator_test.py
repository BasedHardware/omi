# LIFECYCLE: permanent
"""Check the Go socket replay inputs against the current Python pusher."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

GO = Path(__file__).resolve().parents[2] / 'backend-go'
DATA = GO / 'cmd/pushd/testdata'
RECORD = 'cmd/pushd/testdata/record.py'


def stable(path):
    if path.name != 'codec.json':
        return path.read_bytes()
    rows = json.loads(path.read_bytes())
    for row in rows:
        if row['mode'] == 'flac':
            # objects.codec checks the decoded PCM. Encoder versions vary.
            del row['stored'], row['sha256']
    return rows


def main():
    env = dict(os.environ, PYTHONPATH='.:../backend')
    if 'REDIS_TEST_ADDR' not in env:
        env.update(REDIS_TEST_ADDR='127.0.0.1:' + env['REDIS_DB_PORT'], REDIS_TEST_PASSWORD='')
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, RECORD, tmp], cwd=GO, env=env, check=True)
        stale = []
        # Other harnesses own these four top-level files.
        other = {'drain.json', 'routes.json', 'routes_python.json', 'scrapes.json'}
        names = {p.name for p in DATA.glob('*.json')} - other
        for name in sorted(names | {p.name for p in Path(tmp).glob('*.json')}):
            actual, expected = Path(tmp) / name, DATA / name
            if not actual.exists() or not expected.exists() or stable(actual) != stable(expected):
                stale.append(name)
        if stale:
            sys.exit(
                'Stale pushd recordings: ' + ', '.join(stale) + '\n'
                'cd backend-go && PYTHONPATH=.:../backend scripts/with-redis.sh scripts/with-firestore.sh '
                '../backend/.venv/bin/python ' + RECORD
            )


if __name__ == '__main__':
    main()
