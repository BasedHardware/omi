"""Cross-plane Go runtime wiring contract (scripts/go_runtime_contract.py).

The checked-in tree must introduce no violation beyond backend/deploy/go_runtime_known_gaps.json, and
every gap entry must still occur. Each mutation re-creates one of the Go go-live gaps on an in-memory
copy of the relevant file and proves the contract turns it red:

- SCA-3883 / #27811: prod workerd serves erase/intake with no Workload Identity service account
- SCA-4373: workerd vendor keys mounted ``optional: true``, so a vendor route vanishes silently (fixed;
  the mutations below re-create it)
- SCA-4373: Python reads Go env that the prod Cloud Run manifest or the GPU worker chart never declares
- workerd kill switches no chart value could set, and the repair hold its sealer never received
"""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

import pytest

from scripts import go_runtime_contract as contract
from scripts import select_backend_unit_tests as selector

TEST_PATH = 'tests/unit/test_go_runtime_contract.py'
GSA_KEY = 'workerd-gsa|prod|firestoreServiceAccount'
SONIOX_OPTIONAL = 'workerd-vendor-key-optional|prod|SONIOX_API_KEY'
MODULATE_OPTIONAL = 'workerd-vendor-key-optional|prod|MODULATE_API_KEY'
REQUIRED_VENDOR_KEY = '                  key: {{ $key }}\n            {{- end }}'
OPTIONAL_VENDOR_KEY = '                  key: {{ $key }}\n                  optional: true\n            {{- end }}'
ERASE_URL = 'go-env-undeclared|cloud_run|GO_QUEUE_ERASE_URL'
COMPUTE_URL = 'go-env-undeclared|batch-pipeline-worker|BATCH_PIPELINE_GO_COMPUTE_URL'


@pytest.fixture(scope='module')
def repo() -> contract.Sources:
    return contract.Sources()


def _read(repo: contract.Sources, path: str) -> str:
    text = repo.text(path)
    assert text is not None, path
    return text


def _with(repo: contract.Sources, **overrides: str | None) -> contract.Sources:
    return contract.Sources(root=repo.root, overrides={**repo.overrides, **overrides})


def _without_gap(repo: contract.Sources, key: str) -> contract.Sources:
    data = json.loads(_read(repo, contract.KNOWN_GAPS))
    data['gaps'] = [gap for gap in data['gaps'] if gap['key'] != key]
    return _with(repo, **{contract.KNOWN_GAPS: json.dumps(data)})


def _replace(repo: contract.Sources, path: str, old: str, new: str) -> contract.Sources:
    text = _read(repo, path)
    assert old in text, f'{old!r} not in {path}'
    return _with(repo, **{path: text.replace(old, new)})


def _stale_keys(report: contract.Report) -> set[str]:
    return {gap.key for gap in report.stale}


def test_checked_in_tree_matches_known_gaps(repo):
    report = contract.check(repo)
    assert report.ok, '\n'.join(report.lines())


def _without_gsa_binding(repo: contract.Sources) -> str:
    return re.sub(r'^firestoreServiceAccount:.*\n?', '', _read(repo, contract.WORKERD_VALUES_PROD), flags=re.MULTILINE)


def test_tonights_gaps_are_detected_and_tracked(repo):
    violations = contract.evaluate(repo)
    assert all(key.startswith('go-kill-switch-unmounted|pushd|') for key in violations), violations
    assert SONIOX_OPTIONAL not in violations and MODULATE_OPTIONAL not in violations  # resolved by PR #27925
    assert COMPUTE_URL not in violations  # resolved by PR #27841
    assert GSA_KEY not in violations  # resolved by PR #27811
    assert ERASE_URL not in violations  # resolved by SCA-3883 Arm overlay
    gaps, errors = contract.load_gaps(_read(repo, contract.KNOWN_GAPS))
    assert not errors
    assert {(gap.key, gap.issue) for gap in gaps} == {(key, 'SCA-8182') for key in violations}


# Invariant 1: workerd Workload Identity.


def test_removing_the_gsa_gap_fails(repo):
    unwired = _with(repo, **{contract.WORKERD_VALUES_PROD: _without_gsa_binding(repo)})
    report = contract.check(unwired)
    assert GSA_KEY in report.unexpected
    assert 'firestoreServiceAccount' in report.unexpected[GSA_KEY]


def test_binding_the_gsa_makes_the_gap_entry_stale(repo):
    gaps_data = json.loads(_read(repo, contract.KNOWN_GAPS))
    gaps_data['gaps'].append({'key': GSA_KEY, 'issue': 'SCA-3883', 'why': 'synthetic stale check'})
    report = contract.check(_with(repo, **{contract.KNOWN_GAPS: json.dumps(gaps_data)}))
    assert GSA_KEY in _stale_keys(report)
    assert any('remove the resolved entry' in line and GSA_KEY in line for line in report.lines())


