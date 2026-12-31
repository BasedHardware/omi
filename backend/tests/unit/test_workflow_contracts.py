import importlib.util
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest
import yaml

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _load_script(name: str):
    path = BACKEND_DIR / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load_repo_script(name: str):
    path = BACKEND_DIR.parent / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous
    return module


@pytest.fixture(autouse=True)
def graph_selection_on(monkeypatch):
    # Graph assertions must not depend on the ambient kill switch; tests that
    # exercise the switch set it off explicitly.
    monkeypatch.setenv("BACKEND_UNIT_GRAPH_SELECTION", "1")


@pytest.fixture(scope="module")
def selector_and_all_tests():
    selector = _load_script("select_backend_unit_tests")
    return selector, selector.discover_all_tests()


def test_memory_policy_core_change_selects_inv_mem_guard(selector_and_all_tests):
    """Narrow memory policy PRs always pull INV-MEM guard tests."""
    selector, all_tests = selector_and_all_tests

    selected, reason = selector.tests_for_changed_paths(
        ["backend/utils/memory/chat_memory_adapter.py"],
        all_tests,
    )
    assert "tests/unit/test_inv_mem_1_guard.py" in selected
    assert reason == "selected backend unit tests from changed paths and workflow contracts"


def test_background_task_ratchet_change_selects_the_ratchet(selector_and_all_tests):
    """Any module the ratchet can scan (utils/routers/services top-level dirs)
    selects the background-task ratchet and drain harness (#22198); modules
    outside those directories do not."""
    selector, all_tests = selector_and_all_tests
    ratchet = "tests/unit/test_background_task_ratchet.py"
    harness = "tests/unit/test_revision_drain_harness.py"

    for path in (
        "backend/routers/sync.py",
        "backend/services/users/account_deletion.py",
        "backend/utils/stt/soniox.py",  # transitive closure member, not an AREA seed
        "backend/utils/retrieval/agentic.py",
    ):
        selected, reason = selector.tests_for_changed_paths([path], all_tests)
        assert ratchet in selected and harness in selected, path
        assert reason == "selected backend unit tests from changed paths and workflow contracts"

    # Negatives: narrow-area paths outside the ratchet's scanned directories.
    # (backend/database/_client.py is not a valid negative: almost every test
    # reaches it through the import graph, including the ratchet.)
    for path in ("backend/models/users.py", "backend/database/csat.py"):
        selected, reason = selector.tests_for_changed_paths([path], all_tests)
        assert ratchet not in selected, path
        assert reason == "selected backend unit tests from changed paths and workflow contracts"


GRAPH_REASON_PREFIX = "selected backend unit tests from changed paths, workflow contracts and the import graph"


def test_workflow_contract_sources_select_adjacent_tests(selector_and_all_tests, monkeypatch):
    selector, all_tests = selector_and_all_tests

    # Blanket database/ prefix paths now select through the import graph, and
    # still include their workflow-contract tests (union, never replace).
    graph_cases = {
        "backend/database/memory_vector_repair_outbox_worker.py": "tests/unit/test_vector_repair_outbox_worker.py",
        "backend/database/projection_repair.py": "tests/unit/test_memory_ledger.py",
    }
    full_run_cases = {
        "backend/main.py": "tests/unit/test_vector_repair_outbox_worker.py",
        "backend/utils/executors.py": "tests/unit/test_vector_repair_outbox_worker.py",
    }
    selected_cases = {
        "backend/utils/memory/legacy_backfill.py": "tests/unit/test_ws_c_backfill.py",
        "backend/utils/memory/canonical_memory_adapter.py": "testing/e2e/test_canonical_memory_pipeline.py",
        "backend/routers/conversations.py": "tests/unit/test_conversation_lifecycle_contract.py",
        "backend/services/users/account_deletion.py": "tests/services/users/test_account_deletion.py",
        "backend/routers/sync.py": "tests/unit/test_sync_v2.py",
        "backend/utils/sync/legacy_segment_core.py": "tests/unit/test_sync_v2.py",
        "backend/routers/transcribe.py": "tests/unit/test_listen_pipeline.py",
        "backend/config/prerecorded_stt.py": "tests/unit/test_parakeet_prerecorded.py",
        "backend/config/plan_catalog.json": "tests/unit/test_plan_catalog_contract.py",
        "backend/scripts/generate_plan_catalog.py": "tests/unit/test_plan_catalog_contract.py",
        "backend/scripts/validate-backend-runtime-env.py": "tests/unit/test_backend_runtime_env_validator.py",
        "backend/scripts/runtime_env_capability_contracts.py": "tests/unit/test_pusher_static_capability_admission.py",
        "backend/scripts/firebase_release_probe_token.py": "tests/unit/test_firebase_release_probe_token.py",
        "scripts/voice-provider-probe.sh": "tests/unit/test_voice_provider_probe.py",
        ".github/workflows/desktop_backend_auto_dev.yml": "tests/unit/test_voice_provider_probe.py",
        "backend/charts/pusher/templates/deployment.yaml": "tests/unit/test_rendered_deployment_contract.py",
        ".github/workflows/gcp_backend_pusher.yml": "tests/unit/test_verify_pusher_rollout_budget.py",
        "backend/scripts/pusher_prod_canary.py": "tests/unit/test_pusher_deployment_control_workflow.py",
        "backend/scripts/verify_pusher_rollout_budget.py": "tests/unit/test_verify_pusher_rollout_budget.py",
        "backend/scripts/verify_pusher_live_alert_route.py": "tests/unit/test_verify_pusher_live_alert_route.py",
        "backend/charts/monitoring/live-alert-gate.json": "tests/unit/test_verify_pusher_live_alert_route.py",
        "backend/scripts/validate_rendered_deployment_contract.py": "tests/unit/test_rendered_deployment_contract.py",
        ".github/workflows/gcp_backend_auto_dev.yml": "tests/unit/test_llm_gateway_deploy_contract.py",
        ".github/workflows/gcp_llm_gateway.yml": "tests/unit/test_preflight_cloud_run_deploy.py",
        ".github/workflows/gcp_diarizer.yml": "tests/unit/test_record_seal_cluster_repair_deploy.py",
        "backend/jobs/short_term_lifecycle_worker.py": "tests/unit/test_ws_b_short_term_lifecycle.py",
    }

    for source_path, expected_test in selected_cases.items():
        selected, reason = selector.tests_for_changed_paths([source_path], all_tests)
        assert expected_test in selected, source_path
        assert reason == "selected backend unit tests from changed paths and workflow contracts"

    for source_path, expected_test in full_run_cases.items():
        selected, reason = selector.tests_for_changed_paths([source_path], all_tests)
        assert expected_test in selected, source_path
        assert reason == f"{source_path} requires the full backend unit suite"
        assert selected == all_tests

    for source_path, expected_test in graph_cases.items():
        selected, reason = selector.tests_for_changed_paths([source_path], all_tests)
        assert expected_test in selected, source_path
        assert reason.startswith(GRAPH_REASON_PREFIX), (source_path, reason)
        assert selected != all_tests, source_path

    # Kill switch: graph selection off restores the full-suite fallback.
    monkeypatch.setenv(selector.GRAPH_SELECTION_ENV, "0")
    for source_path in graph_cases:
        selected, reason = selector.tests_for_changed_paths([source_path], all_tests)
        assert reason == f"{source_path} requires the full backend unit suite"
        assert selected == all_tests


@pytest.mark.parametrize(
    'source',
    [
        'backend/charts/backend-secrets/templates/metrics-scrape-token.yaml',
        'backend/charts/backend-secrets/prod_omi_backend_secrets_values.yaml',
        'backend/charts/pusher/templates/podmonitoring.yaml',
        'backend/charts/backend-listen/templates/collector-rbac.yaml',
    ],
)
def test_monitoring_sources_select_scrape_auth_contracts(selector_and_all_tests, source):
    selector, all_tests = selector_and_all_tests
    selected, reason = selector.tests_for_changed_paths([source], all_tests)
    assert 'tests/unit/test_serving_podmonitoring_chart.py' in selected
    assert 'tests/unit/test_backend_secrets_chart.py' in selected
    assert reason == 'selected backend unit tests from changed paths and workflow contracts'


def test_workflow_contract_directory_glob_selects_nested_chart_test(selector_and_all_tests):
    selector, all_tests = selector_and_all_tests

    selected, reason = selector.tests_for_changed_paths(
        ["backend/charts/pusher/templates/deployment.yaml"],
        all_tests,
    )

    assert "tests/unit/test_rendered_deployment_contract.py" in selected
    assert reason == "selected backend unit tests from changed paths and workflow contracts"


@pytest.mark.parametrize(
    'source',
    [
        'backend/charts/batch-pipeline-worker/prod_omi_batch-pipeline-worker_values.yaml',
        'backend/charts/batch-pipeline-worker/values.yaml',
    ],
)
def test_batch_worker_chart_edits_select_the_hpa_replay_pins(selector_and_all_tests, source):
    # A floor or target edit in the worker chart must run the replay tests that pin the live
    # bounds and the queueing witness (#25842 changed the floor without running them).
    selector, all_tests = selector_and_all_tests
    selected, reason = selector.tests_for_changed_paths([source], all_tests)
    assert 'tests/unit/test_batch_pipeline_hpa_capacity_replay.py' in selected
    assert 'tests/unit/test_batch_pipeline_hpa_retune_replay.py' in selected
    assert 'tests/unit/test_batch_pipeline_hpa_max_replay.py' in selected
    assert reason == 'selected backend unit tests from changed paths and workflow contracts'


def test_selector_docs_and_flat_utils_do_not_force_full_suite_via_globs(selector_and_all_tests):
    """Docs/AGENTS skip selection; metrics is not a FULL_RUN_GLOBS hit."""
    selector, all_tests = selector_and_all_tests

    for path in (
        "backend/AGENTS.md",
        "backend/docs/runbooks/resilience-dashboards.md",
    ):
        selected, reason = selector.tests_for_changed_paths([path], all_tests)
        assert selected == [], path
        assert reason == "no backend files changed", (path, reason)

    # Monitoring telemetry contract sources (#9587) select monitoring unit tests.
    selected, reason = selector.tests_for_changed_paths(
        ["backend/charts/monitoring/alerts/resilience.json"],
        all_tests,
    )
    assert "tests/unit/test_monitoring_telemetry_contract.py" in selected
    assert "tests/unit/test_monitoring_alert_rule_contract.py" in selected
    assert "tests/unit/test_journey_observability.py" in selected
    assert "tests/unit/test_verify_pusher_live_alert_route.py" in selected
    assert reason == "selected backend unit tests from changed paths and workflow contracts"

    selected, reason = selector.tests_for_changed_paths(["backend/utils/metrics.py"], all_tests)
    # Not a FULL_RUN_GLOBS path; an unmapped module selects its importers.
    assert reason.startswith(GRAPH_REASON_PREFIX), reason
    assert selected != all_tests
    assert "tests/unit/test_auth_callback_failure_class_cardinality.py" in selected  # imports utils.metrics

    selected, reason = selector.tests_for_changed_paths(["backend/routers/sync.py"], all_tests)
    assert "tests/unit/test_sync_v2.py" in selected
    assert selected != all_tests
    assert reason == "selected backend unit tests from changed paths and workflow contracts"

    for path in ("backend/main.py", "backend/dependencies.py", "backend/utils/executors.py"):
        selected, reason = selector.tests_for_changed_paths([path], all_tests)
        assert selected == all_tests, path
        assert reason == f"{path} requires the full backend unit suite"


def test_absent_unmapped_source_forces_full_suite_even_when_direct_test_changed(selector_and_all_tests):
    """A deleted or not-yet-existing unmapped source cannot be resolved by the
    import graph, so one direct test must not narrow it. (A present unmapped
    module selects its importers; see the utils/metrics.py case above.)"""
    selector, all_tests = selector_and_all_tests

    selected, reason = selector.tests_for_changed_paths(
        [
            "backend/new_unmapped_runtime.py",
            "backend/tests/unit/test_workflow_contracts.py",
        ],
        all_tests,
    )

    assert selected == all_tests
    assert reason == "backend/new_unmapped_runtime.py did not match a backend test-selection contract"


def test_mapped_source_with_direct_test_remains_narrow(selector_and_all_tests):
    selector, all_tests = selector_and_all_tests

    selected, reason = selector.tests_for_changed_paths(
        [
            "backend/routers/sync.py",
            "backend/tests/unit/test_sync_v2.py",
        ],
        all_tests,
    )

    assert "tests/unit/test_sync_v2.py" in selected
    assert selected != all_tests
    assert reason == "selected backend unit tests from changed paths and workflow contracts"


def test_location_context_paths_select_their_focused_privacy_regressions(selector_and_all_tests):
    selector, all_tests = selector_and_all_tests

    for source_path in (
        "backend/models/chat.py",
        "backend/models/geolocation.py",
        "backend/utils/llm/chat.py",
        "backend/utils/retrieval/agentic.py",
        "backend/utils/retrieval/graph.py",
        "backend/utils/retrieval/chat_mount.py",
    ):
        selected, reason = selector.tests_for_changed_paths([source_path], all_tests)
        assert "tests/unit/test_city_prompt_context.py" in selected, source_path
        assert "tests/unit/test_chat_async_offload.py" in selected, source_path
        assert "tests/unit/test_prompt_metadata_safety.py" in selected, source_path
        assert selected != all_tests, source_path
        assert reason.startswith("selected backend unit tests from changed paths"), source_path


def test_csat_surface_paths_select_their_focused_contracts(selector_and_all_tests):
    selector, all_tests = selector_and_all_tests

    for source_path in ("backend/database/csat.py", "backend/routers/csat.py"):
        selected, reason = selector.tests_for_changed_paths([source_path], all_tests)
        assert "tests/unit/test_csat.py" in selected, source_path
        assert "tests/unit/test_desktop_rest_inventory.py" in selected, source_path
        assert selected != all_tests, source_path
        assert reason.startswith("selected backend unit tests from changed paths"), source_path


def test_query_guard_paths_select_firestore_shape_guard_tests(selector_and_all_tests):
    selector, all_tests = selector_and_all_tests

    guard_tests = {
        "tests/unit/test_firestore_query_shapes.py",
        "tests/unit/test_firestore_index_rules.py",
        "tests/unit/test_firestore_shape_recorder.py",
    }
    for source_path in ("backend/database/users.py", "backend/database/csat.py"):
        selected, reason = selector.tests_for_changed_paths([source_path], all_tests)
        assert guard_tests <= set(selected), source_path
        assert selected != all_tests, source_path
        assert reason.startswith("selected backend unit tests from changed paths"), source_path
    # A manifest-only change must also run the shape guard: an index added to
    # serve a ledgered gap has to prune the now-stale ledger row before merge,
    # not fail on main after the change lands (Codex review r4144046082).
    selected, reason = selector.tests_for_changed_paths(["firestore.indexes.json"], all_tests)
    assert "tests/unit/test_firestore_query_shapes.py" in selected
    assert selected != all_tests
    assert reason == "selected backend unit tests from changed paths and workflow contracts"


def test_regular_conversations_path_selects_its_importers(selector_and_all_tests, monkeypatch):
    selector, all_tests = selector_and_all_tests

    selected, reason = selector.tests_for_changed_paths(["backend/database/conversations.py"], all_tests)
    assert reason.startswith(GRAPH_REASON_PREFIX), reason
    assert selected != all_tests
    # A direct importer and a conftest-free router test that loads it transitively.
    assert "tests/unit/test_conversation_lifecycle_contract.py" in selected

    monkeypatch.setenv(selector.GRAPH_SELECTION_ENV, "off")
    selected, reason = selector.tests_for_changed_paths(["backend/database/conversations.py"], all_tests)
    assert selected == all_tests
    assert reason == "backend/database/conversations.py requires the full backend unit suite"


def test_removed_test_forces_full_discovered_suite(selector_and_all_tests):
    selector, all_tests = selector_and_all_tests

    selected, reason = selector.tests_for_changed_paths(
        ["backend/tests/unit/test_removed_contract.py"],
        all_tests,
    )

    assert selected == all_tests
    assert reason == "backend/tests/unit/test_removed_contract.py was removed or is outside backend test discovery"


