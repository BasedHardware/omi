"""Cross-service deploy contract (scripts/cross_service_contract.py).

The checked-in dev and prod manifests and charts must introduce no violation beyond the accepted known gaps.
Each mutation re-creates one 2026-10-18 rollout bug on a copy of the current manifest or chart, and the
suite must catch it:

- #22098: Cloud Run-shaped gke.config_map entry without ``source`` (deploy ConfigMap render failed)
- #22149: recovery task dispatched to an empty audience / to a host with recovery off / below the deadline
- #22121: head-priority flag on for the listener but never set on the GPU worker that also reads it

Rendering and code scanning run once in the module fixture; tests only assert on the results.
Replaying the real pre-fix commits needs git history, so it is opt-in: ``CROSS_SERVICE_CONTRACT_REPLAY=1``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterator

import pytest
import yaml

from scripts import cross_service_contract as contract
from tests.support.ast_scan import cyclic_gc_paused, module_walks_reused

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKER_VALUES = 'backend/charts/batch-pipeline-worker/prod_omi_batch-pipeline-worker_values.yaml'
HAS_HELM = shutil.which('helm') is not None
SYNTHETIC_UID = 'SyntheticCohortMember0000000'
assert len(SYNTHETIC_UID) == 28


class OverlaySource(contract.Source):
    """The working tree with selected files replaced, so a mutation reuses the real code readers."""

    def __init__(self, tmp_path: Path, overrides: dict[str, str]):
        super().__init__()
        self.overrides = overrides
        self.tmp_path = tmp_path

    def read(self, rel: str) -> str:
        return self.overrides[rel] if rel in self.overrides else super().read(rel)

    def exists(self, rel: str) -> bool:
        return rel in self.overrides or super().exists(rel)

    def directory(self, rel: str) -> Path:
        if not any(path.startswith(rel + '/') for path in self.overrides):
            return super().directory(rel)
        target = self.tmp_path / rel
        if not target.exists():
            shutil.copytree(super().directory(rel), target)
            for path, text in self.overrides.items():
                if path.startswith(rel + '/'):
                    (self.tmp_path / path).write_text(text, encoding='utf-8')
        return target


def _manifest() -> dict:
    return contract._load_yaml_path(REPO_ROOT / contract.MANIFEST)


def _prod(manifest: dict) -> dict:
    return manifest['environments']['prod']


def _integration_env(manifest: dict) -> dict:
    return _prod(manifest)['cloud_run']['services']['backend-integration']['env']


def _manifest_mutation(mutate: Callable[[dict], None]) -> Callable[[], dict[str, str]]:
    def overrides() -> dict[str, str]:
        manifest = _manifest()
        mutate(manifest)
        dumper = getattr(yaml, 'CSafeDumper', yaml.SafeDumper)
        return {contract.MANIFEST: yaml.dump(manifest, Dumper=dumper, sort_keys=False)}

    return overrides


def _config_map_without_source(manifest: dict) -> None:
    entries = _prod(manifest)['gke']['config_map']['entries']
    entries['SYNTHETIC_FLAG_ENABLED'] = {'value': 'false', 'category': 'rollout'}


def _recovery_without_audience(manifest: dict) -> None:
    del _integration_env(manifest)['BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE']


def _recovery_to_sync(manifest: dict) -> None:
    sync_env = _prod(manifest)['cloud_run']['services']['backend-sync']['env']
    _integration_env(manifest)['BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE']['value'] = sync_env[
        'BATCH_PIPELINE_WORKER_AUDIENCE'
    ]['value']


def _integration_timeout_300(manifest: dict) -> None:
    _prod(manifest)['cloud_run']['services']['backend-integration']['flags']['--timeout'] = '300s'


def _unparseable_boolean(manifest: dict) -> None:
    _integration_env(manifest)['BATCH_PIPELINE_SERVING_ENABLED']['value'] = 'enabled'


def _unparseable_named_set_boolean(manifest: dict) -> None:
    # LIVE_CAPTURE_WINDOW_MERGE_UNION is compared against a named module-level frozenset (_TRUTHY), not a
    # literal tuple; a scanner that skips named sets never sees its tokens.
    for services in (_prod(manifest)['cloud_run']['services'],):
        for svc in services.values():
            if 'LIVE_CAPTURE_WINDOW_MERGE_UNION' in svc.get('env', {}):
                svc['env']['LIVE_CAPTURE_WINDOW_MERGE_UNION']['value'] = 'enabled'


def _sync_handler_wrong_route(manifest: dict) -> None:
    # Route check on a full-URL edge: the sync edge is inert while SYNC_DISPATCH_MODE is live-only
    # inline, so use the prod-active account-deletion edge with a literal URL on the wrong path.
    env = _prod(manifest)['cloud_run']['services']['backend-sync']['env']
    env['ACCOUNT_DELETION_HANDLER_URL'] = {
        'value': 'https://backend-sync-hhibjajaja-uc.a.run.app/v1/users/wrong-route/run',
        'category': 'reliability',
    }


def _recovery_audience_with_path(manifest: dict) -> None:
    _integration_env(manifest)['BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE'][
        'value'
    ] += '/v2/batch-pipeline/recover-quarantine'


def _backfill_audience_mismatch(manifest: dict) -> None:
    # Dispatcher mints one audience while the target verifies another: enable the live-only sync dispatch
    # on backend (its handler URL targets backend-sync) and point the dispatcher's minted audience at the
    # integration host. The target still verifies the backend-sync URL; every task would be rejected 403.
    env = _prod(manifest)['cloud_run']['services']['backend']['env']
    env['SYNC_DISPATCH_MODE'] = {'value': 'cloud_tasks', 'category': 'reliability'}
    env['SYNC_TASKS_OIDC_AUDIENCE']['default'] = 'https://backend-integration-hhibjajaja-uc.a.run.app/v2/sync-jobs/run'


def _typoed_sync_host(manifest: dict) -> None:
    env = _prod(manifest)['cloud_run']['services']['backend-sync']['env']
    env['SYNC_TASKS_HANDLER_URL']['default'] = 'https://backend-sync-hhibjajaja-ud.a.run.app/v2/sync-jobs/run'


def _uid_literal(manifest: dict) -> None:
    _integration_env(manifest)['SYNTHETIC_UID_ALLOWLIST'] = {'value': SYNTHETIC_UID, 'category': 'rollout'}


def _uid_allowlist_appended(manifest: dict) -> None:
    # Appending to an existing accepted cohort: same env key, one more UID-shaped literal. The prod
    # backend-listen STT cohort is accepted at uids=1 in the ratchet; appending must not stay "known".
    listen = _prod(manifest)['gke']['backend-listen']['env']['STT_LIVE_DEMAND_UID_ALLOWLIST']
    listen['value'] = f"{listen['value']},{SYNTHETIC_UID}"


def _prod_url_in_dev(manifest: dict) -> None:
    prod_url = _integration_env(manifest)['BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE']['value']
    dev = manifest['environments']['dev']['cloud_run']['services']['backend-integration']['env']
    dev['BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE']['value'] = prod_url


def _worker_without_head_priority() -> dict[str, str]:
    values = yaml.safe_load((REPO_ROOT / WORKER_VALUES).read_text(encoding='utf-8'))
    assert values['worker'].pop('headPriorityEnabled') is True
    return {WORKER_VALUES: yaml.safe_dump(values, sort_keys=False)}


def _worker_without_independent_recovery_chart() -> dict[str, str]:
    path = 'backend/charts/batch-pipeline-worker/templates/deployment.yaml'
    original = (REPO_ROOT / path).read_text(encoding='utf-8')
    lines = original.splitlines(keepends=True)
    kept = [line for line in lines if 'name: BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED,' not in line]
    assert len(kept) == len(lines) - 1
    return {path: ''.join(kept)}


def _worker_without_independent_recovery() -> dict[str, str]:
    # The ship-on source default must not create a reader split in dev,
    # where the recovery host remains pinned off.
    return _worker_without_independent_recovery_chart()


def _worker_without_independent_recovery_default_off() -> dict[str, str]:
    # Retain coverage of the source rollback as well as today's ship-on default.
    config_path = 'backend/config/batch_language_recovery.py'
    source = (REPO_ROOT / config_path).read_text(encoding='utf-8')
    changed = source.replace(
        "os.getenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'true')",
        "os.getenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'false')",
    )
    assert changed != source
    return {**_worker_without_independent_recovery_chart(), config_path: changed}


MUTATIONS: dict[str, Callable[[], dict[str, str]]] = {
    'config_map_without_source': _manifest_mutation(_config_map_without_source),
    'recovery_without_audience': _manifest_mutation(_recovery_without_audience),
    'recovery_to_sync': _manifest_mutation(_recovery_to_sync),
    'integration_timeout_300': _manifest_mutation(_integration_timeout_300),
    'unparseable_boolean': _manifest_mutation(_unparseable_boolean),
    'unparseable_named_set_boolean': _manifest_mutation(_unparseable_named_set_boolean),
    'sync_handler_wrong_route': _manifest_mutation(_sync_handler_wrong_route),
    'recovery_audience_with_path': _manifest_mutation(_recovery_audience_with_path),
    'backfill_audience_mismatch': _manifest_mutation(_backfill_audience_mismatch),
    'typoed_sync_host': _manifest_mutation(_typoed_sync_host),
    'uid_literal': _manifest_mutation(_uid_literal),
    'uid_allowlist_appended': _manifest_mutation(_uid_allowlist_appended),
    'prod_url_in_dev': _manifest_mutation(_prod_url_in_dev),
    'worker_without_head_priority': _worker_without_head_priority,
    'worker_without_independent_recovery': _worker_without_independent_recovery,
    'worker_without_independent_recovery_default_off': _worker_without_independent_recovery_default_off,
}
HELM_MUTATIONS = {
    'worker_without_head_priority',
    'worker_without_independent_recovery',
    'worker_without_independent_recovery_default_off',
}
SOURCE_DEFAULT_MUTATIONS = {'worker_without_independent_recovery_default_off'}


@dataclass
class Results:
    baseline: contract.Context
    baseline_new: list[contract.Violation]
    mutations: dict[str, list[contract.Violation]]


def _policy_reads_once_per_module(read_rows):
    """``policy_env_reads`` that parses each module text once across entrypoints.

    A module's rows depend on its text and on the kill-switch table. The latter
    is read only when the allowlist module is in the closure, so both belong to
    the key; the real function still computes every row.
    """
    allowlist = 'backend/config/policy/kill_switches.py'
    rows_by_module: dict[tuple[str, str, str | None], list[tuple]] = {}

    def reads(source: contract.Source, module_paths: list[str]):
        switches = source.read(allowlist) if allowlist in module_paths else None
        keys = {rel: (rel, source.read(rel), switches) for rel in module_paths}
        missing = [rel for rel, key in keys.items() if key not in rows_by_module]
        if missing:
            rows_by_module.update((keys[rel], []) for rel in missing)
            extra = [allowlist] if switches is not None and allowlist not in missing else []
            for row in read_rows(source, [*extra, *missing]):
                if row[0] not in extra:
                    rows_by_module[keys[row[0]]].append(row)
        for rel in module_paths:
            yield from rows_by_module[keys[rel]]

    return reads


@pytest.fixture(scope='module')
def results(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Results]:
    with pytest.MonkeyPatch.context() as patch, cyclic_gc_paused(), module_walks_reused():
        patch.setattr(contract, 'policy_env_reads', _policy_reads_once_per_module(contract.policy_env_reads))
        evaluated = _evaluate_all(tmp_path_factory)
    yield evaluated
    # Thousands of indexed syntax trees: free them here, not by a slow collection at interpreter exit.
    contract._INDEX_CACHE.clear()


def _evaluate_all(tmp_path_factory: pytest.TempPathFactory) -> Results:
    gaps = contract.load_known_gaps()
    baseline = contract.build_context(contract.Source())
    baseline_new, _, _ = contract.partition(contract.evaluate(baseline), gaps)
    mutations: dict[str, list[contract.Violation]] = {}
    for name, overrides in MUTATIONS.items():
        if name in HELM_MUTATIONS and not HAS_HELM:
            continue
        source = OverlaySource(tmp_path_factory.mktemp(name), overrides())
        # Source-default mutations need a fresh reader inventory; manifest/chart
        # mutations can reuse the baseline AST scan.
        readers = None if name in SOURCE_DEFAULT_MUTATIONS else baseline.readers
        context = contract.build_context(source, readers=readers)
        mutations[name], _, _ = contract.partition(contract.evaluate(context), gaps)
    return Results(baseline=baseline, baseline_new=baseline_new, mutations=mutations)


def test_current_manifests_add_no_violation_beyond_known_gaps(results: Results) -> None:
    assert not results.baseline_new, (
        'new cross-service violations:\n'
        + '\n'.join(map(str, results.baseline_new))
        + (
            '\n\nFix the wiring, or (only for an intentional, reviewed exception) add the key with a `why` to '
            'backend/deploy/cross_service_known_gaps.json.'
        )
    )


def test_known_gaps_carry_reasons_and_no_values() -> None:
    gaps = contract.load_known_gaps()
    assert gaps, 'baseline is unexpectedly empty'
    for key, why in gaps.items():
        assert why.strip(), key
        assert not contract.FIREBASE_UID_PATTERN.search(key), 'known gaps must name keys, never identifiers'


def test_renders_every_backend_process(results: Results) -> None:
    for env in contract.ENVS:
        model = results.baseline.models[env]
        assert not model.render_errors, model.render_errors
        expected = {
            'cloud_run/backend',
            'cloud_run/backend-sync',
            'cloud_run/backend-integration',
            'gke/backend-listen',
        }
        assert expected <= set(model.deployments)
        assert model.deployments['cloud_run/backend-integration'].url_hosts, 'recovery tasks must trace to integration'
    if HAS_HELM:
        assert 'helm/batch-pipeline-worker' in results.baseline.models['prod'].deployments


def test_config_map_entry_without_source_fails_like_22098(results: Results) -> None:
    invariants = {(v.invariant, v.env) for v in results.mutations['config_map_without_source']}
    assert ('config-map-source', 'prod') in invariants
    assert ('renders', 'prod') in invariants


def test_recovery_task_without_audience_fails_like_22149(results: Results) -> None:
    found = results.mutations['recovery_without_audience']
    assert any(
        v.invariant == 'task-edge' and v.scope == 'cloud_run/backend-integration->batch-quarantine-recovery'
        for v in found
    ), found


def test_recovery_task_to_host_without_recovery_audience_fails_like_22149(results: Results) -> None:
    messages = [v.message for v in results.mutations['recovery_to_sync'] if v.invariant == 'task-edge']
    # A recorded on-policy drains even after the receiver's mode changes. The
    # receiving route still must verify the dispatcher's audience and identity.
    assert any('verifies BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE' in m for m in messages), messages


def test_recovery_handler_timeout_below_deadline_fails(results: Results) -> None:
    found = results.mutations['integration_timeout_300']
    assert any(v.invariant == 'handler-timeout' and 'backend-integration' in v.scope for v in found), found


@pytest.mark.skipif(not HAS_HELM, reason='Helm unavailable; worker chart render runs where helm is installed')
def test_worker_missing_head_priority_fails_like_22121(results: Results) -> None:
    # The chart default renders the key as 'false'; the real pre-fix commit had no env line at all, which
    # reader-split also catches (see the opt-in commit replay).
    found = {(v.invariant, v.scope) for v in results.mutations['worker_without_head_priority']}
    assert ('coupled-flag', 'BATCH_PIPELINE_HEAD_PRIORITY_ENABLED') in found


@pytest.mark.skipif(not HAS_HELM, reason='Helm unavailable; worker chart render runs where helm is installed')
@pytest.mark.parametrize(
    'mutation,envs',
    [
        # Source default flipped on: dev's pinned-off recovery host would split.
        ('worker_without_independent_recovery', {'dev'}),
        # Source default off: prod's declared-on recovery host would split.
        ('worker_without_independent_recovery_default_off', {'prod'}),
    ],
)
def test_worker_missing_independent_recovery_kill_switch_fails(results: Results, mutation: str, envs: set) -> None:
    found = results.mutations[mutation]
    assert {
        v.env
        for v in found
        if v.invariant == 'reader-split'
        and v.scope == 'helm/batch-pipeline-worker/BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED'
    } == envs


def test_unparseable_boolean_value_fails(results: Results) -> None:
    assert any(
        v.invariant == 'boolean-token'
        and v.scope.endswith('backend-integration/BATCH_PIPELINE_SERVING_ENABLED')  # pragma: allowlist secret
        for v in results.mutations['unparseable_boolean']
    )


def test_unparseable_named_set_boolean_fails(results: Results) -> None:
    # LIVE_CAPTURE_WINDOW_MERGE_UNION is read via ``in _TRUTHY`` (a named frozenset); the scanner must
    # resolve named collections or this deployed flag is invisible to boolean-token.
    assert any(
        v.invariant == 'boolean-token' and v.scope.endswith('/LIVE_CAPTURE_WINDOW_MERGE_UNION')
        for v in results.mutations['unparseable_named_set_boolean']
    ), results.mutations['unparseable_named_set_boolean']


def test_wrong_handler_route_fails(results: Results) -> None:
    # Correct host, wrong path: every sync task would 404.
    assert any(
        v.invariant == 'task-edge' and 'not the handler route' in v.message
        for v in results.mutations['sync_handler_wrong_route']
    ), results.mutations['sync_handler_wrong_route']


def test_append_route_edge_with_path_fails(results: Results) -> None:
    # Recovery/worker edges join their RPC path onto the URL; a configured path would double it.
    assert any(
        v.invariant == 'task-edge' and 'bare origin' in v.message
        for v in results.mutations['recovery_audience_with_path']
    ), results.mutations['recovery_audience_with_path']


def test_provider_stt_edge_models_create_wake_route_join() -> None:
    # utils/provider_stt_tasks.create_wake posts to PROVIDER_STT_TASKS_HANDLER_URL + ROUTE (test_wake_task_shape),
    # so the configured URL is a bare origin; without append_route the contract demanded the doubled path.
    edge = next(e for e in contract.TASK_EDGES if e.id == 'provider-stt')
    assert edge.append_route is True


def test_audience_pair_mismatch_fails(results: Results) -> None:
    # Dispatcher mints one audience, target verifies another: every task rejected 403.
    assert any(
        v.invariant == 'task-edge' and 'dispatcher mints' in v.message
        for v in results.mutations['backfill_audience_mismatch']
    ), results.mutations['backfill_audience_mismatch']


def test_typoed_service_host_fails(results: Results) -> None:
    # Service-name prefix matches but the hash is wrong: the manifest itself disagrees on the service's
    # canonical host, and no task edge may silently adopt the typo'd alias.
    invariants = {v.invariant for v in results.mutations['typoed_sync_host']}
    assert 'canonical-host' in invariants, invariants


def test_uid_appended_to_accepted_cohort_fails(results: Results) -> None:
    # The ratchet's gap identity carries a non-sensitive count: appending a UID must not stay "known".
    hits = [v for v in results.mutations['uid_allowlist_appended'] if v.invariant == 'no-uid-literals']
    assert hits, results.mutations['uid_allowlist_appended']
    assert all('uids=2' in v.key for v in hits), [v.key for v in hits]


def test_new_uid_literal_fails_without_echoing_it(results: Results) -> None:
    hits = [v for v in results.mutations['uid_literal'] if v.invariant == 'no-uid-literals']
    assert hits
    assert all(SYNTHETIC_UID not in str(v) for v in hits)


def test_prod_service_url_in_dev_fails(results: Results) -> None:
    assert any(v.invariant == 'cross-env-url' for v in results.mutations['prod_url_in_dev'])


def test_constant_named_env_reads_are_resolved(results: Results) -> None:
    # Read through SMART_MERGE_FLATTEN_ENV; a literal-only scanner would call this kill switch dead.
    assert 'CONVERSATION_SMART_MERGE_FLATTEN_ENABLED' in results.baseline.readers.all_reads
    assert (
        'backend/config/batch_conversation_speakers.py'
        in results.baseline.readers.all_reads['BATCH_FINAL_PASS_ENABLED'].modules
    )


def test_parakeet_stream_allocation_has_a_reader_on_each_deployment(results: Results) -> None:
    key = 'PARAKEET_STREAM_ALLOCATION_PERCENT'
    for model in results.baseline.models.values():
        deployment = model.deployments['gke/parakeet']
        assert deployment.entrypoint == 'parakeet.main'
        reader = results.baseline.readers.by_entrypoint[deployment.entrypoint][key]
        assert 'backend/parakeet/admission.py' in reader.modules
        assert reader.defaults == {None}


@pytest.mark.parametrize(
    'key',
    [
        'RECORD_NOTES_EAGER_ENABLED',
        'RECORD_FOLLOWUP_WAKE_ENABLED',
        'RECORD_SEAL_WAKE_PRESERVED_ENABLED',
    ],
)
def test_post_seal_kill_switches_have_readers_on_every_bound_host(results: Results, key: str) -> None:
    for model in results.baseline.models.values():
        for deployment in model.deployments.values():
            if key not in deployment.env:
                continue
            assert deployment.entrypoint is not None, (model.env, deployment.id, key)
            readers = results.baseline.readers.by_entrypoint[deployment.entrypoint]
            assert key in readers, (model.env, deployment.id, key)
            assert 'backend/config/record_latency.py' in readers[key].modules, (model.env, deployment.id, key)


@pytest.mark.parametrize(
    'helper',
    [
        '_default_on',
        'default_on',
        'modes_default_on',
        'rollout_default_on',
        '_default_off',
        'default_off',
        'modes_default_off',
        'rollout_default_off',
    ],
)
def test_boolean_wrapper_resolves_constant_env_key(tmp_path: Path, helper: str) -> None:
    rel = 'backend/config/synthetic_wrapped_switch.py'
    source = OverlaySource(
        tmp_path,
        {
            rel: (
                "import os\n"
                "SWITCH_ENV = 'SYNTHETIC_WRAPPED_SWITCH_ENABLED'\n"
                "UNREAD_ENV = 'SYNTHETIC_UNREAD_SWITCH_ENABLED'\n"
                f"def {helper}(name):\n"
                "    return os.getenv(name, 'true').lower() not in {'false', '0', 'off'}\n"
                "def enabled():\n"
                f"    return {helper}(SWITCH_ENV)\n"
                "def unrelated():\n"
                "    return lookup(UNREAD_ENV)\n"
            )
        },
    )
    reads = contract.scan_env_reads(source, [rel])
    assert set(reads) == {'SYNTHETIC_WRAPPED_SWITCH_ENABLED'}
    read = reads['SYNTHETIC_WRAPPED_SWITCH_ENABLED']
    assert read.modules == {rel}
    assert read.defaults == {'true'}
    assert 'true' in read.truthy
    assert {'false', '0', 'off'}.issubset(read.compared)


def _context_with_flag(results: Results, reads: dict[str, contract.EnvRead], key: str, val: str) -> contract.Context:
    prod = results.baseline.models['prod']
    listen = prod.deployments['gke/backend-listen']
    mutated_listen = replace(listen, env={**listen.env, key: val})
    mutated_model = replace(prod, deployments={**prod.deployments, 'gke/backend-listen': mutated_listen})
    mutated_readers = replace(results.baseline.readers, all_reads={**results.baseline.readers.all_reads, **reads})
    return replace(results.baseline, models={'prod': mutated_model}, readers=mutated_readers)


def test_default_on_wrapper_boolean_tokens(tmp_path: Path, results: Results) -> None:
    rel = 'backend/config/synthetic_wrapped_switch.py'
    key = 'SYNTHETIC_WRAPPED_SWITCH_ENABLED'
    source = OverlaySource(
        tmp_path,
        {
            rel: (
                "import os\n"
                f"SWITCH_ENV = {key!r}\n"
                "def _default_on(name):\n"
                "    return os.getenv(name, 'true').lower() not in {'false', '0', 'off'}\n"
                "def enabled():\n"
                "    return _default_on(SWITCH_ENV)\n"
            ),
        },
    )
    reads = contract.scan_env_reads(source, [rel])

    # Valid literals must produce no boolean-token violation
    for valid in ('false', '0', 'off', 'true'):
        ctx = _context_with_flag(results, reads, key, valid)
        violations = contract.check_boolean_tokens(ctx)
        assert not any(
            v.invariant == 'boolean-token' and v.scope.endswith(f'/{key}') for v in violations
        ), f"Expected no violation for valid token {valid!r}, got: {violations}"

    # Invalid typos like 'flase' must produce a boolean-token violation
    for invalid in ('flase', 'disabled', 'random'):
        ctx = _context_with_flag(results, reads, key, invalid)
        violations = contract.check_boolean_tokens(ctx)
        assert any(
            v.invariant == 'boolean-token' and v.scope.endswith(f'/{key}') for v in violations
        ), f"Expected boolean-token violation for typo/invalid token {invalid!r}"


def test_default_on_wrapper_on_values_flavor(tmp_path: Path, results: Results) -> None:
    rel = 'backend/config/synthetic_action_item_switch.py'
    key = 'SYNTHETIC_ACTION_ITEM_PRESERVE_ENABLED'
    source = OverlaySource(
        tmp_path,
        {
            rel: (
                "import os\n"
                f"SWITCH_ENV = {key!r}\n"
                "_ON_VALUES = frozenset({'1', 'true', 'on', 'yes', 'enabled'})\n"
                "def _default_on(name):\n"
                "    raw = os.getenv(name, '').strip().lower()\n"
                "    return not raw or raw in _ON_VALUES\n"
                "def enabled():\n"
                "    return _default_on(SWITCH_ENV)\n"
            )
        },
    )
    reads = contract.scan_env_reads(source, [rel])
    read = reads[key]
    assert {'1', 'true', 'on', 'yes', 'enabled'}.issubset(read.truthy)
    assert {'0', 'false', 'off', 'no'}.issubset(read.compared)

    # All on-values and falsy values must produce no boolean-token violation
    for valid in ('1', 'true', 'on', 'yes', 'enabled', '0', 'false', 'off', 'no'):
        ctx = _context_with_flag(results, reads, key, valid)
        violations = contract.check_boolean_tokens(ctx)
        assert not any(
            v.invariant == 'boolean-token' and v.scope.endswith(f'/{key}') for v in violations
        ), f"Expected no violation for valid token {valid!r}, got: {violations}"

    # Invalid typos like 'flase' must produce a boolean-token violation
    for invalid in ('flase', 'disabled', 'random'):
        ctx = _context_with_flag(results, reads, key, invalid)
        violations = contract.check_boolean_tokens(ctx)
        assert any(
            v.invariant == 'boolean-token' and v.scope.endswith(f'/{key}') for v in violations
        ), f"Expected boolean-token violation for typo/invalid token {invalid!r}"


def test_boolean_helper_name_requires_suffix_anchor(tmp_path: Path) -> None:
    for non_helper in ('set_category_default_on_error', 'default_once', 'default_only'):
        assert not contract._is_boolean_helper(non_helper)

    memories_index = contract._index(contract.Source().read('backend/utils/llm/memories.py'))
    assert memories_index is not None
    assert 'set_category_default_on_error' not in memories_index.helpers

    rel = 'backend/config/synthetic_non_boolean_helper.py'
    source = OverlaySource(
        tmp_path,
        {
            rel: (
                "UNREAD_ENV = 'SYNTHETIC_NON_BOOLEAN_HELPER_KEY'\n"
                "def set_category_default_on_error(val):\n"
                "    return val in {'interesting', 'manual'}\n"
                "def default_once(val):\n"
                "    return val\n"
                "def use_them():\n"
                "    return (set_category_default_on_error(UNREAD_ENV), default_once(UNREAD_ENV))\n"
            ),
        },
    )
    assert contract.scan_env_reads(source, [rel]) == {}


def test_delegating_default_on_wrapper_uses_fallback_grammar(tmp_path: Path, results: Results) -> None:
    other_rel = 'backend/config/a_other_default_on.py'
    rel = 'backend/config/synthetic_delegating_switch.py'
    key = 'SYNTHETIC_DELEGATING_SWITCH_ENABLED'
    source = OverlaySource(
        tmp_path,
        {
            other_rel: (
                "import os\n"
                "_ON_VALUES = frozenset({'1', 'true', 'on', 'yes', 'enabled'})\n"
                "def _default_on(name):\n"
                "    raw = os.getenv(name, '').strip().lower()\n"
                "    return not raw or raw in _ON_VALUES\n"
            ),
            rel: (
                "def default_on(name):\n"
                "    return True\n"
                "def _default_on(name):\n"
                "    return default_on(name)\n"
                f"SWITCH_ENV = {key!r}\n"
                "def enabled():\n"
                "    return _default_on(SWITCH_ENV)\n"
            ),
        },
    )
    reads = contract.scan_env_reads(source, [other_rel, rel])
    read = reads[key]
    assert read.defaults == {'true'}
    assert 'true' in read.truthy
    assert {'true', 'false', '0', 'off'}.issubset(read.compared)

    for valid in ('true', 'false', '0', 'off'):
        ctx = _context_with_flag(results, reads, key, valid)
        violations = contract.check_boolean_tokens(ctx)
        assert not any(v.invariant == 'boolean-token' and v.scope.endswith(f'/{key}') for v in violations)

    ctx = _context_with_flag(results, reads, key, 'flase')
    violations = contract.check_boolean_tokens(ctx)
    assert any(v.invariant == 'boolean-token' and v.scope.endswith(f'/{key}') for v in violations)

    for batch_key in (
        'BATCH_FINAL_PASS_ENABLED',
        'BATCH_FINAL_PASS_V3_SOURCES_ENABLED',
        'BATCH_FINAL_PASS_APPEND_CONFLICTING_UNITS_ENABLED',
        'BATCH_FINAL_PASS_KEEP_RESOLVED_ON_PARTIAL_ENABLED',
    ):
        batch_read = results.baseline.readers.all_reads[batch_key]
        assert batch_read.defaults == {'true'}
        assert 'true' in batch_read.truthy


@pytest.mark.parametrize(
    'getenv_expr',
    [
        "os.getenv(name, 'false')",
        "(os.getenv(name) or '')",
    ],
)
def test_default_off_wrapper_boolean_tokens(tmp_path: Path, results: Results, getenv_expr: str) -> None:
    rel = 'backend/config/synthetic_default_off_switch.py'
    key = 'SYNTHETIC_DEFAULT_OFF_SWITCH_ENABLED'
    source = OverlaySource(
        tmp_path,
        {
            rel: (
                "import os\n"
                f"SWITCH_ENV = {key!r}\n"
                "def _default_off(name):\n"
                f"    return {getenv_expr}.strip().lower() in {{'true', '1'}}\n"
                "def enabled():\n"
                "    return _default_off(SWITCH_ENV)\n"
            ),
        },
    )
    reads = contract.scan_env_reads(source, [rel])
    read = reads[key]
    assert read.defaults == {'false'}
    assert read.truthy == {'true', '1'}

    for valid in ('true', '1', 'false', '0', 'off', 'no'):
        ctx = _context_with_flag(results, reads, key, valid)
        violations = contract.check_boolean_tokens(ctx)
        assert not any(v.invariant == 'boolean-token' and v.scope.endswith(f'/{key}') for v in violations)

    for invalid in ('flase', 'enabled'):
        ctx = _context_with_flag(results, reads, key, invalid)
        violations = contract.check_boolean_tokens(ctx)
        assert any(v.invariant == 'boolean-token' and v.scope.endswith(f'/{key}') for v in violations)


def test_wrapped_defaults_flow_into_effective_and_edge_declared(
    tmp_path: Path, results: Results, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = 'SYNTHETIC_WRAPPED_EDGE_ENABLED'
    edge = contract.TaskEdge(
        id='synthetic-wrapped-edge',
        route='/v2/synthetic-wrapped',
        dispatch_when={key: 'true'},
        target_env='SYNTHETIC_WRAPPED_URL',
    )
    monkeypatch.setattr(contract, 'TASK_EDGES', (edge,))
    prod = results.baseline.models['prod']
    sample_deploy = prod.deployments['cloud_run/backend']

    on_rel = 'backend/config/synthetic_edge_on.py'
    on_reads = contract.scan_env_reads(
        OverlaySource(
            tmp_path,
            {
                on_rel: (
                    "import os\n"
                    f"SWITCH_ENV = {key!r}\n"
                    "def _default_on(name):\n"
                    "    return os.getenv(name, 'true').lower() not in {'false', '0', 'off'}\n"
                    "def enabled():\n"
                    "    return _default_on(SWITCH_ENV)\n"
                ),
            },
        ),
        [on_rel],
    )
    on_readers = replace(
        results.baseline.readers,
        all_reads={**results.baseline.readers.all_reads, **on_reads},
    )
    assert contract.effective(sample_deploy, key, on_readers) == 'true'
    assert contract.check_edges_declared(replace(results.baseline, models={'prod': prod}, readers=on_readers)) == []

    off_rel = 'backend/config/synthetic_edge_off.py'
    off_reads = contract.scan_env_reads(
        OverlaySource(
            tmp_path,
            {
                off_rel: (
                    "import os\n"
                    f"SWITCH_ENV = {key!r}\n"
                    "def _default_off(name):\n"
                    "    return os.getenv(name, 'false').lower() in {'true', '1'}\n"
                    "def enabled():\n"
                    "    return _default_off(SWITCH_ENV)\n"
                ),
            },
        ),
        [off_rel],
    )
    off_readers = replace(
        results.baseline.readers,
        all_reads={**results.baseline.readers.all_reads, **off_reads},
    )
    assert contract.effective(sample_deploy, key, off_readers) == 'false'
    edge_violations = contract.check_edges_declared(
        replace(results.baseline, models={'prod': prod}, readers=off_readers)
    )
    assert [v.key for v in edge_violations] == [f'edge-declared|prod|synthetic-wrapped-edge/{key}']


def test_kill_switch_logger_mapping_read_is_in_inventory() -> None:
    key = 'BATCH_POLICY_KILL_SWITCH_LOG_ON_CHANGE_ENABLED'
    reads = contract.scan_env_reads(contract.Source(), ['backend/config/policy/kill_switches.py'])

    assert key in reads
    assert 'backend/config/policy/kill_switches.py' in reads[key].modules


def test_ops_kill_without_reader_still_fails(results: Results) -> None:
    key = 'SYNTHETIC_UNREAD_SWITCH_ENABLED'
    # This check reads manifest entries and the reader inventory only; reuse
    # the rendered fixture instead of rebuilding every deployment in the call.
    manifest = {
        'environments': {
            'prod': {'gke': {'backend-listen': {'env': {key: {'value': 'false', 'category': 'ops_kill'}}}}}
        }
    }
    model = replace(results.baseline.models['prod'], manifest=manifest)
    context = replace(results.baseline, models={'prod': model})
    violations = contract.check_kill_switches(context)
    assert any(violation.key == f'kill-switch-reader|prod|gke/backend-listen/{key}' for violation in violations)


# Real pre-fix commits from the 2026-10-18 rollout, each with the invariant that must catch it and its fix:
# #22098 → #22138, #22121's first commit → its fix, #22149's FIX-FIRST head → its fix. Commit SHAs, not secrets.
REPLAYS = (
    ('2f1416c413e2c463867840b5ea905a068d3f9904', 'e11a6850177', 'config-map-source'),  # pragma: allowlist secret
    ('2db920a724e7f6199ea917ef6f8d6bb32b9754a8', 'bd6d1625ee4', 'coupled-flag'),  # pragma: allowlist secret
    ('9a5231de4837ca6391fd42e87ef2cabcd4ef47b4', '11aa6faf410', 'task-edge'),  # pragma: allowlist secret
)


def _has_commit(ref: str) -> bool:
    result = subprocess.run(['git', '-C', str(REPO_ROOT), 'cat-file', '-e', f'{ref}^{{commit}}'], capture_output=True)
    return result.returncode == 0


@pytest.mark.skipif(os.environ.get('CROSS_SERVICE_CONTRACT_REPLAY') != '1', reason='opt-in: needs git history')
def test_pre_fix_commit_fails_and_fix_clears_it(replayed_pair) -> None:
    invariant, broken, fixed = replayed_pair
    assert invariant in broken
    assert invariant not in fixed


@pytest.fixture(scope='module', params=REPLAYS)
def replayed_pair(request):
    broken, fixed, invariant = request.param
    if not (_has_commit(broken) and _has_commit(fixed)):
        pytest.skip('commit not in this clone')

    def invariants_at(ref: str) -> set[str]:
        source = contract.Source(ref=ref)
        try:
            return {v.invariant for v in contract.evaluate(contract.build_context(source))}
        finally:
            source.close()

    return invariant, invariants_at(broken), invariants_at(fixed)


@pytest.mark.skipif(not HAS_HELM, reason='Helm unavailable; worker chart render runs where helm is installed')
def test_integration_cadence_exception_preserves_worker_role_boundary(results: Results) -> None:
    model = results.baseline.models['prod']
    integration = model.deployments['cloud_run/backend-integration']
    worker = model.deployments['helm/batch-pipeline-worker']
    expected = {
        'BATCH_PIPELINE_SERVING_SWEEP_PAGE_ROWS': ('200', '100'),
        'BATCH_PIPELINE_SERVING_TICK_SECONDS': ('20', '20'),
    }
    gap_prefix = 'reader-split|prod|helm/batch-pipeline-worker/'
    cadence_gaps = {gap_prefix + key for key, values in expected.items() if values[0] != values[1]}
    observed = {v.key for v in contract.check_reader_split(results.baseline)}
    assert observed & {gap_prefix + key for key in expected} == cadence_gaps
    for key, (admitted, retained_default) in expected.items():
        assert integration.env[key] == admitted
        assert key not in worker.env
        assert contract.effective(worker, key, results.baseline.readers) == retained_default
    # The page-row split remains an exact role-specific gap.
    # The existing head-priority and independent-recovery mutations still reject real drift.
    assert cadence_gaps <= contract.load_known_gaps().keys()