def test_malformed_gsa_is_a_violation(repo):
    broken = _with(
        repo,
        **{contract.WORKERD_VALUES_PROD: _without_gsa_binding(repo) + 'firestoreServiceAccount: workerd\n'},
    )
    assert 'workerd-gsa-format|prod|firestoreServiceAccount' in contract.check(broken).unexpected


def test_gsa_not_required_when_prod_serves_no_erase_or_intake(repo):
    workflow = re.sub(r'vars\.WORKERD_(ERASE|INTAKE)_ENABLED', 'vars.UNRELATED', _read(repo, contract.RELEASE_WORKFLOW))
    unwired = _with(
        repo, **{contract.RELEASE_WORKFLOW: workflow, contract.WORKERD_VALUES_PROD: _without_gsa_binding(repo)}
    )
    assert contract.prod_workerd_planes(unwired) == []
    assert GSA_KEY not in contract.evaluate(unwired)


def test_values_prod_enabling_a_plane_requires_the_gsa(repo):
    workflow = re.sub(r'vars\.WORKERD_(ERASE|INTAKE)_ENABLED', 'vars.UNRELATED', _read(repo, contract.RELEASE_WORKFLOW))
    values = _without_gsa_binding(repo) + 'intake:\n  enabled: true\n'
    sources = _with(repo, **{contract.RELEASE_WORKFLOW: workflow, contract.WORKERD_VALUES_PROD: values})
    assert contract.prod_workerd_planes(sources) == ['intake']
    assert GSA_KEY in contract.evaluate(sources)


def test_dropping_the_ksa_annotation_is_a_violation(repo):
    broken = _replace(repo, contract.WORKERD_SERVICE_ACCOUNT, 'iam.gke.io/gcp-service-account', 'example.com/other')
    assert 'workerd-gsa-binding|prod|firestoreServiceAccount' in contract.check(broken).unexpected


# Invariant 2: workerd vendor keys.


def _with_optional_vendor_keys(repo: contract.Sources) -> contract.Sources:
    return _replace(repo, contract.WORKERD_DEPLOYMENT, REQUIRED_VENDOR_KEY, OPTIONAL_VENDOR_KEY)


def _with_gaps(repo: contract.Sources, *keys: str) -> contract.Sources:
    data = json.loads(_read(repo, contract.KNOWN_GAPS))
    data['gaps'] += [{'key': key, 'issue': 'SCA-4373', 'why': 'synthetic'} for key in keys]
    return _with(repo, **{contract.KNOWN_GAPS: json.dumps(data)})


def test_optional_vendor_key_is_a_violation(repo):
    report = contract.check(_with_optional_vendor_keys(repo))
    assert {SONIOX_OPTIONAL, MODULATE_OPTIONAL} <= set(report.unexpected)
    assert 'optional: true' in report.unexpected[SONIOX_OPTIONAL]


def test_accepted_optional_vendor_keys_pass_until_made_required(repo):
    accepted = _with_gaps(_with_optional_vendor_keys(repo), SONIOX_OPTIONAL, MODULATE_OPTIONAL)
    assert contract.check(accepted).ok
    report = contract.check(_with_gaps(repo, SONIOX_OPTIONAL, MODULATE_OPTIONAL))
    assert {SONIOX_OPTIONAL, MODULATE_OPTIONAL} <= _stale_keys(report)
    assert not report.unexpected


def test_unmounted_vendor_key_is_a_violation(repo):
    broken = _replace(repo, contract.WORKERD_DEPLOYMENT, '"MODULATE_API_KEY" "SONIOX_API_KEY"', '"MODULATE_API_KEY"')
    assert 'workerd-vendor-key-unmounted|prod|SONIOX_API_KEY' in contract.check(broken).unexpected


def test_new_vendor_route_key_must_be_mounted(repo):
    config = _read(repo, contract.SESSION_CONFIG) + '\ns.acmeKey, _ = lookup("ACME_API_KEY")\n'
    runtime = _read(repo, contract.SESSION_RUNTIME) + '\nvendors[session.Acme] = speech.NewReservedAcme(s.acmeKey)\n'
    sources = _with(repo, **{contract.SESSION_CONFIG: config, contract.SESSION_RUNTIME: runtime})
    assert contract.vendor_route_keys(sources)['ACME_API_KEY'] == 'acme'
    assert 'workerd-vendor-key-unmounted|prod|ACME_API_KEY' in contract.check(sources).unexpected


def test_vendor_scan_rejects_one_unresolved_key(repo):
    sources = _replace(repo, contract.SESSION_CONFIG, 's.sonioxKey, _', 's.otherKey, _')
    assert 'workerd-vendor-scan|prod|sessionVendors' in contract.check(sources).unexpected


