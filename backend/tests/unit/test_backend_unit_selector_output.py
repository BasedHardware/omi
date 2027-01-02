import json
from pathlib import Path
import subprocess
import sys
import runpy

import pytest

from scripts.repo_files_read_by_tests import module_reference, repo_reads

BACKEND_DIR = Path(__file__).resolve().parents[2]
SELECTOR = BACKEND_DIR / 'scripts' / 'select_backend_unit_tests.py'
SELECTED_TEST = 'tests/unit/test_workflow_contracts.py'


def test_selector_artifacts_use_lf_on_every_platform(tmp_path: Path) -> None:
    input_list = tmp_path / 'input.txt'
    selected_list = tmp_path / 'selected.txt'
    reason_file = tmp_path / 'reason.txt'
    input_list.write_bytes(f'{SELECTED_TEST}\r\n'.encode('utf-8'))

    subprocess.run(
        [
            sys.executable,
            str(SELECTOR),
            '--from-test-list',
            str(input_list),
            '--output',
            str(selected_list),
            '--reason-output',
            str(reason_file),
        ],
        cwd=BACKEND_DIR,
        check=True,
    )

    assert selected_list.read_bytes() == f'{SELECTED_TEST}\n'.encode('utf-8')
    assert reason_file.read_bytes() == b'using provided backend unit test list\n'


@pytest.mark.parametrize(
    'source',
    [
        'backend/charts/backend-listen/templates/deployment.yaml',
        'backend/charts/pusher/templates/deployment.yaml',
        'backend/charts/monitoring/kube-prometheus-stack/prod_omi_monitoring_values.yaml',
    ],
)
def test_monitoring_changes_select_firestore_attribution_charts(tmp_path, source):
    changed = tmp_path / 'changed.txt'
    changed.write_text(source + '\n')
    result = subprocess.run(
        [sys.executable, str(SELECTOR), '--changed-files', str(changed)],
        cwd=BACKEND_DIR,
        check=True,
        capture_output=True,
        text=True,
    )
    assert 'tests/unit/test_firestore_attribution_charts.py' in result.stdout.splitlines()


@pytest.fixture(scope='module')
def selector():
    loaded = runpy.run_path(str(SELECTOR))
    loaded['all_tests'] = loaded['discover_all_tests']()
    # The first selection reads and parses the shared sources. Later ones reuse them.
    loaded['repo_reader_tests'](['app/scripts/x.py', 'docs/api-reference/app-client-openapi.json'], loaded['all_tests'])
    return loaded


@pytest.mark.parametrize('max_hops', [2, None])
@pytest.mark.parametrize(
    ('paths', 'expected'),
    [
        (
            ['app/lib/pages/home/home_deep_links.dart', 'app/lib/pages/home/page.dart'],
            ['tests/unit/test_silent_device_push.py', 'tests/unit/test_wear_reactivation.py'],
        ),
        (['app/lib/services/wals/local_wal_sync.dart'], ['tests/unit/test_sync_silent_failure.py']),
        (['app/lib/services/wals/wal_job_reconciliation.dart'], ['tests/unit/test_sync_silent_failure.py']),
        (['app/test/fixtures/storefront_v2/free_settings.json'], ['tests/unit/test_storefront_presentation.py']),
        (
            ['app/scripts/mobile_store_promote.py'],
            [
                'tests/unit/test_app_review_config_lifecycle.py',
                'tests/unit/test_mobile_rollout_brake.py',
            ],
        ),
        (['app/lib/pages/home/widgets/quiet_payer_row.dart'], ['tests/unit/test_silent_device_push.py']),
        (['app/lib/pages/settings/about_page.dart', 'app/lib/pages/other/home_deep_links.dart'], []),
    ],
)
def test_app_readers(selector, max_hops, paths, expected):
    selected, _ = selector['tests_for_changed_paths'](paths, selector['all_tests'], max_hops=max_hops)
    assert selected == expected


