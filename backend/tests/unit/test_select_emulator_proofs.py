"""Regression cases for the path-only full-suite fallback."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

BACKEND = Path(__file__).resolve().parents[2]
# The CLI imports backend_import_graph from its script directory.
with patch.object(sys, 'path', [str(BACKEND), str(BACKEND / 'scripts'), *sys.path]):
    from scripts import select_emulator_proofs as selector
    from testing import required_proof


class SelectorTest(unittest.TestCase):
    def test_late_fallback_does_not_build_graph(self):
        with patch.object(selector, 'cached_import_graph') as build:
            for trigger in (
                'backend/readme.md',
                'backend/conftest.py',
                'firebase.json',
                'backend/scripts/backend_import_graph.py',
                'backend/scripts/select_emulator_proofs.py',
                'firestore.rules',
                '.github/workflows/backend-emulator-proofs.yml',
                '.github/actions/ci-tier/action.yml',
            ):
                for paths in (['backend/a.py', trigger], [trigger, 'backend/a.py']):
                    self.assertEqual(selector.select(paths, []), '')
            build.assert_not_called()

    def test_deletion_and_hold_files_remain_mandatory_even_for_an_unrelated_diff(self):
        proofs = list(selector.inventory())
        selected = selector.select(['README.md'], proofs).split(',')
        for filename in (
            'test_memory_outbox_erasure_firestore.py',
            'test_account_deletion_recheck_firestore.py',
            'test_audio_link_cleanup_emulator.py',
            'test_bpp_generation_fence_emulator.py',
            'test_go_queue_erase_marker.py',
            'test_jobstore_production_copy_postgres.py',
            'test_user_doc_deletion_fence_firestore.py',
            'test_pinecone_account_purge_stale_write_firestore.py',
            'test_recurring_voice_privacy_firestore.py',
            'test_speaker_evidence_erasure.py',
            'test_r7_rollback_scope_firestore.py',
            'test_stale_recovery_emulator.py',
            'test_kg_prune_citations_firestore.py',
            'test_jobstore_purge_postgres.py',
            'test_batch_voice_evidence_firestore.py',
            'test_space_key_destroy_contention_firestore.py',
            'test_batch_pipeline_deletion_firestore.py',
            'test_bpp_cert_emulator.py',
            'test_conversation_purge_redrive_emulator.py',
            'test_held_rejoin_emulator.py',
            'test_missing_target_placement_tombstones_firestore.py',
            'test_sync_enrichment_custody_emulator.py',
            'test_sync_reprocess_emulator.py',
            'test_unreadable_transcript_part_firestore.py',
        ):
            path = 'tests/integration/' + filename
            [index] = [i for i, (_, files, _) in enumerate(proofs) if path in files]
            self.assertIn(str(index), selected, filename)
            command = proofs[index][2]
            self.assertIn(path, command.split())
            self.assertNotIn('-k', command.split())
            self.assertIn('testing.required_proof', command.split())
            self.assertEqual('--postgres' in command.split(), filename.endswith('_postgres.py'))
            if filename.endswith('_postgres.py'):
                self.assertIn('OMI_REQUIRE_STORE_BACKENDS=emulator,postgres', command.split())
                self.assertIn('-u OMI_TEST_POSTGRES_DSN', command)
                self.assertIn('-u OMI_TEST_POSTGRES_IAM', command)

    def test_required_proof_rejects_a_different_postgres_version_before_running_tests(self):
        connect = MagicMock()
        connect.return_value.__enter__.return_value.info.server_version = 160015
        with patch.object(required_proof, 'postgres_connect', return_value=connect), patch.object(
            required_proof.pytest, 'main'
        ) as run_tests, patch.object(sys, 'argv', ['required_proof', '--postgres', 'test_pg.py']):
            self.assertEqual(required_proof.main(), 1)
            run_tests.assert_not_called()

    def test_runner_rejects_incomplete_proofs_even_when_pytest_returns_success(self):
        # Run the real shell and pytest in an empty backend with one synthetic proof.
        label = 'memory outbox erasure'
        index = next(i for i, proof in enumerate(selector.inventory()) if proof[0] == label)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runner = root / 'scripts/run-emulator-proofs.sh'
            runner.parent.mkdir()
            shutil.copyfile(BACKEND / 'scripts' / runner.name, runner)
            proof = root / 'tests/integration/test_memory_outbox_erasure_firestore.py'
            proof.parent.mkdir(parents=True)
            passing = 'def test_runs(): pass\n'
            skipped = 'def test_skips(): pytest.skip("injected")\n'
            for body, options, expected in (
                (passing, '', 'PASS'),
                (passing + skipped, '', 'FAIL'),
                (skipped, '', 'FAIL'),
                (passing, '--collect-only', 'FAIL'),
                (passing + 'def test_other(): pass\n', '-k runs', 'FAIL'),
                ('', '', 'FAIL'),
            ):
                with self.subTest(body=body, options=options):
                    proof.write_text('import pytest\n' + body)
                    result = subprocess.run(
                        ['bash', str(runner)],
                        env=dict(
                            os.environ,
                            PYTHON=sys.executable,
                            PYTHONPATH=str(BACKEND),
                            PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
                            PYTEST_ADDOPTS=options,
                            FIRESTORE_EMULATOR_HOST='127.0.0.1:1',
                            EMULATOR_PROOF_SELECTION=str(index),
                            EMULATOR_PROOF_SHARD='',
                        ),
                        capture_output=True,
                        text=True,
                        timeout=20,
                    )
                    self.assertEqual(result.returncode, int(expected == 'FAIL'), result.stdout + result.stderr)
                    self.assertIn(f'{expected} {label}', result.stdout)
                    if body == passing + skipped:
                        self.assertIn('1 passed, 1 skipped', result.stdout)
                        self.assertIn('Incomplete proof', result.stdout)

    def test_required_replay_rejects_a_missing_case_even_if_all_collected_cases_pass(self):
        def only_three(args, *, plugins):
            plugins[0].collected = plugins[0].passed = 3
            return 0

        with patch.object(required_proof.pytest, 'main', side_effect=only_three), patch.object(
            sys, 'argv', ['required_proof', '--expected-count', '4', 'test_replay.py::test_cases']
        ):
            self.assertEqual(required_proof.main(), 1)

    def test_pushd_recordings(self):
        proofs = list(selector.inventory())
        index = str(next(i for i, (label, _, _) in enumerate(proofs) if label == 'pushd Python recordings'))
        graph = Mock(path_modules={'routers/pusher.py'}, unparseable=set())
        graph.dependent_tests.return_value = {'routers/pusher.py'}
        with patch.object(selector, 'cached_import_graph', return_value=graph):
            self.assertIn(index, selector.select(['backend/routers/pusher.py'], proofs).split(','))
        for path in (
            'backend-go/cmd/pushd/testdata/record.py',
            'backend-go/cmd/pushd/testdata/frames.json',
            'backend-go/parity/port_goldens/app.py',
        ):
            self.assertIn(index, selector.select([path], proofs).split(','), path)
        self.assertNotIn(index, selector.select(['README.md'], proofs).split(','))

    def test_each_group_uses_its_own_diff(self):
        proofs = [('ordinary', {'tests/a.py'}, ''), ('privacy', set(), '')]
        graph = Mock(path_modules={'a.py', 'b.py'}, unparseable=set())
        graph.dependent_tests.side_effect = lambda name, _: {'tests/a.py'} if name == 'a.py' else set()
        with patch.object(selector, 'cached_import_graph', return_value=graph), patch.object(
            selector, 'protected', return_value=False
        ):
            self.assertEqual(selector.select(['backend/a.py'], proofs), '0,1')
            self.assertEqual(selector.select(['backend/a.py', 'backend/data.json'], proofs), '')
            self.assertEqual(selector.select(['backend/b.py'], proofs), '1')
            self.assertEqual(selector.select(['backend/deleted.py'], proofs), '')
            graph.unparseable.add('b.py')
            self.assertEqual(selector.select(['backend/b.py'], proofs), '')
            self.assertEqual(selector.select([], proofs), '')


if __name__ == '__main__':
    unittest.main()