def test_vendor_scan_cannot_pass_vacuously(repo):
    sources = _with(repo, **{contract.SESSION_RUNTIME: 'package main\n'})
    assert 'workerd-vendor-scan|prod|sessionVendors' in contract.check(sources).unexpected


def test_mounted_env_reads_literal_and_range_items():
    template = (
        '          env:\n'
        '            - name: A_KEY\n              valueFrom:\n                secretKeyRef:\n'
        '                  key: A_KEY\n                  optional: true\n'
        '            - {name: B_KEY, value: "x"}\n'
        '            {{- range $key := list "C_KEY" "D_KEY" }}\n'
        '            - name: {{ $key }}\n              valueFrom:\n                secretKeyRef:\n'
        '                  key: {{ $key }}\n            {{- end }}\n'
    )
    assert contract.mounted_env(template) == {'A_KEY': True, 'B_KEY': False, 'C_KEY': False, 'D_KEY': False}


# Invariant 3: Python -> deploy env parity.


def test_removing_an_env_gap_fails(repo):
    new_env = 'GO_QUEUE_ERASE_TEST_UNDECLARED'
    new_gap_key = f'go-env-undeclared|cloud_run|{new_env}'
    py_path = 'backend/services/users/go_queue_erase.py'
    py_with_read = _read(repo, py_path) + f"\n_ = os.getenv('{new_env}')\n"
    report = contract.check(_with(repo, **{py_path: py_with_read}))
    assert new_gap_key in report.unexpected


def test_new_go_env_read_must_be_declared(repo):
    source = (
        _read(repo, 'backend/config/go_batch.py') + "\n\ndef _extra():\n    return os.getenv('GO_BATCH_NEW_KNOB')\n"
    )
    report = contract.check(_with(repo, **{'backend/config/go_batch.py': source}))
    assert 'go-env-undeclared|cloud_run|GO_BATCH_NEW_KNOB' in report.unexpected


def test_declaring_cloud_run_env_makes_the_gap_entry_stale(repo):
    gaps_data = json.loads(_read(repo, contract.KNOWN_GAPS))
    gaps_data['gaps'].append({'key': ERASE_URL, 'issue': 'SCA-4373', 'why': 'synthetic stale check'})
    report = contract.check(_with(repo, **{contract.KNOWN_GAPS: json.dumps(gaps_data)}))
    assert ERASE_URL in _stale_keys(report)


def test_declaring_gpu_worker_env_makes_the_gap_entry_stale(repo):
    new_env = 'BATCH_PIPELINE_GO_COMPUTE_NEW_KEY'
    new_gap_key = f'go-env-undeclared|batch-pipeline-worker|{new_env}'
    py_path = 'backend/config/go_batch.py'
    py_with_read = _read(repo, py_path) + f"\n_ = os.getenv('{new_env}')\n"
    gaps_data = json.loads(_read(repo, contract.KNOWN_GAPS))
    gaps_data['gaps'].append({'key': new_gap_key, 'issue': 'SCA-4373', 'why': 'synthetic test gap'})
    gaps_with_entry = json.dumps(gaps_data)

    # Adding a key only in prod values (without template wiring) must NOT clear the gap.
    values_path = f'{contract.GPU_WORKER_CHART}/prod_omi_batch-pipeline-worker_values.yaml'
    unwired = _read(repo, values_path) + f'\ngoComputeEnv:\n  {new_env}: https://compute.internal\n'
    sources_unwired = _with(repo, **{py_path: py_with_read, contract.KNOWN_GAPS: gaps_with_entry, values_path: unwired})
    assert new_gap_key not in _stale_keys(contract.check(sources_unwired))

    # Wiring the env item into templates/deployment.yaml clears the gap (making the entry stale).
    template_path = f'{contract.GPU_WORKER_CHART}/templates/deployment.yaml'
    wired = _read(repo, template_path) + f'\n            - {{name: {new_env}, value: "https://compute.internal"}}\n'
    sources_wired = _with(repo, **{py_path: py_with_read, contract.KNOWN_GAPS: gaps_with_entry, template_path: wired})
    report = contract.check(sources_wired)
    assert new_gap_key in _stale_keys(report)


def test_checks_manifest_runs_contract_on_backend_go_prs(repo):
    manifest = _read(repo, '.github/checks-manifest.yaml')
    assert 'id: go-runtime-wiring-contract' in manifest
    assert 'backend-go/deploy/workerd/**' in manifest
    assert 'backend-go/cmd/workerd/**' in manifest


def test_comment_mentions_do_not_declare_gpu_worker_env(repo):
    new_env = 'BATCH_PIPELINE_GO_COMPUTE_COMMENT_ONLY'
    template = f'{contract.GPU_WORKER_CHART}/templates/deployment.yaml'
    sources = _with(repo, **{template: _read(repo, template) + f'\n# {new_env} comes later\n'})
    assert new_env not in contract.gpu_worker_declared(sources)