@pytest.mark.parametrize(
    ('path', 'expected'),
    [
        ('app/lib/pages/home/page.dart', []),
        (
            'app/lib/backend/http/api/x.dart',
            [
                'tests/unit/test_app_client_generator_utf8_contract.py',
                'tests/unit/test_app_client_schema_inventory.py',
                'tests/unit/test_flutter_rest_inventory.py',
                'tests/unit/test_inventory_whitelist_honesty.py',
            ],
        ),
        (
            'app/lib/backend/schema/x.dart',
            [
                'tests/unit/test_app_client_generator_utf8_contract.py',
                'tests/unit/test_app_client_schema_inventory.py',
                'tests/unit/test_inventory_whitelist_honesty.py',
            ],
        ),
    ],
)
def test_flutter_backend_client_changes_select_inventory_tests(selector, path, expected):
    selected, _ = selector['tests_for_changed_paths']([path], selector['all_tests'])

    assert selected == expected


@pytest.mark.parametrize('max_hops', [2, None], ids=['pr', 'merge-group'])
@pytest.mark.parametrize(
    ('path', 'reader'),
    [
        ('app/lib/models/announcement.dart', 'test_app_client_schema_inventory.py'),
        ('app/lib/models/subscription.dart', 'test_app_client_schema_inventory.py'),
        ('app/lib/models/user_usage.dart', 'test_app_client_schema_inventory.py'),
        ('backend-go/docs/contracts/testdata/listen-edge-v1/audio_batch/added.json', 'test_listen_edge.py'),
        ('backend-go/docs/contracts/testdata/listen-edge-v1/audio_batch/removed.json', 'test_listen_edge.py'),
    ],
)
def test_inventory_and_fixture_readers_do_not_need_the_changed_file_to_exist(selector, max_hops, path, reader):
    selected, _ = selector['tests_for_changed_paths']([path], selector['all_tests'], max_hops=max_hops)
    assert f'tests/unit/{reader}' in selected
    assert len(selected) < len(selector['all_tests'])


@pytest.mark.parametrize('max_hops', [2, None], ids=['pr', 'merge-group'])
def test_repo_file_readers_are_added_to_app_readers(selector, max_hops):
    paths = ['contracts/note_citation_contract.json', 'app/lib/pages/home/home_deep_links.dart']
    selected, _ = selector['tests_for_changed_paths'](paths, selector['all_tests'], max_hops=max_hops)
    assert selected == [
        'tests/unit/test_meeting_notes_citation_contract.py',
        'tests/unit/test_silent_device_push.py',
        'tests/unit/test_wear_reactivation.py',
    ]


def test_runtime_settings_select_the_retired_name_contract_without_the_graph(selector, monkeypatch):
    monkeypatch.setenv('BACKEND_UNIT_GRAPH_SELECTION', '0')
    changed = ['backend/deploy/runtime_env/_base.yaml', 'backend/deploy/runtime_env/dev.overlay.yaml']
    selected, _ = selector['tests_for_changed_paths'](changed, selector['all_tests'])

    assert 'tests/unit/test_gpu_fleet_retirement.py' in selected
    assert len(selected) < 100


def test_a_path_counts_as_read_only_when_a_test_joins_it():
    reads = repo_reads(
        "app = ROOT / 'app' / 'lib'\n"
        "page = (app / 'pages' / 'home.dart').read_text()\n"
        "whole = ROOT / 'config/flags.yaml'\n"
        "each = [(ROOT / 'docs' / 'api' / name) for name in NAMES]\n"
        "top = ROOT / 'app' / name\n"
        "example = 'app/lib/main.dart'\n"
    )

    assert {'app/lib/pages/home.dart', 'config/flags.yaml'} <= reads.files
    assert 'app/lib/main.dart' not in reads.files
    assert reads.folders == {'docs/api'}


def test_path_bindings_are_local_and_joins_use_the_binding_at_the_read():
    files = repo_reads(
        "repo = BACKEND_DIR.parent\n"
        "scripts = repo / 'scripts'\n"
        "def temporary(tmp_path):\n"
        "    repo = tmp_path / 'repo'\n"
        "    scripts = repo / 'tools'\n"
        "    (scripts / 'sample.sh').read_text()\n"
        "async def real():\n"
        "    (repo / 'desktop/macos/scripts/swift-test-suites.sh').read_text()\n"
        "    (scripts / 'pre_push_ci_prediction.py').read_text()\n"
        "    folder = repo / 'tools'\n"
        "    (folder / 'first.sh').read_text()\n"
        "    folder = BACKEND_DIR.parent\n"
        "    (folder / 'contracts/example.json').read_text()\n"
    ).files
    assert {
        'repo/tools/sample.sh',
        'desktop/macos/scripts/swift-test-suites.sh',
        'scripts/pre_push_ci_prediction.py',
        'tools/first.sh',
        'contracts/example.json',
    } <= files
    assert 'tools/contracts/example.json' not in files


