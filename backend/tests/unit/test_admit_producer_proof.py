"""Producer-proof admission (custody rev 4/5): provenance, permanent floor, all three image paths."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
TOOLS = ROOT / '.github/scripts'
WORKFLOW = ROOT / '.github/workflows/gcp_diarizer.yml'
FLOOR = ROOT / 'backend/charts/batch-pipeline-worker/producer-proof-floor.json'
with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
    spec = importlib.util.spec_from_file_location('admit_producer_proof', TOOLS / 'admit_producer_proof.py')
    admit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(admit)

REPO = 'gcr.io/based-hardware/batch-pipeline-worker'
GOOD_PROBE = {'contract': 2, 'cases': dict(admit.EXPECTED_CASES), 'static': dict(admit.EXPECTED_STATIC)}


def _probe(**changes):
    result = json.loads(json.dumps(GOOD_PROBE))
    for key, value in changes.items():
        if key == 'contract':
            result['contract'] = value
        else:
            result['cases'].update(value)
    return result


# The five images every path must refuse, and what their in-image probe reports.
BAD_PROBES = {
    'pre_c0': _probe(contract=None, cases={'H2': True, 'H3': True, 'H4': True}),
    'full_revert': _probe(contract=None, cases={'H2': True, 'H3': True, 'H4': True}),
    'partial_revert': _probe(cases={'H3': True, 'H4': True}),
    'always_held': _probe(cases={name: False for name in ('R1', 'R2', 'R3', 'R4', 'R5')}),
    'always_dead': _probe(cases={name: True for name in ('H1', 'H2', 'H3', 'H4', 'H5', 'H7', 'H8', 'H9', 'H10')}),
}


def ref(n):
    return f'{REPO}@sha256:{n * 64}'


class Registry:
    """gh, docker and git fakes keyed by digest. ``calls`` records every argv."""

    def __init__(self):
        self.images = {}
        self.calls = []
        self.render = ''

    def add(self, digest_ref, *, probe=GOOD_PROBE, attested=True, kind='commit', on_main=True, tree='e' * 40):
        revision = hashlib.sha1(digest_ref.encode()).hexdigest()  # A distinct commit per image.
        self.images[digest_ref] = dict(
            probe=probe,
            attested=attested,
            kind=kind,
            on_main=on_main,
            revision=revision,
            label_tree='e' * 40,
            tree=tree,
        )
        return digest_ref

    def by_revision(self, revision):
        return next(image for image in self.images.values() if image['revision'] == revision)

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        ok = lambda out='': subprocess.CompletedProcess(argv, 0, out, '')  # noqa: E731
        fail = subprocess.CompletedProcess(argv, 1, '', 'refused')
        if argv[:2] == ['helm', 'template']:
            return ok(self.render)
        if argv[:3] == ['gh', 'attestation', 'verify']:
            image = self.images[argv[3].removeprefix('oci://')]
            payload = [{'verificationResult': {'signature': {'certificate': {'runInvocationURI': 'run/1'}}}}]
            return ok(json.dumps(payload)) if image['attested'] else fail
        if argv[:4] == ['docker', 'buildx', 'imagetools', 'inspect']:
            image = self.images[argv[4]]
            return ok(json.dumps({admit.REVISION_LABEL: image['revision'], admit.TREE_LABEL: image['label_tree']}))
        if argv[:2] == ['docker', 'run']:
            return ok(json.dumps(self.images[argv[argv.index('python') + 1]]['probe']) + '\n')
        if argv[:3] == ['git', 'cat-file', '-t']:
            return ok(self.by_revision(argv[3])['kind'] + '\n')
        if argv[:3] == ['git', 'merge-base', '--is-ancestor']:
            return ok() if self.by_revision(argv[3])['on_main'] else fail
        if argv[:2] == ['git', 'rev-parse']:
            return ok(self.by_revision(argv[2].removesuffix('^{tree}'))['tree'] + '\n')
        raise AssertionError(f'unexpected command {argv}')


@pytest.fixture
def floor(monkeypatch):
    monkeypatch.setenv('PRODUCER_PROOF_FLOOR_REQUIRED', '1')
    return FLOOR


def run_admit(registry, floor, tmp_path, *, rendered=None, image=None):
    argv = ['admit', '--floor', str(floor), '--probe', str(TOOLS / 'producer_proof_contract_probe.py')]
    if rendered is not None:
        path = tmp_path / 'rendered.yaml'
        path.write_text(rendered)
        argv += ['--rendered', str(path)]
    if image is not None:
        argv += ['--image', image]
    return admit.main(argv, runner=registry)


def rendered(primary, repair=None):
    """The image lines a Helm render of the batch-worker chart produces."""
    repair = repair or primary
    return '\n'.join(
        [
            'kind: Deployment\nmetadata:\n  name: prod-omi-batch-pipeline-worker',
            f'          image: "{primary}"',
            '---\nkind: Deployment\nmetadata:\n  name: prod-omi-batch-pipeline-worker-t4',
            f'          image: "{primary}"',
            '---\nkind: Deployment\nmetadata:\n  name: record-seal-worker',
            f'          image: "{primary}"',
            '---\nkind: CronJob\nmetadata:\n  name: record-seal-sweeper',
            f'              image: "{primary}"',
            '---\nkind: CronJob\nmetadata:\n  name: record-seal-repair',
            f'              image: "{repair}"',
        ]
    )


# Provenance


def _refusal(capsys):
    return capsys.readouterr().err


def test_tree_hash_never_used_as_commit(floor, tmp_path, capsys):
    registry = Registry()
    image = registry.add(ref('1'), kind='tree')
    assert run_admit(registry, floor, tmp_path, image=image) == 1
    assert '(revision_not_commit)' in _refusal(capsys)


def test_no_attestation_refused_while_floor_present(floor, tmp_path, capsys):
    registry = Registry()
    image = registry.add(ref('1'), attested=False)
    assert run_admit(registry, floor, tmp_path, image=image) == 1
    assert '(no_provenance)' in _refusal(capsys)
    assert not any(call[:2] == ['docker', 'run'] for call in registry.calls)


def test_attestation_wrong_workflow_or_non_main_ref_refused():
    registry = Registry()
    image = registry.add(ref('1'))
    admit.resolve(image, runner=registry)
    verify = registry.calls[0]
    assert verify[verify.index('--signer-workflow') + 1] == 'BasedHardware/omi/.github/workflows/gcp_diarizer.yml'
    assert verify[verify.index('--source-ref') + 1] == 'refs/heads/main'
    assert '--deny-self-hosted-runners' in verify


def test_revision_not_on_main_refused(floor, tmp_path, capsys):
    registry = Registry()
    image = registry.add(ref('1'), on_main=False)
    assert run_admit(registry, floor, tmp_path, image=image) == 1
    assert '(revision_not_on_main)' in _refusal(capsys)


def test_label_tree_differs_from_revision_tree_refused(floor, tmp_path, capsys):
    registry = Registry()
    image = registry.add(ref('1'), tree='f' * 40)
    assert run_admit(registry, floor, tmp_path, image=image) == 1
    assert '(tree_mismatch)' in _refusal(capsys)


def test_tag_reference_refused(floor, tmp_path, capsys):
    assert run_admit(Registry(), floor, tmp_path, rendered=rendered(f'{REPO}:abc1234')) == 1
    assert '(not_digest_pinned)' in _refusal(capsys)


# Permanent floor


def test_floor_required_refuses_when_trusted_floor_missing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('PRODUCER_PROOF_FLOOR_REQUIRED', '1')
    registry = Registry()
    image = registry.add(ref('1'))
    assert run_admit(registry, tmp_path / 'absent.json', tmp_path, image=image) == 1
    assert '(floor_missing)' in _refusal(capsys)
    assert registry.calls == []


@pytest.mark.parametrize('floor_body', [{'min_contract': 1}, {'min_contract': True}, {}, 'not json'])
def test_floor_required_refuses_min_contract_below_2(tmp_path, monkeypatch, capsys, floor_body):
    monkeypatch.setenv('PRODUCER_PROOF_FLOOR_REQUIRED', '0')
    path = tmp_path / 'producer-proof-floor.json'
    path.write_text(floor_body if isinstance(floor_body, str) else json.dumps(floor_body))
    assert run_admit(Registry(), path, tmp_path, image=ref('1')) == 1
    assert '(floor_missing)' in _refusal(capsys)


def test_floor_absent_and_not_required_leaves_admission_unchanged(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('PRODUCER_PROOF_FLOOR_REQUIRED', '0')
    registry = Registry()
    assert run_admit(registry, tmp_path / 'absent.json', tmp_path, rendered=rendered(ref('1'))) == 0
    assert json.loads(capsys.readouterr().out) == {'floor': 'absent', 'admission': 'unchanged', 'images': 1}
    assert registry.calls == []


def test_floor_read_from_workflow_checkout_not_source():
    steps = _steps()
    run = steps['Admit producer-proof contract']['run']
    assert '--floor "$proof/backend/charts/batch-pipeline-worker/producer-proof-floor.json"' in run
    checkout = steps['Checkout immutable producer-proof admission']
    assert checkout['with']['ref'] == '${{ github.workflow_sha }}'
    assert checkout['with']['path'] == '.github/proof-workflow'


# The three image-moving paths, each against the five bad images and a good one


@pytest.mark.parametrize('bad', sorted(BAD_PROBES))
def test_helm_rebuild_and_image_digest_refuse_bad_primary(floor, tmp_path, capsys, bad):
    registry = Registry()
    image = registry.add(ref('2'), probe=BAD_PROBES[bad])
    assert run_admit(registry, floor, tmp_path, rendered=rendered(image)) == 1
    assert '(contract_mismatch)' in _refusal(capsys)


@pytest.mark.parametrize('bad', sorted(BAD_PROBES))
def test_repair_pin_refused_when_only_repair_digest_regressed(floor, tmp_path, capsys, bad):
    registry = Registry()
    good, pinned = registry.add(ref('1')), registry.add(ref('2'), probe=BAD_PROBES[bad])
    assert run_admit(registry, floor, tmp_path, rendered=rendered(good, repair=pinned)) == 1
    assert f'{pinned}:' in _refusal(capsys)


@pytest.mark.parametrize('bad', sorted(BAD_PROBES))
def test_preserve_live_rollback_and_dry_run_refuse_bad_target(floor, tmp_path, capsys, bad):
    registry = Registry()
    image = registry.add(ref('2'), probe=BAD_PROBES[bad])
    assert run_admit(registry, floor, tmp_path, image=image) == 1
    assert '(contract_mismatch)' in _refusal(capsys)


@pytest.mark.parametrize('path', ['helm', 'repair_pin', 'preserve_live'])
def test_good_c0_descendant_admitted_on_every_path_requires_positive_release(floor, tmp_path, capsys, path):
    registry = Registry()
    good, also_good = registry.add(ref('1')), registry.add(ref('3'))
    kwargs = {
        'helm': {'rendered': rendered(good)},
        'repair_pin': {'rendered': rendered(good, repair=also_good)},
        'preserve_live': {'image': good},
    }[path]
    assert run_admit(registry, floor, tmp_path, **kwargs) == 0
    receipts = [json.loads(line)['admitted'] for line in capsys.readouterr().out.splitlines()]
    assert {r['digest'] for r in receipts} == ({good, also_good} if path == 'repair_pin' else {good})
    assert all(r['contract'] == 2 and r['attestation_run'] == 'run/1' for r in receipts)
    probes = [call for call in registry.calls if call[:2] == ['docker', 'run']]
    assert len(probes) == len(receipts)  # One probe per distinct digest.
    assert all({'--network', 'none', '--read-only'} <= set(call) for call in probes)


def test_missing_case_or_wrong_type_is_a_mismatch():
    result = _probe()
    del result['cases']['R3']
    result['cases']['H6'] = False
    assert set(admit.compare(result)) == {'case_missing:R3', "case:H6:False!='raises'"}
    assert admit.compare(_probe(cases={'R1': 1})) == ["case:R1:1!=True"]


# Workflow wiring (static)


def _steps():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    return {step['name']: step for step in workflow['jobs']['deploy']['steps'] if 'name' in step}


DIRECT_STEPS = (
    'Dry-run worker image preserving live runtime',
    'Deploy worker image preserving live runtime',
    'Dry-run the dormant T4 image repin',
    'Repin only the dormant T4 worker',
)


def test_every_image_writing_step_requires_proof_success():
    steps = _steps()
    names = list(steps)
    for name in ('Deploy Diarizer to GKE cluster using Helm', *DIRECT_STEPS):
        assert "steps.proof.outcome == 'success'" in steps[name]['if'], name
        assert names.index('Admit producer-proof contract') < names.index(name)
    assert steps['Admit producer-proof contract']['id'] == 'proof'


def test_admission_runs_only_trusted_checkout_paths():
    steps = _steps()
    run = steps['Admit producer-proof contract']['run']
    assert 'python3 "$proof/.github/scripts/admit_producer_proof.py" admit' in run
    assert '--probe "$proof/.github/scripts/producer_proof_contract_probe.py"' in run
    assert 'proof=.github/proof-workflow' in run
    assert 'gcp_diarizer.yml@refs/heads/main' in run
    sparse = steps['Checkout immutable producer-proof admission']['with']['sparse-checkout'].split()
    assert sorted(sparse) == [
        '/.github/scripts/admit_producer_proof.py',
        '/.github/scripts/producer_proof_contract_probe.py',
        '/backend/charts/batch-pipeline-worker/producer-proof-floor.json',
    ]


def test_depth_and_env_modes_never_change_image():
    steps = _steps()
    for name, step in steps.items():
        if 'depth' in name.lower() or 'env apply' in name.lower() or 'env primary' in name.lower():
            assert 'image.digest' not in step.get('run', ''), name
            assert 'worker_image_only.py deploy' not in step.get('run', ''), name
    assert "inputs.mode != 'worker-depth-only'" in steps['Admit producer-proof contract']['if']
    assert "inputs.mode != 'worker-env-primary'" in steps['Admit producer-proof contract']['if']


def test_floor_required_flag_pinned_in_workflow():
    proof = _steps()['Admit producer-proof contract']
    assert proof['env']['PRODUCER_PROOF_FLOOR_REQUIRED'] == '1'
    assert admit.load_floor(FLOOR, required=True) == 2


def test_direct_targets_use_the_admitted_digest():
    steps = _steps()
    proof = steps['Admit producer-proof contract']
    assert 'if [[ "$PRESERVE_LIVE" == true || "$MODE" == worker-t4-repin ]]' in proof['run']
    assert 'target=(--image "${IMAGE_REPOSITORY}@${IMAGE_DIGEST}")' in proof['run']
    for name in DIRECT_STEPS:
        step = steps[name]
        assert '--image "${IMAGE_REPOSITORY}@${IMAGE_DIGEST}"' in step['run']
        assert step['env']['IMAGE_REPOSITORY'] == proof['env']['IMAGE_REPOSITORY']
        if name == 'Deploy worker image preserving live runtime':
            assert step['env']['IMAGE_DIGEST'] == proof['env']['IMAGE_DIGEST']
        else:
            # Dry runs and T4 repins always promote an existing digest.
            assert step['env']['IMAGE_DIGEST'] == '${{ steps.promote.outputs.image_digest }}'


def test_build_provenance_is_attested_in_the_protected_job_only():
    # David's approval (2026-12-11T20:02Z, R-20261022-01) scopes `attestations: write` to the
    # protected production batch-worker provenance operation, never the shared deploy job.
    workflow = yaml.safe_load(WORKFLOW.read_text())
    provenance = workflow['jobs']['batch-worker-provenance']
    assert provenance['permissions'] == {'contents': 'read', 'id-token': 'write', 'attestations': 'write'}
    assert "github.event.inputs.service == 'batch-pipeline-worker'" in provenance['if']
    assert "github.event.inputs.environment == 'prod'" in provenance['if']
    assert 'inputs.worker_dry_run != true' in provenance['if']
    assert workflow['jobs']['deploy']['permissions']['attestations'] == 'read'
    assert workflow['jobs']['deploy']['needs'] == ['batch-worker-provenance']
    step = next(s for s in provenance['steps'] if s.get('name') == 'Attest batch worker build provenance')
    assert step['uses'].startswith('actions/attest-build-provenance@')
    assert step['with']['subject-digest'] == '${{ steps.build.outputs.image_digest }}'
    # A fresh signed digest is the one the deploy job admits and rolls; a promoted digest was
    # signed when it was published and is verified from its own attestation.
    for name in ('Deploy Diarizer to GKE cluster using Helm', 'Deploy worker image preserving live runtime'):
        assert 'needs.batch-worker-provenance.outputs.image_digest ||' in _steps()[name]['env']['IMAGE_DIGEST'], name


def test_helm_path_renders_with_the_deploy_arguments_and_admits_the_repair_pin(floor, capsys):
    registry = Registry()
    good, pinned = registry.add(ref('1')), registry.add(ref('2'), probe=BAD_PROBES['always_held'])
    registry.render = rendered(good, repair=pinned)
    argv = [
        'admit',
        '--floor',
        str(floor),
        '--probe',
        str(TOOLS / 'producer_proof_contract_probe.py'),
        '--render-release',
        'prod-omi-batch-pipeline-worker',
        '--render-chart',
        './backend/charts/batch-pipeline-worker',
        '--render-values',
        './backend/charts/batch-pipeline-worker/prod_omi_batch-pipeline-worker_values.yaml',
        '--render-namespace',
        'prod-omi-backend',
        '--render-digest',
        good.split('@', 1)[1],
    ]
    assert admit.main(argv, runner=registry) == 1
    assert f'{pinned}:' in capsys.readouterr().err
    assert registry.calls[0] == [
        'helm',
        'template',
        'prod-omi-batch-pipeline-worker',
        './backend/charts/batch-pipeline-worker',
        '-n',
        'prod-omi-backend',
        '-f',
        './backend/charts/batch-pipeline-worker/prod_omi_batch-pipeline-worker_values.yaml',
        '--set-string',
        f"image.digest={good.split('@', 1)[1]}",
    ]


def test_workflow_render_arguments_match_the_helm_deploy_step():
    steps = _steps()
    proof, deploy = (
        steps['Admit producer-proof contract']['run'],
        steps['Deploy Diarizer to GKE cluster using Helm']['run'],
    )
    assert '--render-chart "./$TARGET_CHART"' in proof and '"./$TARGET_CHART"' in deploy
    assert '--render-values "./$TARGET_VALUES"' in proof and '-f "./$TARGET_VALUES"' in deploy
    digest = steps['Admit producer-proof contract']['env']['IMAGE_DIGEST']
    assert 'steps.promote.outputs.image_digest' in digest
    assert f'--set-string "image.digest={digest}"' in deploy
    assert 'helm ' not in proof  # The trusted script renders; the step itself never calls helm.