def test_every_external_workflow_contract_source_applies_to_backend_unit_prs():
    contracts = json.loads((BACKEND_DIR / "testing/workflow_contracts.json").read_text(encoding="utf-8"))
    workflow_text = (BACKEND_DIR.parent / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8")

    external_sources = {
        source
        for workflow in contracts["workflows"]
        for source in workflow.get("sources", [])
        if not source.startswith("backend/")
    }
    scope = runpy.run_path(str(BACKEND_DIR.parent / ".github/actions/ci-tier/backend_unit_scope.py"))
    triggers = scope["workflow_paths"](workflow_text, "push") + [scope["FLUTTER_BACKEND_CLIENT_PATH"]]
    missing = {
        source
        for source in external_sources
        if not any(
            source == trigger
            or (trigger.endswith("/**") and source.startswith(trigger[:-2]))
            or ("*" not in source and PurePosixPath(source).match(trigger))
            for trigger in triggers
        )
    }

    assert missing == set()


@pytest.mark.parametrize(
    ('changed_path', 'inventory'),
    [
        # #27946: this edit passed pull-request CI without the Flutter inventory,
        # then failed it in the merge queue and evicted every group behind it.
        ('app/lib/backend/http/api/payment.dart', 'tests/unit/test_flutter_rest_inventory.py'),
        ('backend/docs/api/dream-openapi.json', 'tests/unit/test_flutter_rest_inventory.py'),
        ('desktop/macos/Desktop/Sources/APIClient.swift', 'tests/unit/test_desktop_rest_inventory.py'),
        (
            'desktop/macos/Desktop/Sources/Services/APIClient/APIClient+Apps.swift',
            'tests/unit/test_desktop_rest_inventory.py',
        ),
        ('desktop/windows/src/api/client.ts', 'tests/unit/test_windows_rest_inventory.py'),
    ],
)
def test_client_rest_call_site_selects_its_inventory(selector_and_all_tests, changed_path, inventory):
    selector, all_tests = selector_and_all_tests

    selected, _ = selector.tests_for_changed_paths([changed_path], all_tests)

    assert inventory in selected
    assert selected != all_tests


def test_every_rest_inventory_runs_when_the_app_client_spec_changes(selector_and_all_tests):
    """Each `*_rest_inventory.py` checks a client tree against the app-client spec.

    A new inventory must join a workflow contract, or its client tree and the
    spec it reads can drift with no pull-request run, as #27946 did.
    """
    selector, all_tests = selector_and_all_tests
    inventories = {test for test in all_tests if re.fullmatch(r'tests/unit/test_\w+_rest_inventory\.py', test)}

    selected, _ = selector.tests_for_changed_paths(['docs/api-reference/app-client-openapi.json'], all_tests)

    assert len(inventories) >= 3
    assert inventories <= set(selected)
    assert selected != all_tests

    # The spec alone is not enough: each inventory also declares the client tree it reads.
    specs = {'docs/api-reference/app-client-openapi.json', 'backend/docs/api/dream-openapi.json'}
    for inventory in inventories:
        trees = {
            source
            for contract in selector.load_workflow_contracts()
            if inventory in (contract.get('tests') or [])
            for source in contract.get('sources') or []
            if source not in specs
        }
        assert trees, f'{inventory} has no workflow contract for its client call-site tree'


def test_registered_deployment_workflows_have_exact_discovered_tests(selector_and_all_tests):
    selector, all_tests = selector_and_all_tests
    registry = json.loads(selector.RUNTIME_IMAGES_PATH.read_text(encoding='utf-8'))
    contracts = selector.load_workflow_contracts()

    assert selector.deployment_workflow_contract_errors(registry, contracts, all_tests) == []


@pytest.mark.parametrize('registration', ['image', 'service'])
@pytest.mark.parametrize('sources', [[], ['.github/workflows/**'], ['.github/workflows/new_*.yml']])
def test_new_deployment_workflow_requires_exact_mapping(selector_and_all_tests, registration, sources):
    selector, all_tests = selector_and_all_tests
    path = '.github/workflows/new_deploy.yml'
    registry = {'images': [], 'services': {}}
    if registration == 'image':
        registry['images'].append({'deployment_workflows': [path]})
    else:
        registry['services']['new-service'] = {'current_deploy': [path, 'backend/deploy/new-service.yaml']}
    contracts = [{'sources': sources, 'tests': ['tests/unit/test_workflow_contracts.py']}]

    assert selector.deployment_workflow_contract_errors(registry, contracts, all_tests) == [
        f'{path}: registered deployment workflow has no exact-path workflow contract'
    ]


@pytest.mark.parametrize(
    'targets', [[], ['tests/unit/test_nonexistent_deploy.py'], ['tests/integration/test_deploy.py']]
)
def test_deployment_workflow_exact_mapping_requires_discovered_target(selector_and_all_tests, targets):
    selector, all_tests = selector_and_all_tests
    path = '.github/workflows/gcp_diarizer.yml'
    registry = {'images': [{'deployment_workflows': [path]}], 'services': {}}
    contracts = [
        {'sources': [path], 'tests': targets},
        # A broad contract selecting a real test cannot repair an empty exact entry.
        {'sources': ['.github/workflows/**'], 'tests': ['tests/unit/test_workflow_contracts.py']},
    ]

    assert selector.deployment_workflow_contract_errors(registry, contracts, all_tests) == [
        f'{path}: exact-path workflow contracts select no existing discovered backend tests'
    ]
    contracts[0]['tests'] = ['tests/unit/test_workflow_contracts.py']
    assert selector.deployment_workflow_contract_errors(registry, contracts, all_tests) == []


@pytest.mark.parametrize('registration', ['image', 'service'])
def test_renamed_deployment_workflow_rejects_stale_registry_and_catalog(
    selector_and_all_tests, monkeypatch, tmp_path, registration
):
    selector, all_tests = selector_and_all_tests
    monkeypatch.setattr(selector, 'REPO_DIR', tmp_path)
    path = '.github/workflows/deploy.yml'
    workflow = tmp_path / path
    workflow.parent.mkdir(parents=True)
    workflow.write_text('jobs: {}\n', encoding='utf-8')
    registry = {'images': [], 'services': {}}
    if registration == 'image':
        registry['images'].append({'deployment_workflows': [path]})
    else:
        registry['services']['service'] = {'current_deploy': [path]}
    contracts = [{'sources': [path], 'tests': ['tests/unit/test_workflow_contracts.py']}]
    assert selector.deployment_workflow_contract_errors(registry, contracts, all_tests) == []

    workflow.rename(workflow.with_name('renamed_deploy.yml'))
    assert selector.deployment_workflow_contract_errors(registry, contracts, all_tests) == [
        f'{path}: registered deployment workflow does not exist; update registry and exact mapping'
    ]


@pytest.mark.parametrize('mode', ['--all', '--changed-files', '--from-test-list', '--check-deployment-contracts'])
def test_selector_cli_fails_before_emitting_tests_for_unmapped_deployment(
    selector_and_all_tests, monkeypatch, tmp_path, capsys, mode
):
    selector, _ = selector_and_all_tests
    registry = json.loads(selector.RUNTIME_IMAGES_PATH.read_text(encoding='utf-8'))
    registry['images'].append({'deployment_workflows': ['.github/workflows/new_deploy.yml']})
    registry_path = tmp_path / 'runtime_images.json'
    registry_path.write_text(json.dumps(registry), encoding='utf-8')
    monkeypatch.setattr(selector, 'RUNTIME_IMAGES_PATH', registry_path)
    argv = ['select_backend_unit_tests.py', mode]
    if mode in ('--changed-files', '--from-test-list'):
        inputs = tmp_path / 'inputs.txt'
        inputs.write_text('backend/runtime_images.json\n', encoding='utf-8')
        argv.append(str(inputs))
    monkeypatch.setattr(sys, 'argv', argv)

    with pytest.raises(SystemExit, match='new_deploy.yml: registered deployment workflow has no exact-path'):
        selector.main()
    assert capsys.readouterr().out == ''


def test_deployment_inventory_and_selector_changes_select_coverage_guard(selector_and_all_tests):
    selector, all_tests = selector_and_all_tests
    for path in ('backend/runtime_images.json', 'backend/scripts/select_backend_unit_tests.py'):
        selected, _ = selector.tests_for_changed_paths([path], all_tests)
        assert 'tests/unit/test_workflow_contracts.py' in selected

    selected, _ = selector.tests_for_changed_paths(['backend/scripts/prepare_backend_unit_shards.sh'], all_tests)
    assert 'tests/unit/test_workflow_contracts.py' in selected
    assert 'tests/unit/test_backend_unit_sharding.py' in selected


def test_backend_unit_ci_runner_stays_in_ci_while_pre_push_keeps_its_budget():
    """#9440: CI is full-suite authority; push latency must remain bounded."""
    repo = BACKEND_DIR.parent
    workflow_text = (repo / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8")
    pre_push = (repo / "scripts/pre-push").read_text(encoding="utf-8")
    runner = (BACKEND_DIR / "scripts/run-unit-ci.sh").read_text(encoding="utf-8")

    assert "scripts/run-unit-ci.sh --changed-files" in workflow_text
    assert "scripts/run-unit-ci.sh --all" in workflow_text
    assert "backend/scripts/run-unit-ci.sh" not in pre_push
    assert "backend/scripts/needs-typecheck.sh" in pre_push
    # The runner parses its argv into named variables before this call; the
    # pin is that the changed-files diff still feeds the typecheck boundary.
    assert '"$SCRIPT_DIR/needs-typecheck.sh" "$changed_files_arg"' in runner
    assert 'PRE_PUSH_MAX_BACKEND_UNIT_TEST_FILES:-40' in pre_push
    assert "pre-push is intentionally a bounded local-feedback gate" in pre_push
    assert 'BACKEND_FAST_UNIT_WARN_SECONDS="0.1"' in runner
    assert 'BACKEND_FAST_UNIT_FAIL_SECONDS="1.0"' in runner
    # Timing guards fail only pull_request runs; merge_group, main push and nightly report them.
    assert "BACKEND_UNIT_TIMING_ENFORCE: ${{ github.event_name == 'pull_request' && '1' || '0' }}" in workflow_text


def test_expensive_pr_contracts_cancel_only_superseded_pull_request_runs():
    repo = BACKEND_DIR.parent
    # backend-unit-tests (2026-10-21 runner economy, named by David): PR runs
    # still cancel that PR's older run, but main pushes share one ref-keyed
    # group with cancel-in-progress false — the running suite finishes and
    # only the newest pending main SHA runs next, so a merge burst no longer
    # queues a full superseded suite per intermediate SHA. A manual run on a
    # branch shares that branch's PR group (SCA-9202); one on main keeps a
    # per-run group so it can never evict a pending push run.
    backend_unit_tests = (repo / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8")
    assert "concurrency:" in backend_unit_tests
    assert "group: backend-unit-tests-${{ github.event_name == 'pull_request'" in backend_unit_tests
    assert "format('pr-{0}', github.event.pull_request.number)" in backend_unit_tests
    assert (
        "|| (github.event_name == 'push' && github.ref)"
        " || (github.event_name == 'workflow_dispatch' && github.ref != 'refs/heads/main'"
        " && format('dispatch-{0}', github.ref_name)) || format('run-{0}', github.run_id) }}-" in backend_unit_tests
    )
    assert (
        "group: backend-unit-tests-${{ github.event_name == 'pull_request' && format('pr-{0}', github.event.pull_request.number)"
        in backend_unit_tests
    )
    assert (
        "cancel-in-progress: ${{ github.event_name == 'pull_request' || (github.event_name == 'workflow_dispatch'"
        " && github.ref != 'refs/heads/main' && inputs.nightly_main_sha == '') }}" in backend_unit_tests
    )
    # openapi-contract keeps per-run manual isolation: its runs are cheap and
    # path-filtered, and its pending-run accounting is not release evidence.
    openapi_contract = (repo / ".github/workflows/openapi-contract.yml").read_text(encoding="utf-8")
    assert "concurrency:" in openapi_contract
    assert "group: openapi-contract-${{ github.event_name == 'pull_request'" in openapi_contract
    assert "format('pr-{0}', github.event.pull_request.number)" in openapi_contract
    assert "format('run-{0}', github.run_id)" in openapi_contract
    assert "cancel-in-progress: true" in openapi_contract


def test_backend_unit_suite_is_sharded_with_a_literal_gate_and_budget():
    """The suite is per-file pytest process bound; CI sizes its guarded matrix.

    Measured 2026-09-10 (run 34430370667): 1126 files each in its own pytest
    session cost 19m18s of a 21m53s run while only two files exceeded 4.5s of
    test time, and sharing processes across files is blocked by dense
    sys.modules contamination (see the BACKEND_PYTEST_PARALLEL_SESSION
    measurement in backend/test.sh). Eligible PRs use weighted LPT to choose
    the smallest shard count with a 40% cushion under the existing wall budget,
    for a full run too; main pushes keep eight. The weighted partitions still cover the selected
    file list exactly, and the literal-named gate preserves the required check.
    """
    repo = BACKEND_DIR.parent
    workflow = (repo / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8")
    runner = (BACKEND_DIR / "scripts/run-unit-ci.sh").read_text(encoding="utf-8")

    assert "shard: ${{ fromJSON(needs.ci-tier.outputs.unit_shards) }}" in workflow
    jobs = yaml.safe_load(workflow)["jobs"]
    full, capped = jobs["backend-unit-shard"], jobs["backend-unit-shard-pr"]
    assert (full["strategy"]["max-parallel"], capped["strategy"]["max-parallel"]) == (8, 2)
    # The capped job differs only in who runs it and how many shards run at once.
    for field in ("name", "needs", "runs-on", "timeout-minutes", "steps"):
        assert full[field] == capped[field], field
    assert full["strategy"]["matrix"] == capped["strategy"]["matrix"]
    assert "name: Backend unit shard ${{ matrix.shard }}/${{ needs.ci-tier.outputs.unit_shard_count }}" in workflow
    assert "fetch-depth: ${{ needs.ci-tier.outputs.unit_history_required == 'true' && '0' || '1' }}" in workflow
    assert "unit_history_required: ${{ steps.unit-shards.outputs.history_required }}" in workflow
    assert "unit_artifact_attempt: ${{ github.run_attempt }}" in workflow
    assert "name: backend-unit-changed-files-${{ github.run_id }}-${{ github.run_attempt }}" in workflow
    assert (
        "name: backend-unit-changed-files-${{ github.run_id }}-${{ needs.ci-tier.outputs.unit_artifact_attempt }}"
        in workflow
    )
    assert "actions/upload-artifact@v7" in workflow
    assert "actions/download-artifact@v8" in workflow
    assert "BACKEND_UNIT_SHARD_TARGET_FRACTION: \"0.6\"" in workflow
    assert 'BACKEND_UNIT_STEP_BUDGET_SECONDS: "1200"' in workflow
    assert "backend unit shard wall: ${elapsed}s" in workflow
    # The gate keeps the exact check name and fails closed on any shard or
    # guardrail result that is not a plain success.
    assert "name: Backend unit suite" in workflow
    assert (
        "needs: [ci-tier, backend-unit-shard, backend-unit-shard-pr, backend-unit-guardrails, hermetic-e2e]" in workflow
    )
    assert 'if [ "$SHARD_RESULT" != "success" ]' in workflow
    # Guardrails are required on merge groups, main and nightly; a pull request
    # must report them skipped, never silently green.
    assert 'guardrails_required=success' in workflow
    assert 'if [ "$GUARDRAILS_RESULT" != "$guardrails_required" ]' in workflow
    assert '::notice title=Heavy CI deferred::' in workflow
    assert 'echo "Heavy CI deferred: $notice" >> "$GITHUB_STEP_SUMMARY"' in workflow
    assert 'guardrails_required=skipped' in workflow
    # The shared planner deals the deterministic selection heaviest-first
    # (measured weights) to the least loaded shard (PR #23767: round-robin left
    # walls 433-754s); ties use file count, then one-based shard index.
    sharding = (BACKEND_DIR / "scripts/backend_unit_sharding.py").read_text(encoding="utf-8")
    prepare = (repo / "backend/scripts/prepare_backend_unit_shards.sh").read_text(encoding="utf-8")
    assert "backend_unit_sharding.py" in runner
    assert "backend_unit_shard_weights.tsv" in sharding
    assert (BACKEND_DIR / "scripts/backend_unit_shard_weights.tsv").is_file()
    assert "key=lambda index: (loads[index], counts[index], index)" in sharding
    assert "assigned[path] = target" in sharding
    assert "FULL_CI" not in prepare
    assert 'target_met="$(python3 -c' in prepare


@pytest.mark.parametrize(
    ("full_ci", "changed_path", "expected_shard_count", "expected_history"),
    [
        ("false", "backend/tests/unit/test_backend_unit_sharding.py", 1, "false"),
        ("false", "backend/tests/unit/test_audio_fleet_helm.py", 1, "true"),
        ("false", "backend/tests/unit/test_capture_window_resolution_r4.py", 1, "true"),
        # The tier no longer reaches the planner: a same-repository PR is sized like a fork PR.
        ("true", "backend/tests/unit/test_backend_unit_sharding.py", 1, "false"),
    ],
)
def test_backend_unit_pr_shards_follow_the_selection_on_every_tier(
    tmp_path, full_ci, changed_path, expected_shard_count, expected_history
):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    backend_scripts = repo / "backend/scripts"
    backend_scripts.mkdir(parents=True)
    (repo / "backend/tests").mkdir(parents=True)
    os.symlink(BACKEND_DIR / "tests/unit", repo / "backend/tests/unit")
    changed_files = repo / "scripts/changed-files"
    changed_files.write_text(
        f"#!/usr/bin/env bash\nprintf '%s\\n' '{changed_path}'\n",
        encoding="utf-8",
    )
    changed_files.chmod(0o755)
    for name in (
        "select_backend_unit_tests.py",
        "backend_unit_sharding.py",
        "backend_unit_shard_weights.tsv",
        "needs-typecheck.sh",
    ):
        os.symlink(BACKEND_DIR / "scripts" / name, backend_scripts / name)

    runner_temp = tmp_path / "runner"
    output = tmp_path / "github-output"
    result = subprocess.run(
        ["bash", str(BACKEND_DIR / "scripts/prepare_backend_unit_shards.sh")],
        cwd=repo,
        env={
            **os.environ,
            "APPLIES": "true",
            "BASE_REF": "main",
            "BACKEND_UNIT_GRAPH_SELECTION": "1",
            "FULL_CI": full_ci,
            "GITHUB_OUTPUT": str(output),
            "RUNNER_TEMP": str(runner_temp),
            "UNIT_MODE": "pr",
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    outputs = output.read_text(encoding="utf-8")
    expected_shards = "[" + ",".join(str(index) for index in range(1, expected_shard_count + 1)) + "]"
    assert f"shard_count={expected_shard_count}" in outputs
    assert f"shards={expected_shards}" in outputs
    assert f"history_required={expected_history}" in outputs
    assert (runner_temp / "backend-unit-selection/changed-files.txt").read_text().strip() == (changed_path)


def test_backend_unit_full_suite_uses_the_planned_shard_count(tmp_path):
    output = tmp_path / "github-output"
    one_core = tmp_path / "bin"
    one_core.mkdir()
    (one_core / "getconf").write_text("#!/bin/sh\necho 1\n", encoding="utf-8")
    (one_core / "getconf").chmod(0o755)
    result = subprocess.run(
        ["bash", str(BACKEND_DIR / "scripts/prepare_backend_unit_shards.sh")],
        cwd=BACKEND_DIR.parent,
        env={
            **os.environ,
            "GITHUB_OUTPUT": str(output),
            "PATH": f"{one_core}{os.pathsep}{os.environ['PATH']}",
            "RUNNER_TEMP": str(tmp_path),
            "UNIT_MODE": "all",
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    assert outputs["mode"] == "all"
    assert outputs["has_changed_files"] == "false"
    assert outputs["history_required"] == "true"
    count = int(outputs["shard_count"])
    assert outputs["shards"] == "[" + ",".join(str(index) for index in range(1, count + 1)) + "]"
    # The planner runs on a one-core runner and once planned with its own core count, which always asked for
    # all eight.
    assert 2 <= count < 8
    assert '"target_met":true' in result.stdout


def test_backend_unit_merge_group_uses_exact_head_diff_and_dynamic_matrix(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    backend_scripts = repo / "backend/scripts"
    backend_scripts.mkdir(parents=True)
    (repo / "backend/tests").mkdir(parents=True)
    os.symlink(BACKEND_DIR / "tests/unit", repo / "backend/tests/unit")
    changed_files = repo / "scripts/changed-files"
    changed_files.write_text(
        "#!/usr/bin/env bash\nprintf '%s\\n' \"$@\" > \"$CHANGED_ARGS_FILE\"\n"
        "printf '%s\\n' 'backend/tests/unit/test_backend_unit_sharding.py'\n",
        encoding="utf-8",
    )
    changed_files.chmod(0o755)
    for name in (
        "select_backend_unit_tests.py",
        "backend_unit_sharding.py",
        "backend_unit_shard_weights.tsv",
        "needs-typecheck.sh",
    ):
        os.symlink(BACKEND_DIR / "scripts" / name, backend_scripts / name)

    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-m",
            "base",
        ],
        check=True,
    )
    base = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-m",
            "merge group head",
        ],
        check=True,
    )
    head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

    runner_temp = tmp_path / "runner"
    output = tmp_path / "github-output"
    args_file = tmp_path / "changed-files-args"
    result = subprocess.run(
        ["bash", str(BACKEND_DIR / "scripts/prepare_backend_unit_shards.sh")],
        cwd=repo,
        env={
            **os.environ,
            "APPLIES": "true",
            "BACKEND_UNIT_GRAPH_SELECTION": "1",
            "CHANGED_ARGS_FILE": str(args_file),
            "FULL_CI": "false",
            "GITHUB_OUTPUT": str(output),
            "RUNNER_TEMP": str(runner_temp),
            "UNIT_GROUP_BASE": base,
            "UNIT_GROUP_HEAD": head,
            "UNIT_MODE": "merge_group",
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    outputs = output.read_text(encoding="utf-8")
    assert "mode=merge_group" in outputs
    assert "shard_count=1" in outputs
    assert "shards=[1]" in outputs
    assert args_file.read_text(encoding="utf-8").splitlines() == [base, head]
    assert (runner_temp / "backend-unit-selection/changed-files.txt").read_text().strip() == (
        "backend/tests/unit/test_backend_unit_sharding.py"
    )


def test_backend_test_runner_defaults_python_to_utf8():
    runner = (BACKEND_DIR / "test.sh").read_text(encoding="utf-8")
    utf8_export = 'export PYTHONUTF8="${PYTHONUTF8:-1}"'

    assert utf8_export in runner
    assert runner.index(utf8_export) < runner.index('PYTHON_BIN="${PYTHON:-}"')


def test_pre_push_requires_backend_python_lazily():
    pre_push = (BACKEND_DIR.parent / "scripts/pre-push").read_text(encoding="utf-8")
    setup_prefix = pre_push[: pre_push.index("run_step()")]

    assert "require_backend_python()" in setup_prefix
    assert 'if [[ ! -x "$BACKEND_PYTHON" ]]' not in setup_prefix
    for function_name in (
        "check_backend_runtime_env_if_needed",
        "check_backend_typecheck_if_needed",
        "check_backend_unit_tests_if_needed",
        "check_openapi_contract_if_needed",
    ):
        function_start = pre_push.index(f"{function_name}()")
        function_end = pre_push.find("\n}\n", function_start)
        assert "require_backend_python" in pre_push[function_start:function_end], function_name


def test_pre_push_selects_release_guard_and_focused_test_for_release_contract_changes():
    """The fast lane catches qualification guard drift without cloning the backend suite."""
    pre_push = (BACKEND_DIR.parent / "scripts/pre-push").read_text(encoding="utf-8")
    function_start = pre_push.index("check_release_process_guards_if_needed()")
    function_end = pre_push.index("\n}\n", function_start)
    guard = pre_push[function_start:function_end]

    assert ".github/scripts/check-release-process-guards.py" in guard
    assert "scripts/run-release-process-guards.sh" in guard
    assert "tests/unit/test_desktop_release_scripts.py" in guard
    assert "bash scripts/run-release-process-guards.sh" in guard
    assert "BACKEND_UNIT_TEST_FILE_LIST" in guard


def test_pre_push_runs_each_named_check_phase_once():
    pre_push = (BACKEND_DIR.parent / "scripts/pre-push").read_text(encoding="utf-8")
    check_calls = re.findall(r"^run_step (check_[A-Za-z0-9_]+)$", pre_push, flags=re.MULTILINE)
    duplicates = sorted({name for name in check_calls if check_calls.count(name) > 1})

    assert duplicates == []


def test_shared_change_detection_and_backend_isolation_are_ci_wired():
    repo = BACKEND_DIR.parent
    detect_changes = (repo / ".github/actions/detect-changes/action.yml").read_text(encoding="utf-8")
    manifest = (repo / ".github/checks-manifest.yaml").read_text(encoding="utf-8")
    backend_checks = (repo / ".github/workflows/backend-checks.yml").read_text(encoding="utf-8")
    repo_checks = (repo / ".github/workflows/repo-checks.yml").read_text(encoding="utf-8")
    desktop_checks = (repo / ".github/workflows/desktop-checks.yml").read_text(encoding="utf-8")

    swift_test_suites = (repo / "desktop/macos/scripts/swift-test-suites.sh").read_text(encoding="utf-8")
    pre_push = (repo / "scripts/pre-push").read_text(encoding="utf-8")

    assert 'DIFF_SPEC="$DIFF_BASE...HEAD"' in detect_changes
    assert 'DIFF_SPEC="$DIFF_BASE..HEAD"' in detect_changes
    assert 'FILES=$(scripts/changed-files "$DIFF_SPEC")' in detect_changes
    assert "has_backend_isolation_gate" in detect_changes
    assert "has_desktop_rust" not in desktop_checks
    assert "scan_import_time_side_effects.py" in manifest
    assert "check_module_stub_pollution.py" in manifest
    assert '"--check-allowlist-monotonic", "{base}"' in manifest
    assert "backend/dependencies.py" in manifest
    assert "unmanaged_thread_offload" in manifest
    assert "scan_import_time_side_effects.py" not in backend_checks
    assert "check_module_stub_pollution.py" not in backend_checks
    assert "run_checks.py --lane ci" in repo_checks
    assert 'BASE_REMOTE="${PRE_PUSH_BASE_REMOTE:-origin}"' in pre_push
    assert 'scripts/changed-files "$DIFF_BASE" "$local_oid"' in pre_push
    assert "scripts/pr-preflight --lane local" in pre_push
    assert "backend/scripts/run-unit-ci.sh" not in pre_push
    assert 'PRE_PUSH_MAX_BACKEND_UNIT_TEST_FILES:-40' in pre_push
    assert "scan_import_time_side_effects.py" not in pre_push
    assert "check_module_stub_pollution.py" not in pre_push
    assert "check_desktop_test_quality.py" in manifest
    assert 'python3 "$SCRIPT_DIR/check_desktop_test_quality.py"' in swift_test_suites
    assert 'if [ -z "${OMI_SWIFT_TEST_DISCOVERY_ROOT:-}" ]; then' in swift_test_suites


@pytest.mark.parametrize('filename', ['backend-checks.yml', 'repo-checks.yml'])
def test_backend_static_contract_job_uses_the_pinned_backend_environment(filename):
    repo = BACKEND_DIR.parent
    workflow = (repo / '.github/workflows' / filename).read_text(encoding='utf-8')
    pre_deploy = (BACKEND_DIR / 'scripts/pre-deploy-check.sh').read_text(encoding='utf-8')

    assert 'uses: actions/setup-python@v6' in workflow
    assert 'uses: astral-sh/setup-uv@6ee6290f1cbc4156c0bdd66691b2c144ef8df19a' in workflow
    assert 'uv pip sync pylock.toml --system' in workflow
    assert 'backend/scripts/pre-deploy-check.sh' in workflow
    assert 'python3 -m pip install' not in pre_deploy
    assert "python3 -c 'import pytest, yaml'" in pre_deploy


def _github_jobs(workflow_text: str) -> dict[str, str]:
    """Map top-level GitHub Actions job ids to their YAML bodies."""
    match = re.search(r"^jobs:\n", workflow_text, re.MULTILINE)
    assert match is not None
    body = workflow_text[match.end() :]
    tokens = re.split(r"^(  [A-Za-z0-9_-]+:)\n", body, flags=re.MULTILINE)
    jobs: dict[str, str] = {}
    index = 1
    while index < len(tokens):
        job_id = tokens[index].strip()[:-1]
        job_body = tokens[index + 1] if index + 1 < len(tokens) else ""
        jobs[job_id] = job_body
        index += 2
    return jobs


def test_mobile_generated_files_only_run_for_codegen_or_localization_changes():
    repo = BACKEND_DIR.parent
    mobile_checks = (repo / '.github/workflows/mobile-app-checks.yml').read_text(encoding='utf-8')
    jobs = _github_jobs(mobile_checks)
    generated = jobs["generated-files"]
    android = jobs["android-compile-smoke"]
    changes = jobs["changes"]
    resolver = _load_repo_script("pre_push_ci_prediction")

    regular_dart = "app/lib/utils/date_formats.dart"
    regular_plan = resolver.resolve_impact(
        [regular_dart],
        read_text=lambda path: {regular_dart: "class DateFormats {}"}.get(path),
    )
    regular_outputs = resolver.github_outputs(regular_plan)
    assert regular_outputs["has_app_codegen"] == "false"
    assert regular_outputs["has_app_l10n"] == "false"
    assert regular_outputs["has_flutter_generated"] == "false"

    asset_plan = resolver.resolve_impact(["app/assets/icons/omi.png"])
    asset_outputs = resolver.github_outputs(asset_plan)
    assert asset_outputs["has_app_codegen"] == "true"
    assert asset_outputs["has_flutter_generated"] == "true"

    assert "needs.changes.outputs.has_flutter_generated == 'true'" in generated
    assert "HAS_APP_CODEGEN: ${{ needs.changes.outputs.has_app_codegen }}" in generated
    assert "HAS_APP_L10N: ${{ needs.changes.outputs.has_app_l10n }}" in generated
    assert 'fetch-depth: 1' in generated
    assert 'fetch-depth: 1' in android
    assert 'fetch-depth: 0' in changes


def test_mobile_jobs_share_the_repository_flutter_toolchain_pin():
    repo = BACKEND_DIR.parent
    mobile_checks = (repo / ".github/workflows/mobile-app-checks.yml").read_text(encoding="utf-8")
    repo_checks = (repo / ".github/workflows/repo-checks.yml").read_text(encoding="utf-8")

    pinned_version = re.search(r"flutter-version:\s*([^\s#]+)", repo_checks)
    assert pinned_version is not None
    pinned = f"flutter-version: {pinned_version.group(1)}"
    # Every Flutter-installing job must use the repo pin. A new job that
    # installs Flutter without this pin (or a mismatched version) fails
    # because the two counts diverge. The floor is the historical four
    # (generated-files, analyze-and-test, journeys-hermetic,
    # android-compile-smoke); android-unit-tests, dart-tests-kiritimati, and
    # ios-compile-check add three more.
    action_count = mobile_checks.count("uses: subosito/flutter-action")
    action_count += mobile_checks.count("uses: ./.github/actions/restore-flutter-cache")
    assert action_count == mobile_checks.count(pinned)
    assert action_count >= 6


def test_backend_hermetic_fork_deferral_stays_neutral_and_requires_skipped_jobs():
    repo = BACKEND_DIR.parent
    workflow = (repo / ".github/workflows/backend-hermetic-e2e.yml").read_text(encoding="utf-8")
    gate = workflow.split("  merge-gate:\n", 1)[1].split("  post-merge-failure-issues:\n", 1)[0]

    assert "::notice title=Heavy CI deferred::$notice" in gate
    assert 'echo "Heavy CI deferred: $notice" >> "$GITHUB_STEP_SUMMARY"' in gate
    assert "required_result=skipped" in gate
    assert '[[ "$HERMETIC_E2E_RESULT" == "$required_result" ]]' in gate
    assert '[[ "$LISTEN_PUSHER_RESULT" == "$listen_required" ]]' in gate
    assert '[[ "$SYNC_CLOUD_TASKS_RESULT" == "$sync_required" ]]' in gate


def test_backend_hermetic_gate_requires_gauntlets_everywhere_but_pull_requests(tmp_path):
    workflow = yaml.safe_load(
        (BACKEND_DIR.parent / ".github/workflows/backend-hermetic-e2e.yml").read_text(encoding="utf-8")
    )
    for job_id in ("listen-pusher-stack-gauntlet", "sync-cloud-tasks-stack-gauntlet"):
        assert workflow["jobs"][job_id]["if"].startswith("${{ github.event_name != 'pull_request' &&")
    gate_step = workflow["jobs"]["merge-gate"]["steps"][0]
    run = "set -e\n" + gate_step["run"]
    # The job skips exactly the pull requests whose skip the gate accepts.
    train = gate_step["env"]["TRAIN_PR"].removeprefix("${{ ").removesuffix(" }}")
    assert f"!({train})" in workflow["jobs"]["hermetic-e2e"]["if"]
    assert "github.event.pull_request.head.repo.full_name == github.repository" in train

    def gate(event: str, e2e: str, listen: str, sync: str, train_pr: str = "false") -> bool:
        env = {
            "EVENT_NAME": event,
            "SCOPE_RESULT": "success",
            "SCOPE_APPLIES": "true",
            "FULL_CI": "true",
            "RUN_LISTEN": "true",
            "RUN_SYNC": "true",
            "TRAIN_PR": train_pr,
            "HERMETIC_E2E_RESULT": e2e,
            "LISTEN_PUSHER_RESULT": listen,
            "SYNC_CLOUD_TASKS_RESULT": sync,
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        }
        return _run_step(run, env, {}, tmp_path)[0].returncode == 0

    assert gate("pull_request", "success", "skipped", "skipped")
    assert not gate("pull_request", "failure", "skipped", "skipped")
    assert not gate("pull_request", "skipped", "skipped", "skipped")
    assert gate("pull_request", "skipped", "skipped", "skipped", train_pr="true")
    assert not gate("pull_request", "failure", "skipped", "skipped", train_pr="true")
    assert gate("schedule", "success", "success", "success")
    assert not gate("schedule", "success", "skipped", "success")
    assert not gate("schedule", "success", "success", "skipped")


def test_backend_unit_inline_merge_group_runs_the_same_work_as_the_matrix():
    """A one-shard merge group may finish in ci-tier only by doing the shard's and the guardrails' work."""
    jobs = yaml.safe_load(
        (BACKEND_DIR.parent / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8")
    )["jobs"]
    tier = jobs["ci-tier"]
    start = next(index for index, step in enumerate(tier["steps"]) if step.get("id") == "inline")
    decision, inline = tier["steps"][start], tier["steps"][start + 1 :]
    for clause in (
        "github.event_name == 'merge_group'",
        "outputs.mode == 'merge_group'",
        "outputs.shard_count == '1'",
        "outputs.has_changed_files == 'true'",
        "outputs.history_required == 'false'",
    ):
        assert clause in decision["if"]
    assert "||" not in decision["if"]
    assert {step["if"] for step in inline} == {"steps.inline.outputs.run == 'true'"}
    assert not any(step.get("continue-on-error") for step in inline)

    def work(steps):
        # Checkout, its recovery and artifact transfer are the matrix's own; its cache save runs on main only.
        ours = ("actions/checkout@", "actions/download-artifact@", "actions/cache/save@")
        return [
            (step["name"], step.get("uses"), step.get("with"), step.get("run"), step.get("working-directory"))
            for step in steps
            if not str(step.get("uses", "")).startswith(ours)
            and not str(step.get("name", "")).startswith("Recover checkout")
            # Never runs in a merge group.
            and not str(step.get("if", "")).startswith("github.event_name == 'pull_request' &&")
        ]

    guardrails = work(jobs["backend-unit-guardrails"]["steps"])
    shard = work(jobs["backend-unit-shard"]["steps"])
    done = work(inline)
    assert [item for item in shard + guardrails if item not in done] == []
    assert len(done) == len(shard) + 1  # the shard's steps plus the guardrail run

    unit = next(step for step in inline if step.get("id") == "inline-unit")
    matrix_unit = next(step for step in jobs["backend-unit-shard"]["steps"] if step["name"] == unit["name"])
    assert unit["env"].keys() == matrix_unit["env"].keys()
    assert unit["env"]["BACKEND_UNIT_STEP_BUDGET_SECONDS"] == matrix_unit["env"]["BACKEND_UNIT_STEP_BUDGET_SECONDS"]
    assert (unit["env"]["UNIT_SHARD_COUNT"], unit["env"]["UNIT_SHARD"]) == ("1", "1")

    # Only passed steps suppress the other jobs; anything else leaves them required.
    assert tier["outputs"]["unit_inline"] == (
        "${{ steps.inline-guardrails.outcome == 'success' && steps.inline-unit.outcome == 'success' }}"
    )
    for job_id in ("backend-unit-shard", "backend-unit-shard-pr", "backend-unit-guardrails"):
        assert "needs.ci-tier.outputs.unit_inline != 'true'" in jobs[job_id]["if"]


@pytest.mark.parametrize(
    "event, nightly, draft, head_ref, same_repo, job",
    [
        ("pull_request", "", False, "feat/x", True, "backend-unit-shard-pr"),
        ("pull_request", "", True, "feat/x", True, None),
        ("pull_request", "", False, "train/20261225T091205Z-176ac1", True, "backend-unit-shard"),
        ("pull_request", "", True, "train/20261225T091205Z-176ac1", True, None),
        ("pull_request", "", False, "train/20261225T091205Z-176ac1", False, "backend-unit-shard-pr"),
        ("workflow_dispatch", "", False, "feat/x", True, "backend-unit-shard-pr"),
        ("merge_group", "", False, "main", True, "backend-unit-shard"),
        ("push", "", False, "main", True, "backend-unit-shard"),
        # The nightly caller runs on its schedule or by hand.
        ("schedule", "a" * 40, False, "main", True, "backend-unit-shard"),
        ("workflow_dispatch", "a" * 40, False, "main", True, "backend-unit-shard"),
    ],
)
def test_backend_unit_shards_run_in_exactly_one_job_per_event(event, nightly, draft, head_ref, same_repo, job):
    jobs = yaml.safe_load(
        (BACKEND_DIR.parent / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8")
    )["jobs"]

    def runs(job_id: str) -> bool:
        text = jobs[job_id]["if"].strip().removeprefix("${{").removesuffix("}}")
        text = text.replace("!github.event.pull_request.draft", str(not draft))
        for name, value in (
            ("needs.ci-tier.outputs.applies", "true"),
            ("needs.ci-tier.outputs.unit_inline", "false"),
            ("inputs.nightly_main_sha", nightly),
            ("github.event_name", event),
            ("github.event.pull_request.head.repo.full_name", "BasedHardware/omi" if same_repo else "fork/omi"),
            ("github.repository", "BasedHardware/omi"),
            ("github.head_ref", head_ref),
        ):
            text = text.replace(name, repr(value))
        text = text.replace("!(", " not (").replace("&&", " and ").replace("||", " or ")
        # A leftover name raises, so an unknown term fails the test.
        return bool(
            eval(
                " ".join(text.split()),
                {"__builtins__": {}, "startsWith": lambda s, prefix: s.startswith(prefix)},
            )
        )

    assert [job_id for job_id in ("backend-unit-shard", "backend-unit-shard-pr") if runs(job_id)] == (
        [job] if job else []
    )


@pytest.mark.parametrize(
    "event, tier, applies, inline, shards, guardrails, passes",
    [
        # Pull requests skip the guardrails and still need every shard.
        ("pull_request", "success", "true", "false", "success", "skipped", True),
        ("pull_request", "success", "true", "false", "failure", "skipped", False),
        ("pull_request", "success", "true", "false", "skipped", "skipped", False),
        ("pull_request", "success", "false", "false", "skipped", "skipped", True),
        # The matrix path keeps the guardrails required outside pull requests.
        ("merge_group", "success", "true", "false", "success", "success", True),
        ("merge_group", "success", "true", "false", "success", "skipped", False),
        ("merge_group", "success", "true", "false", "skipped", "skipped", False),
        ("merge_group", "success", "true", "", "skipped", "skipped", False),
        ("push", "success", "true", "false", "success", "success", True),
        ("push", "success", "true", "false", "success", "skipped", False),
        ("schedule", "success", "true", "false", "success", "failure", False),
        # The inline path needs a green ci-tier job and an in-scope merge group.
        ("merge_group", "success", "true", "true", "skipped", "skipped", True),
        ("merge_group", "failure", "true", "true", "skipped", "skipped", False),
        ("merge_group", "failure", "true", "false", "skipped", "skipped", False),
        ("merge_group", "success", "false", "true", "skipped", "skipped", False),
        ("merge_group", "success", "true", "true", "failure", "skipped", False),
        ("pull_request", "success", "true", "true", "skipped", "skipped", False),
        ("push", "success", "true", "true", "skipped", "skipped", False),
    ],
)
@pytest.mark.parametrize("reporting", ["SHARD_RESULT", "PR_SHARD_RESULT"])
def test_backend_unit_suite_gate_fails_closed(
    event, tier, applies, inline, shards, guardrails, passes, reporting, tmp_path
):
    step = _workflow_run_step("backend-unit-tests.yml", "Require every shard and the guardrails to pass")
    env = {
        "EVENT_NAME": event,
        "TIER_RESULT": tier,
        "APPLIES": applies,
        "UNIT_INLINE": inline,
        "SHARD_RESULT": "skipped",
        "PR_SHARD_RESULT": "skipped",
        "GUARDRAILS_RESULT": guardrails,
        "HERMETIC_E2E_RESULT": "success" if event == "merge_group" and applies == "true" else "skipped",
        "FULL_CI": "true",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
    }
    env[reporting] = shards
    proc, _ = _run_step("set -e\n" + step["run"], env, {}, tmp_path)
    assert (proc.returncode == 0) is passes, proc.stdout + proc.stderr


@pytest.mark.parametrize(
    "shard, pr_shard",
    [("success", "failure"), ("failure", "success"), ("success", "cancelled"), ("success", "success"), ("success", "")],
)
def test_backend_unit_suite_gate_rejects_two_shard_verdicts(shard, pr_shard, tmp_path):
    step = _workflow_run_step("backend-unit-tests.yml", "Require every shard and the guardrails to pass")
    env = {
        "EVENT_NAME": "pull_request",
        "TIER_RESULT": "success",
        "APPLIES": "true",
        "UNIT_INLINE": "false",
        "SHARD_RESULT": shard,
        "PR_SHARD_RESULT": pr_shard,
        "GUARDRAILS_RESULT": "skipped",
        "HERMETIC_E2E_RESULT": "skipped",
        "FULL_CI": "false",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
    }
    assert _run_step("set -e\n" + step["run"], env, {}, tmp_path)[0].returncode != 0


def _backend_unit_and_hermetic_workflows() -> tuple[dict, dict]:
    workflows = BACKEND_DIR.parent / ".github/workflows"
    unit, hermetic = (
        yaml.safe_load((workflows / name).read_text(encoding="utf-8"))
        for name in ("backend-unit-tests.yml", "backend-hermetic-e2e.yml")
    )
    return unit, hermetic


def test_merge_groups_run_the_pull_request_hermetic_e2e_job_once():
    """#30680 went stale after its own green run and broke main, so the queue runs the same job (SCA-9202)."""
    unit, hermetic = _backend_unit_and_hermetic_workflows()
    triggers = hermetic.get("on") or hermetic[True]
    assert "merge_group" not in triggers
    assert "backend/**" in triggers["pull_request"]["paths"]

    queue, pull_request = unit["jobs"]["hermetic-e2e"], hermetic["jobs"]["hermetic-e2e"]
    assert queue["if"] == "${{ github.event_name == 'merge_group' && needs.ci-tier.outputs.applies == 'true' }}"
    assert queue["needs"] == "ci-tier"
    assert queue["runs-on"] == pull_request["runs-on"]
    # About three times the 2.7-minute run: a hung job must not hold the queue.
    assert queue["timeout-minutes"] <= 10

    # Same steps, except that the queue bounds its checkout more tightly.
    def steps(job):
        return [
            {key: value for key, value in step.items() if (step.get("id"), key) != ("checkout", "timeout-minutes")}
            for step in job["steps"]
        ]

    assert steps(queue) == steps(pull_request)
    # A checkout that uses its whole recovery still leaves room for the 2.5 minutes of work.
    bounded = sum(step.get("timeout-minutes", 0) for step in queue["steps"])
    assert queue["timeout-minutes"] - bounded >= 3

    gate = unit["jobs"]["backend-unit-suite"]
    assert gate["name"] == "Backend unit suite"
    assert "hermetic-e2e" in gate["needs"]
    step = _workflow_run_step("backend-unit-tests.yml", "Require every shard and the guardrails to pass")
    assert step["env"]["HERMETIC_E2E_RESULT"] == "${{ needs.hermetic-e2e.result }}"


def test_backend_hermetic_run_holds_two_standard_runners():
    """Sync starts after listen and the pipeline lab after hermetic-e2e, whatever their results (SCA-9202)."""
    jobs = _backend_unit_and_hermetic_workflows()[1]["jobs"]
    assert jobs["hermetic-e2e"]["needs"] == jobs["listen-pusher-stack-gauntlet"]["needs"] == "scope"
    assert jobs["sync-cloud-tasks-stack-gauntlet"]["needs"] == ["scope", "listen-pusher-stack-gauntlet"]
    assert jobs["pipeline-lab-scenarios"]["needs"] == ["scope", "hermetic-e2e"]
    for job_id in ("sync-cloud-tasks-stack-gauntlet", "pipeline-lab-scenarios"):
        assert "!cancelled()" in jobs[job_id]["if"]


@pytest.mark.parametrize(
    "event, applies, inline, e2e, passes",
    [
        ("merge_group", "true", "false", "failure", False),
        ("merge_group", "true", "false", "cancelled", False),
        ("merge_group", "true", "false", "skipped", False),
        ("merge_group", "true", "true", "failure", False),
        ("merge_group", "true", "true", "cancelled", False),
        ("merge_group", "true", "true", "skipped", False),
        ("merge_group", "true", "false", "success", True),
        ("merge_group", "true", "true", "success", True),
        ("merge_group", "false", "false", "skipped", True),
        ("pull_request", "true", "false", "skipped", True),
        ("pull_request", "false", "false", "skipped", True),
        ("push", "true", "false", "skipped", True),
        # The nightly caller runs on its schedule.
        ("schedule", "true", "false", "skipped", True),
        # Unknown scope or a lost result is never a pass.
        ("merge_group", "", "false", "skipped", False),
        ("merge_group", "true", "true", "", False),
    ],
)
def test_backend_unit_suite_gate_requires_hermetic_e2e_on_merge_groups(event, applies, inline, e2e, passes, tmp_path):
    step = _workflow_run_step("backend-unit-tests.yml", "Require every shard and the guardrails to pass")
    # Every other input is green for the event, so only the E2E result decides.
    ran = applies != "false" and inline != "true"
    env = {
        "EVENT_NAME": event,
        "TIER_RESULT": "success",
        "APPLIES": applies,
        "UNIT_INLINE": inline,
        "SHARD_RESULT": "success" if ran else "skipped",
        "PR_SHARD_RESULT": "skipped",
        "GUARDRAILS_RESULT": "success" if ran and event != "pull_request" else "skipped",
        "HERMETIC_E2E_RESULT": e2e,
        "FULL_CI": "true",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
    }
    proc, _ = _run_step("set -e\n" + step["run"], env, {}, tmp_path)
    assert (proc.returncode == 0) is passes, proc.stdout + proc.stderr
    assert ("FAIL: Hermetic Backend E2E result was" in proc.stderr) is not passes, proc.stdout + proc.stderr


def test_python_cli_fork_deferral_uses_the_standard_notice():
    # #19729 standardized the heavy-CI deferral surface across the ci-tier workflows;
    # python-cli-ci kept the pre-refactor summary line with no annotation.
    repo = BACKEND_DIR.parent
    workflow = (repo / ".github/workflows/python-cli-ci.yml").read_text(encoding="utf-8")

    assert "::notice title=Heavy CI deferred::$notice" in workflow
    assert 'echo "Heavy CI deferred: $notice" >> "$GITHUB_STEP_SUMMARY"' in workflow
    assert "deferred: fork PR — a maintainer adds label ci:full, then Re-run all jobs" not in workflow


def test_mobile_android_compile_smoke_uploads_debug_apk_and_runs_jvm_tests_in_parallel():
    repo = BACKEND_DIR.parent
    mobile_checks = (repo / ".github/workflows/mobile-app-checks.yml").read_text(encoding="utf-8")
    jobs = _github_jobs(mobile_checks)

    android = jobs["android-compile-smoke"]
    unit_tests = jobs["android-unit-tests"]

    assert "name: Android Compile Smoke" in mobile_checks
    assert "name: Android JVM Unit Tests" in mobile_checks
    assert "needs: changes" in android
    assert "needs: changes" in unit_tests
    assert "needs: android-compile-smoke" not in unit_tests
    assert "needs: android-unit-tests" not in android
    assert "has_app_compile_smoke" in android
    assert "has_app_compile_smoke" in unit_tests

    # PRs and main both stay arm64-only (disk; extra ABIs OOM'd ubuntu-latest).
    assert "flutter build apk --debug --flavor dev --target-platform android-arm64" in android
    android_run_lines = {line.strip() for line in android.splitlines()}
    assert "flutter build apk --debug --flavor dev" not in android_run_lines
    assert "GITHUB_EVENT_NAME" not in android
    assert "testDevDebugUnitTest" not in android
    assert "actions/upload-artifact@v7" in android
    assert "app-dev-debug-${{ github.event.pull_request.head.sha || github.sha }}" in android
    assert "app/build/app/outputs/flutter-apk/app-dev-debug.apk" in android
    assert "retention-days: 5" in android
    assert "${{ secrets." not in android
    # setup-gradle saves the whole Gradle home, 4.99 GB of a 10 GB repository
    # quota. Its caching stays off; the restore step beside it brings back the
    # downloaded modules and the wrapper (test_mobile_ci_infra_guards.py).
    parsed_jobs = yaml.safe_load(mobile_checks)["jobs"]
    for job_id in ("android-compile-smoke", "android-unit-tests"):
        setup = next(
            step["with"]
            for step in parsed_jobs[job_id]["steps"]
            if step.get("uses") == "gradle/actions/setup-gradle@v6"
        )
        assert setup == {"cache-provider": "external"}, job_id

    # Size report is a zip breakdown of the debug APK this job already built.
    # --analyze-size would need a second release compile; this is never a gate.
    assert "report_debug_apk_size.py" in android
    assert "GITHUB_STEP_SUMMARY" in android
    assert "apk-size-${{ github.event.pull_request.head.sha || github.sha }}" in android
    assert not any("--analyze-size" in line and not line.lstrip().startswith("#") for line in android.splitlines())
    assert "github-script" not in android
    assert "create-or-update-comment" not in android
    assert "${{ secrets." not in android
    assert "THRESHOLD" not in (repo / ".github/scripts/report_debug_apk_size.py").read_text(encoding="utf-8")

    assert "./gradlew :app:testDevDebugUnitTest -Ptarget-platform=android-arm64" in unit_tests
    unit_run_lines = {line.strip() for line in unit_tests.splitlines()}
    assert "flutter build apk --debug --flavor dev --target-platform android-arm64" not in unit_run_lines
    assert "uses: gradle/actions/setup-gradle@v6" in android
    assert "uses: gradle/actions/setup-gradle@v6" in unit_tests
    # Configuration cache broke AGP 8.11.1 + Kotlin 2.2.20 in CI
    # (run 35207698338): warn mode does not downgrade a cache-state
    # serialization failure.
    assert "org.gradle.configuration-cache" not in android
    assert "org.gradle.configuration-cache" not in unit_tests
    assert "--config-only" not in android
    assert "flutter build apk --debug --flavor dev --target-platform android-arm64 --config-only" in unit_tests
    assert "${{ secrets." not in unit_tests
    # Fork PRs must keep working: debug keystore is the in-repo prebuilt file.
    assert "app/setup/prebuilt/debug.keystore" in android
    assert "app/setup/prebuilt/debug.keystore" in unit_tests


def test_mobile_far_timezone_suites_are_independent_parallel_jobs():
    repo = BACKEND_DIR.parent
    mobile_checks = (repo / ".github/workflows/mobile-app-checks.yml").read_text(encoding="utf-8")
    jobs = _github_jobs(mobile_checks)

    kiritimati = jobs["dart-tests-kiritimati"]
    pago_pago = jobs["dart-tests-pago-pago"]
    journeys = jobs["journeys-hermetic"]
    analyze = jobs["analyze-and-test"]

    assert "name: Dart Tests (Pacific/Kiritimati)" in mobile_checks
    assert "name: Dart Tests (Pacific/Pago_Pago)" in mobile_checks
    for job_id, zone in (
        ("dart-tests-kiritimati", "Pacific/Kiritimati"),
        ("dart-tests-pago-pago", "Pacific/Pago_Pago"),
    ):
        body = jobs[job_id]
        assert "needs: changes" in body, job_id
        assert "needs: analyze-and-test" not in body, job_id
        assert "needs: android-compile-smoke" not in body, job_id
        assert "needs: journeys-hermetic" not in body, job_id
        assert "has_app_dart" in body, job_id
        # Each zone owns a full ceiling; the sequential pair used 59m51s of
        # steps before the prelude and was cancelled at the 60-minute cap.
        assert "timeout-minutes: 60" in body, job_id
        assert f"TZ={zone} bash app/test.sh" in body, job_id
        assert "${{ secrets." not in body, job_id
    # Neither zone may run inside the other's job: that is the serialization
    # that exhausted the single ceiling.
    assert "TZ=Pacific/Pago_Pago" not in kiritimati
    assert "TZ=Pacific/Kiritimati" not in pago_pago
    # The UTC Dart job and the journeys lane must not grow this TZ serial
    # dependency — a needs: edge here would lengthen the critical path.
    assert "dart-tests-kiritimati" not in analyze
    assert "dart-tests-pago-pago" not in analyze
    assert "TZ=" not in journeys
    assert "Pacific/Kiritimati" not in journeys
    assert "Pacific/Pago_Pago" not in journeys


def _mobile_eligibility_env(**overrides: str) -> dict[str, str]:
    env = {
        "EVENT_NAME": "pull_request",
        "CHANGES_RESULT": "success",
        "DART_EXPECTED": "false",
        "FULL_CI": "true",
        "HAS_GENERATED": "false",
        "GENERATED_EXPECTED": "false",
        "HAS_DART": "false",
        "HAS_JOURNEYS": "false",
        "JOURNEYS_EXPECTED": "false",
        "HAS_ANDROID": "false",
        "ANDROID_COMPILE_EXPECTED": "false",
        "ANDROID_UNIT_EXPECTED": "false",
        "HAS_IOS": "false",
        "IOS_EXPECTED": "false",
        "GENERATED_FILES_RESULT": "skipped",
        "ANALYZE_AND_TEST_RESULT": "skipped",
        "JOURNEYS_RESULT": "skipped",
        "ANDROID_COMPILE_RESULT": "skipped",
        "ANDROID_UNIT_RESULT": "skipped",
        "ANDROID_EMULATOR_RESULT": "skipped",
        "EMULATOR_EXPECTED": "false",
        "IOS_COMPILE_RESULT": "skipped",
        "DART_TIMEZONE_KIRITIMATI_RESULT": "skipped",
        "DART_TIMEZONE_PAGO_PAGO_RESULT": "skipped",
        "DART_TIMEZONE_EXPECTED": "false",
    }
    env.update(overrides)
    return env


@pytest.mark.parametrize(
    "workflow, gate_id, gate_name, work_ids, scope_env, result_prefixes",
    [
        (
            "desktop-swift-ci.yml",
            "desktop-swift",
            "Desktop Swift Build & Tests",
            ["desktop-swift-verify", "desktop-swift-release-compile"],
            {
                "CHANGES_RESULT": "success",
                "FULL_CI": "true",
                "SHOULD_RUN": "true",
                "STATIC_REQUIRED": "true",
                "TESTS_REQUIRED": "true",
                "COMPILE_REQUIRED": "true",
                "RELEASE_REQUIRED": "true",
            },
            ["VERIFY", "RELEASE"],
        ),
    ],
)
def test_merge_group_cancellation_is_isolated_and_fails_closed(
    workflow, gate_id, gate_name, work_ids, scope_env, result_prefixes, tmp_path
):
    path = BACKEND_DIR.parent / ".github/workflows" / workflow
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "write" not in document["permissions"].values()
    jobs = document["jobs"]
    assert {job_id for job_id, job in jobs.items() if job.get("permissions", {}).get("actions") == "write"} == {
        f"cancel-failed-{work_id}" for work_id in work_ids
    }
    for work_id in work_ids:
        coordinator = jobs[f"cancel-failed-{work_id}"]
        condition = "github.event_name == 'merge_group' && failure()"
        if "needs" in jobs[work_id]:
            condition += f" && needs.{work_id}.result == 'failure'"
        assert coordinator["if"] == "${{ " + condition + " }}"
        assert coordinator["needs"] == work_id
        assert coordinator["permissions"] == {"actions": "write"}
        assert coordinator["timeout-minutes"] == 1
        assert coordinator["steps"] == [
            {
                "name": "Cancel this merge-group run",
                "env": {"GH_TOKEN": "${{ github.token }}"},
                "run": 'gh run cancel "$GITHUB_RUN_ID" --repo "$GITHUB_REPOSITORY"',
            }
        ]

    gate = jobs[gate_id]
    assert gate["name"] == gate_name
    assert "always()" in gate["if"]
    assert set(work_ids) <= set(gate["needs"])
    step = gate["steps"][0]
    assert step["if"] in {
        "${{ always() }}",
        "${{ github.event_name == 'merge_group' || !cancelled() }}",
    }
    env = {"EVENT_NAME": "merge_group", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"), **scope_env}
    for prefix in result_prefixes:
        env[f"{prefix}_RESULT"] = "success"
    # The default Actions bash runner enables errexit.
    script = "set -e\n" + step["run"]
    passed, _ = _run_step(script, env, {}, tmp_path)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    for prefix in result_prefixes:
        cancelled, _ = _run_step(script, env | {f"{prefix}_RESULT": "cancelled"}, {}, tmp_path)
        assert cancelled.returncode != 0, cancelled.stdout + cancelled.stderr


def test_mobile_release_eligibility_requires_both_far_timezone_suites(tmp_path):
    step = _workflow_run_step("mobile-app-checks.yml", "Aggregate conditional mobile checks")
    run = step["run"]

    def aggregate(name: str, **overrides: str):
        case = tmp_path / name
        case.mkdir(parents=True, exist_ok=True)
        env = _mobile_eligibility_env(**overrides)
        env["GITHUB_STEP_SUMMARY"] = str(case / "summary.md")
        return _run_step(run, env, {}, case)

    # Both zones green on a full-CI run that selected the timezone jobs.
    proc, _ = aggregate(
        "both-green",
        HAS_DART="true",
        DART_EXPECTED="true",
        ANALYZE_AND_TEST_RESULT="success",
        DART_TIMEZONE_EXPECTED="true",
        DART_TIMEZONE_KIRITIMATI_RESULT="success",
        DART_TIMEZONE_PAGO_PAGO_RESULT="success",
    )
    assert proc.returncode == 0, proc.stderr
    assert "Mobile Release Eligibility: success" in proc.stdout

    # An expected zone that was cancelled or skipped is a missing result, not
    # an inapplicable lane: the aggregate must fail either way.
    for zone, result in (
        ("DART_TIMEZONE_KIRITIMATI_RESULT", "cancelled"),
        ("DART_TIMEZONE_PAGO_PAGO_RESULT", "cancelled"),
        ("DART_TIMEZONE_KIRITIMATI_RESULT", "skipped"),
        ("DART_TIMEZONE_PAGO_PAGO_RESULT", "skipped"),
        ("DART_TIMEZONE_PAGO_PAGO_RESULT", "failure"),
    ):
        env = _mobile_eligibility_env(
            HAS_DART="true",
            DART_EXPECTED="true",
            ANALYZE_AND_TEST_RESULT="success",
            DART_TIMEZONE_EXPECTED="true",
            DART_TIMEZONE_KIRITIMATI_RESULT="success",
            DART_TIMEZONE_PAGO_PAGO_RESULT="success",
        )
        env[zone] = result
        proc, _ = aggregate(f"{zone}-{result}", **env)
        assert proc.returncode == 1, (zone, result, proc.stdout)
        required_job = {
            "DART_TIMEZONE_KIRITIMATI_RESULT": "Dart Tests Pacific/Kiritimati",
            "DART_TIMEZONE_PAGO_PAGO_RESULT": "Dart Tests Pacific/Pago_Pago",
        }[zone]
        assert f"Required {required_job} did not pass" in proc.stderr

    # A PR that did not select the timezone jobs keeps them skipped and stays
    # eligible; the requirement is scoped to the jobs' own selection.
    proc, _ = aggregate(
        "pr-not-selected",
        HAS_DART="true",
        DART_EXPECTED="true",
        ANALYZE_AND_TEST_RESULT="success",
        DART_TIMEZONE_EXPECTED="false",
    )
    assert proc.returncode == 0, proc.stderr

    # The fork deferral path must also see both zones skipped, not just one.
    proc, _ = aggregate(
        "fork-deferral",
        FULL_CI="false",
        HAS_DART="true",
        HAS_ANDROID="true",
        DART_EXPECTED="true",
        ANALYZE_AND_TEST_RESULT="success",
        DART_TIMEZONE_PAGO_PAGO_RESULT="success",
    )
    assert proc.returncode == 1
    assert "A deferred mobile check must be skipped" in proc.stderr


def test_mobile_ios_compile_check_is_path_gated_simulator_unsigned_and_secret_free():
    repo = BACKEND_DIR.parent
    mobile_checks = (repo / ".github/workflows/mobile-app-checks.yml").read_text(encoding="utf-8")
    detect_changes = (repo / ".github/actions/detect-changes/action.yml").read_text(encoding="utf-8")
    jobs = _github_jobs(mobile_checks)
    ios = jobs["ios-compile-check"]
    changes = jobs["changes"]
    resolver = _load_repo_script("pre_push_ci_prediction")

    assert "name: iOS Compile Check" in mobile_checks
    assert "runs-on: macos-26" in ios
    assert "needs: changes" in ios
    assert "has_app_ios_compile" in ios
    assert "has_app_ios_compile" in changes
    assert "has_app_ios_compile:" in detect_changes
    assert "timeout-minutes: 65" in ios
    assert "fetch-depth: 0" in ios
    assert 'BASE_SHA: ${{ needs.changes.outputs.diff_base }}' in ios
    assert '--exclusive-platform --base "$BASE_SHA"' in ios
    assert "run-swift-ci.sh --select-toolchain" in ios
    assert "Prove stable iOS compiler emits no Siri metadata" in ios
    assert "hashFiles('app/ios/Podfile.lock')" in ios
    assert "GoogleService-Info-Local.plist" in ios
    assert "flutter build ios --simulator --debug --flavor dev --no-codesign -d \"$IOS_SIMULATOR_UDID\"" in ios
    assert "simctl" in ios
    assert "IOS_SIMULATOR_UDID" in ios
    assert "${{ secrets." not in ios
    assert "ios-compile-check.yml" not in mobile_checks

    dart = "app/lib/pages/chat/page.dart"
    dart_outputs = resolver.github_outputs(
        resolver.resolve_impact([dart], read_text=lambda path: {dart: "class ChatPage {}"}.get(path))
    )
    assert dart_outputs["has_app_ios_compile"] == "false"
    assert dart_outputs["has_app_compile_smoke"] == "true"

    swift = "app/ios/Runner/AppDelegate.swift"
    swift_outputs = resolver.github_outputs(resolver.resolve_impact([swift]))
    assert swift_outputs["has_app_ios_compile"] == "true"

    workflow = ".github/workflows/mobile-app-checks.yml"
    workflow_outputs = resolver.github_outputs(resolver.resolve_impact([workflow]))
    assert workflow_outputs["has_app_ios_compile"] == "true"

    # Stacked PRs whose base is not main must still start this workflow.
    # `pull_request: branches: main` skipped the entire run for #14358.
    header = mobile_checks.split("jobs:", 1)[0]
    dispatcher = yaml.safe_load((BACKEND_DIR.parent / ".github/workflows/mobile-pr-checks.yml").read_text())
    pull_request = dispatcher[True]["pull_request"] or {}
    assert "branches" not in pull_request
    assert "ready_for_review" in pull_request.get("types", [])
    assert dispatcher["jobs"]["standard"]["uses"] == "./.github/workflows/mobile-app-checks.yml"
    assert "pull_request:" not in header
    # SCA-9202: main pushes, not the merge queue, mint mobile release evidence.
    triggers = yaml.safe_load(mobile_checks)[True]
    assert triggers["push"] == {"branches": "main"}
    assert "merge_group" not in triggers
    assert "workflow_dispatch" in triggers


def test_installed_pre_push_hook_falls_back_for_older_worktrees():
    installer = (BACKEND_DIR.parent / "scripts/install-git-hooks.sh").read_text(encoding="utf-8")

    assert 'if [ -x "$ROOT/scripts/pre-push-singleflight" ]' in installer
    assert 'exec "$ROOT/scripts/pre-push" "$@"' in installer


def test_workflow_contracts_static_check_accepts_current_allowlist():
    checker = _load_script("check_workflow_contracts")
    contracts = checker.load_contracts()

    assert checker.check_no_large_tuple_results(contracts) == []


def test_workflow_contracts_static_check_rejects_unlisted_large_tuple_result(tmp_path, monkeypatch):
    checker = _load_script("check_workflow_contracts")
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    fake_source = fake_repo / "backend" / "utils" / "memory" / "new_workflow.py"
    fake_source.parent.mkdir(parents=True)
    fake_source.write_text("def bad_contract() -> tuple[int, int, int]:\n    return 1, 2, 3\n")

    monkeypatch.setattr(checker, "REPO_DIR", fake_repo)
    contracts = {
        "checks": {"no_large_tuple_results": {"allowlist": []}},
        "workflows": [
            {
                "risk": "high",
                "sources": ["backend/utils/memory/new_workflow.py"],
                "tests": ["tests/unit/test_new_workflow.py"],
                "checks": ["no_large_tuple_results"],
            }
        ],
    }

    errors = checker.check_no_large_tuple_results(contracts)

    assert len(errors) == 1
    assert "bad_contract returns a positional tuple with 3 fields" in errors[0]


def test_workflow_contracts_static_check_skips_workflows_without_tuple_check(tmp_path, monkeypatch):
    checker = _load_script("check_workflow_contracts")
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    fake_source = fake_repo / "backend" / "routers" / "sync.py"
    fake_source.parent.mkdir(parents=True)
    fake_source.write_text("def bad_contract() -> tuple[int, int, int]:\n    return 1, 2, 3\n")

    monkeypatch.setattr(checker, "REPO_DIR", fake_repo)
    contracts = {
        "checks": {"no_large_tuple_results": {"allowlist": []}},
        "workflows": [
            {
                "risk": "high",
                "sources": ["backend/routers/sync.py"],
                "tests": ["tests/unit/test_sync_v2.py"],
                "checks": [],
            }
        ],
    }

    assert checker.check_no_large_tuple_results(contracts) == []


def test_workflow_contracts_static_check_ignores_non_python_glob_matches(tmp_path, monkeypatch):
    checker = _load_script("check_workflow_contracts")
    fake_repo = tmp_path / "repo"
    source_dir = fake_repo / "backend" / "utils" / "memory"
    source_dir.mkdir(parents=True)
    (source_dir / "contract.py").write_text("def safe_contract() -> tuple[int, int, int]:\n    return 1, 2, 3\n")
    (source_dir / "ARCHITECTURE.md").write_text("# architecture\n")
    pycache = source_dir / "__pycache__"
    pycache.mkdir()
    (pycache / "contract.cpython-311.pyc").write_bytes(b"\xa7\r\r\n")

    monkeypatch.setattr(checker, "REPO_DIR", fake_repo)
    contracts = {
        "checks": {
            "no_large_tuple_results": {
                "allowlist": [
                    {
                        "path": "backend/utils/memory/contract.py",
                        "function": "safe_contract",
                    }
                ]
            }
        },
        "workflows": [
            {
                "risk": "high",
                "sources": ["backend/utils/memory/**"],
                "tests": ["tests/unit/test_contract.py"],
                "checks": ["no_large_tuple_results"],
            }
        ],
    }

    assert checker.check_no_large_tuple_results(contracts) == []


def test_workflow_contracts_static_check_validates_all_sources_when_manifest_changes(tmp_path, monkeypatch):
    checker = _load_script("check_workflow_contracts")
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    fake_source = fake_repo / "backend" / "utils" / "memory" / "new_workflow.py"
    fake_source.parent.mkdir(parents=True)
    fake_source.write_text("def bad_contract() -> tuple[int, int, int]:\n    return 1, 2, 3\n")

    monkeypatch.setattr(checker, "REPO_DIR", fake_repo)
    contracts = {
        "checks": {"no_large_tuple_results": {"allowlist": []}},
        "workflows": [
            {
                "risk": "high",
                "sources": ["backend/utils/memory/new_workflow.py"],
                "tests": ["tests/unit/test_new_workflow.py"],
                "checks": ["no_large_tuple_results"],
            }
        ],
    }

    errors = checker.check_no_large_tuple_results(contracts, [checker.CONTRACTS_REL_PATH])

    assert len(errors) == 1
    assert "bad_contract returns a positional tuple with 3 fields" in errors[0]


def test_codemagic_mobile_app_builds_inject_build_provenance_defines():
    repo = BACKEND_DIR.parent
    cm = (repo / "codemagic.yaml").read_text(encoding="utf-8")
    script = repo / "app/scripts/build_provenance_dart_defines.sh"
    assert script.is_file()
    text = script.read_text(encoding="utf-8")
    assert "OMI_GIT_SHA" in text
    assert "OMI_BUILD_NUMBER" in text
    assert "OMI_GIT_DIRTY" in text
    assert "diff --quiet HEAD --" in text
    assert "git status --porcelain" not in text
    assert "CM_BUILD_ID" in text
    assert "diff --name-only HEAD --" in text
    assert "invalid OMI_GIT_SHA" in text
    assert "invalid OMI_BUILD_NUMBER" in text

    for workflow_id in (
        "ios-internal-auto",
        "android-internal-auto",
        "ios-prod-testflight",
        "android-prod-internal",
        "ios-prod-patch",
        "android-prod-patch",
    ):
        assert f"  {workflow_id}:" in cm

    assert cm.count("scripts/build_provenance_dart_defines.sh") == 6
    assert "shorebird patch ios" in cm
    assert "shorebird patch android" in cm


def _workflow_policy():
    path = BACKEND_DIR / "scripts" / "firestore_workflow_policy.py"
    spec = importlib.util.spec_from_file_location("firestore_workflow_policy", path)
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get("firestore_workflow_policy")
    sys.modules["firestore_workflow_policy"] = module
    try:
        spec.loader.exec_module(module)
    finally:
        if previous is None:
            sys.modules.pop("firestore_workflow_policy", None)
        else:
            sys.modules["firestore_workflow_policy"] = previous
    return module


def _file_test_step_indices(steps):
    # A unary operator starts a test or a new operand of a compound [[ condition.
    # Skip quoted words when looking for && or || inside that condition.
    word = r"""(?:"(?:\\.|[^"\\])*"|'[^']*'|[^\s"']+)"""
    matcher = re.compile(
        r"(?<![^\s;()&|])(?:\[\[|\[|test)[ \t]+(?:[!(][ \t]*)*-[fe](?=[ \t])"
        r"|(?<![^\s;()&|])\[\[[ \t]+"
        rf"(?:(?!\]\](?=\s|$)){word}[ \t]+)*?"
        r"(?:&&|\|\|)[ \t]+(?:[!(][ \t]*)*-[fe](?=[ \t])"
    )
    return [index for index, step in enumerate(steps) if matcher.search(step.get("run", "").replace("\\\n", ""))]


@pytest.mark.parametrize("operator", ["-f", "-e"])
@pytest.mark.parametrize(
    "file_test",
    [
        "[[ {operator} {path} ]]",
        "[ ! {operator} {path} ]",
        "test {operator} {path}",
        "[[ ( {operator} {path} ) ]]",
        '[[ "$ready" == yes && {operator} {path} ]]',
    ],
)
def test_diarizer_file_test_matcher_detects_pre_checkout_checks(operator, file_test):
    steps = [
        {"run": file_test.format(operator=operator, path="backend/charts/diarizer/prod_values.yaml")},
        {"uses": "actions/checkout@v4"},
    ]
    assert _file_test_step_indices(steps) == [0]


@pytest.mark.parametrize(
    "script",
    [
        '[[ "$SOURCE_REF" =~ ^[0-9a-f]{40}$ ]]',
        '[[ "$SOURCE_REF" =~ "literal -e text" ]]',
        '[[ "$SOURCE_REF" == "-f" ]]',
        'docker build -f "$dockerfile" .',
    ],
)
def test_diarizer_file_test_matcher_ignores_non_operators(script):
    assert _file_test_step_indices([{"run": script}]) == []


def test_gcp_diarizer_checks_deployment_files_only_after_checkout():
    workflow_path = BACKEND_DIR.parent / ".github/workflows/gcp_diarizer.yml"
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["deploy"]["steps"]
    checkout_index = next(
        index for index, step in enumerate(steps) if step.get("uses", "").startswith("actions/checkout@")
    )
    target_index = next(index for index, step in enumerate(steps) if step.get("name") == "Resolve deployment target")
    file_check_indices = _file_test_step_indices(steps)

    assert file_check_indices
    assert target_index > checkout_index
    assert all(index > checkout_index for index in file_check_indices)
    target_script = steps[target_index]["run"]
    assert re.search(r"(?:\[\[?|\btest\b)[^\n]*-f[^\n]*\$dockerfile", target_script)
    assert re.search(r"(?:\[\[?|\btest\b)[^\n]*-f[^\n]*\$values_file", target_script)


def test_gcp_diarizer_batch_deploys_dedicated_release_like_the_runbook():
    """W1: the diarizer-batch dispatch must reproduce the lead-only install.

    backend/scripts/diarization_eval/batch_install.md installs the separate
    prod-omi-diarizer-batch release from the same chart and image as diarizer,
    stacking the batch values on the base values and pinning the published
    digest with the tag emptied. The workflow option must not drift from that.
    """
    workflow_path = BACKEND_DIR.parent / ".github/workflows/gcp_diarizer.yml"
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))

    service_input = workflow[True]["workflow_dispatch"]["inputs"]["service"]
    assert "diarizer-batch" in service_input["options"]

    steps = workflow["jobs"]["deploy"]["steps"]
    target_step = next(step for step in steps if step.get("name") == "Resolve deployment target")
    target_script = target_step["run"]
    assert 'diarizer-batch)' in target_script
    assert 'values_overlay="backend/charts/diarizer/${DEPLOY_ENV}_omi_diarizer_batch_values.yaml"' in target_script
    assert '[[ -n "$values_overlay" && ! -f "$values_overlay" ]]' in target_script
    assert 'echo "values_overlay=$values_overlay"' in target_script
    # release_name stays ${DEPLOY_ENV}-omi-${SERVICE}, so diarizer-batch targets
    # prod-omi-diarizer-batch, never prod-omi-diarizer.
    assert 'echo "release_name=${DEPLOY_ENV}-omi-${SERVICE}"' in target_script

    build_step = next(step for step in steps if step.get("name") == "Build and Push Docker image")
    assert '"$SERVICE" == "batch-pipeline-worker" || "$SERVICE" == "diarizer-batch"' in build_step["run"]

    helm_step = next(step for step in steps if "Helm" in step.get("name", ""))
    helm_script = helm_step["run"]
    assert helm_step["env"]["TARGET_VALUES_OVERLAY"] == "${{ steps.target.outputs.values_overlay }}"
    assert '-f "./$TARGET_VALUES" -f "./$TARGET_VALUES_OVERLAY"' in helm_script
    assert "--set-string image.tag= --set-string" in helm_script
    assert '--atomic --wait --timeout 15m' in helm_script
    assert 'if [[ "$DEPLOY_ENV" == "prod" ]]; then' in helm_script
    assert ".github/scripts/deploy_diarizer_batch.py" in helm_script
    assert '--drain-values ./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml' in helm_script
    # SCA-8387: prod is held at zero by the last steady overlay; dropping it restores the HPA floor.
    assert '--steady-values ./backend/charts/diarizer/prod_omi_diarizer_batch_zero_values.yaml' in helm_script
    assert helm_step["timeout-minutes"] >= 45

    verify_step = next(step for step in steps if step.get("name") == "Verify rollout")
    assert '"$SERVICE" == "diarizer-batch"' in verify_step["run"]
    assert "rollout_budget=900" in verify_step["run"]
    assert "hpa/$TARGET_RELEASE" not in verify_step["run"]
    assert "/apis/external.metrics.k8s.io/" not in verify_step["run"]
    deploy_helper = (BACKEND_DIR.parent / ".github/scripts/deploy_diarizer_batch.py").read_text(encoding="utf-8")
    assert "def _wait_for_steady_release(" in deploy_helper
    assert "_wait_for_steady_release(" in deploy_helper[deploy_helper.index("def deploy(") :]
    assert "production steady release still contains" in deploy_helper
    runbook = (BACKEND_DIR / "scripts/diarization_eval/batch_install.md").read_text(encoding="utf-8")
    manual_helper_index = runbook.index("python3 .github/scripts/deploy_diarizer_batch.py")
    manual_diagnostics = runbook[manual_helper_index : runbook.index("```", manual_helper_index)]
    assert "|| true" in manual_diagnostics
    assert "jq -e" not in manual_diagnostics


def test_gcp_diarizer_verify_rollout_asserts_the_digest_helm_deploys():
    """Promotion deploys verify the promoted digest, not only freshly built ones.

    bramp2 (2026-10-25) found Verify rollout asserting against steps.build only,
    while Helm deploys steps.build || steps.promote, so an image_digest
    promotion skipped the exact deployed-digest check entirely. EXPECTED_DIGEST
    must stay the same selection Helm deploys for batch-pipeline-worker.
    """
    workflow_path = BACKEND_DIR.parent / ".github/workflows/gcp_diarizer.yml"
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["deploy"]["steps"]

    verify_step = next(step for step in steps if step.get("name") == "Verify rollout")
    # Prod batch-worker builds run in the provenance job (it alone holds attestations: write), so
    # its output comes first; other services build in this job, and promotion supplies a digest.
    assert verify_step["env"]["EXPECTED_DIGEST"] == (
        "${{ needs.batch-worker-provenance.outputs.image_digest || steps.build.outputs.image_digest "
        "|| steps.promote.outputs.image_digest }}"
    )
    # The message must be right for both paths: it reports what was expected, not what was built.
    assert "not the expected digest" in verify_step["run"]
    assert "not the built digest" not in verify_step["run"]

    # The expression Helm deploys for batch-pipeline-worker is exactly the one
    # Verify rollout asserts, so the two selections cannot drift apart again.
    helm_step = next(step for step in steps if "Helm" in step.get("name", ""))
    assert f'"image.digest={verify_step["env"]["EXPECTED_DIGEST"]}"' in helm_step["run"]


def test_firestore_readiness_gate_covers_every_backend_image_shipment():
    """Every backend-source image push/deploy needs the shared immutable gate."""
    policy = _workflow_policy()
    assert policy.repository_gate_violations(BACKEND_DIR.parent, validate_unrelated_workflows=False) == []
    assert policy._yaml_document.cache_info().hits > 0


def _firestore_local_actions(repo):
    actions_dir = repo / '.github/actions'
    return {
        str(path.relative_to(repo)): path.read_text(encoding='utf-8')
        for pattern in ('action.yml', 'action.yaml')
        for path in actions_dir.rglob(pattern)
    }


def test_pushd_route_stop_cannot_authorize_an_image_shipment():
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    name = 'gcp_backend.yml'
    original = (repo / '.github/workflows' / name).read_text()
    dockerfiles = policy._runtime_images(repo)
    actions = _firestore_local_actions(repo)

    def violations(text, workflow=name):
        return policy.workflow_gate_violations(text, name=workflow, local_actions=actions, dockerfiles=dockerfiles)

    assert not violations(original)
    assert any('only valid in the manual backend' in error for error in violations(original, 'other.yml'))
    assert violations(original.replace(policy.PUSHD_ROUTE_STOP_GUARD, "inputs.mode != 'pushd-serve'", 1))
    prefix, deploy = original.split('\n  deploy:\n', 1)
    for mode_check in (
        "github.event.inputs.mode == 'pushd-python'",
        'true',
        "(inputs.mode == 'pushd-python' || github.event.inputs.mode == 'deploy')",
    ):
        changed = prefix + '\n  deploy:\n' + deploy.replace("github.event.inputs.mode == 'deploy'", mode_check, 1)
        assert any(':deploy: image shipment' in error for error in violations(changed))


def test_mobile_pr_call_is_local_and_cannot_forward_deployment_credentials():
    policy = _workflow_policy()
    name = '.github/workflows/mobile-pr-checks.yml'
    original = (BACKEND_DIR.parent / name).read_text()
    jobs = yaml.safe_load(original)['jobs']
    assert set(jobs) == {'standard', 'eligibility'}
    worker = jobs['standard']
    assert worker['uses'] == './.github/workflows/mobile-app-checks.yml'
    assert worker['permissions'] == {'contents': 'read', 'issues': 'read'}
    assert 'secrets' not in worker
    assert not policy.workflow_gate_violations(original, name=name)

    # The former external call must no longer bypass the local workflow scan.
    worker['uses'] = 'BasedHardware/omi/.github/workflows/mobile-app-checks.yml@main'
    external = yaml.safe_dump({'jobs': {'priority': worker}})
    assert any(
        'cannot prove Firestore gate coverage' in error
        for error in policy.workflow_gate_violations(external, name=name)
    )


def test_firestore_notifications_forward_gate_cannot_be_bypassed():
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    name = 'gcp_notifications_job.yml'
    text = (repo / '.github/workflows' / name).read_text(encoding='utf-8')
    dockerfiles = policy._runtime_images(repo)
    mutations = (
        (
            "if: inputs.mode != 'image-only-rollback' && inputs.mode == 'image-only-validate'",
            "if: inputs.mode == 'image-only-validate'",
            'lacks an earlier successful Firestore readiness gate',
        ),
        (
            'source_sha: ${{ inputs.release_sha }}',
            'source_sha: ${{ env.CHECKED_OUT_SHA }}',
            'notifications image-only readiness must use inputs.release_sha',
        ),
        (
            "if: inputs.mode != 'image-only-rollback'\n        uses: ./.github/firestore-workflow/",
            'uses: ./.github/firestore-workflow/',
            'notifications image-only readiness must gate validate and apply while allowing rollback',
        ),
    )
    for original, replacement, expected in mutations:
        assert original in text
        violations = policy.workflow_gate_violations(
            text.replace(original, replacement), name=name, dockerfiles=dockerfiles
        )
        assert any(expected in violation for violation in violations), violations


def test_firestore_pusher_image_only_forward_gate_cannot_be_bypassed():
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    name = 'gcp_backend_pusher.yml'
    text = (repo / '.github/workflows' / name).read_text(encoding='utf-8')
    dockerfiles = policy._runtime_images(repo)
    mutations = (
        (
            "if: inputs.pusher_image_only != 'rollback'",
            "if: inputs.pusher_image_only == 'promote'",
            'pusher image-only readiness must gate forward operations while allowing rollback',
        ),
        (
            "source_sha: ${{ github.event_name == 'workflow_run' && "
            "github.event.workflow_run.head_sha || inputs.branch }}",
            "source_sha: ${{ github.event_name == 'workflow_run' && "
            "github.event.workflow_run.head_sha || github.sha }}",
            'pusher image-only readiness must use inputs.branch or the qualified workflow_run source',
        ),
        (
            "environment: ${{ github.event_name == 'workflow_run' && 'pusher-prod-auto' || 'prod' }}",
            "environment: ${{ github.event_name == 'workflow_run' && 'pusher-prod-auto' || 'development' }}",
            'readiness gate must run inside a prod/development deployment environment',
        ),
    )
    for original, replacement, expected in mutations:
        assert original in text
        mutated = text.replace(original, replacement)
        violations = policy.workflow_gate_violations(mutated, name=name, dockerfiles=dockerfiles)
        assert any(expected in violation for violation in violations), violations


@pytest.mark.parametrize(
    'workflow_name, job_id',
    [('gcp_backend_pusher.yml', 'other-job'), ('other-workflow.yml', 'pusher-image-only')],
)
def test_firestore_pusher_image_only_auto_expressions_are_job_scoped(workflow_name, job_id):
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    text = (repo / '.github/workflows/gcp_backend_pusher.yml').read_text(encoding='utf-8')
    text = text.replace('  pusher-image-only:', f'  {job_id}:', 1)
    violations = policy.workflow_gate_violations(text, name=workflow_name, dockerfiles=policy._runtime_images(repo))
    prefix = f'{workflow_name}:{job_id}: '
    assert prefix + 'readiness gate must run inside a prod/development deployment environment' in violations
    assert prefix + 'pusher image-only workflow_run source is only valid in the pusher-image-only job' in violations


def test_firestore_repository_scan_keeps_worker_workflow_in_scope():
    policy = _workflow_policy()
    worker_workflow = (BACKEND_DIR.parent / '.github/workflows/gcp_diarizer.yml').read_text(encoding='utf-8')

    assert policy._workflow_policy_relevant(worker_workflow)


def test_firestore_repository_scan_still_rejects_malformed_workflows(tmp_path):
    policy = _workflow_policy()
    repo = tmp_path / 'repo'
    workflows = repo / '.github/workflows'
    (repo / 'backend').mkdir(parents=True)
    workflows.mkdir(parents=True)
    (repo / 'backend/runtime_images.json').write_text('{"images": []}', encoding='utf-8')
    (workflows / 'unrelated.yml').write_text('name: [', encoding='utf-8')

    assert policy.repository_gate_violations(repo) == ['.github/workflows/unrelated.yml: workflow YAML must parse']


def test_firestore_repository_scan_follows_local_image_builder_actions(tmp_path):
    policy = _workflow_policy()
    repo = tmp_path / 'repo'
    (repo / 'backend').mkdir(parents=True)
    action_dir = repo / '.github/actions/build-backend'
    action_dir.mkdir(parents=True)
    workflows = repo / '.github/workflows'
    workflows.mkdir(parents=True)
    (repo / 'backend/runtime_images.json').write_text(
        json.dumps({'images': [{'dockerfile': 'backend/Dockerfile', 'name': 'backend'}]}), encoding='utf-8'
    )
    (action_dir / 'action.yml').write_text(
        '''name: Build backend
runs:
  using: composite
  steps:
    - shell: bash
      run: docker build -f backend/Dockerfile -t gcr.io/project/backend:abc . && docker push gcr.io/project/backend:abc
''',
        encoding='utf-8',
    )
    (workflows / 'new-backend-builder.yml').write_text(
        '''name: New backend builder
on: workflow_dispatch
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: ./.github/actions/build-backend
''',
        encoding='utf-8',
    )

    violations = policy.repository_gate_violations(repo)

    assert any('new-backend-builder.yml:build:' in violation for violation in violations)
    assert any('lacks an earlier successful Firestore readiness gate' in violation for violation in violations)


def test_firestore_workflow_yaml_documents_are_parsed_once():
    policy = _workflow_policy()
    policy._yaml_document.cache_clear()
    text = 'jobs: {}\n'

    first = policy._yaml_document(text)
    second = policy._yaml_document(text)

    assert first == second == {'jobs': {}}
    cache = policy._yaml_document.cache_info()
    assert cache.misses == 1
    assert cache.hits == 1


def test_firestore_gate_policy_rejects_ungated_deploy_mutations():
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    dockerfiles = policy._runtime_images(repo)
    workflow = (repo / '.github/workflows/gcp_frame_request_retention_job.yml').read_text(encoding='utf-8')

    gate_block = re.search(r'      - name: Verify serving Firestore indexes\n(?:        .*\n)+', workflow).group(0)
    removed = workflow.replace(gate_block, '')
    assert policy.workflow_gate_violations(removed, name='removed.yml', dockerfiles=dockerfiles)

    disabled = workflow.replace(
        '        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness',
        "        if: 'false'\n        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness",
    )
    assert policy.workflow_gate_violations(disabled, name='disabled.yml', dockerfiles=dockerfiles)

    tolerated = workflow.replace(
        '        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness',
        '        continue-on-error: true\n        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness',
    )
    assert policy.workflow_gate_violations(tolerated, name='tolerated.yml', dockerfiles=dockerfiles)

    tolerated_expr = workflow.replace(
        '        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness',
        '        continue-on-error: ${{ true }}\n'
        '        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness',
        1,
    )
    assert policy.workflow_gate_violations(tolerated_expr, name='tolerated-expr.yml', dockerfiles=dockerfiles)

    tolerated_job = workflow.replace('  deploy:\n', '  deploy:\n    continue-on-error: ${{ true }}\n', 1)
    assert policy.workflow_gate_violations(tolerated_job, name='tolerated-job.yml', dockerfiles=dockerfiles)

    tolerated_control = workflow.replace(
        '          persist-credentials: false\n',
        '          persist-credentials: false\n        continue-on-error: ${{ true }}\n',
        1,
    )
    assert policy.workflow_gate_violations(tolerated_control, name='tolerated-control.yml', dockerfiles=dockerfiles)


def _synthetic_deploy(steps: str, *, extra_jobs: str = '', job_prefix: str = '') -> str:
    return f"""name: synthetic-deploy
on: workflow_dispatch
jobs:
  deploy:
{job_prefix}    environment: development
    runs-on: ubuntu-latest
    steps:
{steps}
{extra_jobs}"""


_SYNTHETIC_GATE = """      - uses: actions/checkout@v7
      - name: Checkout immutable Firestore gate controls
        uses: actions/checkout@v7
        with:
          ref: ${{ github.workflow_sha }}
          path: .github/firestore-workflow
          persist-credentials: false
      - name: Verify serving Firestore indexes
        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness
        with:
          source_sha: ${{ github.sha }}
          project_id: ${{ vars.RUNTIME_GCP_PROJECT_ID }}
          database: ${{ vars.FIRESTORE_DATABASE_ID || '(default)' }}
          workload_identity_provider: projects/1031333818730/locations/global/workloadIdentityPools/omi-gha-deploy-dev/providers/github
          service_account: omi-ci-index-check@based-hardware.iam.gserviceaccount.com
"""


def test_firestore_gate_policy_rejects_new_ungated_backend_deploy_workflow():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    synthetic = _synthetic_deploy("""      - uses: actions/checkout@v7
      - name: Build backend image
        uses: docker/build-push-action@v7
        with:
          context: .
          file: backend/Dockerfile
          push: true
          tags: gcr.io/example/brand-new-worker:abc1234
""")
    violations = policy.workflow_gate_violations(synthetic, name='synthetic-new-worker.yml', dockerfiles=dockerfiles)
    assert any('Firestore readiness gate' in violation for violation in violations)

    gated = _synthetic_deploy(_SYNTHETIC_GATE + """      - name: Build backend image
        uses: docker/build-push-action@v7
        with:
          context: .
          file: backend/Dockerfile
          push: true
          tags: gcr.io/example/brand-new-worker:abc1234
""")
    assert policy.workflow_gate_violations(gated, name='synthetic-gated.yml', dockerfiles=dockerfiles) == []


@pytest.mark.parametrize(
    'ship_steps',
    [
        """      - run: |
          docker build -f backend/Dockerfile -t "$IMAGE" .
      - run: docker push "$IMAGE"
""",
        """      - run: |
          docker build -t "$IMAGE" backend
      - run: docker push "$IMAGE"
""",
        """      - run: |
          docker build -t "$IMAGE" .
        working-directory: backend
      - run: docker push "$IMAGE"
""",
        """      - run: |
          docker buildx build -f backend/Dockerfile -t "$IMAGE" --push .
""",
    ],
    ids=['split-build-push', 'default-backend-context', 'backend-working-directory', 'buildx-push'],
)
def test_firestore_gate_policy_tracks_split_build_and_push_provenance(ship_steps):
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    job_prefix = '    env:\n      IMAGE: gcr.io/example/backend:abc1234\n'
    ungated = _synthetic_deploy('      - uses: actions/checkout@v7\n' + ship_steps, job_prefix=job_prefix)
    assert policy.workflow_gate_violations(ungated, name='ungated.yml', dockerfiles=dockerfiles)
    gated = _synthetic_deploy(_SYNTHETIC_GATE + ship_steps, job_prefix=job_prefix)
    assert policy.workflow_gate_violations(gated, name='gated.yml', dockerfiles=dockerfiles) == []


@pytest.mark.parametrize(
    'ship_steps,job_prefix',
    [
        (
            """      - run: |
          docker build -f backend/Dockerfile -t gcr.io/example/brand-new-worker:abc1234 .
      - run: docker push gcr.io/example/brand-new-worker:abc1234
""",
            '',
        ),
        (
            """      - run: |
          docker build -f backend/Dockerfile -t "$IMAGE" .
      - run: docker push "$IMAGE"
""",
            '    env:\n      IMAGE: gcr.io/example/brand-new-worker:abc1234\n',
        ),
    ],
    ids=['literal-tag', 'variable-tag'],
)
def test_firestore_gate_policy_tracks_brand_new_worker_provenance(ship_steps, job_prefix):
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    ungated = _synthetic_deploy('      - uses: actions/checkout@v7\n' + ship_steps, job_prefix=job_prefix)
    assert policy.workflow_gate_violations(ungated, name='ungated.yml', dockerfiles=dockerfiles)
    gated = _synthetic_deploy(_SYNTHETIC_GATE + ship_steps, job_prefix=job_prefix)
    assert policy.workflow_gate_violations(gated, name='gated.yml', dockerfiles=dockerfiles) == []


@pytest.mark.parametrize(
    'ship_steps',
    [
        """      - uses: google-github-actions/deploy-cloudrun@v3
        with:
          service: backend
          image: gcr.io/example/backend@sha256:%s
""" % ('a' * 64),
        '      - run: gcloud run services update backend --image gcr.io/example/backend:abc1234 --region us-central1\n',
    ],
    ids=['deploy-cloudrun-action', 'services-update-image'],
)
def test_firestore_gate_policy_covers_cloud_run_shipments(ship_steps):
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    ungated = _synthetic_deploy('      - uses: actions/checkout@v7\n' + ship_steps)
    assert policy.workflow_gate_violations(ungated, name='ungated.yml', dockerfiles=dockerfiles)
    gated = _synthetic_deploy(_SYNTHETIC_GATE + ship_steps)
    assert policy.workflow_gate_violations(gated, name='gated.yml', dockerfiles=dockerfiles) == []


def test_firestore_gate_policy_ignores_traffic_only_updates():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    traffic_only = _synthetic_deploy(
        '      - run: gcloud run services update-traffic backend --to-revisions backend-abc=100 --region us-central1\n'
    )
    assert policy.workflow_gate_violations(traffic_only, name='traffic.yml', dockerfiles=dockerfiles) == []


def test_firestore_gate_policy_rejects_or_dependency_bypass():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    gate_job = """  gate:
    environment: development
    runs-on: ubuntu-latest
    steps:
"""
    gate_job += _SYNTHETIC_GATE
    for deploy_if in (
        "    if: always() && needs.gate.result == 'success' || true\n",
        "    if: always() || needs.gate.result == 'failure'\n",
        '    if: always()\n',
        "    if: always() && (needs.gate.result == 'success' || true)\n",
        "    if: (always() && needs.gate.result == 'success') || true\n",
        "    if: failure() && needs.gate.result == 'success' || needs.gate.result == 'failure'\n",
        "    if: needs.gate.result != 'failure'\n",
        "    if: always() && !(needs.gate.result == 'success')\n",
    ):
        deploy_job = (
            '  deploy:\n    needs: [gate]\n'
            + deploy_if
            + '    environment: development\n    runs-on: ubuntu-latest\n    steps:\n'
            + '      - run: docker push gcr.io/example/backend:abc1234\n'
        )
        synthetic = _synthetic_deploy('      - uses: actions/checkout@v7\n', extra_jobs=gate_job + deploy_job)
        assert policy.workflow_gate_violations(synthetic, name='orbypass.yml', dockerfiles=dockerfiles), deploy_if

    gated_job = (
        '  deploy:\n    needs: [gate]\n'
        "    if: always() && needs.gate.result == 'success'\n"
        '    environment: development\n    runs-on: ubuntu-latest\n    steps:\n'
        '      - run: docker push gcr.io/example/backend:abc1234\n'
    )
    synthetic = _synthetic_deploy('      - uses: actions/checkout@v7\n', extra_jobs=gate_job + gated_job)
    assert policy.workflow_gate_violations(synthetic, name='orbypass.yml', dockerfiles=dockerfiles) == []

    false_gate_job = gate_job.replace('  gate:', "  gate:\n    if: 'false'", 1)
    false_deploy = (
        '  deploy:\n    needs: [gate]\n    if: always()\n'
        '    environment: development\n    runs-on: ubuntu-latest\n    steps:\n'
        '      - run: docker push gcr.io/example/backend:abc1234\n'
    )
    synthetic = _synthetic_deploy('      - uses: actions/checkout@v7\n', extra_jobs=false_gate_job + false_deploy)
    assert policy.workflow_gate_violations(synthetic, name='falsegate.yml', dockerfiles=dockerfiles)


def test_firestore_gate_policy_step_working_directory_overrides_job_defaults():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    job_prefix = '    env:\n      IMAGE: gcr.io/example/backend:abc1234\n    defaults:\n      run:\n        working-directory: frontend\n'
    ship = (
        '      - run: docker build -t "$IMAGE" .\n        working-directory: backend\n'
        '      - run: docker push "$IMAGE"\n'
    )
    ungated = _synthetic_deploy('      - uses: actions/checkout@v7\n' + ship, job_prefix=job_prefix)
    assert policy.workflow_gate_violations(ungated, name='wd.yml', dockerfiles=dockerfiles)
    gated = _synthetic_deploy(_SYNTHETIC_GATE + ship, job_prefix=job_prefix)
    assert policy.workflow_gate_violations(gated, name='wd.yml', dockerfiles=dockerfiles) == []


def test_firestore_gate_policy_action_file_is_workspace_relative():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    ship = """      - uses: docker/build-push-action@v7
        with:
          context: backend
          file: backend/Dockerfile
          push: true
          tags: gcr.io/example/backend:abc1234
"""
    ungated = _synthetic_deploy('      - uses: actions/checkout@v7\n' + ship)
    violations = policy.workflow_gate_violations(ungated, name='ctx.yml', dockerfiles=dockerfiles)
    assert violations and not any('unregistered' in v for v in violations)
    gated = _synthetic_deploy(_SYNTHETIC_GATE + ship)
    assert policy.workflow_gate_violations(gated, name='ctx.yml', dockerfiles=dockerfiles) == []


def test_firestore_gate_policy_expands_local_action_inputs():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    helper = {'.github/actions/ship-image/action.yml': """name: ship
runs:
  using: composite
  steps:
    - uses: docker/build-push-action@v7
      with:
        context: .
        file: ${{ inputs.dockerfile }}
        push: true
        tags: gcr.io/example/brand-new-worker:abc1234
"""}
    ship = """      - uses: ./.github/actions/ship-image
        with:
          dockerfile: backend/Dockerfile
"""
    ungated = _synthetic_deploy('      - uses: actions/checkout@v7\n' + ship)
    assert policy.workflow_gate_violations(ungated, name='nested.yml', local_actions=helper, dockerfiles=dockerfiles)
    gated = _synthetic_deploy(_SYNTHETIC_GATE + ship)
    assert (
        policy.workflow_gate_violations(gated, name='nested.yml', local_actions=helper, dockerfiles=dockerfiles) == []
    )


def test_firestore_gate_policy_rejects_unregistered_backend_dockerfile_context():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    synthetic = _synthetic_deploy(
        _SYNTHETIC_GATE + """      - run: docker build -t gcr.io/example/backend:f00d backend/future-service
"""
    )
    violations = policy.workflow_gate_violations(synthetic, name='unregistered.yml', dockerfiles=dockerfiles)
    assert any('unregistered backend Dockerfile' in violation for violation in violations)


@pytest.mark.parametrize(
    'gate_mutation',
    [
        "        if: ${{ false }}\n",
        '        if: always()\n',
        '        if: ${{ success() || true }}\n',
        '        continue-on-error: true\n',
    ],
    ids=['if-false', 'if-always', 'if-or-true', 'continue-on-error'],
)
def test_firestore_gate_policy_rejects_disabled_or_soft_gates(gate_mutation):
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    uses_line = '        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness\n'
    mutated = _synthetic_deploy(
        _SYNTHETIC_GATE.replace(uses_line, gate_mutation + uses_line)
        + '      - run: docker push gcr.io/example/backend:abc1234\n'
    )
    assert policy.workflow_gate_violations(mutated, name='soft-gate.yml', dockerfiles=dockerfiles)


def test_firestore_gate_policy_rejects_commented_and_reordered_and_orphan_gates():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    push = '      - run: docker push gcr.io/example/backend:abc1234\n'

    commented = _synthetic_deploy(
        '      - uses: actions/checkout@v7\n'
        + ''.join(f'      # {line.lstrip()}' for line in _SYNTHETIC_GATE.splitlines(keepends=True))
        + push
    )
    assert policy.workflow_gate_violations(commented, name='commented.yml', dockerfiles=dockerfiles)

    gate_after_checkout = _SYNTHETIC_GATE.split('      - name: Checkout', 1)
    reordered = _synthetic_deploy(
        '      - uses: actions/checkout@v7\n' + push + '      - name: Checkout' + gate_after_checkout[1]
    )
    assert policy.workflow_gate_violations(reordered, name='reordered.yml', dockerfiles=dockerfiles)

    unrelated_gate_job = """  gate:
    environment: development
    runs-on: ubuntu-latest
    steps:
"""
    sibling = _synthetic_deploy(
        '      - uses: actions/checkout@v7\n' + push,
        extra_jobs=unrelated_gate_job + _SYNTHETIC_GATE,
    )
    assert policy.workflow_gate_violations(sibling, name='unrelated.yml', dockerfiles=dockerfiles)


def test_firestore_gate_policy_rejects_always_failure_dependency_bypass():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    push = '      - run: docker push gcr.io/example/backend:abc1234\n'
    gate_job = """  firestore_readiness:
    environment: development
    runs-on: ubuntu-latest
    steps:
"""
    bypassing = _synthetic_deploy(
        '      - uses: actions/checkout@v7\n' + push,
        extra_jobs=gate_job + _SYNTHETIC_GATE,
        job_prefix="    needs: firestore_readiness\n    if: always() || needs.firestore_readiness.result == 'failure'\n",
    )
    assert policy.workflow_gate_violations(bypassing, name='bypass.yml', dockerfiles=dockerfiles)

    guarded = _synthetic_deploy(
        '      - uses: actions/checkout@v7\n' + push,
        extra_jobs=gate_job + _SYNTHETIC_GATE,
        job_prefix="    needs: firestore_readiness\n    if: always() && needs.firestore_readiness.result == 'success'\n",
    )
    assert policy.workflow_gate_violations(guarded, name='guarded.yml', dockerfiles=dockerfiles) == []


def test_firestore_gate_policy_fails_closed_on_unexpandable_local_action():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    synthetic = _synthetic_deploy(_SYNTHETIC_GATE + '      - uses: ./.github/actions/missing-composite\n')
    violations = policy.workflow_gate_violations(synthetic, name='missing-action.yml', dockerfiles=dockerfiles)
    assert any('cannot expand local action' in violation for violation in violations)

    hiding_action = {'.github/actions/ship/action.yml': """name: ship
runs:
  using: composite
  steps:
    - shell: bash
      run: |
        docker build -f backend/Dockerfile -t gcr.io/example/backend:abc1234 .
        docker push gcr.io/example/backend:abc1234
"""}
    hidden = _synthetic_deploy(_SYNTHETIC_GATE + '      - uses: ./.github/actions/ship\n')
    assert (
        policy.workflow_gate_violations(hidden, name='hidden.yml', local_actions=hiding_action, dockerfiles=dockerfiles)
        == []
    )
    hidden_ungated = _synthetic_deploy('      - uses: actions/checkout@v7\n      - uses: ./.github/actions/ship\n')
    assert policy.workflow_gate_violations(
        hidden_ungated, name='hidden-ungated.yml', local_actions=hiding_action, dockerfiles=dockerfiles
    )


def test_firestore_gate_policy_rejects_source_sha_workflow_commit_substitution():
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    dockerfiles = policy._runtime_images(repo)
    for workflow_name in ('gcp_backend_listen_helm.yml', 'gcp_backend_pusher.yml'):
        workflow = (repo / '.github/workflows' / workflow_name).read_text(encoding='utf-8')
        mutated = re.sub(
            r'source_sha: \$\{\{ [^}]*\}\}',
            'source_sha: ${{ github.workflow_sha }}',
            workflow,
        )
        violations = policy.workflow_gate_violations(mutated, name=workflow_name, dockerfiles=dockerfiles)
        assert any('workflow commit' in violation for violation in violations), workflow_name


def test_firestore_gate_policy_rejects_orphaned_readiness_dependency():
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    dockerfiles = policy._runtime_images(repo)
    workflow = (repo / '.github/workflows/gcp_backend.yml').read_text(encoding='utf-8')
    readiness_job = re.search(
        r'  firestore_readiness:\n(?:    .*\n|      .*\n|        .*\n|          .*\n|            .*\n)+', workflow
    )
    assert readiness_job is not None
    orphaned = workflow[: readiness_job.start()] + workflow[readiness_job.end() :]
    violations = policy.workflow_gate_violations(orphaned, name='orphan.yml', dockerfiles=dockerfiles)
    assert any('firestore_readiness' in violation for violation in violations)


_LANE_SOURCE_BINDINGS = {
    'gcp_backend.yml': '${{ steps.admitted_source.outputs.admitted_sha }}',
    'gcp_diarizer.yml': '${{ steps.vars.outputs.source_sha }}',
    'gcp_backend_auto_dev.yml': '${{ needs.admit_source.outputs.admitted_sha }}',
    'desktop_backend_prod.yml': '${{ steps.admitted-source.outputs.source_sha }}',
    'desktop_backend_auto_dev.yml': '${{ steps.candidate-identity.outputs.source_sha }}',
    'gcp_llm_gateway.yml': '${{ env.CHECKED_OUT_SHA }}',
    'gcp_notifications_job.yml': '${{ env.CHECKED_OUT_SHA }}',
    'gcp_x_connector_sync_job.yml': '${{ env.CHECKED_OUT_SHA }}',
    'gcp_day3_reengagement_email_job.yml': '${{ steps.admitted_source.outputs.admitted_sha }}',
    'gcp_day3_reengagement_email_job_auto_dev.yml': '${{ steps.admitted_source.outputs.admitted_sha }}',
    'gcp_frame_request_retention_job.yml': '${{ github.event.inputs.release_sha }}',
    'gcp_backend_pusher.yml': '${{ env.FIRESTORE_GATE_SOURCE_SHA }}',
    'gcp_backend_pusher_auto_deploy.yml': '${{ github.sha }}',
    'gcp_backend_listen_helm.yml': '${{ env.BACKEND_LISTEN_SOURCE_SHA }}',
}


@pytest.mark.parametrize('workflow_name', sorted(_LANE_SOURCE_BINDINGS))
def test_firestore_gate_lane_source_binding(workflow_name):
    workflows = BACKEND_DIR.parent / '.github/workflows'
    text = (workflows / workflow_name).read_text(encoding='utf-8')
    expected = _LANE_SOURCE_BINDINGS[workflow_name]
    count = text.count(f'source_sha: {expected}')
    assert count >= 1, f'{workflow_name} must bind the gate source_sha to {expected}'
    assert 'source_sha: ${{ github.workflow_sha }}' not in text


def test_firestore_gate_lane_source_and_target_bindings():
    """Lane-specific source identities the dynamic discovery cannot infer."""
    repo = BACKEND_DIR.parent
    workflows = repo / '.github/workflows'

    pusher = (workflows / 'gcp_backend_pusher.yml').read_text(encoding='utf-8')
    assert 'echo "FIRESTORE_GATE_SOURCE_SHA=$QUALIFIED_SOURCE_SHA"' in pusher
    assert 'source_sha: ${{ env.CHECKED_OUT_SHA }}' not in pusher

    listen = (workflows / 'gcp_backend_listen_helm.yml').read_text(encoding='utf-8')
    assert 'echo "BACKEND_LISTEN_SOURCE_SHA=$(git rev-parse "${REQUESTED_TAG}^{commit}")" >> "$GITHUB_ENV"' in listen
    assert 'BACKEND_LISTEN_SOURCE_SHA=$CHECKED_OUT_SHA' not in listen
    assert 'BACKEND_LISTEN_SOURCE_SHA=$ROLLBACK_SHA' not in listen
    assert 'BACKEND_LISTEN_SOURCE_SHA=$SELECTED_SHA' not in listen
    # Rollback replays the operator's requested Helm revision verbatim; there is
    # no resolver step and no source-sha derivation on that lane.
    assert 'helm -n "$NS" rollback "$RELEASE" "$TARGET_REVISION" --wait --timeout 70m' in listen
    assert 'helm -n "$NS" rollback "$RELEASE" --wait --timeout 70m' in listen
    assert 'TARGET_REVISION: ${{ github.event.inputs.helm_revision }}' in listen
    assert 'BACKEND_LISTEN_ROLLBACK_REVISION' not in listen
    # A listen rollback must not roll back or uninstall the NEG coverage
    # exporter; it is a separate monitoring release (2026-10-18 rollback
    # 39161774715 uninstalled its only revision).
    assert 'uninstall' not in listen
    assert 'RELEASE=prod-omi-neg-coverage-exporter' not in listen
    assert 'BACKEND_LISTEN_SOURCE_SHA=$RUNNING_TAG' not in listen
    gate_condition = "if: ${{ env.BACKEND_LISTEN_SOURCE_SHA != '' }}"
    assert listen.count(gate_condition) == 2

    auto_dev = (workflows / 'gcp_backend_auto_dev.yml').read_text(encoding='utf-8')
    assert "verify_credential_project: 'true'" in auto_dev

    scope_patterns = re.findall(r"grep -Eq '([^']+)' <<<\"\$changed_files\"", auto_dev)
    assert len(scope_patterns) >= 2, 'auto-dev must independently scope workerd publication and backend deployment'
    workerd_pattern = next(
        (pattern for pattern in scope_patterns if re.search(pattern, 'backend-go/cmd/workerd/main.go')),
        None,
    )
    assert workerd_pattern, 'auto-dev scope must select backend-go source for workerd publication'
    for gate_path in (
        '.github/actions/firestore-readiness/action.yml',
        '.github/actions/deploy-backend-stack/action.yml',
    ):
        backend_pattern = next((pattern for pattern in scope_patterns if re.search(pattern, gate_path)), None)
        assert backend_pattern, f'auto backend deploy scope regex must match {gate_path}'
        assert not re.search(
            workerd_pattern, gate_path
        ), f'workerd-only scope must not match backend deployment input {gate_path}'


def test_listen_gate_is_the_conditional_source_sha_gate():
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    dockerfiles = policy._runtime_images(repo)
    name = 'gcp_backend_listen_helm.yml'
    workflow = (repo / '.github/workflows' / name).read_text(encoding='utf-8')
    assert policy.workflow_gate_violations(workflow, name=name, dockerfiles=dockerfiles) == []

    # A separate exporter deployment job may inherit protection from the
    # listen rollout only through a required successful dependency.
    without_exporter_dependency = workflow.replace('    needs: helm-upgrade\n', '    needs: []\n', 1)
    assert any(
        'listen requires the env.BACKEND_LISTEN_SOURCE_SHA-conditional readiness gate' in violation
        for violation in policy.workflow_gate_violations(
            without_exporter_dependency, name=name, dockerfiles=dockerfiles
        )
    )

    gate_block = re.search(r'      - name: Verify serving Firestore indexes\n(?:        .*\n)+', workflow).group(0)
    removed = workflow.replace(gate_block, '')
    assert policy.workflow_gate_violations(removed, name=name, dockerfiles=dockerfiles)

    tolerated = workflow.replace(
        '        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness',
        '        continue-on-error: true\n        uses: ./.github/firestore-workflow/.github/actions/firestore-readiness',
        1,
    )
    assert policy.workflow_gate_violations(tolerated, name=name, dockerfiles=dockerfiles)

    unconditional = workflow.replace(
        gate_block, gate_block.replace("        if: ${{ env.BACKEND_LISTEN_SOURCE_SHA != '' }}\n", ''), 1
    )
    assert any(
        'listen readiness gate must be conditioned' in violation
        for violation in policy.workflow_gate_violations(unconditional, name=name, dockerfiles=dockerfiles)
    )

    control_block = re.search(
        r'      - name: Checkout immutable Firestore gate controls\n(?:        .*\n|          .*\n)+', workflow
    ).group(0)
    control_after = workflow.replace(control_block, '', 1).replace(gate_block, gate_block + control_block, 1)
    assert policy.workflow_gate_violations(control_after, name=name, dockerfiles=dockerfiles)

    unconditional_control = workflow.replace(
        control_block,
        control_block.replace("        if: ${{ env.BACKEND_LISTEN_SOURCE_SHA != '' }}\n", ''),
        1,
    )
    assert policy.workflow_gate_violations(unconditional_control, name=name, dockerfiles=dockerfiles)

    gate_steps = control_block + '\n' + gate_block
    assert gate_steps in workflow
    late = workflow.replace(gate_steps, '', 1).replace(
        '      - name: Upgrade backend-listen Helm chart',
        gate_steps + '      - name: Upgrade backend-listen Helm chart',
        1,
    )
    assert policy.workflow_gate_violations(late, name=name, dockerfiles=dockerfiles)

    after_config = workflow.replace(gate_steps, '', 1).replace(
        '      - name: Upgrade backend-secrets Helm chart',
        gate_steps + '      - name: Upgrade backend-secrets Helm chart',
        1,
    )
    assert policy.workflow_gate_violations(after_config, name=name, dockerfiles=dockerfiles)

    no_source = workflow.replace(
        '          echo "BACKEND_LISTEN_SOURCE_SHA=$(git rev-parse "${REQUESTED_TAG}^{commit}")" >> "$GITHUB_ENV"\n',
        '',
        1,
    )
    assert policy.workflow_gate_violations(no_source, name=name, dockerfiles=dockerfiles)

    kept_write = workflow.replace(
        '            echo "BACKEND_LISTEN_IMAGE_TAG=$RUNNING_TAG" >> "$GITHUB_ENV"\n            exit 0',
        '            echo "BACKEND_LISTEN_IMAGE_TAG=$RUNNING_TAG" >> "$GITHUB_ENV"\n'
        '            echo "BACKEND_LISTEN_SOURCE_SHA=$(git rev-parse HEAD)" >> "$GITHUB_ENV"\n            exit 0',
        1,
    )
    assert kept_write != workflow
    assert policy.workflow_gate_violations(kept_write, name=name, dockerfiles=dockerfiles)

    resolver = workflow + "\n        # helm -n ns get values rel --revision 2\n"
    assert policy.workflow_gate_violations(resolver, name=name, dockerfiles=dockerfiles)

    built = workflow.replace(
        '      - name: Carry forward config this workflow does not own',
        '      - run: docker push gcr.io/example/backend:abc1234\n'
        '      - name: Carry forward config this workflow does not own',
        1,
    )
    assert policy.workflow_gate_violations(built, name=name, dockerfiles=dockerfiles)


def test_firestore_gate_checkouts_are_sparse():
    """Controls and admitted-source checkouts fetch only what the gate needs."""
    repo = BACKEND_DIR.parent
    controls_sparse = (
        '          path: .github/firestore-workflow\n'
        '          persist-credentials: false\n'
        '          fetch-depth: 1\n'
        '          sparse-checkout: |\n'
        '            .github/actions/firestore-readiness\n'
        '            backend/scripts\n'
        '            backend/database\n'
        '            backend/deploy\n'  # trusted runtime_env.yaml names the production data plane
    )
    gated = 0
    for path in (repo / '.github/workflows').glob('*.yml'):
        text = path.read_text(encoding='utf-8')
        count = text.count('path: .github/firestore-workflow')
        assert text.count(controls_sparse) == count, path
        gated += count
    assert gated == len(_LANE_SOURCE_BINDINGS) + 2  # Notifications and Pusher image-only gates.

    action = (repo / '.github/actions/firestore-readiness/action.yml').read_text(encoding='utf-8')
    assert (
        '        path: .github/firestore-source\n'
        '        persist-credentials: false\n'
        '        fetch-depth: 1\n'
        '        sparse-checkout: backend/database\n'
    ) in action


def _local_actions(repo):
    actions_dir = repo / '.github/actions'
    return {
        str(path.relative_to(repo)): path.read_text(encoding='utf-8')
        for pattern in ('action.yml', 'action.yaml')
        for path in actions_dir.rglob(pattern)
    }


def test_backend_gcr_publishers_are_exactly_the_gated_builders():
    """Only the gated builder workflows may publish the backend GCR repository."""
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    dockerfiles = policy._runtime_images(repo)
    known = policy._known_image_names(dockerfiles)
    local_actions = _local_actions(repo)
    # Workflows publish only by pushing gcr.io refs directly or through local
    # composites that do so (transitively); anything else cannot ship an image.
    push_actions = {key for key, body in local_actions.items() if policy._GCR_HOST.search(body)}
    while True:
        push_names = {key.rsplit('/', 2)[-2] for key in push_actions}
        grown = push_actions | {
            key
            for key, body in local_actions.items()
            if any(f'./.github/actions/{action_name}' in body for action_name in push_names)
        }
        if grown == push_actions:
            break
        push_actions = grown
    push_refs = {f'./.github/actions/{key.rsplit("/", 2)[-2]}' for key in push_actions}
    publishers: set[str] = set()
    for path in sorted((repo / '.github/workflows').glob('*.yml')):
        text = path.read_text(encoding='utf-8')
        if not policy._GCR_HOST.search(text) and not any(ref in text for ref in push_refs):
            continue
        document = policy._yaml_document(text)
        for job_id, job in (document.get('jobs') or {}).items():
            if not isinstance(job, dict) or not isinstance(job.get('steps'), list):
                continue
            errors: list[str] = []
            expanded = policy._expand_steps(job['steps'], local_actions, path.name, job_id, errors)
            job_state = {'var_images': {}, 'tag_images': {}, 'env': {}, 'built_firestore': False}
            for step in expanded:
                _shipments, _unregistered, published = policy._step_shipments(
                    step, document, job, dockerfiles, known, job_state
                )
                if 'backend' in published:
                    publishers.add(path.name)
    assert publishers == {'gcp_backend.yml', 'gcp_backend_auto_dev.yml'}


def test_cutover_consumes_gated_images_without_building():
    """Cutover is exempt only because it consumes; adding a build/push fails."""
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    dockerfiles = policy._runtime_images(repo)
    local_actions = _local_actions(repo)
    name = 'sync_ledger_fence_cutover.yml'
    workflow = (repo / '.github/workflows' / name).read_text(encoding='utf-8')
    assert (
        policy.workflow_gate_violations(workflow, name=name, local_actions=local_actions, dockerfiles=dockerfiles) == []
    )

    built = workflow.replace(
        '      - name: Upload standby cutover state',
        '      - run: docker push gcr.io/example/backend:abc1234\n      - name: Upload standby cutover state',
        1,
    )
    assert built != workflow
    assert policy.workflow_gate_violations(built, name=name, local_actions=local_actions, dockerfiles=dockerfiles)

    # Only the named cutover workflow may invoke the consume helper ungated.
    renamed = policy.workflow_gate_violations(
        workflow, name='renamed_cutover.yml', local_actions=local_actions, dockerfiles=dockerfiles
    )
    assert renamed


def test_new_workflow_pushing_backend_repository_is_ungated_violation():
    policy = _workflow_policy()
    dockerfiles = policy._runtime_images(BACKEND_DIR.parent)
    synthetic = _synthetic_deploy(
        '      - uses: actions/checkout@v7\n      - run: docker push gcr.io/example/backend:anytag\n'
    )
    assert policy.workflow_gate_violations(synthetic, name='synthetic.yml', dockerfiles=dockerfiles)


def test_no_customer_data_gate_for_central_or_qa():
    policy = _workflow_policy()
    repo = BACKEND_DIR.parent
    dockerfiles = policy._runtime_images(repo)
    local_actions = _firestore_local_actions(repo)
    for workflow_name in (
        'gcp_backend.yml',
        'gcp_backend_auto_dev.yml',
    ):
        workflow = (repo / '.github/workflows' / workflow_name).read_text(encoding='utf-8')
        violations = policy.workflow_gate_violations(
            workflow, name=workflow_name, local_actions=local_actions, dockerfiles=dockerfiles
        )
        assert violations == [], violations
        assert not re.search(r"(?m)^\s*project_id:\s*['\"]?based-hardware['\"]?\s*$", workflow), workflow_name


def test_firestore_gate_contract_selects_the_coverage_guard(selector_and_all_tests):
    selector, all_tests = selector_and_all_tests
    contracts = json.loads((BACKEND_DIR / 'testing/workflow_contracts.json').read_text(encoding='utf-8'))
    readiness = next(workflow for workflow in contracts['workflows'] if workflow['id'] == 'firestore_schema_readiness')
    assert '.github/actions/firestore-readiness/action.yml' in readiness['sources']
    assert '.github/workflows/**' in readiness['sources']
    assert 'tests/unit/test_workflow_contracts.py' in readiness['tests']

    selected, _reason = selector.tests_for_changed_paths(
        ['.github/workflows/gcp_models.yml'],
        all_tests,
    )
    assert 'tests/unit/test_workflow_contracts.py' in selected
    assert 'tests/unit/test_reconcile_firestore_indexes.py' in selected


def _workflow_run_step(workflow_name: str, step_name: str):
    document = yaml.safe_load((BACKEND_DIR.parent / '.github/workflows' / workflow_name).read_text(encoding='utf-8'))
    for job in document['jobs'].values():
        for step in job.get('steps') or []:
            if isinstance(step, dict) and step.get('name') == step_name:
                return step
    raise AssertionError(f'{workflow_name} has no step {step_name}')


def _render_run(run: str, substitutions: dict[str, str]) -> str:
    def replace(match):
        key = match.group(1).strip()
        if key in substitutions:
            return substitutions[key]
        raise AssertionError(f'unbound workflow expression {key}')

    rendered = re.sub(r'\$\{\{\s*([^}]+?)\s*\}\}', replace, run)
    assert '${{' not in rendered
    return rendered


_GIT_STUB = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
while args and args[0] == '-C':
    args = args[2:]
tags_file = os.environ.get('STUB_GIT_TAGS', '')
tags = json.load(open(tags_file)) if tags_file and os.path.exists(tags_file) else {}
ancestors_file = os.environ.get('STUB_GIT_ANCESTORS', '')
ancestors = set(json.load(open(ancestors_file))) if ancestors_file and os.path.exists(ancestors_file) else set()
cmd = args[0]
if cmd == 'fetch':
    sys.exit(0)
if cmd == 'cat-file':
    spec = args[-1].removesuffix('^{commit}')
    if ':' in spec:
        # Path-object probe ("<sha>:<path>"): resolvable commits are cohort-aware
        # unless the case explicitly opts out with STUB_GIT_COHORT_PATH_COMMITS.
        cohort_file = os.environ.get('STUB_GIT_COHORT_PATH_COMMITS', '')
        cohort = (
            json.load(open(cohort_file))
            if cohort_file and os.path.exists(cohort_file)
            else list(tags.values()) + list(tags)
        )
        sys.exit(0 if spec.split(':', 1)[0] in cohort else 1)
    sys.exit(0 if spec in tags else 1)
if cmd == 'merge-base':
    sys.exit(0 if args[2] in ancestors else 1)
if cmd == 'rev-parse':
    ref = args[-1]
    if ref in ('HEAD', 'HEAD^{commit}'):
        print(os.environ['STUB_GIT_HEAD']); sys.exit(0)
    if ref == 'origin/main':
        print(os.environ.get('STUB_GIT_MAIN', '')); sys.exit(0)
    sha = tags.get(ref.removesuffix('^{commit}'))
    if sha:
        print(sha[:7] if '--short=7' in args else sha)
        sys.exit(0)
    sys.exit(1)
sys.exit(1)
"""

_KUBECTL_STUB = """#!/usr/bin/env python3
import os, sys
if 'get' in sys.argv and 'deploy/' in ' '.join(sys.argv):
    image = os.environ.get('STUB_KUBECTL_IMAGE', '')
    if image:
        print(image)
        sys.exit(0)
sys.exit(1)
"""

_GCLOUD_STUB = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
if args[:3] == ['container', 'images', 'describe']:
    ref = args[3]
    tag = ref.rsplit(':', 1)[-1]
    tags = json.load(open(os.environ['STUB_GIT_TAGS']))
    if tag in tags and '--format=value(image_summary.digest)' in args:
        print(os.environ.get('STUB_GCLOUD_DIGEST', 'sha256:' + 'e' * 64))
    sys.exit(0 if tag in tags else 1)
if args[:2] == ['config', 'get-value']:
    print(os.environ.get('STUB_GCLOUD_PROJECT', '(unset)'))
    sys.exit(0)
if args == ['auth', 'configure-docker', 'gcr.io', '--quiet']:
    sys.exit(0)
if args[:2] == ['auth', 'print-access-token']:
    print('stub-token')
    sys.exit(0)
if 'indexes' in args and 'composite' in args and 'list' in args:
    first = os.environ.get('STUB_GCLOUD_FIRST_INDEXES')
    if first and Path(first).is_file():
        path = Path(first)
        sys.stdout.write(path.read_text())
        path.unlink()
    else:
        sys.stdout.write(os.environ.get('STUB_GCLOUD_INDEXES', '[]'))
    sys.exit(0)
sys.exit(1)
"""


def _stub_bin(tmp_path: Path) -> Path:
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name, body in (
        ('git', _GIT_STUB),
        ('kubectl', _KUBECTL_STUB),
        ('gcloud', _GCLOUD_STUB),
    ):
        stub = bin_dir / name
        stub.write_text(body, encoding='utf-8')
        stub.chmod(0o755)
    return bin_dir


def _run_step(run: str, env: dict[str, str], substitutions: dict[str, str], tmp_path: Path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    env_file = tmp_path / 'github.env'
    output_file = tmp_path / 'github.output'
    env_file.touch()
    output_file.touch()
    proc = subprocess.run(
        ['bash', '-c', _render_run(run, substitutions)],
        env={**os.environ, **env, 'GITHUB_ENV': str(env_file), 'GITHUB_OUTPUT': str(output_file)},
        capture_output=True,
        text=True,
    )
    outputs = {}
    for output_path in (env_file, output_file):
        if output_path.exists():
            for line in output_path.read_text(encoding='utf-8').splitlines():
                if '=' in line:
                    key, value = line.split('=', 1)
                    outputs[key] = value
    return proc, outputs


def _listen_digest_env(tmp_path, bin_dir, *, reference, source, label=None, **listen):
    """A digest deploy: the registry answers only for ``reference`` and labels it ``label`` (default ``source``)."""
    docker = bin_dir / 'docker'
    docker.write_text(
        '#!/bin/bash\n'
        f'[[ "$1 $2 $3 $4" == "buildx imagetools inspect {reference}" ]] || exit 1\n'
        f'echo {source if label is None else label}\n',
        encoding='utf-8',
    )
    docker.chmod(0o755)
    return (
        {'PATH': f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
        | _listen_env(tmp_path, {source[:7]: source, source: source}, **listen)
        | {'REQUESTED_TAG': '', 'REQUESTED_IMAGE_REFERENCE': reference}
    )


def test_listen_image_reference_admits_only_a_contained_listen_digest(tmp_path):
    step = _workflow_run_step('gcp_backend_listen_helm.yml', 'Resolve backend-listen image tag')
    assert step['env']['REQUESTED_IMAGE_REFERENCE'] == '${{ github.event.inputs.image_reference }}'
    run = step['run']
    bin_dir = _stub_bin(tmp_path)
    digest = 'sha256:' + 'a' * 64
    source = 'c' * 40
    reference = f'gcr.io/test-project/backend@{digest}'
    running = 'gcr.io/test-project/backend:abc1234'

    case = tmp_path / 'admitted'
    env = _listen_digest_env(case, bin_dir, reference=reference, source=source, image=running)
    proc, outputs = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 0, proc.stderr
    # The digest is what Helm pins, the exporter follows it, and the index gate reads the image's commit.
    assert outputs == {
        'BACKEND_LISTEN_SOURCE_SHA': source,
        'BACKEND_LISTEN_IMAGE_DIGEST': digest,
        'neg_coverage_exporter_image_digest': digest,
    }
    assert f'Deploying image digest {reference} ' in proc.stdout

    # No running release is needed: a digest deploy never reads the serving tag.
    case = tmp_path / 'admitted-without-release'
    env = _listen_digest_env(case, bin_dir, reference=reference, source=source, image='')
    proc, outputs = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 0, proc.stderr
    assert outputs['BACKEND_LISTEN_IMAGE_DIGEST'] == digest

    refused = {
        'with-image-tag': ({'REQUESTED_TAG': source[:7]}, {}, 'mutually exclusive'),
        'other-project': ({'REQUESTED_IMAGE_REFERENCE': f'gcr.io/other-project/backend@{digest}'}, {}, 'exactly'),
        'other-image': ({'REQUESTED_IMAGE_REFERENCE': f'gcr.io/test-project/pusher@{digest}'}, {}, 'exactly'),
        'tag-reference': ({'REQUESTED_IMAGE_REFERENCE': 'gcr.io/test-project/backend:abc1234'}, {}, 'exactly'),
        'short-digest': ({'REQUESTED_IMAGE_REFERENCE': reference[:-1]}, {}, 'exactly'),
        'trailing-text': ({'REQUESTED_IMAGE_REFERENCE': reference + ' x'}, {}, 'exactly'),
        'unlabelled': ({}, {'label': ''}, 'cohort-aware commit'),
        'short-label': ({}, {'label': source[:7]}, 'cohort-aware commit'),
        'not-contained': ({}, {'ancestors': []}, 'cohort-aware commit'),
    }
    for name, (overrides, stub, message) in refused.items():
        case = tmp_path / name
        env = _listen_digest_env(case, bin_dir, reference=reference, source=source, image=running, **stub)
        proc, outputs = _run_step(run, env | overrides, _LISTEN_SUBSTITUTIONS, case)
        assert proc.returncode == 1, name
        assert message in proc.stderr, name
        assert outputs == {}, name

    case = tmp_path / 'pre-cohort'
    env = _listen_digest_env(case, bin_dir, reference=reference, source=source, image=running)
    (case / 'cohort-commits.json').write_text(json.dumps([]), encoding='utf-8')
    env |= {'STUB_GIT_COHORT_PATH_COMMITS': str(case / 'cohort-commits.json')}
    proc, outputs = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 1
    assert 'cohort-aware commit' in proc.stderr
    assert outputs == {}

    # The exporter job takes the same digest and never a tag.
    workflow = yaml.safe_load(
        (BACKEND_DIR.parent / '.github/workflows/gcp_backend_listen_helm.yml').read_text(encoding='utf-8')
    )
    exporter = workflow['jobs']['deploy-neg-coverage-exporter']
    assert 'neg_coverage_exporter_image_digest' in exporter['if']
    deploy = exporter['steps'][-1]
    assert deploy['env'] == {'IMAGE_DIGEST': '${{ needs.helm-upgrade.outputs.neg_coverage_exporter_image_digest }}'}
    assert deploy['run'].count('--set-string "image.digest=${IMAGE_DIGEST}" --set-string image.tag= \\\n') == 2
    assert 'image.tag=${' not in deploy['run']


@pytest.mark.parametrize(
    'resolved,pin',
    [
        ({'BACKEND_LISTEN_IMAGE_DIGEST': 'sha256:' + 'a' * 64}, 'image.digest=sha256:' + 'a' * 64),
        ({'BACKEND_LISTEN_IMAGE_TAG': 'abc1234'}, 'image.tag=abc1234'),
    ],
)
def test_listen_dry_run_builds_the_helm_argv_from_one_full_reference(tmp_path, resolved, pin):
    """The dry-run step composes repository plus pin, and the real argv builder turns it into the Helm pin."""
    run = _workflow_run_step('gcp_backend_listen_helm.yml', 'Helm diff (dry run)')['run']
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    calls = tmp_path / 'helm-calls'
    (bin_dir / 'helm').write_text(f'#!/bin/bash\nprintf \'%s\\n\' "$*" >> "{calls}"\n', encoding='utf-8')
    (bin_dir / 'python3').write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n', encoding='utf-8')
    for stub in bin_dir.iterdir():
        stub.chmod(0o755)
    overrides = tmp_path / 'overrides.argv'
    overrides.write_text('', encoding='utf-8')
    rendered = _render_run(
        run, {'vars.ENV': 'prod', 'vars.GCP_PROJECT_ID': 'infra-control', 'vars.RUNTIME_GCP_PROJECT_ID': 'runtime-data'}
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith('BACKEND_LISTEN_')}
    env |= {'PATH': f"{bin_dir}{os.pathsep}{os.environ['PATH']}", 'RUNNER_TEMP': str(tmp_path)}
    env |= {'LISTEN_HELM_ENV_OVERRIDES_ARGV': str(overrides)} | resolved
    bash = shutil.which('bash', path=os.pathsep.join(('/opt/homebrew/bin', os.environ.get('PATH', '')))) or 'bash'
    proc = subprocess.run([bash, '-c', rendered], cwd=BACKEND_DIR.parent, env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    argv = (tmp_path / 'listen-deploy.argv').read_text(encoding='utf-8').splitlines()
    source = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=BACKEND_DIR.parent, text=True).strip()
    assert argv[-4:] == ['--set-string', pin, '--set-string', f'chartSourceCommit={source}']
    assert argv[argv.index('--set') + 1] == 'image.repository=gcr.io/infra-control/backend'
    assert sum(arg.startswith(('image.tag=', 'image.digest=')) for arg in argv) == 1
    # The same argv, plus the client dry run, is what Helm was asked to render.
    assert calls.read_text(encoding='utf-8').splitlines()[-1] == ' '.join([*argv[1:], '--dry-run=client'])


def _listen_env(tmp_path: Path, tags: dict, *, image='', ancestors=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / 'tags.json').write_text(json.dumps(tags), encoding='utf-8')
    (tmp_path / 'ancestors.json').write_text(
        json.dumps(ancestors if ancestors is not None else list(tags) + list(tags.values())), encoding='utf-8'
    )
    return {
        'STUB_GIT_TAGS': str(tmp_path / 'tags.json'),
        'STUB_GIT_ANCESTORS': str(tmp_path / 'ancestors.json'),
        'STUB_GIT_HEAD': 'f' * 40,
        'STUB_GIT_MAIN': 'f' * 40,
        'STUB_KUBECTL_IMAGE': image,
    }


_LISTEN_SUBSTITUTIONS = {
    'vars.ENV': 'prod',
    'vars.GCP_PROJECT_ID': 'test-project',
    'github.event.inputs.environment': 'prod',
}


def test_listen_deploy_tag_resolution_executes_against_stubbed_tools(tmp_path):
    step = _workflow_run_step('gcp_backend_listen_helm.yml', 'Resolve backend-listen image tag')
    run = step['run']
    bin_dir = _stub_bin(tmp_path)
    base_env = {'PATH': f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}

    case = tmp_path / 'kept-tag'
    env = (
        base_env
        | _listen_env(case, {'abc1234': 'c' * 40}, image='gcr.io/test-project/backend:abc1234')
        | {'REQUESTED_TAG': ''}
    )
    proc, outputs = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 0, proc.stderr
    assert outputs['BACKEND_LISTEN_IMAGE_TAG'] == 'abc1234'
    # The kept lane replays an already-gated image; it must not resolve a SHA.
    assert 'BACKEND_LISTEN_SOURCE_SHA' not in outputs

    # A chart-only upgrade must not land cohort-removal values on an image whose
    # commit predates the Firestore cohort resolver.
    case = tmp_path / 'kept-tag-pre-cohort'
    env = base_env | _listen_env(case, {'abc1234': 'c' * 40}, image='gcr.io/test-project/backend:abc1234')
    (case / 'cohort-commits.json').write_text(json.dumps([]), encoding='utf-8')
    env |= {'STUB_GIT_COHORT_PATH_COMMITS': str(case / 'cohort-commits.json'), 'REQUESTED_TAG': ''}
    proc, outputs = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 1
    assert 'cohort resolver' in proc.stderr

    # An unresolvable running tag cannot be proven cohort-aware; the kept lane
    # must fail closed rather than apply cohort-removal values blindly.
    case = tmp_path / 'kept-tag-unresolvable'
    env = base_env | _listen_env(case, {}, image='gcr.io/test-project/backend:eeeeeee') | {'REQUESTED_TAG': ''}
    proc, outputs = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 1
    assert 'BACKEND_LISTEN_SOURCE_SHA' not in outputs

    case = tmp_path / 'explicit-tag'
    env = (
        base_env
        | _listen_env(case, {'ddddddd': 'd' * 40}, image='gcr.io/test-project/backend:abc1234')
        | {'REQUESTED_TAG': 'ddddddd'}
    )
    proc, outputs = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 0, proc.stderr
    assert outputs['BACKEND_LISTEN_IMAGE_TAG'] == 'ddddddd'
    assert outputs['BACKEND_LISTEN_SOURCE_SHA'] == 'd' * 40
    # The exporter is pinned by the digest the admitted tag resolves to.
    assert outputs['neg_coverage_exporter_image_digest'] == 'sha256:' + 'e' * 64

    case = tmp_path / 'explicit-tag-without-digest'
    env |= {'STUB_GCLOUD_DIGEST': ''}
    proc, outputs = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 1
    assert 'does not exist' in proc.stderr
    assert 'neg_coverage_exporter_image_digest' not in outputs

    case = tmp_path / 'kept-digest'
    digest = 'sha256:' + 'a' * 64
    source = 'c' * 40
    registry = 'gcr.io/based-hardware/backend'
    docker = bin_dir / 'docker'
    docker.write_text(
        '#!/bin/bash\n'
        f'[[ "$1 $2 $3 $4" == "buildx imagetools inspect {registry}@{digest}" ]] || exit 1\n'
        f'echo {source}\n',
        encoding='utf-8',
    )
    docker.chmod(0o755)
    env = base_env | _listen_env(case, {'ccccccc': source}, image=f'{registry}@{digest}') | {'REQUESTED_TAG': ''}
    proc, outputs = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 0, proc.stderr
    assert outputs == {'BACKEND_LISTEN_IMAGE_DIGEST': digest}

    case = tmp_path / 'missing-tag'
    env = base_env | _listen_env(case, {'abc1234': 'c' * 40}, image='') | {'REQUESTED_TAG': ''}
    proc, _ = _run_step(run, env, _LISTEN_SUBSTITUTIONS, case)
    assert proc.returncode == 1


def _composite_control_root(tmp_path: Path) -> Path:
    control = tmp_path / 'firestore-workflow'
    (control / '.github' / 'actions' / 'firestore-readiness').mkdir(parents=True)
    scripts_dir = control / 'backend' / 'scripts'
    database_dir = control / 'backend' / 'database'
    scripts_dir.mkdir(parents=True)
    database_dir.mkdir(parents=True)
    backend = BACKEND_DIR
    for name in ('reconcile_firestore_indexes.py', 'firestore_field_indexes.py'):
        (scripts_dir / name).write_text((backend / 'scripts' / name).read_text(encoding='utf-8'), encoding='utf-8')
    for name in (
        '__init__.py',
        'firestore_index_registry.py',
        'firestore_query_types.py',
        'firestore_target.py',
        'home_feed_queries.py',
        'mcp_read_queries.py',
        'review_queries.py',
        'messaging_queries.py',
        'sync_pipeline_indexes.py',
        'batch_pipeline_indexes.py',
        'lifecycle_metrics_indexes.py',
    ):
        (database_dir / name).write_text((backend / 'database' / name).read_text(encoding='utf-8'), encoding='utf-8')
    (scripts_dir / '__init__.py').write_text('', encoding='utf-8')
    return control


def _composite_source_root(tmp_path: Path, manifest) -> Path:
    source = tmp_path / 'firestore-source'
    database_dir = source / 'backend' / 'database'
    database_dir.mkdir(parents=True)
    (database_dir / '__init__.py').write_text('', encoding='utf-8')
    (database_dir / 'firestore_index_registry.py').write_text(
        'import json\n\n\ndef firebase_index_manifest():\n    return json.loads('
        + repr(json.dumps(manifest))
        + ")\n\n\nif __name__ == '__main__':\n    print(json.dumps(firebase_index_manifest()))\n",
        encoding='utf-8',
    )
    (source / 'firestore.indexes.json').write_text(json.dumps(manifest), encoding='utf-8')
    return source


def _composite_run_steps():
    document = yaml.safe_load(
        (BACKEND_DIR.parent / '.github/actions/firestore-readiness/action.yml').read_text(encoding='utf-8')
    )
    return [step for step in document['runs']['steps'] if 'run' in step]


def _run_composite(
    tmp_path: Path,
    *,
    live_indexes,
    first_live_indexes=None,
    source_sha='e' * 40,
    head_sha=None,
    verify_credential_project='false',
    creating_wait_seconds='0',
    run_validate_step=False,
    project='dev-project',
    database='(default)',
):
    workspace = tmp_path / 'ws'
    control = _composite_control_root(tmp_path)
    source = _composite_source_root(
        tmp_path,
        {
            'indexes': [
                {
                    'collectionGroup': 'target_group',
                    'queryScope': 'COLLECTION',
                    'fields': [
                        {'fieldPath': 'a', 'order': 'ASCENDING'},
                        {'fieldPath': 'b', 'order': 'DESCENDING'},
                        {'fieldPath': '__name__', 'order': 'DESCENDING'},
                    ],
                }
            ],
            'fieldOverrides': [],
        },
    )
    checked_out = workspace / '.github' / 'firestore-source'
    checked_out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, checked_out)
    runner_temp = tmp_path / 'runner-temp'
    runner_temp.mkdir(exist_ok=True)
    _stub_bin(tmp_path)
    credentials_path = tmp_path / 'credentials.json'
    credentials_path.write_text('{}', encoding='utf-8')

    substitutions = {
        'inputs.source_sha': source_sha,
        'inputs.project_id': project,
        'inputs.database': database,
        'inputs.verify_credential_project': verify_credential_project,
        'inputs.creating_wait_seconds': creating_wait_seconds,
        'inputs.artifact_suffix': '',
        'runner.temp': str(runner_temp),
        'github.run_id': '1',
        'github.run_attempt': '1',
        'github.action_path': str(control / '.github' / 'actions' / 'firestore-readiness'),
        'github.workspace': str(workspace),
        'steps.firestore-readonly-auth.outputs.credentials_file_path': str(credentials_path),
        'steps.firestore-readonly-auth.outputs.project_id': 'dev-project',
    }
    env = {
        'PATH': f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
        'STUB_GIT_TAGS': str(tmp_path / 'no-tags.json'),
        'STUB_GIT_ANCESTORS': str(tmp_path / 'no-ancestors.json'),
        'STUB_GIT_HEAD': head_sha or source_sha,
        'STUB_GCLOUD_INDEXES': json.dumps(live_indexes),
        'GITHUB_WORKSPACE': str(workspace),
    }
    if first_live_indexes is not None:
        first_indexes_file = tmp_path / 'first-live-indexes.json'
        first_indexes_file.write_text(json.dumps(first_live_indexes), encoding='utf-8')
        env['STUB_GCLOUD_FIRST_INDEXES'] = str(first_indexes_file)

    steps = {step['name']: step for step in _composite_run_steps()}

    def run_named(name):
        step = steps[name]
        step_env = {key: _render_run(str(value), substitutions) for key, value in (step.get('env') or {}).items()}
        return subprocess.run(
            ['bash', '-c', _render_run(step['run'], substitutions)],
            env={**os.environ, **env, **step_env},
            capture_output=True,
            text=True,
        )

    result = run_named('Validate Firestore readiness inputs')
    if result.returncode != 0:
        return result, None
    result = run_named('Verify admitted Firestore source identity')
    if result.returncode != 0:
        return result, None
    check = run_named('Verify serving Firestore indexes')
    validated = None
    if check.returncode != 0 and run_validate_step:
        validated = run_named('Validate blocked Firestore schema proposal')
    return check, validated


def test_firestore_readiness_composite_executes_hermetically(tmp_path):
    index = {
        'collectionGroup': 'target_group',
        'queryScope': 'COLLECTION',
        'fields': [
            {'fieldPath': 'a', 'order': 'ASCENDING'},
            {'fieldPath': 'b', 'order': 'DESCENDING'},
            {'fieldPath': '__name__', 'order': 'DESCENDING'},
        ],
    }
    ready_live = [
        {
            'name': 'projects/dev-project/databases/(default)/collectionGroups/target_group/indexes/x',
            'queryScope': 'COLLECTION',
            'fields': index['fields'],
            'state': 'READY',
        }
    ]

    check, _ = _run_composite(tmp_path / 'ready', live_indexes=ready_live)
    assert check.returncode == 0, check.stderr
    assert 'Firestore index readiness passed' in check.stdout

    creating_case = tmp_path / 'creating-then-ready'
    check, _ = _run_composite(
        creating_case,
        live_indexes=ready_live,
        first_live_indexes=[{**ready_live[0], 'state': 'CREATING'}],
        creating_wait_seconds='2',
    )
    assert check.returncode == 0, check.stderr
    assert 'Waiting for Firestore index builds' in check.stdout
    assert 'Firestore index readiness passed' in check.stdout
    assert not list((creating_case / 'runner-temp').glob('firestore-schema-proposal-*.json'))

    check, validated = _run_composite(tmp_path / 'missing', live_indexes=[], run_validate_step=True)
    assert check.returncode == 1
    assert '::error title=Firestore index readiness failed::' in check.stdout
    assert 'COLLECTION/target_group' in check.stdout + check.stderr
    assert validated is not None and validated.returncode == 0, validated.stderr if validated else ''
    proposals = list((tmp_path / 'missing' / 'runner-temp').glob('firestore-schema-proposal-*.json'))
    assert len(proposals) == 1

    check, _ = _run_composite(tmp_path / 'bad-sha', live_indexes=ready_live, source_sha='not-a-sha')
    assert check.returncode == 1
    assert 'Invalid Firestore source SHA' in check.stdout

    check, _ = _run_composite(tmp_path / 'mismatch', live_indexes=ready_live, head_sha='0' * 40)
    assert check.returncode == 1
    assert 'Firestore source mismatch' in check.stdout

    check, _ = _run_composite(tmp_path / 'stale-prod', live_indexes=[], project='based-hardware')
    assert check.returncode == 1
    assert 'Invalid production Firestore database' in check.stdout


def test_notifications_job_deploy_restores_singleton_before_action_and_reattaches():
    workflow = yaml.safe_load((BACKEND_DIR.parent / '.github/workflows/gcp_notifications_job.yml').read_text())
    steps = workflow['jobs']['deploy']['steps']
    deploy_index = next(i for i, step in enumerate(steps) if step.get('id') == 'deploy')
    deploy = steps[deploy_index]
    assert deploy['uses'] == 'google-github-actions/deploy-cloudrun@v3'
    assert deploy['with']['job'] == '${{ env.SERVICE }}'
    assert deploy['with']['env_vars'] == '${{ steps.runtime-env.outputs.notifications_job_env_vars }}'
    assert deploy['with']['secrets'] == '${{ steps.runtime-env.outputs.notifications_job_secrets }}'
    assert '--container' not in deploy['with']['flags']
    detach = steps[deploy_index - 1]
    attach = steps[deploy_index + 1]
    assert 'attach_cloud_run_gmp_sidecar.py' in detach['run']
    assert '--job --detach' in detach['run']
    assert 'attach_cloud_run_gmp_sidecar.py' in attach['run']
    assert '--job' in attach['run'] and '--detach' not in attach['run']
    assert 'if' not in detach and 'if' not in attach
    assert workflow['concurrency']['cancel-in-progress'] is False


def test_notifications_job_renders_the_verified_gateway_endpoint():
    """The manifest default for OMI_LLM_GATEWAY_URL is the inert http://127.0.0.1:9.

    The 2026-10-10 deploy rendered without the gated endpoint and every daily
    recap generation failed with APIConnectionError until the next redeploy.
    """
    workflow = yaml.safe_load(
        (BACKEND_DIR.parent / ".github" / "workflows" / "gcp_notifications_job.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["deploy"]["steps"]
    ids = [step.get("id") for step in steps]
    gate = ids.index("gateway-serving")
    render = ids.index("runtime-env")
    assert gate < render
    assert "verify-llm-gateway-serving.py" in steps[gate]["run"]
    assert "--github-output" in steps[gate]["run"]
    assert steps[render]["env"]["OMI_LLM_GATEWAY_URL"] == "${{ steps.gateway-serving.outputs.gateway_url }}"
    assert "http://127.0.0.1:9" in steps[render]["run"]


def _gcp_backend_workflow() -> dict:
    return yaml.safe_load((BACKEND_DIR.parent / '.github/workflows/gcp_backend.yml').read_text(encoding='utf-8'))


def test_backend_dispatch_input_names_its_requester():
    """Every manual backend dispatch names who requested it (lead ruling 310a7c).

    Prod run 40214727824 (2026-10-25) could not be traced to any session: every
    agent dispatches as the shared account, so the run itself must carry the
    requester. `required` alone is not enough -- the REST API does not enforce
    required string inputs -- so the prod boundary step checks it again.
    """
    workflow = _gcp_backend_workflow()
    triggers = workflow.get('on', workflow.get(True))
    inputs = triggers['workflow_dispatch']['inputs']

    requested_by = inputs['requested_by']
    assert requested_by['type'] == 'string'
    assert requested_by['required'] is True
    assert 'lane label or session' in requested_by['description']

    run_name = workflow['run-name']
    assert 'inputs.requested_by' in run_name
    # Non-dispatch triggers still render the event and actor instead of blanks.
    assert 'inputs.environment || github.event_name' in run_name
    assert 'inputs.requested_by || github.actor' in run_name


def test_backend_prod_boundary_rejects_dispatches_without_a_requester(tmp_path):
    """The prod boundary check fails closed when requested_by is empty or
    whitespace, echoes the requester into the log, and ignores it for
    development dispatches."""
    workflow = _gcp_backend_workflow()
    job = workflow['jobs']['validate-production-boundary']
    step = next(step for step in job['steps'] if step.get('env', {}).get('DEPLOY_ENVIRONMENT') is not None)
    assert step['env']['REQUESTED_BY'] == '${{ github.event.inputs.requested_by }}'

    script = tmp_path / 'boundary.sh'
    # Expand the inline deploy_gateway expressions the way the dispatcher does;
    # literal ${{ }} is not valid bash and is irrelevant to the requester check.
    script.write_text(re.sub(r'\$\{\{[^}]*\}\}', 'false', step['run']), encoding='utf-8')

    def run_boundary(environment: str, requested_by: str) -> subprocess.CompletedProcess:
        env = {
            **os.environ,
            'DEPLOY_ENVIRONMENT': environment,
            'DEPLOY_TARGETS': 'cloud-run-only',
            'WORKFLOW_MODE': 'deploy',
            'SERVICE_IMAGES': '',
            'GITHUB_OUTPUT': str(tmp_path / 'boundary-output'),
            'REQUESTED_BY': requested_by,
            'RELEASE_SHA': '',
            'SKIP_ELIGIBILITY': 'false',
            'BREAK_GLASS_LOCK': 'false',
        }
        return subprocess.run(['bash', str(script)], env=env, capture_output=True, text=True)

    rejected = run_boundary('prod', '   ')
    assert rejected.returncode != 0
    assert '::error::' in rejected.stdout and 'requested_by' in rejected.stdout

    accepted = run_boundary('prod', 'train:nightly-42')
    assert accepted.returncode == 0, accepted.stderr
    assert 'requested_by=train:nightly-42' in accepted.stdout

    development = run_boundary('development', '')
    assert development.returncode == 0, development.stderr


def test_backend_traffic_repair_prod_dispatch_needs_a_requester(tmp_path):
    """repair-traffic-only is an independent prod mutation path: it skips
    validate-production-boundary and validates in its own first step, so the
    requester check must live there too (Luna round 1, PR #23694)."""
    workflow = _gcp_backend_workflow()
    steps = workflow['jobs']['repair-traffic']['steps']
    step = next(step for step in steps if step.get('name') == 'Validate Environment Input')
    assert step['env']['REQUESTED_BY'] == '${{ github.event.inputs.requested_by }}'

    script = tmp_path / 'repair.sh'
    # Expand the inline github.event.inputs.environment expressions the way the
    # dispatcher does; literal ${{ }} is not valid bash.
    script.write_text(
        re.sub(r'\$\{\{\s*github\.event\.inputs\.(\w+)\s*\}\}', r'${INPUT_\1}', step['run']),
        encoding='utf-8',
    )

    def run_repair(environment: str, requested_by: str) -> subprocess.CompletedProcess:
        env = {**os.environ, 'INPUT_environment': environment, 'REQUESTED_BY': requested_by}
        return subprocess.run(['bash', str(script)], env=env, capture_output=True, text=True)

    rejected = run_repair('prod', '')
    assert rejected.returncode != 0
    assert '::error::' in rejected.stdout and 'requested_by' in rejected.stdout

    accepted = run_repair('prod', 'op1')
    assert accepted.returncode == 0, accepted.stderr
    assert 'requested_by=op1' in accepted.stdout

    development = run_repair('development', '')
    assert development.returncode == 0, development.stderr


DETECT_CHANGES_WORKFLOWS = ("backend-checks", "desktop-checks", "mobile-app-checks", "repo-checks", "web-checks")


def _detect_job_sparse_paths(workflow: str) -> set[str]:
    path = BACKEND_DIR.parent / ".github" / "workflows" / f"{workflow}.yml"
    job = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]["changes"]
    checkout = next(step for step in job["steps"] if str(step.get("uses", "")).startswith("actions/checkout@"))
    options = checkout.get("with", {})
    assert options.get("sparse-checkout-cone-mode") is False, workflow
    assert options.get("filter") == "blob:none", workflow
    return {line.strip().lstrip("/") for line in str(options["sparse-checkout"]).splitlines() if line.strip()}


def test_detect_changes_sparse_checkout_covers_every_file_the_action_loads():
    """SCA-6656: detect jobs check out only what detection reads.

    Static tripwire: the file closure is derived from the action's run script
    and the prediction script's import-time loads, so adding a dependency
    without widening the five sparse lists fails here instead of failing every
    Detect Changes job in CI (panel review-20261204t032053-cf2e F1).
    """
    repo = BACKEND_DIR.parent
    action = (repo / ".github/actions/detect-changes/action.yml").read_text(encoding="utf-8")
    predictor = (repo / "scripts/pre_push_ci_prediction.py").read_text(encoding="utf-8")
    required = {".github/actions/detect-changes/"}
    required |= set(re.findall(r"(?<![\w./-])(scripts/[\w.-]+)", action))
    required |= set(re.findall(r'REPO_ROOT / "([^"]+)"', predictor))
    assert {"scripts/changed-files", "scripts/pre_push_ci_prediction.py"} <= required
    for workflow in DETECT_CHANGES_WORKFLOWS:
        missing = sorted(required - _detect_job_sparse_paths(workflow))
        assert not missing, f"{workflow} Detect Changes sparse checkout omits {missing}"


BLOBLESS_CHECKOUT_JOBS = ("changes", "main-push-manifest", "hygiene", "formatting")

# Run 50377370449 attempt 1 (job 155422385641, Priority / Detect Changes) died
# with "Failed to connect to github.com port 443 ... Couldn't connect to
# server" and "Connection reset by peer" across actions/checkout's three ref
# fetches and the recovery's three 20s-spaced attempts (~90s total); attempt 2
# of the same commit passed. The recovery must wait out a connectivity outage
# inside its step ceiling instead of stopping at a fixed short attempt count.
MIN_CHECKOUT_RETRY_SECONDS = 240
MIN_CHECKOUT_RETRY_MARGIN_SECONDS = 60


def _blobless_workflow_documents(workflows: list[Path]) -> dict[str, dict]:
    """Parse only the workflows whose text can declare a blobless checkout.

    The sweep has to cover every workflow, but a full parse of all ~94 files
    costs 0.84-1.99s of call-phase CPU against a 1.0s fast-unit fail limit, so
    runner contention alone tripped the duration guard: Backend Unit Tests run
    49323324718 attempt 1, shard 1/1, measured 1.65s in the shard and 1.22s in
    isolation, and the same commit passed on attempt 2. Reading each workflow's
    text first, and parsing the rest with CSafeLoader, keeps the sweep
    exhaustive while parsing only the files that can still produce a gap.

    The filter is sound, not a sample: every step
    ``_blobless_checkout_recovery_gaps`` inspects carries the literal
    ``blob:none`` in its parsed ``filter`` value, and that value is written in
    the file -- an expression or matrix entry that selects it is spelled out
    there too -- so a workflow whose text lacks the literal has no such step.
    """
    documents: dict[str, dict] = {}
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    for path in workflows:
        text = path.read_text(encoding="utf-8")
        if "blob:none" not in text:
            continue
        document = yaml.load(text, Loader=loader)
        if isinstance(document, dict):
            documents[path.name] = document
    return documents


def _blobless_checkout_recovery_gaps(document: dict) -> list[str]:
    """Reasons a blobless checkout's hydration retry can fail open or be absent."""
    gaps: list[str] = []
    for job_name, job in document.get("jobs", {}).items():
        steps = job.get("steps", [])
        for index, step in enumerate(steps):
            options = step.get("with", {})
            if not str(step.get("uses", "")).startswith("actions/checkout@"):
                continue
            # An expression can choose the filter per event (Backend Emulator
            # Proofs checks out blobless on pull requests and merge groups
            # only), so a literal comparison would skip exactly the checkouts
            # whose depth and cone also vary.
            if "blob:none" not in str(options.get("filter", "")):
                continue
            where = f"{job_name} checkout"
            depth = str(options.get("fetch-depth", ""))
            # A depth expression can evaluate to '0' on some events, so the
            # recovery must be able to restore the branch heads those events
            # diff against.
            keeps_history = depth == "0" or "${{" in depth
            shallow_only = depth != "0" and "${{" not in depth
            # The step's own working directory decides where its git commands
            # bind; a recovery that inherits a package subdirectory repairs a
            # different lock and evaluates a different tree.
            if step.get("id") != "checkout":
                gaps.append(f"{where} has no id for the recovery to test")
            if step.get("continue-on-error") is not True:
                gaps.append(f"{where} aborts the job before the recovery can run")
            recovery = steps[index + 1] if index + 1 < len(steps) else {}
            if recovery.get("if") != "steps.checkout.outcome == 'failure'":
                gaps.append(f"{where} is not followed by a recovery gated on the failed checkout")
                continue
            script = str(recovery.get("run", ""))
            env = recovery.get("env", {})
            if env.get("TARGET_SHA") != options.get("ref"):
                gaps.append(f"{where} recovery fetches {env.get('TARGET_SHA')!r}, not the checked-out ref")
            workdir = str(recovery.get("working-directory", ""))
            if workdir and "${{ github.workspace }}" not in workdir:
                gaps.append(f"{where} recovery runs in {workdir!r}, not the checkout root")
            deadline = re.search(r"retry_deadline=\$\(\( SECONDS \+ (\d+) \)\)", script)
            if deadline is None:
                gaps.append(f"{where} recovery has no wall-clock retry deadline")
            else:
                retry_seconds = int(deadline.group(1))
                if retry_seconds < MIN_CHECKOUT_RETRY_SECONDS:
                    gaps.append(
                        f"{where} recovery retries for only {retry_seconds}s, shorter than {MIN_CHECKOUT_RETRY_SECONDS}s"
                    )
                if "while :; do" not in script:
                    gaps.append(f"{where} recovery defines a deadline it never enforces")
                if "sleep_for=$(( remaining / 2 ))" not in script:
                    gaps.append(f"{where} recovery can sleep its remaining budget away instead of retrying")
                ceiling = recovery.get("timeout-minutes")
                if not isinstance(ceiling, int) or ceiling * 60 - retry_seconds < MIN_CHECKOUT_RETRY_MARGIN_SECONDS:
                    gaps.append(
                        f"{where} recovery ceiling {ceiling!r} leaves under "
                        f"{MIN_CHECKOUT_RETRY_MARGIN_SECONDS}s beyond its {retry_seconds}s deadline"
                    )
            for needed, reason in (
                ("--filter=blob:none", "re-fetches without the blobless filter"),
                ('git checkout --progress --force "$TARGET_SHA"', "does not re-checkout the target"),
                ("git diff --quiet HEAD --", "drops the tree-completeness gate"),
            ):
                if needed not in script:
                    gaps.append(f"{where} recovery {reason}")
            # The recovery must restore the same depth the checkout promised: a
            # full-history checkout whose retry is depth-1 loses the merge base
            # every diff above starts from, and a shallow checkout whose retry
            # is unbounded pays the transfer the shallow clone existed to skip.
            if keeps_history:
                if "'+refs/heads/*:refs/remotes/origin/*'" not in script:
                    gaps.append(f"{where} recovery re-fetches without the branch heads its merge base needs")
            elif shallow_only and f"--depth={depth or 1} " not in script:
                gaps.append(f"{where} shallow recovery does not re-fetch at its own depth")
            if script.strip().splitlines()[-1].strip() != "exit 1":
                gaps.append(f"{where} recovery does not fail the job when exhausted")
            cone = [line.strip() for line in str(options.get("sparse-checkout", "")).splitlines() if line.strip()]
            declared = str(env.get("SPARSE_PATTERNS", "")).split()
            if cone:
                if declared != cone:
                    gaps.append(f"{where} recovery does not re-apply the sparse cone")
                elif options.get("sparse-checkout-cone-mode") is False:
                    if "git sparse-checkout set --no-cone" not in script:
                        gaps.append(f"{where} recovery never re-applies the sparse cone")
                elif "git sparse-checkout init --cone" not in script:
                    gaps.append(f"{where} recovery never re-applies the cone-mode tree")
            elif declared:
                gaps.append(f"{where} recovery declares a sparse cone the checkout does not materialize")
    return gaps


def _checkout_recovery_lock_cleanup_gaps(document: dict) -> list[str]:
    """Reasons a checkout recovery step cannot clear locks left by a timed-out checkout."""
    gaps: list[str] = []
    for job_name, job in document.get("jobs", {}).items():
        if not isinstance(job, dict):
            continue
        for step in job.get("steps", []) or []:
            if not isinstance(step, dict):
                continue
            name = str(step.get("name", ""))
            if not name.startswith("Recover checkout"):
                continue
            script = str(step.get("run", ""))
            clears_locks = any(
                "rm -f" in line and "index.lock" in line and "shallow.lock" in line for line in script.splitlines()
            )
            if not clears_locks:
                gaps.append(f"{job_name} {name} does not clear stale index and shallow fetch locks")
    return gaps


def test_every_checkout_recovery_clears_stale_index_and_shallow_fetch_locks():
    """SCA-11432: a timed-out shallow fetch's shallow.lock must not wedge every recovery retry.

    Web Checks run 52225501503 attempt 1 (Frontend Lint, PR 31323) timed out its
    depth-1 actions/checkout fetch after 10 minutes, leaving .git/shallow.lock
    behind. The recovery cleared only index.lock, so all 16 attempts failed with
    "Unable to create .../.git/shallow.lock: File exists"; attempt 2 of the same
    commit passed. Every checkout recovery must clear both stale locks before
    retrying.
    """
    workflows = sorted((BACKEND_DIR.parent / ".github/workflows").glob("*.yml"))
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    gaps: list[str] = []
    checked = 0
    for path in workflows:
        text = path.read_text(encoding="utf-8")
        if "Recover checkout" not in text:
            continue
        document = yaml.load(text, Loader=loader)
        if not isinstance(document, dict):
            continue
        recovered = sum(
            1
            for job in document.get("jobs", {}).values()
            if isinstance(job, dict)
            for step in job.get("steps", []) or []
            if isinstance(step, dict) and str(step.get("name", "")).startswith("Recover checkout")
        )
        if recovered:
            checked += recovered
            gaps.extend(f"{path.name}: {gap}" for gap in _checkout_recovery_lock_cleanup_gaps(document))
    assert checked >= 1, "no checkout recovery steps found to sweep"
    assert gaps == [], "\n".join(gaps)

    web_checks = (BACKEND_DIR.parent / ".github/workflows/web-checks.yml").read_text(encoding="utf-8")
    tampered = yaml.load(web_checks.replace(" .git/shallow.lock", ""), Loader=loader)
    assert _checkout_recovery_lock_cleanup_gaps(tampered), "dropping shallow.lock cleanup must fail the sweep"


def test_blobless_checkouts_retry_their_hydration():
    """A truncated blob pack must not red a merge gate on a clean commit.

    A blobless checkout hydrates the working tree with one on-demand blob pack
    inside actions/checkout, and the action retries only its ref fetch. Repo
    Checks run 48610481610 attempt 1 (Formatting job 149401078012) died there
    with "fatal: early EOF" / "fatal: fetch-pack: invalid index-pack output" /
    "could not fetch 0dfa0dd8... from promisor remote", and the same commit
    passed on attempt 2. Detect Changes gates every other job through `needs`,
    so a truncated pack there skips the whole run; each blobless checkout must
    keep its job alive and be followed by the recovery that re-fetches,
    re-checks out, and verifies the tree against HEAD before any check runs.
    """
    workflow = BACKEND_DIR.parent / ".github/workflows/repo-checks.yml"
    document = yaml.safe_load(workflow.read_text(encoding="utf-8"))

    assert _blobless_checkout_recovery_gaps(document) == []
    jobs = [
        job_name
        for job_name, job in document["jobs"].items()
        for step in job.get("steps", [])
        if str(step.get("uses", "")).startswith("actions/checkout@")
        and step.get("with", {}).get("filter") == "blob:none"
    ]
    assert jobs == list(BLOBLESS_CHECKOUT_JOBS)


def test_every_blobless_checkout_in_every_workflow_retries_its_hydration():
    """The recovery pair must cover every blobless checkout, not one workflow.

    FC-blobless-checkout-truncated-hydration was adopted workflow by workflow
    and recurred in each one it had not reached yet: Backend Unit Tests run
    49289423924 attempt 1 (job "Resolve CI Tier") died in its blobless
    checkout's hydration with "fatal: protocol error: bad pack header" /
    "could not fetch dbe2462... from promisor remote", and the same commit
    passed on attempt 2 (Backend unit suite and its shard green on the rerun).
    A new blobless checkout without the recovery reopens the class, so this
    sweep fails on the first one that lacks it.
    """
    workflows = sorted((BACKEND_DIR.parent / ".github/workflows").glob("*.yml"))
    assert workflows, "no workflows found to sweep"
    documents = _blobless_workflow_documents(workflows)
    assert documents, "no workflow declaring a blobless checkout found to sweep"
    gaps: list[str] = []
    for name, document in documents.items():
        gaps.extend(f"{name}: {gap}" for gap in _blobless_checkout_recovery_gaps(document))
    assert gaps == [], "\n".join(gaps)


def test_backend_unit_shard_sparse_checkout_keeps_blobless_recovery_contract():
    """A sparse checkout is blobless in actions/checkout v7 even without ``filter``.

    Backend Unit Tests run 51390342120 attempt 1 (Backend unit shard 6/8, job
    158790950760) died in its lazy blob hydration with "Operation too slow.
    Less than 1000 bytes/sec transferred the last 60 seconds" / "could not fetch
    ... from promisor remote"; attempt 2 of the same commit passed. The shard
    checkout keeps an explicit ``filter: blob:none`` so the blobless recovery
    sweep inspects it; removing that filter would silently reopen the hole
    because actions/checkout still defaults a sparse checkout to blob:none.
    """
    repo = BACKEND_DIR.parent
    document = yaml.load(
        (repo / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8"),
        Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader),
    )
    shard = document["jobs"]["backend-unit-shard"]
    checkouts = [
        (index, step)
        for index, step in enumerate(shard["steps"])
        if str(step.get("uses", "")).startswith("actions/checkout@")
    ]
    assert len(checkouts) == 1
    index, checkout = checkouts[0]
    assert checkout["with"]["filter"] == "blob:none"
    assert checkout["with"]["sparse-checkout"]
    assert _blobless_checkout_recovery_gaps({"jobs": {"backend-unit-shard": shard}}) == []
    recovery = shard["steps"][index + 1]
    assert recovery["env"]["UNIT_HISTORY_REQUIRED"] == "${{ needs.ci-tier.outputs.unit_history_required }}"
    assert "--depth=1" in recovery["run"]


def test_backend_unit_shard_recovery_replays_the_claimed_fetch_depth(tmp_path):
    """The shard recovery must fetch full history for baselines and depth 1 otherwise."""
    repo = BACKEND_DIR.parent
    document = yaml.load(
        (repo / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8"),
        Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader),
    )
    recovery = next(
        step
        for step in document["jobs"]["backend-unit-shard"]["steps"]
        if step.get("name") == "Recover checkout after a truncated blob fetch"
    )
    script = recovery["run"]
    for history in ("true", "false"):
        git_log = tmp_path / f"git-{history}.log"
        harness = (
            "SECONDS=0\n"
            'git() { printf "%s\\n" "$*" >> "$GIT_LOG"; return 0; }\n'
            'sleep() { SECONDS=$(( SECONDS + $1 )); }\n'
            f"{script}\n"
        )
        env = dict(
            os.environ,
            TARGET_SHA="0" * 40,
            UNIT_HISTORY_REQUIRED=history,
            SPARSE_PATTERNS="/* !/.agent-artifacts/ !/omi/ !/omiGlass/",
            GIT_LOG=str(git_log),
        )
        result = subprocess.run(
            ["bash", "-e", "-c", harness],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        calls = git_log.read_text(encoding="utf-8").splitlines()
        fetch = next(call for call in calls if " fetch " in f" {call} ")
        assert "--filter=blob:none" in fetch
        assert ("--depth=1" in fetch) == (history == "false")
        if history == "true":
            assert "+refs/heads/*:refs/remotes/origin/*" in fetch
        assert any("sparse-checkout set --no-cone" in call for call in calls)
        assert any("checkout --progress --force" in call for call in calls)
        assert any("diff --quiet HEAD --" in call for call in calls)


def test_adversarial_blobless_checkout_recovery_removal_detected():
    """Dropping any half of the recovery pair must fail the guard above."""
    workflow = BACKEND_DIR.parent / ".github/workflows/repo-checks.yml"
    text = workflow.read_text(encoding="utf-8")
    assert _blobless_checkout_recovery_gaps(yaml.safe_load(text)) == []

    for tamper, replacement in (
        ("continue-on-error: true", "continue-on-error: false"),
        ("if: steps.checkout.outcome == 'failure'", "if: success()"),
        ('TARGET_SHA: ${{ inputs.nightly_main_sha || github.sha }}', "TARGET_SHA: ${{ github.ref }}"),
        ("git diff --quiet HEAD --", "true"),
        ("git checkout --progress --force", "git checkout"),
        ("fetch-depth: 0", "fetch-depth: 1"),
        ("SPARSE_PATTERNS: /", "SPARSE_IGNORED: /"),
        ("git sparse-checkout set --no-cone", "true"),
        ("retry_deadline=$(( SECONDS + 480 ))", "retry_deadline=$(( SECONDS + 60 ))"),
        ("while :; do", "for attempt in 1 2 3; do"),
        ("sleep_for=$(( remaining / 2 ))", "sleep_for=$remaining"),
        ("exit 1", "exit 0"),
    ):
        assert tamper in text, tamper
        with_gap = yaml.safe_load(text.replace(tamper, replacement))
        assert _blobless_checkout_recovery_gaps(with_gap), tamper


def test_checkout_recovery_uses_its_deadline_instead_of_sleeping_it_away(tmp_path):
    """A final partial backoff must not consume the last attempts.

    Panel review-20261218t204917-9652 F1: with 50s left and a 60s backoff the
    loop slept all 50s and exited without another attempt, cutting the retry
    window short. Run the real recovery script with a stubbed clock and git so
    the last attempt lands at the deadline.
    """
    workflow = BACKEND_DIR.parent / ".github/workflows/repo-checks.yml"
    document = yaml.load(workflow.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    recovery = next(
        step
        for step in document["jobs"]["changes"]["steps"]
        if step.get("name") == "Recover checkout after a truncated blob fetch"
    )
    script = recovery["run"]
    deadline_match = re.search(r"retry_deadline=\$\(\( SECONDS \+ (\d+) \)\)", script)
    assert deadline_match is not None
    deadline = int(deadline_match.group(1))
    attempt_log = tmp_path / "attempts.log"
    harness = (
        "SECONDS=0\n"
        'git() { printf "%s\\n" "$SECONDS" >> "$ATTEMPT_LOG"; return 1; }\n'
        'sleep() { SECONDS=$(( SECONDS + $1 )); }\n'
        f"{script}\n"
    )
    env = dict(os.environ, TARGET_SHA="0" * 40, SPARSE_PATTERNS=".github", ATTEMPT_LOG=str(attempt_log))
    result = subprocess.run(
        ["bash", "-e", "-c", harness],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 1, result.stderr
    attempts = [int(line) for line in attempt_log.read_text(encoding="utf-8").splitlines()]
    assert len(attempts) > 3
    assert deadline - 1 <= attempts[-1] <= deadline + 2, attempts


def test_shallow_checkout_recovery_removes_stale_locks_before_retrying(tmp_path):
    """A timed-out shallow fetch's lock files must be gone before the retry fetches.

    Web Checks run 52225501503 attempt 1 left .git/shallow.lock after its
    depth-1 checkout timed out; the recovery removed only index.lock and failed
    all 16 attempts on the stale shallow lock. Run the real recovery script
    against a tree carrying both locks and fail its fetch if either survives.
    """
    workflow = BACKEND_DIR.parent / ".github/workflows/web-checks.yml"
    document = yaml.load(workflow.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    recovery = next(
        step
        for step in document["jobs"]["frontend-lint"]["steps"]
        if step.get("name") == "Recover checkout after a truncated fetch"
    )
    script = recovery["run"]
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "index.lock").write_text("", encoding="utf-8")
    (git_dir / "shallow.lock").write_text("", encoding="utf-8")
    call_log = tmp_path / "calls.log"
    harness = (
        "SECONDS=0\n"
        "git() {\n"
        '  case "$*" in\n'
        '    *"rev-parse --absolute-git-dir"*) printf "%s\\n" "$PWD/.git" ;;\n'
        '    *" fetch "*) { [ ! -e .git/index.lock ] && [ ! -e .git/shallow.lock ]; } || return 1; printf "fetch\\n" >> "$CALL_LOG" ;;\n'
        "    *) return 0 ;;\n"
        "  esac\n"
        "}\n"
        "sleep() { SECONDS=$(( SECONDS + $1 )); }\n"
        f"{script}\n"
    )
    env = dict(os.environ, TARGET_SHA="0" * 40, CALL_LOG=str(call_log))
    result = subprocess.run(
        ["bash", "-e", "-c", harness],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert call_log.read_text(encoding="utf-8").splitlines() == ["fetch"]


def test_blobless_sweep_still_parses_a_workflow_that_declares_one(tmp_path):
    """Reading before parsing must not skip the files the sweep exists to check.

    The sweep counts coverage from each workflow's text and parses only the
    files that spell out a blobless checkout, so a prefilter that also dropped
    such a file would retire the guard silently. A workflow added with the
    checkout but without the recovery must still be reported.
    """
    clean = tmp_path / "no-checkouts.yml"
    clean.write_text(
        "name: no checkouts\non: push\njobs:\n  lint:\n    runs-on: ubuntu-latest\n    steps:\n      - run: true\n",
        encoding="utf-8",
    )
    text = (BACKEND_DIR.parent / ".github/workflows/repo-checks.yml").read_text(encoding="utf-8")
    broken = tmp_path / "new-lane.yml"
    broken.write_text(text.replace("continue-on-error: true", "continue-on-error: false"), encoding="utf-8")

    documents = _blobless_workflow_documents(sorted(tmp_path.glob("*.yml")))

    assert sorted(documents) == ["new-lane.yml"]
    gaps = _blobless_checkout_recovery_gaps(documents["new-lane.yml"])
    assert any("aborts the job before the recovery can run" in gap for gap in gaps), gaps


def test_detect_changes_reads_changed_files_from_head_in_a_sparse_worktree(tmp_path):
    """A changed file outside the sparse set must classify as it does in a full checkout.

    Before SCA-6656's fix the worktree read returned None for an absent file,
    which _is_codegen_input treats as a deleted codegen input, so every plain
    Dart change would wake Flutter Codegen.
    """
    resolver = _load_repo_script("pre_push_ci_prediction")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    dart = tmp_path / "app/lib/utils/date_formats.dart"
    dart.parent.mkdir(parents=True)
    dart.write_text("class DateFormats {}\n", encoding="utf-8")
    (tmp_path / "keep.txt").write_text("x\n", encoding="utf-8")
    subprocess.run([*git, "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run([*git, "-C", str(tmp_path), "commit", "-qm", "seed"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "sparse-checkout", "set", "--no-cone", "/keep.txt"], check=True)
    assert not dart.exists()

    read = resolver.current_text_reader(tmp_path)
    assert read("app/lib/utils/date_formats.dart") == "class DateFormats {}\n"
    plan = resolver.resolve_impact(["app/lib/utils/date_formats.dart"], read_text=read, read_base_text=read)
    assert resolver.github_outputs(plan)["has_app_codegen"] == "false"

    subprocess.run(["git", "-C", str(tmp_path), "sparse-checkout", "disable"], check=True)
    assert resolver.current_text_reader(tmp_path) is resolver._default_read_text