@pytest.mark.parametrize(
    'scan',
    [
        "for path in SOURCES.rglob('*.swift'): pass",
        "for path in SOURCES.glob('**/*.swift'): pass",
        "for folder in ('Onboarding', 'Services'): list((SOURCES / folder).rglob('*.swift'))",
        "found = [p for folder in FOLDERS for p in (SOURCES / folder).rglob('*.swift')]",
        "def scan(root): return list(root.rglob('*.swift'))\nscan(SOURCES)",
        "for _ in glob.glob(os.path.join(SOURCES, '**/*.swift'), recursive=True): pass",
    ],
)
def test_a_recursive_scan_reads_every_matching_descendant(scan):
    reads = repo_reads(
        "REPO = Path(__file__).resolve().parents[3]\n"
        "SOURCES = REPO / 'desktop' / 'Sources'\n"
        "FOLDERS = ['Onboarding', 'Services']\n" + scan,
        'tests/unit/test_scan.py',
    )

    # The file is gone from disk, or was never there.
    assert reads.match({'desktop/Sources/Onboarding/Deep/Gone.swift'})
    assert not reads.match({'desktop/Sources/Onboarding/notes.md'})
    assert not reads.match({'desktop/Tests/Onboarding/Gone.swift'})


def test_a_scan_of_backend_folders_does_not_read_the_repository_folder_of_the_same_name():
    source = "BACKEND = Path(__file__).resolve().parents[2]\nlist((BACKEND / 'scripts').rglob('*.py'))\n"
    reads = repo_reads(source, 'tests/unit/test_scan.py')
    assert not reads.match({'scripts/build.py'})
    assert reads.match({'backend/scripts/build.py'})


@pytest.mark.parametrize(
    'load',
    [
        'import tests.support.reader',
        'from tests.support import (\n    other,\n    reader,\n)',
        'from tests.support.reader import text',
        'from .reader import text',
        "spec_from_file_location('reader', SUPPORT / 'reader.py')",
    ],
)
def test_a_module_reference_covers_imports_and_loads_by_path(load):
    assert module_reference('tests/support/reader.py')(load)


def test_a_module_reference_ignores_names_that_only_look_alike():
    source = 'from tests.support import reader_two\nfrom tests.other import reader\nreader = 1\n'
    assert not module_reference('tests/support/reader.py')(source)


def test_a_test_is_selected_for_a_path_its_helper_reads(selector, monkeypatch, tmp_path):
    for name, text in {
        'tests/support/reader.py': "text = (REPO / 'web' / 'config.json').read_text()\n",
        'tests/support/wrapper.py': 'from tests.support import reader\n',
        'tests/unit/test_direct.py': 'from tests.support.reader import text\n',
        'tests/unit/test_wrapped.py': 'import tests.support.wrapper\n',
        'tests/unit/test_other.py': 'import json\n',
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding='utf-8')
    read = selector['repo_reader_tests']
    monkeypatch.setitem(read.__globals__, 'BACKEND_DIR', tmp_path)
    tests = [f'tests/unit/test_{name}.py' for name in ('direct', 'wrapped', 'other')]

    assert read(['web/config.json'], tests) == set(tests[:2])
    assert read(['web/other.json'], tests) == set()


