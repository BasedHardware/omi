"""Static wiring contracts for the backend hermetic CI gate."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml

from testing.listen_pusher_stack import run as stack_runner

_REPO_ROOT = Path(__file__).resolve().parents[3]

# Unbounded `apt-get` against the hosted-runner Azure mirror can stall with no
# output until the job ceiling, so the hermetic gauntlets keep Acquire
# retries/timeouts on both update and install, plus a step-level timeout.
_APT_ACQUIRE_BOUNDS = '-o Acquire::Retries=3 -o Acquire::http::Timeout=10 -o Acquire::https::Timeout=10'

# The install must not read the runner's own apt sources: on ubuntu-26.04 image
# 20261207.23.1 some AWS runners boot with an empty
# /etc/apt/sources.list.d/ubuntu.sources (actions/runner-images#15501), which
# made `apt-get install redis-server` fail with "no installation candidate".
# Each step therefore generates its source list and passes an apt config that
# disables /etc/apt/sources.list.d.
_REDIS_APT_CONFIG = '-c "$RUNNER_TEMP/redis-apt.conf"'
# Each attempt is sliced (`timeout`) below the step ceiling: a slow but
# progressing index fetch must resume on the next attempt instead of the step
# clock killing it (FC-wall-clock-kill-of-progressing-install).
_REDIS_APT_UPDATE = (
    f'sudo timeout --kill-after=5s "${{slice}}s" apt-get {_REDIS_APT_CONFIG} {_APT_ACQUIRE_BOUNDS} update'
)
_REDIS_APT_INSTALL = (
    f'sudo env DEBIAN_FRONTEND=noninteractive apt-get {_REDIS_APT_CONFIG} '
    f'{_APT_ACQUIRE_BOUNDS} install --yes redis-server'
)


@pytest.mark.parametrize('value', ['0', '301', 'nan', 'inf'])
def test_startup_budget_rejects_unbounded_or_invalid_values(monkeypatch, capsys, value):
    monkeypatch.setattr(sys, 'argv', ['listen-pusher-stack', '--startup-timeout', value])
    with pytest.raises(SystemExit) as error:
        stack_runner.main()
    assert error.value.code == 2
    assert '--startup-timeout must be between 20 and 300 seconds' in capsys.readouterr().err


def test_listen_pusher_stack_gauntlet_has_a_deterministic_hermetic_ci_job() -> None:
    workflow = (_REPO_ROOT / '.github' / 'workflows' / 'backend-hermetic-e2e.yml').read_text(encoding='utf-8')
    package = json.loads((_REPO_ROOT / 'package.json').read_text(encoding='utf-8'))
    contracts = json.loads((_REPO_ROOT / 'backend' / 'testing' / 'workflow_contracts.json').read_text(encoding='utf-8'))

    assert '  listen-pusher-stack-gauntlet:' in workflow
    job = workflow.split('  listen-pusher-stack-gauntlet:\n', 1)[1].split('\n  sync-cloud-tasks-stack-gauntlet:\n', 1)[
        0
    ]

    assert 'timeout-minutes: 30' in job
    assert 'uses: actions/setup-python@v6' in job
    assert 'uses: astral-sh/setup-uv@6ee6290f1cbc4156c0bdd66691b2c144ef8df19a' in job
    assert 'uv venv .venv' in job
    assert 'uv pip sync pylock.toml --python .venv/bin/python' in job
    assert 'uses: actions/setup-node@v7' in job
    assert "node-version: '22'" in job
    assert 'cache-dependency-path: package-lock.json' in job
    assert 'npm ci --ignore-scripts --prefer-offline --no-audit --fund=false' in job
    assert 'for attempt in 1 2 3' in job
    assert 'uses: actions/setup-java@v5' in job
    assert "java-version: '21'" in job
    assert 'uses: ./.github/actions/install-redis-server' in job
    assert 'timeout-minutes: 5' in job
    assert 'npm run test:listen-pusher-stack:emulator -- --state-dir "$RUNNER_TEMP/listen-pusher-stack"' in job
    assert 'name: Show listen gauntlet process diagnostics on failure' in job
    assert 'failure()' in job
    assert "find \"$state_dir\" -type f \\( -name '*.log' -o -name '*.jsonl' \\) -print -exec tail -n 160 {} \\;" in job

    assert package['scripts']['test:listen-pusher-stack:emulator'] == 'backend/testing/listen_pusher_stack/run.sh'
    listen_contract = next(
        contract for contract in contracts['workflows'] if contract['id'] == 'listen_pusher_pipeline'
    )
    assert 'backend/testing/listen_pusher_stack/**' in listen_contract['sources']
    assert 'tests/unit/test_listen_pusher_stack_ci_wiring.py' in listen_contract['tests']

    # Static wiring tripwire only: the emulator stack proves behavior. This
    # keeps #10000's REST admission/restart scenario in the blocking command.
    runner = (_REPO_ROOT / 'backend' / 'testing' / 'listen_pusher_stack' / 'run.py').read_text(encoding='utf-8')
    task_seam = (_REPO_ROOT / 'backend' / 'testing' / 'listen_pusher_stack' / 'cloud_tasks.py').read_text(
        encoding='utf-8'
    )
    listener_entrypoint = (_REPO_ROOT / 'backend' / 'testing' / 'listen_pusher_stack' / 'listener_app.py').read_text(
        encoding='utf-8'
    )
    finalizer_leaves = (_REPO_ROOT / 'backend' / 'testing' / 'listen_pusher_stack' / 'finalizer_leaves.py').read_text(
        encoding='utf-8'
    )
    assert 'def _free_ports(count: int) -> list[int]:' in runner
    # SO_REUSEADDR on a probe waives the exclusive bind that makes the
    # reservation meaningful; a probe must hold the port alone.
    assert 'SO_REUSEADDR' not in runner
    assert 'ports = _free_ports(5)' in runner
    assert 'self.redis_port = ports[0]' in runner
    assert 'self.backend_port = ports[1]' in runner
    assert 'self.finalization_worker_port = ports[2]' in runner
    assert 'self.pusher_port = ports[3]' in runner
    assert 'self.parakeet_port = ports[4]' in runner
    assert '_rest_finalization_survives_listener_restart' in runner
    assert "state_dir / 'cloud-rest-restart'" in runner
    assert '_stale_processing_orphan_reconciled' in runner
    assert "state_dir / 'cloud-stale-orphan'" in runner
    assert '_memory_fence_blocks_durable_finalization' in runner
    assert "state_dir / 'cloud-memory-fence'" in runner
    assert 'finalization_worker_memory_enabled=None' in runner
    assert 'finalizer.process_conversation =' not in finalizer_leaves
    assert 'finalizer.extract_memories =' not in finalizer_leaves
    assert 'processing._extract_memories_canonical = _offline_extract_memories_canonical' in finalizer_leaves
    assert '_stale_processing_orphan_reconciled_inline' in runner
    assert "state_dir / 'inline-stale-orphan'" in runner
    assert "'task_already_exists'" in task_seam
    assert 'OMI_STACK_FINALIZATION_RACE_PARTIES' in listener_entrypoint
    assert 'OMI_STACK_RECORDING_LIFECYCLE_FAULT' in listener_entrypoint
    assert '_recording_lifecycle_fault_enforce' in runner
    assert '_recording_lifecycle_fault_compatibility' in runner
    assert "state_dir / f'lifecycle-fault-{mode.replace(\"_\", \"-\")}'" in runner
    assert "('enforce', 'stack-lifecycle-enforce'" in runner
    assert "('shadow', 'stack-lifecycle-shadow'" in runner
    assert "('dual_write', 'stack-lifecycle-dual-write'" in runner
    assert 'last {min(len(lines), 120)} line(s) from {child.log_path}' in runner
    # #10468 r4: the emulator concurrency tests are chained after the gauntlet
    # in the same Firestore emulator session, not left as a skipped pytest.
    run_sh = (_REPO_ROOT / 'backend' / 'testing' / 'listen_pusher_stack' / 'run.sh').read_text(encoding='utf-8')
    assert 'test_stale_processing_emulator_concurrency.py' in run_sh
    # #10468 r5: CI's --state-dir (and any other runner argument) must route to
    # the listen-pusher runner only, never leak into the pytest command after &&.
    command_lines = [line for line in run_sh.splitlines() if line.lstrip().startswith('runner_command=')]
    assert len(command_lines) == 1, 'run.sh must define a single runner_command'
    command_line = command_lines[0]
    runner_side = command_line.split('&&')[0]
    pytest_side = command_line.split('&&', 1)[1]
    assert '${runner_args}' in runner_side, 'runner_args must land on the runner side of &&'
    assert 'runner_args' not in pytest_side, 'runner_args must not leak into the pytest command'

    # The emulator session is owned by the bounded retry supervisor, not by a
    # bare `firebase emulators:exec` in this script: a port chosen by a probe
    # that has already closed it can be stolen before Firebase binds it, and
    # that produced `Trying to connect an http1.x server (HTTP status 400)`.
    assert 'testing.listen_pusher_stack.emulator_supervisor' in run_sh
    assert 'emulators:exec' not in run_sh
    assert '$runner_command' in run_sh and '$lifecycle_command' in run_sh
    supervisor = (_REPO_ROOT / 'backend' / 'testing' / 'listen_pusher_stack' / 'emulator_supervisor.py').read_text(
        encoding='utf-8'
    )
    assert 'MAX_ATTEMPTS_CEILING = 3' in supervisor
    assert 'DEFAULT_MAX_TOTAL_SECONDS' in supervisor
    assert 'emulator_readiness' in supervisor
    # A gauntlet that reached its own assertions must never be retried.
    assert "'FAILED backend/'," in supervisor
    assert "'StackFailure'," in supervisor


def test_backend_hermetic_gate_is_always_reported_and_fails_closed() -> None:
    workflow = (_REPO_ROOT / '.github' / 'workflows' / 'backend-hermetic-e2e.yml').read_text(encoding='utf-8')
    trigger = workflow.split('jobs:', 1)[0]

    assert (
        "  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review]\n    branches: main\n" in trigger
    )
    # Not a required check, so it holds no merge-queue runners (2026-12-16).
    assert "\n  merge_group:" not in trigger
    # No ruleset requires it either, so pull requests outside the hermetic scope
    # start no run (test_main_push_ci_economy.py checks the filter's coverage).
    assert "    paths:\n      - 'backend/**'\n" in trigger

    assert '  scope:\n' in workflow
    scope = workflow.split('  scope:\n', 1)[1].split('\n  hermetic-e2e:\n', 1)[0]
    scope_action = (_REPO_ROOT / '.github' / 'actions' / 'detect-changes' / 'action.yml').read_text(encoding='utf-8')
    # The PR base is resolved live against the checkout (origin/<base-ref>) rather
    # than the event-payload base.sha, which can be stale for a queued run
    # (FC-stale-event-payload-diff-base, #10785).
    assert 'github.event.pull_request.base.sha' not in scope
    assert 'uses: ./.github/actions/detect-changes' in scope
    assert 'PR_BASE_REF: origin/${{ github.base_ref }}' in scope_action
    assert 'github.event.merge_group.base_sha' in scope_action
    assert 'timeout-minutes: 15' in scope
    assert 'fetch-depth: 0' not in scope_action
    assert 'git fetch --unshallow --filter=blob:none --no-tags' in scope_action
    assert '--filter=blob:none' in scope_action
    assert 'merge_group) base_sha="$MERGE_GROUP_BASE_SHA"; diff_spec="$base_sha..HEAD" ;;' in scope_action
    assert 'git diff --name-only "$diff_spec"' in scope_action
    assert (
        "^(backend/|package\\.json$|package-lock\\.json$|\\.github/workflows/backend-hermetic-e2e\\.yml$)"
        in scope_action
    )

    # #10945: fail closed on unresolvable scope base or a failed (partial-clone)
    # history fetch. The scope job must FAIL rather than silently emit
    # applies=false, which would skip the hermetic backend gate entirely.
    run_block = scope_action.split('    - name: Decide whether hermetic backend coverage applies', 1)[1].split(
        'run: |', 1
    )[1]
    assert 'set -euo pipefail' in run_block
    assert 'if [[ -z "$base_sha" ]] || ! git cat-file -e "${base_sha}^{commit}"; then' in run_block
    assert 'Cannot resolve hermetic backend scope base' in run_block
    assert 'exit 1' in run_block
    assert 'a failed diff must never yield empty -> applies=false' in run_block.lower()
    # applies=false must be reachable only AFTER a successful diff, never as a fallback.
    diff_index = run_block.index('changed_files="$(git diff')
    applies_index = run_block.index('echo "applies=$hermetic_applies" >> "$GITHUB_OUTPUT"')
    assert diff_index < applies_index
    # The two exit-1 guards precede the diff; a failed scope never reaches applies=false.

    for job_name in ('hermetic-e2e', 'listen-pusher-stack-gauntlet', 'sync-cloud-tasks-stack-gauntlet'):
        job = workflow.split(f'  {job_name}:\n', 1)[1]
        assert 'needs: scope' in job
        assert "github.event_name != 'merge_group' && (needs.scope.outputs.applies == 'true'" in job

    gate = workflow.split('  merge-gate:\n', 1)[1]
    assert 'name: Backend Hermetic Merge Gate' in gate
    pipeline_lab = workflow.split('  pipeline-lab-scenarios:\n', 1)[1].split('\n  hermetic-e2e-merge-group:\n', 1)[0]
    assert "github.event_name != 'pull_request'" in pipeline_lab
    assert "github.event_name != 'push'" in pipeline_lab
    merge_gate = gate.split('\n  post-merge-failure-issues:\n', 1)[0]
    assert 'pipeline-lab-scenarios' not in merge_gate
    # Drafts defer the gate. Superseded pull_request runs stay neutral.
    assert "github.event.pull_request.draft" in gate
    assert (
        "if: ${{ always() && (github.event_name != 'pull_request' || !github.event.pull_request.draft) && (github.event_name == 'merge_group' || !cancelled()) }}"
        in gate
    )
    assert 'if: ${{ always() }}' not in gate.split('    steps:\n', 1)[0]
    gate_needs = next(line for line in gate.splitlines() if line.strip().startswith('needs:'))
    for job_name in (
        'scope',
        'hermetic-e2e',
        'listen-pusher-stack-gauntlet',
        'sync-cloud-tasks-stack-gauntlet',
        'hermetic-e2e-merge-group',
        'listen-pusher-stack-gauntlet-merge-group',
        'sync-cloud-tasks-stack-gauntlet-merge-group',
    ):
        assert job_name in gate_needs
    assert "true) required_result='success'" in gate
    assert "false) required_result='skipped'" in gate
    for result_name in (
        'SCOPE_RESULT',
        'SCOPE_APPLIES',
        'HERMETIC_E2E_RESULT',
        'LISTEN_PUSHER_RESULT',
        'SYNC_CLOUD_TASKS_RESULT',
    ):
        assert result_name in gate


def test_hermetic_scope_checkout_materializes_only_the_paths_it_reads() -> None:
    """The scope job must not download the product tree it never opens.

    Run 46948021226 attempt 1 (job 143701535319) gave the scope job's blobless
    checkout the whole ~1 GB tree; `git checkout` then lazily fetched every
    product blob inside the 5-minute step cap, timed out, and failed the merge
    gate on a commit that passed on attempt 2 (checkout 46 s). The scope job
    reads only `.github/` (the local ci-tier action) plus Git object metadata,
    so a cone-mode sparse tree of `.github` keeps the transfer a few MB and
    leaves the step cap as a hang backstop.
    """
    workflow = yaml.safe_load((_REPO_ROOT / '.github' / 'workflows' / 'backend-hermetic-e2e.yml').read_text())
    steps = workflow['jobs']['scope']['steps']
    checkout = next(step for step in steps if step.get('name') == 'Checkout code')

    assert checkout['uses'].startswith('actions/checkout@')
    assert checkout['timeout-minutes'] == 5
    assert checkout['with']['filter'] == 'blob:none'
    assert checkout['with'].get('sparse-checkout-cone-mode', True) is not False
    patterns = str(checkout['with']['sparse-checkout']).split()
    assert patterns == ['.github'], f'scope checkout must stay sparse to .github, got {patterns}'

    # Every local action the job runs must live in the sparse tree.
    local_actions = [step['uses'] for step in steps if str(step.get('uses', '')).startswith('./')]
    assert local_actions, 'scope job is expected to run the local ci-tier action'
    for action in local_actions:
        assert action.startswith('./.github/'), action


def test_sparse_checkouts_retry_lazy_blob_hydration() -> None:
    """A truncated lazy blob pack must not fail a job on a clean commit.

    Every job here checks out a blobless sparse tree, so its blobs arrive inside
    actions/checkout's own `git checkout`, which retries only its ref fetch. Run
    48612694343 attempt 1 (job 149401504096, "Sync Cloud Tasks Stack Gauntlet")
    died there with "fatal: early EOF" / "could not fetch a599ea2... from
    promisor remote" and passed on attempt 2 of the same commit. Keep the job
    alive on a checkout failure and retry the hydration, verified against HEAD,
    so a transient pack never reaches the merge gate as red.
    """
    workflow = yaml.safe_load((_REPO_ROOT / '.github' / 'workflows' / 'backend-hermetic-e2e.yml').read_text())

    # The scope job hydrates `.github` alone; the gauntlets hydrate the four
    # paths their tests open. All of them are blobless and all of them retry.
    expected_patterns = {
        'scope': ['.github'],
        'hermetic-e2e': ['.github', 'backend', 'contracts', 'scripts'],
        'listen-pusher-stack-gauntlet': ['.github', 'backend', 'contracts', 'scripts'],
        'sync-cloud-tasks-stack-gauntlet': ['.github', 'backend', 'contracts', 'scripts'],
        'pipeline-lab-scenarios': ['.github', 'backend', 'contracts', 'scripts'],
    }
    for job_name, patterns in expected_patterns.items():
        job = workflow['jobs'][job_name]
        steps = job['steps']
        checkout_index = next(
            index
            for index, step in enumerate(steps)
            if step.get('name') == 'Checkout code' and step.get('uses', '').startswith('actions/checkout@')
        )
        checkout = steps[checkout_index]

        assert checkout['id'] == 'checkout', job_name
        assert checkout['continue-on-error'] is True, job_name
        # Explicit, so the recovery's premise (lazy blob hydration) stays true.
        assert checkout['with']['filter'] == 'blob:none', job_name
        assert str(checkout['with']['sparse-checkout']).split() == patterns, job_name

        recover = steps[checkout_index + 1]
        assert recover['name'] == 'Recover checkout after a truncated blob fetch', job_name
        assert recover['if'] == "steps.checkout.outcome == 'failure'", job_name
        assert recover['timeout-minutes'] == 5, job_name
        assert recover['env']['TARGET_SHA'] == '${{ inputs.nightly_main_sha || github.sha }}', job_name
        assert recover['env']['SPARSE_PATTERNS'] == ' '.join(patterns), job_name
        run = recover['run']
        deadline = re.search(r'retry_deadline=\$\(\( SECONDS \+ (\d+) \)\)', run)
        assert deadline is not None, job_name
        assert int(deadline.group(1)) >= 240, job_name
        assert 'while :; do' in run, job_name
        assert 'sleep_for=$(( remaining / 2 ))' in run, job_name
        assert '--filter=blob:none --depth=1 origin "$TARGET_SHA"' in run, job_name
        assert 'git sparse-checkout set "${sparse_paths[@]}"' in run, job_name
        assert 'git checkout --progress --force "$TARGET_SHA"' in run, job_name
        # A tree that still differs from HEAD must fail, never read as recovered.
        assert 'git diff --quiet HEAD --' in run, job_name
        assert run.rstrip().endswith('exit 1'), job_name

        # The recovery must fit inside the job ceiling alongside the checkout and
        # the work: a job killed by its own timeout reports as cancelled, which
        # the PR gate reads as superseded work rather than a failure.
        slack = job['timeout-minutes'] - checkout['timeout-minutes'] - recover['timeout-minutes']
        assert slack >= 5, job_name


def test_hermetic_e2e_tokenizer_warmup_is_cached_and_bounded() -> None:
    workflow = (_REPO_ROOT / '.github' / 'workflows' / 'backend-hermetic-e2e.yml').read_text(encoding='utf-8')
    job = workflow.split('  hermetic-e2e:\n', 1)[1].split('\n  listen-pusher-stack-gauntlet:\n', 1)[0]

    assert 'uses: actions/cache@v6' in job
    assert 'path: ${{ runner.temp }}/tiktoken-cache' in job
    assert "key: tiktoken-${{ runner.os }}-${{ hashFiles('backend/pylock.toml') }}" in job
    assert job.count('TIKTOKEN_CACHE_DIR: ${{ runner.temp }}/tiktoken-cache') == 2
    assert 'python backend/scripts/prewarm_tiktoken_cache.py' in job


def test_hermetic_gauntlet_redis_apt_installs_are_bounded() -> None:
    workflow = (_REPO_ROOT / '.github' / 'workflows' / 'backend-hermetic-e2e.yml').read_text(encoding='utf-8')
    action = (_REPO_ROOT / '.github' / 'actions' / 'install-redis-server' / 'action.yml').read_text(encoding='utf-8')

    # Both gauntlet jobs call the shared composite action and keep the step
    # ceiling on the caller, where timeout-minutes is valid.
    assert workflow.count('uses: ./.github/actions/install-redis-server\n        timeout-minutes: 5') == 2
    assert action.count(_REDIS_APT_UPDATE) == 1
    assert action.count(_REDIS_APT_INSTALL) == 1
    assert action.count('Dir::Etc::sourceparts "-"') == 1
    assert 'sudo apt-get install --yes redis-server' not in action
    # A mirror caught mid-rsync rejects its own index with "File has unexpected
    # size ... Mirror sync in progress?" and apt exits 100 (run 49860701902).
    # Acquire::Retries refetches the same pre-sync file, so the refresh itself has
    # to be re-run; keep that loop wired in the shared action.
    assert action.count(f'until {_REDIS_APT_UPDATE}') == 1


def test_every_self_sourced_ubuntu_refresh_retries_a_mirror_sync() -> None:
    """A workspace mirror serves its previous index while it rsyncs.

    apt reconciles that index against the size and hash the release file
    published, so it exits 100 with "File has unexpected size ... Mirror sync in
    progress?" (run 49860701902) before the install runs. Acquire::Retries cannot
    recover it - the retry refetches the same pre-sync file - so every workflow
    that generates its own signed Ubuntu source list has to re-run the refresh.
    Derive the set from that source list instead of naming files, so a workflow
    that adopts the pattern cannot re-introduce a bare single call.
    """

    offenders = []
    self_sourced = []
    for path in sorted((_REPO_ROOT / '.github' / 'workflows').glob('*.yml')):
        text = path.read_text(encoding='utf-8')
        if 'ubuntu-archive-keyring.gpg' not in text:
            continue
        self_sourced.append(path.name)
        for number, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith('#') or 'apt-get' not in stripped or ' update' not in stripped:
                continue
            # Either the refresh sits directly in an enclosing `until`, or the
            # step hands it to its own bounded retry helper (`recycle_download`).
            if not stripped.startswith('until ') and not stripped.startswith('recycle_download '):
                offenders.append(f'{path.name}:{number}: {stripped}')

    assert self_sourced == [
        'android_internal_build.yml',
        'backend-edge.yml',
        'backend-emulator-proofs.yml',
        'backend-slow-timing-tests.yml',
        'backend-unit-tests.yml',
        'desktop-windows-ci.yml',
    ]
    assert not offenders, 'apt index refresh must retry a mirror sync:\n' + '\n'.join(offenders)


def test_runner_apt_call_sites_install_from_a_job_controlled_source_list() -> None:
    """Every distro install outside the hermetic gauntlets uses its own source list.

    A hosted ubuntu-26.04 runner can boot with an empty
    /etc/apt/sources.list.d/ubuntu.sources (actions/runner-images#15501), so an
    apt-get install that reads the runner's sources fails with "no installation
    candidate". Each of these call sites must generate the signed Ubuntu archive
    list, pin apt to it, and verify the package actually landed.
    """

    expected = {
        'backend-slow-timing-tests.yml': (
            'install -y --no-install-recommends ffmpeg libopus0',
            ('ffmpeg -version', 'libopus.so.0'),
        ),
        'backend-edge.yml': (
            'install -y --no-install-recommends pkg-config libopus-dev',
            ('pkg-config --modversion opus',),
        ),
        'android_internal_build.yml': (
            'install -y libopus-dev opus-tools',
            ('pkg-config --modversion opus', 'opusenc --version'),
        ),
        'desktop-windows-ci.yml': (
            'install -y imagemagick fonts-dejavu-core tesseract-ocr tesseract-ocr-eng xvfb',
            ('dpkg -s imagemagick fonts-dejavu-core tesseract-ocr tesseract-ocr-eng xvfb', 'tesseract --version'),
        ),
    }
    for name, (install_command, verifications) in expected.items():
        text = (_REPO_ROOT / '.github' / 'workflows' / name).read_text(encoding='utf-8')
        assert 'Types: deb' in text, name
        assert 'URIs: https://archive.ubuntu.com/ubuntu' in text, name
        assert 'URIs: https://security.ubuntu.com/ubuntu' in text, name
        assert 'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' in text, name
        assert 'Dir::Etc::sourcelist "$RUNNER_TEMP/' in text, name
        assert 'Dir::Etc::sourceparts "-"' in text, name
        assert install_command in text, name
        for verification in verifications:
            assert verification in text, (name, verification)
        apt_lines = [
            line.strip()
            for line in text.splitlines()
            if not line.strip().startswith('#') and 'apt-get' in line and (' update' in line or ' install' in line)
        ]
        assert apt_lines, name
        assert all('-c "$RUNNER_TEMP/' in line for line in apt_lines), (name, apt_lines)
        # A failed warm replay falls back through the same isolated source list;
        # a successful warm replay still exits before any refresh call.
        if name == 'desktop-windows-ci.yml':
            assert 'if sudo dpkg -i "$HOME"/apt-debs/*.deb; then\n              exit 0' in text
            assert 'refresh_apt_index' in text


def test_every_self_sourced_ubuntu_refresh_bounds_attempts_inside_its_step_ceiling() -> None:
    """A slow but progressing fetch must finish inside the step, not be killed by it.

    Backend Emulator Proofs run 50074703162 attempt 2 (job 154384459971) fetched
    the ~29 MB of signed indexes in 2 min 6 s at 231 kB/s and the step's
    2-minute ceiling killed it while it was still producing bytes, so the
    mirror-sync retry on the next line never got to run. Slice each attempt
    under the ceiling and keep the refresh deadline inside it, so a slow runner
    resumes the index partials and only a refresh that never lands fails.
    """

    offenders = []
    over_ceiling = []
    for path in sorted((_REPO_ROOT / '.github' / 'workflows').glob('*.yml')):
        text = path.read_text(encoding='utf-8')
        if 'ubuntu-archive-keyring.gpg' not in text:
            continue
        document = yaml.safe_load(text)
        for job_name, job in (document.get('jobs') or {}).items():
            for step in (job or {}).get('steps') or []:
                run = step.get('run') or ''
                if 'ubuntu-archive-keyring.gpg' not in run:
                    continue
                for line in run.splitlines():
                    stripped = line.strip()
                    # The call that refreshes the indexes, whichever shape wraps it.
                    if stripped.startswith('#') or 'apt-get' not in stripped or ' update' not in stripped:
                        continue
                    if 'timeout ' not in stripped:
                        offenders.append(f'{path.name}:{job_name}: {stripped}')
                deadline = re.search(r'refresh_deadline=\$\(\( SECONDS \+ (\d+) \)\)', run)
                if deadline is None:
                    continue
                ceiling = step.get('timeout-minutes')
                if not ceiling or ceiling * 60 <= int(deadline.group(1)):
                    over_ceiling.append(f'{path.name}:{job_name}: {deadline.group(0)}')

    assert not offenders, 'slice each apt index refresh attempt under the step ceiling:\n' + '\n'.join(offenders)
    assert not over_ceiling, 'the step ceiling must cover the refresh deadline:\n' + '\n'.join(over_ceiling)


def test_listen_pusher_stack_free_ports_are_strictly_distinct_and_bindable() -> None:
    import socket

    def _free_ports(count: int) -> list[int]:
        probes = []
        ports = []
        try:
            for _ in range(count):
                probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                probe.bind(('127.0.0.1', 0))
                probes.append(probe)
                ports.append(int(probe.getsockname()[1]))
            return ports
        finally:
            for probe in probes:
                probe.close()

    ports = _free_ports(5)
    assert len(ports) == 5
    assert len(set(ports)) == 5
    assert all(isinstance(p, int) and p > 1024 for p in ports)

    sockets = []
    try:
        for p in ports:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(('127.0.0.1', p))
            sockets.append(s)
    finally:
        for s in sockets:
            s.close()


# The merge-group scope-fetch fixture lives in
# .github/scripts/test_detect_changes_scope_fetch.py: it guards the CI workflow
# shell, and the deterministic manifest runs it in a job that installs only
# pyyaml, so it cannot be a pytest node here.


class _TimingOutFinalizeClient:
    """Minimal AsyncClient stand-in that reproduces a client read timeout."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def post(self, *args, **kwargs):
        raise httpx.ReadTimeout('finalize burst timed out')


def test_rest_finalization_burst_reports_its_own_timeout(monkeypatch):
    """A burst timeout must stay this scenario's assertion, not a transport fault.

    The emulator supervisor retries `httpx.ReadTimeout` as a stolen-emulator-port
    transport failure, which re-runs the whole gauntlet against its wall-clock
    budget. A contended burst that genuinely stalls has to surface as a
    StackFailure so it is reported once, with its own message.
    """
    created: dict[str, object] = {}

    def build_client(**options):
        created.update(options)
        return _TimingOutFinalizeClient()

    monkeypatch.setattr(stack_runner.httpx, 'AsyncClient', build_client)
    stack = SimpleNamespace(backend_port=1234)
    with pytest.raises(stack_runner.StackFailure) as error:
        asyncio.run(stack_runner._request_rest_finalization(stack, 'conversation', 'uid', requests=4))

    assert created['timeout'] == stack_runner.REST_FINALIZATION_RACE_TIMEOUT_SECONDS
    assert '4 parties' in str(error.value)
    assert 'ReadTimeout' in str(error.value)
    # StackFailure is an AssertionError, which the supervisor's REAL signature
    # list matches, so the timeout is never laundered into a retried attempt.
    assert isinstance(error.value, AssertionError)


def test_rest_finalization_burst_budget_clears_contended_transaction_rounds() -> None:
    """Runner speed must not fail the burst.

    A 15s budget produced intermittent `httpx.ReadTimeout` flakes on shared
    runners while four parties raced one finalization-intent transaction. The
    harness now admits them one at a time (listener_app.py); the budget stays wide.
    """
    runner = (_REPO_ROOT / 'backend' / 'testing' / 'listen_pusher_stack' / 'run.py').read_text(encoding='utf-8')
    assert 'timeout=REST_FINALIZATION_RACE_TIMEOUT_SECONDS' in runner
    assert stack_runner.REST_FINALIZATION_RACE_TIMEOUT_SECONDS >= 60.0


def test_backend_hermetic_has_no_main_push_trigger() -> None:
    workflow = (_REPO_ROOT / '.github' / 'workflows' / 'backend-hermetic-e2e.yml').read_text(encoding='utf-8')
    trigger = workflow.split('jobs:', 1)[0]
    assert '  push:' not in trigger
