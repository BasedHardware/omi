"""Exact cost smoke test against the emulator and the private database wrapper."""

from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import psycopg
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client

from testing.batch_replay.meter.firestore import FirestoreMeter
from testing.batch_replay.meter.postgres import PostgresMeter
from testing.batch_replay.meter.reference import PythonReference
from testing.batch_replay.meter.report import Denominators, case_report, side_report


def client(project, endpoint):
    original = os.environ.get('FIRESTORE_EMULATOR_HOST')
    os.environ['FIRESTORE_EMULATOR_HOST'] = endpoint
    try:
        return Client(project=project, credentials=AnonymousCredentials())
    finally:
        if original is None:
            os.environ.pop('FIRESTORE_EMULATOR_HOST')
        else:
            os.environ['FIRESTORE_EMULATOR_HOST'] = original


def sql(url, statement):
    subprocess.run(
        [os.environ['BATCH_METER_PSQL'], '-XqAt', '-v', 'ON_ERROR_STOP=1', '--dbname', url],
        input=statement,
        text=True,
        capture_output=True,
        check=True,
        timeout=15,
    )


class MeterTest(unittest.TestCase):
    def test_exact_firestore_callers_and_postgres_window(self):
        target = os.environ['FIRESTORE_EMULATOR_HOST']
        pg = PostgresMeter('go')
        frozen = PostgresMeter('python_frozen')
        base = PostgresMeter('python_base')
        project = f'demo-batch-{uuid4().hex[:12]}'
        n = 4
        with FirestoreMeter(target, ['admission', 'projection']) as meter:
            control = client(project, target)
            admission = client(project, meter.endpoint('admission'))
            projection = client(project, meter.endpoint('projection'))
            try:
                seed = control.collection('users').document('test-owner').collection('ledger')
                admission_rows = admission.collection('users').document('test-owner').collection('ledger')
                projection_rows = projection.collection('users').document('test-owner').collection('ledger')
                seed.document('seed').set({'counter': 0})
                admission_rows.document('seed').get()
                sql(pg.url, 'CREATE TABLE meter_items (id integer PRIMARY KEY); INSERT INTO meter_items VALUES (0);')
                with (
                    closing(psycopg.connect(pg.url, autocommit=True)) as pg_session,
                    closing(psycopg.connect(frozen.url, autocommit=True)) as frozen_session,
                    closing(psycopg.connect(base.url, autocommit=True)) as base_session,
                    meter.window(),
                    pg.window(),
                    frozen.window(),
                    base.window(),
                ):
                    # Direct observation remains unmetered even during a product window.
                    seed.document('seed').get()
                    changes = admission.batch()
                    for index in range(1, n + 1):
                        ref = admission_rows.document(str(index))
                        self.assertFalse(ref.get().exists)
                        changes.set(ref, {'counter': index})
                    changes.commit()
                    self.assertEqual(len(list(projection_rows.stream())), n + 1)
                    removals = projection.batch()
                    for index in range(1, n + 1):
                        removals.delete(projection_rows.document(str(index)))
                    removals.commit()
                    pg_session.execute(
                        'BEGIN; INSERT INTO meter_items VALUES (1), (2); SELECT * FROM meter_items; COMMIT;'
                    )
                    frozen_session.execute('SELECT 1;')
                    base_session.execute('SELECT 2; SELECT 3;')
                    for session in (pg_session, frozen_session, base_session):
                        session.close()
                admission_rows.document('seed').get()
                sql(pg.url, 'SELECT * FROM meter_items;')
                counts = meter.snapshot()
            finally:
                for firestore in (control, admission, projection):
                    firestore.close()

        self.assertEqual((counts['admission']['reads'], counts['admission']['writes']), (n, n))
        self.assertEqual((counts['projection']['reads'], counts['projection']['deletes']), (n + 1, n))
        self.assertEqual(counts['admission']['tables'], {'users/ledger': {'reads': n, 'writes': n, 'deletes': 0}})
        self.assertEqual(counts['projection']['tables'], {'users/ledger': {'reads': n + 1, 'writes': 0, 'deletes': n}})
        snapshot = pg.snapshot()
        self.assertEqual(snapshot['statements'], 4)
        self.assertEqual(snapshot['rows'], 5)
        self.assertEqual(snapshot['committed_transactions'], 1)
        self.assertEqual(snapshot['rolled_back_transactions'], 0)
        self.assertEqual(frozen.snapshot()['statements'], 1)
        self.assertEqual(base.snapshot()['statements'], 2)

        denominators = Denominators(n, 2, 35 * 16000)
        report = case_report(
            'meter-self-test',
            'a' * 64,
            'b' * 64,
            side_report('go', '1' * 40, denominators, counts, snapshot),
            side_report('python_frozen', '2' * 40, denominators, counts, frozen.snapshot()),
            side_report('python_base', '3' * 40, denominators, counts, base.snapshot()),
        )
        self.assertEqual(report['schema'], 'batch-replay-cost/v1')
        self.assertEqual(
            report['sides']['go']['firestore']['callers']['admission']['rates']['reads']['per_committed_unit'], 1
        )
        self.assertEqual(report['firestore_gate_against_frozen'], {'reads': True, 'writes': True, 'deletes': True})
        self.assertEqual(json.loads(json.dumps(report)), report)

    def test_reject_non_loopback_firestore(self):
        with self.assertRaises(ValueError):
            FirestoreMeter('example.invalid:443', ['admission'])

    def test_distinct_pinned_python_sources(self):
        # A local two-commit source proves the import path and same-process
        # environment do not silently select the active rig revision.
        with TemporaryDirectory() as folder:
            root = Path(folder)

            def git(*args):
                return subprocess.check_output(
                    ['git', '-C', folder, *args], text=True, stderr=subprocess.DEVNULL
                ).strip()

            git('init', '-q')
            backend = root / 'backend'
            backend.mkdir()
            marker = backend / 'meter_source.py'
            shas = {}
            for side in ('python_frozen', 'python_base'):
                marker.write_text(f"revision = '{side}'\n")
                git('add', 'backend')
                git(
                    '-c',
                    'user.name=Meter Test',
                    '-c',
                    'user.email=meter@example.invalid',
                    '-c',
                    'core.hooksPath=/dev/null',
                    'commit',
                    '-qm',
                    side,
                )
                shas[side] = git('rev-parse', 'HEAD')
            for side, sha in shas.items():
                git('checkout', '--detach', '-q', sha)
                source = PythonReference(side, sha, root)
                source.run(
                    [os.sys.executable, '-B', '-c', f'import meter_source; assert meter_source.revision == {side!r}'],
                    env=dict(os.environ),
                    timeout=10,
                )
            with self.assertRaises(ValueError):
                PythonReference('python_frozen', shas['python_frozen'], root).backend()