@pytest.mark.parametrize('graph', ['1', '0'])
@pytest.mark.parametrize(
    'path, reader',
    [
        ('desktop/macos/Desktop/Sources/Onboarding/Removed.swift', 'tests/unit/test_memory_import_static_guards.py'),
        ('desktop/macos/Desktop/Sources/APIClient+New.swift', 'tests/unit/test_desktop_rest_inventory.py'),
        ('desktop/windows/src/renderer/src/lib/apiClient.ts', 'tests/unit/test_windows_rest_inventory.py'),
        ('backend-go/deploy/workerd/values-prod.yaml', 'tests/unit/test_go_runtime_contract.py'),
    ],
)
def test_client_and_deploy_paths_select_their_readers(selector, monkeypatch, path, reader, graph):
    monkeypatch.setenv('BACKEND_UNIT_GRAPH_SELECTION', graph)
    selected, _ = selector['tests_for_changed_paths']([path], selector['all_tests'], max_hops=2)
    assert reader in selected
    assert len(selected) < 10


@pytest.mark.parametrize(
    'path', ['desktop/macos/CHANGELOG.json', 'desktop/macos/Desktop/Tests/A.swift', 'web/admin/package.json']
)
def test_paths_beside_a_scan_or_a_contract_select_nothing(selector, path):
    assert selector['tests_for_changed_paths']([path], selector['all_tests'], allow_full_suite=False)[0] == []


@pytest.mark.parametrize('max_hops', [2, None], ids=['pr', 'merge-group'])
def test_workflow_contract_sees_repository_paths_across_functions(selector, max_hops):
    tests = selector['all_tests']
    select = selector['tests_for_changed_paths']
    for path in ('desktop/macos/scripts/swift-test-suites.sh', 'scripts/pre_push_ci_prediction.py'):
        selected, _ = select([path], tests, max_hops=max_hops)
        assert SELECTED_TEST in selected, path


@pytest.mark.parametrize('max_hops', [2, None], ids=['pr', 'merge-group'])
def test_selector_helper_changes_run_every_test(selector, max_hops):
    tests = selector['all_tests']
    changed = ['backend/scripts/repo_files_read_by_tests.py']
    selected, _ = selector['tests_for_changed_paths'](changed, tests, max_hops=max_hops)
    assert set(selected) == set(tests)


@pytest.mark.parametrize(
    'source',
    [
        'backend/scripts/jobstore_operator/readiness_probe.py',
        'backend/scripts/jobstore_operator/readiness_contract.py',
        'backend/scripts/jobstore_operator/artifact-contract.json',
        'backend/scripts/jobstore_operator/tests/test_readiness_probe.py',
        'backend/scripts/jobstore_operator/tests/fixtures/pod-api-response.json',
    ],
)
def test_operator_changes_select_portable_files_and_retain_generic_guards(selector, source):
    portable = {
        path.relative_to(BACKEND_DIR).as_posix()
        for path in (BACKEND_DIR / 'scripts/jobstore_operator/tests').glob('test_*.py')
    }
    assert 'scripts/jobstore_operator/tests/test_readiness_probe.py' in portable
    assert portable <= set(selector['discover_unit_tests']())
    selected, reason = selector['tests_for_changed_paths']([source], selector['all_tests'])
    assert portable <= set(selected)
    assert len(selected) < 40
    assert 'full backend unit suite' not in reason
    assert 'did not match' not in reason
    assert portable <= set(selector['focused_tests_for_changed_paths']([source], selector['all_tests']))
    if source.endswith('.py'):
        assert 'tests/unit/test_lifecycle_state_table_writers.py' in selected
        assert 'tests/unit/test_reason_label_enums.py' in selected


@pytest.mark.parametrize(
    ('source', 'guardrail'),
    [
        # Area-mapped sources: the import graph is not consulted for them, so the guardrail must be named.
        ('backend/routers/users.py', 'llm_gateway_coverage_guardrails'),
        ('backend/docs/llm/model_endpoint_inventory.yaml', 'llm_gateway_coverage_guardrails'),
        ('backend/utils/batch_pipeline/serving.py', 'reliability_experiment_commit_wake'),
        ('backend/diarizer/batch_pipeline_runtime.py', 'reliability_experiment_commit_wake'),
        ('backend/utils/subscription.py', 'plan_quota_env_retirement'),
        ('backend/deploy/runtime_env/prod.overlay.yaml', 'managed_spend_ledger'),
        ('backend/charts/backend-listen/prod_omi_backend_listen_values.yaml', 'managed_spend_ledger'),
        ('backend/utils/stt/vad.py', 'thread_join_elimination'),
        ('backend/scripts/listen_canary_guard.py', 'verify_backend_release_vector'),
        ('desktop/macos/Desktop/Sources/Chat/New.swift', 'desktop_gemini_attribution'),
        ('desktop/windows/src/renderer/src/new.ts', 'desktop_gemini_attribution'),
    ],
)
def test_a_source_guardrail_runs_on_the_pull_request_that_can_break_it(selector, source, guardrail):
    # SCA-9202: these ran only in the merge queue, where a failure ejects the pull request.
    test = f'tests/unit/test_{guardrail}.py'
    assert test in selector['SOURCE_GUARD_TESTS']
    selected, _ = selector['tests_for_changed_paths']([source], selector['all_tests'], max_hops=2)
    assert test in selected