def test_python_env_reads_cover_every_access_form():
    source = (
        'import os\n'
        "a = os.getenv('GO_BATCH_A', '')\n"
        "b = os.environ.get('GO_BATCH_B')\n"
        "c = os.environ['GO_QUEUE_ERASE_C']\n"
        "d = os.getenv(name)\n"
    )
    assert contract.python_env_reads(source) == {'GO_BATCH_A', 'GO_BATCH_B', 'GO_QUEUE_ERASE_C'}


def test_env_scan_cannot_pass_vacuously(repo):
    sources = _with(repo, **{'backend/services/users/go_queue_erase.py': 'import os\n'})
    assert 'go-env-scan|python|go_queue_erase' in contract.check(sources).unexpected


# Invariant 4: Go kill switches can be flipped.


@pytest.mark.parametrize('name', ['PIPELINE_LEDGER', 'GO_BATCH_SESSION_BYOK', 'RECORD_REPAIR_HOLD_REVISION'])
def test_switch_the_workerd_chart_cannot_set_fails(repo, name):
    report = contract.check(_replace(repo, contract.WORKERD_DEPLOYMENT, name, 'RENAMED_SWITCH'))
    assert f'go-kill-switch-unmounted|workerd|{name}' in report.unexpected


def test_misspelled_switch_read_by_a_new_go_file_fails(repo):
    source = 'package main\n\nvar off, _ = sessionSwitch(lookup, "GO_BATCH_NEW_SWITCH")\n// "PUSHER_RECORD_SEAL_WAKE_ENABLED"\n'
    unexpected = contract.check(_with(repo, **{'backend-go/cmd/workerd/new_switch.go': source})).unexpected
    assert set(unexpected) == {'go-kill-switch-unmounted|workerd|GO_BATCH_NEW_SWITCH'}


def test_switch_the_release_preflight_refuses_fails(repo):
    report = contract.check(_replace(repo, contract.RELEASE_WORKFLOW, '"PIPELINE_LEDGER",', ''))
    assert set(report.unexpected) == {'go-kill-switch-refused|workerd|PIPELINE_LEDGER'}


def test_go_switch_scan_cannot_pass_vacuously(repo):
    unexpected = contract.check(_with(repo, **{contract.FLAG_REGISTRY: 'flags: []\n'})).unexpected
    assert {'go-kill-switch-scan|workerd|switches', 'go-kill-switch-scan|pushd|switches'} <= set(unexpected)


# Known-gap file hygiene and CI selection.


@pytest.mark.parametrize(
    'entry, message',
    [
        ({'key': GSA_KEY, 'why': 'x'}, 'issue must be'),
        ({'key': GSA_KEY, 'issue': '3883', 'why': 'x'}, 'issue must be'),
        ({'key': GSA_KEY, 'issue': 'SCA-1', 'pr': '27811', 'why': 'x'}, 'pr must look like'),
        ({'key': GSA_KEY, 'issue': 'SCA-1', 'why': ' '}, 'why must explain'),
        ({'key': 'workerd-gsa|prod|a@b.iam.gserviceaccount.com', 'issue': 'SCA-1', 'why': 'x'}, 'names only'),
        ({'key': GSA_KEY, 'issue': 'SCA-1', 'why': 'x', 'value': 'secret'}, 'allowed fields'),
    ],
)
def test_gap_entries_are_validated(entry, message):
    _, errors = contract.load_gaps(json.dumps({'gaps': [entry]}))
    assert any(message in error for error in errors), errors


def test_duplicate_gap_entries_fail():
    entry = {'key': GSA_KEY, 'issue': 'SCA-1', 'why': 'x'}
    _, errors = contract.load_gaps(json.dumps({'gaps': [entry, entry]}))
    assert any('duplicate' in error for error in errors)


def test_selector_runs_this_contract_for_every_input(repo):
    concrete = [
        path for pattern in contract.INPUT_PATHS for path in (repo.glob(pattern) if '*' in pattern else [pattern])
    ]
    assert concrete
    uncovered = [path for path in concrete if not path.startswith(selector.GO_RUNTIME_CONTRACT_PREFIXES)]
    assert not uncovered, f'add these to GO_RUNTIME_CONTRACT_PREFIXES: {uncovered}'
    assert selector.GO_RUNTIME_CONTRACT_TESTS == (TEST_PATH,)
    assert PurePosixPath(__file__).as_posix().endswith(TEST_PATH)


def test_selector_picks_this_test_for_a_backend_go_only_change():
    selected, _ = selector.tests_for_changed_paths(
        [contract.WORKERD_VALUES_PROD], [TEST_PATH, 'tests/unit/test_unrelated.py'], allow_full_suite=False
    )
    assert TEST_PATH in selected