def test_source_guardrails_exist_and_ignore_test_edits(selector):
    guards = set(selector['SOURCE_GUARD_TESTS'])
    assert guards <= set(selector['all_tests'])
    selected, _ = selector['tests_for_changed_paths'](['backend/' + SELECTED_TEST], selector['all_tests'])
    assert not guards & set(selected)


def test_operator_fixture_cli_selection_matches_portable_discovery(tmp_path):
    changed = tmp_path / 'changed.txt'
    changed.write_text('backend/scripts/jobstore_operator/tests/fixtures/pod-api-response.json\n')
    output = subprocess.run(
        [sys.executable, str(SELECTOR), '--changed-files', str(changed)],
        cwd=BACKEND_DIR,
        check=True,
        capture_output=True,
        text=True,
    )
    portable = {
        path.relative_to(BACKEND_DIR).as_posix()
        for path in (BACKEND_DIR / 'scripts/jobstore_operator/tests').glob('test_*.py')
    }
    assert set(output.stdout.splitlines()) == portable


@pytest.mark.parametrize(
    'source',
    [
        'backend/scripts/integration_canary_controller.py',
        'backend/scripts/integration_canary_metrics.py',
        'backend/scripts/runtime_env_canary_ops.py',
        'backend/scripts/runtime_env_validation/manifest.py',
    ],
)
def test_controller_sources_have_focused_contracts(selector, source):
    all_tests = selector['all_tests']
    selected, reason = selector['tests_for_changed_paths']([source], all_tests)
    assert len(selected) < 40
    assert 'requires the full' not in reason
    assert 'did not match' not in reason
    assert 'tests/unit/test_integration_canary_controller.py' in selected
    assert 'tests/unit/test_integration_canary_workflow.py' in selected
    assert 'tests/unit/test_integration_canary_imports.py' in selected


@pytest.mark.parametrize(
    'broad_source',
    ['backend/scripts/select_backend_unit_tests.py', 'backend/unknown_controller.py', 'backend/tests/unit/conftest.py'],
)
def test_broad_selection_keeps_known_contracts_and_changed_tests(selector, broad_source):
    all_tests = selector['all_tests']
    paths = [broad_source, 'backend/scripts/runtime_env_canary_ops.py', 'backend/' + SELECTED_TEST]
    selected, _ = selector['tests_for_changed_paths'](paths, all_tests)
    assert selected == all_tests  # CI must still retain its broad fallback.
    focused = selector['focused_tests_for_changed_paths'](paths, all_tests)
    assert 'tests/unit/test_integration_canary_workflow.py' in focused
    assert SELECTED_TEST in focused
    assert focused[-1] == SELECTED_TEST  # affected contracts precede changed tests
    assert len(focused) == len(set(focused)) < 40
    assert not any(path.endswith('conftest.py') for path in focused)


def test_focused_cli_emits_lf_and_does_not_weaken_broad_selection(tmp_path):
    changed = tmp_path / 'changed.txt'
    changed.write_text('backend/unknown_controller.py\nbackend/scripts/runtime_env_canary_ops.py\n')
    broad, focused = tmp_path / 'broad.txt', tmp_path / 'focused.txt'
    subprocess.run(
        [
            sys.executable,
            str(SELECTOR),
            '--changed-files',
            str(changed),
            '--output',
            str(broad),
            '--focused-output',
            str(focused),
        ],
        cwd=BACKEND_DIR,
        check=True,
    )
    assert len(broad.read_text().splitlines()) > 40
    assert 'tests/unit/test_integration_canary_workflow.py' in focused.read_text().splitlines()
    assert b'\r' not in focused.read_bytes()


def test_focused_unknown_or_empty_inputs_do_not_expand_to_full_suite(selector):
    all_tests = selector['all_tests']
    assert selector['focused_tests_for_changed_paths']([], all_tests) == []
    for paths in (['backend/unknown_controller.py'], ['backend/tests/unit/removed_test.py']):
        focused = selector['focused_tests_for_changed_paths'](paths, all_tests)
        assert len(focused) < 40
        assert 'tests/unit/removed_test.py' not in focused
        # Existing cross-cutting guards still apply to otherwise unknown Python.
        assert 'tests/unit/test_lifecycle_state_table_writers.py' in focused


@pytest.mark.parametrize(
    'other_paths',
    [
        [],
        [
            'backend/database/conversations.py',
            'backend/docs/feature-flag-registry.md',
            'backend/routers/conversations.py',
            'backend/tests/support/firestore_query_driver_registry.py',
            'backend/tests/unit/test_fsr_wq4_cursor.py',
            'backend/tests/unit/test_home_hidden_run_pagination.py',
        ],
    ],
    ids=['budget-only', 'omi-26193-backend-diff'],
)
def test_list_budget_regressions_run_under_pre_push_cap(selector, other_paths):
    paths = ['backend/utils/other/list_budget.py', *other_paths]
    all_tests = selector['all_tests']
    regressions = {
        'tests/unit/test_pending_bridge_read_budget.py',
        'tests/unit/test_retired_list_projection.py',
    }
    selected, _ = selector['tests_for_changed_paths'](paths, all_tests)
    assert regressions <= set(selected)
    focused = selector['focused_tests_for_changed_paths'](paths, all_tests)
    assert regressions <= set(focused[:40])
    if not other_paths:
        assert len(focused) <= 40


def test_runtime_overlay_selects_direct_and_composed_readers(selector, monkeypatch):
    monkeypatch.setenv('BACKEND_UNIT_GRAPH_SELECTION', '1')
    selected, _ = selector['tests_for_changed_paths'](
        ['backend/deploy/runtime_env/prod.overlay.yaml'], selector['all_tests']
    )
    assert 'tests/unit/test_messaging_modalities.py' in selected
    assert 'tests/unit/test_gpu_fleet_retirement.py' in selected
    assert 'tests/unit/test_backend_import_graph.py' not in selected


@pytest.mark.parametrize('max_hops', [2, None], ids=['pr', 'merge-group'])
def test_runtime_env_changes_select_composed_env_readers(selector, max_hops, monkeypatch):
    monkeypatch.setenv('BACKEND_UNIT_GRAPH_SELECTION', '1')
    # #30572 passed the merge group without running the GPU retirement guard.
    paths = [
        'backend/deploy/runtime_env.yaml',
        'backend/deploy/runtime_env/_base.yaml',
        'backend/deploy/runtime_env/dev.overlay.yaml',
        'backend/tests/unit/test_cloud_run_forbidden_env_deploy.py',
    ]
    selected, _ = selector['tests_for_changed_paths'](paths, selector['all_tests'], max_hops=max_hops)

    assert 'tests/unit/test_gpu_fleet_retirement.py' in selected
    assert len(selected) < len(selector['all_tests'])


@pytest.mark.parametrize(
    'source',
    [
        'backend/deploy/compose_runtime_env.py',
        'backend/deploy/runtime_env/prod.overlay.yaml',
        'backend/scripts/render_backend_runtime_env.py',
        'backend/scripts/render_gke_backend_config.py',
    ],
)
def test_runtime_composition_selects_render_and_binding_contracts(selector, source, monkeypatch):
    # The narrow size bound applies to static contracts alone.
    monkeypatch.setenv('BACKEND_UNIT_GRAPH_SELECTION', '0')
    selected, _ = selector['tests_for_changed_paths']([source], selector['all_tests'])
    assert len(selected) < 40
    assert 'tests/unit/test_cross_service_deploy_contract.py' in selected
    assert 'tests/unit/test_render_backend_runtime_env.py' in selected
    assert 'tests/unit/test_render_gke_backend_config.py' in selected


ISOLATED_ROUTER_TESTS = (
    'tests/unit/test_conversations_date_range_validation.py',
    'tests/unit/test_conversations_merge_duplicate_guard.py',
    'tests/unit/test_dev_api_lock_bypass.py',
    'tests/unit/test_lock_bypass_fixes.py',
    'tests/unit/test_recovery_rule_skip.py',
    'tests/unit/test_client_processing_finalize.py',
    'tests/unit/test_process_conversation_duplicate_capture.py',
)


@pytest.mark.parametrize(
    'source',
    [
        'backend/database/conversations_v3.py',
        'backend/database/conversations_v3_processing.py',
        'backend/database/home_feed_writer.py',
        'backend/database/home_feed_fields.py',
    ],
)
def test_v3_chain_changes_select_isolated_router_tests(selector, source):
    """Pins the #25739 guard: these fresh-loading router tests broke main without the import graph selecting them."""
    assert set(ISOLATED_ROUTER_TESTS) <= set(selector['all_tests'])
    selected, _reason = selector['tests_for_changed_paths']([source], selector['all_tests'])
    assert set(ISOLATED_ROUTER_TESTS) <= set(selected)


@pytest.mark.parametrize(
    ('source', 'regression'),
    [
        ('backend/utils/batch_pipeline/pump.py', 'tests/unit/test_batch_read_origin_thread_hops.py'),
        ('backend/utils/conversations/search.py', 'tests/unit/test_paid_user_conversation_unlock_recovery.py'),
    ],
)
def test_queue_regressions_are_selected_on_the_pr(selector, source, regression):
    selected, _ = selector['tests_for_changed_paths']([source], selector['all_tests'])

    assert regression in selected
    assert len(selected) < len(selector['all_tests'])


@pytest.mark.parametrize(
    ('source', 'regression_test'),
    [
        # #24481/#24493: a chart edit reverted because the max-replacement replay went unselected.
        (
            'backend/charts/batch-pipeline-worker/prod_omi_batch-pipeline-worker_values.yaml',
            'tests/unit/test_batch_pipeline_hpa_max_replay.py',
        ),
        # b7cf37f3/12f0f7ed: a late-sync change reverted because the sync-burst test went unselected.
        ('backend/utils/conversations/v3/late_sync.py', 'tests/unit/test_conversations_v3_sync_burst.py'),
    ],
)
def test_revert_causing_edges_select_their_regression_test(selector, monkeypatch, source, regression_test):
    # Pin the static edge: the import graph must not be what keeps these selected.
    monkeypatch.setenv('BACKEND_UNIT_GRAPH_SELECTION', '0')
    selected, _ = selector['tests_for_changed_paths']([source], selector['all_tests'])

    assert regression_test in selected


@pytest.mark.parametrize(
    ('path', 'audited'),
    [
        ('backend/database/review_changes.py', True),
        ('backend/utils/speaker_learning_jobs.py', True),
        ('backend/routers/a_new_module.py', True),
        ('backend/docs/people-generation-writers.json', True),
        ('backend/charts/pusher/templates/deployment.yaml', False),
        ('app/lib/pages/home/page.dart', False),
    ],
)
def test_a_changed_people_writer_meets_its_audit_before_the_merge_queue(selector, path, audited):
    selected, _ = selector['tests_for_changed_paths']([path], selector['all_tests'])
    assert ('tests/unit/test_people_generation_inventory.py' in selected) is audited


def test_every_audited_people_writer_is_in_the_scope_of_that_rule(selector):
    audited = json.loads((BACKEND_DIR.parent / selector['INVENTORY']).read_text())
    assert audited and all(selector['is_people_writer_audit_path'](key.split(':')[0]) for key in audited)


def test_app_readers_using_os_path_join_are_selected_without_hardcoded_list(selector):
    selected, _ = selector['tests_for_changed_paths'](['app/lib/backend/http/api/audio.dart'], selector['all_tests'])
    assert 'tests/unit/test_audio_merge_tasks.py' in selected
    assert len(selected) < 20
