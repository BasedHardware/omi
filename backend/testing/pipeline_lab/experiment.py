"""Hill-climb experiments: run named arms over corpus days, then score them against a baseline and a noise arm.

    python -m testing.pipeline_lab experiment run --plan PLAN.json --days D1,D2 --budget-usd 0.30 \
        [--llm-mode record --llm-upstream URL --token-file FILE]
    python -m testing.pipeline_lab experiment compare --arms S1,S2,bc --baseline S1 --noise-arm S2 --days D1,D2 \
        [--root-for S2=ROOT] [--ground-truth FILE] [--json]

``PLAN.json`` maps an arm label to ``{"worktree": PATH, "env": {}, "v3": {}, "overlay": PATH}`` (all but
``worktree`` optional). Each (arm, day) replays alone, one after another, on ``local_stack`` (the host's shared
stack when running, else a fresh one on free ports), as run ``<day>-<arm>`` under the lab root. A run with any
non-200 LLM call is never scored: it is rerun once against the same proxy cache (good answers replay, failed calls
are asked again) as ``<day>-<arm>-r1``; if that run fails too, the experiment stops. Accepted run ids go to
``experiments/<name>.json`` (0600), which ``compare`` reads.

Output holds numbers, arm labels and days only: never titles, transcripts, names, uids or conversation ids.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from testing.pipeline_lab.affected import CodeState
from testing.pipeline_lab.keys import hash_json
from testing.pipeline_lab.store import StoreRefused, atomic_write_json, lab_root, read_json, read_jsonl, safe_segment

# Per-day numbers in print order. Recompute fragmentation over the combined speech hours.
SCORECARD = (
    'live_cards',
    'cards_shown_on_home',
    'speech_hours',
    'cards_per_speech_hour',
    'hollow_envelope_shown_count',
    'consecutive_repeat_loops_shown',
    'repeat_loops_min3_shown',
    'language_named_title_shown_count',
    'action_items_total',
    'action_items_from_zero_owner_cards',
    'action_items_from_voice_work_cards',
    'action_item_duplicate_pairs',
    'daily_summary_present',
    'daily_highlight_episodes',
    'daily_overflow_mentions',
    'r20261026_02_total_leaks',
    'placeholder_or_generic_title_shown_count',
    'dup_adjacent_title',
    'title_lang_mismatch',
    'title_lag',
    'title_lag_eligible',
    'recording_topic_burial',
    'hidden_real_min',
    'all_lane_calls_outline',
    'all_lane_cost_outline_usd',
    'all_lane_cost_notes_usd',
    'all_lane_cost_side_usd',
    'all_lane_cost_other_usd',
    'all_lane_cost_total_usd',
    'non_200_calls',
)
_GCP_ENV = ('GOOGLE_APPLICATION_CREDENTIALS', 'CLOUDSDK_CORE_ACCOUNT', 'CLOUDSDK_CONFIG')


class ExperimentError(Exception):
    pass


def slug(value: str) -> str:
    """A lowercase run-id / project-id segment: ``_`` and other separators become ``-``."""
    text = re.sub(r'[^a-z0-9-]+', '-', value.strip().lower().replace('_', '-'))
    text = re.sub(r'-{2,}', '-', text).strip('-')
    if not text:
        raise ExperimentError('empty arm or day label')
    return text


def project_id(run_id: str) -> str:
    """An emulator project id (``demo-`` prefix, 6–30 chars of ``[a-z0-9-]``) unique to the run id."""
    base = f'demo-omi-{slug(run_id)}'
    if len(base) <= 30:
        return base
    digest = hashlib.sha256(run_id.encode()).hexdigest()[:6]
    return f'{base[:23].rstrip("-")}-{digest}'


def run_errors(run_dir: Path) -> int:
    from testing.pipeline_lab.quality_metrics import non_200

    return sum(non_200(call) for call in read_jsonl(run_dir / 'llm_calls.jsonl'))


def _unique(labels: Iterable[str], what: str) -> list[str]:
    normalized = [slug(label) for label in labels]
    if len(set(normalized)) != len(normalized):
        raise ExperimentError(f'duplicate {what} after normalization')
    return normalized


def _validate_days(days: Sequence[str]) -> None:
    if not days:
        raise ExperimentError('at least one day is required')
    _unique(days, 'day')
    try:
        for day in days:
            safe_segment(day, 'day')
    except StoreRefused:
        raise ExperimentError('invalid day') from None


def load_plan(path: Path) -> dict[str, dict[str, Any]]:
    def unique_keys(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ExperimentError('duplicate key in plan')
        return obj

    plan = json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=unique_keys)
    if not isinstance(plan, dict) or not plan:
        raise ExperimentError('plan must be a non-empty JSON object of arm -> {"worktree": ...}')
    arms = _unique(plan, 'arm')
    for arm, spec in plan.items():
        if not isinstance(spec, dict) or not spec.get('worktree'):
            raise ExperimentError(f'arm {slug(arm)}: "worktree" is required')
    return dict(zip(arms, plan.values()))


def build_overlay(backend: Path, spec: Mapping[str, Any]) -> dict[str, Any]:
    """The production overlay from the arm's ``runtime_env.yaml`` in the standard replay mode (v3, sim clock,
    no partial steps or sweeps), with the arm's ``env`` and ``v3`` on top. ``overlay`` replaces it whole."""
    if spec.get('overlay'):
        return json.loads(Path(spec['overlay']).read_text(encoding='utf-8'))
    from testing.pipeline_lab.stack.runtime_env import overlay_from_runtime_env

    config, _ = overlay_from_runtime_env(backend / 'deploy' / 'runtime_env.yaml')
    model_config = config.get('model_config') or {}
    config['model_config'] = {
        **model_config,
        'pipeline': 'v3',
        'v3': {**(model_config.get('v3') or {}), 'sweeps': False, 'partial_step_seconds': 0, **(spec.get('v3') or {})},
    }
    config['env'] = {**(config.get('env') or {}), 'CONVERSATIONS_V3': 'on', **(spec.get('env') or {})}
    return config


def replay(
    *,
    root: Path,
    backend: Path,
    day: str,
    run_id: str,
    overlay: Path,
    budget_usd: float,
    llm_mode: str,
    llm_upstream: str | None,
    token_file: Path | None,
    timeout_s: float,
) -> int:
    """One ``testing.pipeline_lab run`` in the arm's checkout on its own emulator project; returns the exit code.
    Logs go to ``<root>/logs/<run_id>.{out,err}`` (0600)."""
    from testing.pipeline_lab.scenario.stack import local_stack
    from testing.pipeline_lab.store import private_open

    rev = subprocess.check_output(['git', '-C', str(backend), 'rev-parse', 'HEAD'], text=True).strip()
    env = {k: v for k, v in os.environ.items() if k not in _GCP_ENV}
    env.update(
        {
            'PYTHONPATH': str(backend),
            'OMI_PIPELINE_LAB_ROOT': str(root),
            'OMI_PIPELINE_LAB_VERDICTS': f'{root}-verdicts',
            'OMI_PIPELINE_LAB_EMBEDDER': 'fake',
            'OMI_PIPELINE_LAB_TYPESENSE': 'off',
            'OMI_PIPELINE_LAB_PROJECT_ID': project_id(run_id),
        }
    )
    if token_file is not None:  # read at the moment of use, into the child's env only
        env['OMI_PIPELINE_LAB_UPSTREAM_TOKEN'] = token_file.read_text(encoding='utf-8').strip()
    python = backend / '.venv' / 'bin' / 'python'
    command = [str(python if python.exists() else sys.executable), '-m', 'testing.pipeline_lab', 'run']
    command += ['--day', day, '--ref', rev, '--in-place', '--no-cache', '--budget-usd', str(budget_usd)]
    command += ['--overlay', str(overlay), '--run-id', run_id, '--json', '--llm-mode', llm_mode]
    command += ['--llm-upstream', llm_upstream] if llm_upstream else []
    with local_stack(root / f'stack-{run_id}') as peers:
        env.update(peers.env())
        with private_open(root / 'logs' / f'{run_id}.out') as out, private_open(root / 'logs' / f'{run_id}.err') as err:
            process = subprocess.Popen(command, cwd=backend, env=env, stdout=out, stderr=err, start_new_session=True)
            try:
                return process.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                return 124
            finally:
                if process.poll() is None:  # the whole group: the run's own proxy and children
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()


Replay = Callable[..., int]


def run_experiment(
    *,
    root: Path,
    name: str,
    plan: Mapping[str, Mapping[str, Any]],
    days: Sequence[str],
    budget_usd: float,
    llm_mode: str = 'record',
    llm_upstream: str | None = None,
    token_file: Path | None = None,
    timeout_s: float = 5400.0,
    retries: int = 1,
    launch: Replay = replay,
    log: Callable[[str], None] = lambda line: print(line, flush=True),
) -> dict[str, Any]:
    """Run every (arm, day) in turn. Fail fast: a run that exits nonzero, or still has non-200 LLM calls after
    ``retries`` cache-preserving reruns, stops the experiment with ``status: failed``."""
    _validate_days(days)
    if not plan:
        raise ExperimentError('at least one arm is required')
    _unique(plan, 'arm')
    path = root / 'experiments' / f'{slug(name)}.json'
    manifest = read_json(path, {'name': slug(name), 'runs': {}})
    if not isinstance(manifest, dict) or not isinstance(manifest.get('runs'), dict):
        raise ExperimentError('invalid experiment manifest')
    # A later run adds arms or days; keep the earlier ones so the manifest still names every run it holds.
    manifest.update(
        status='running',
        measurement_validity='invalid-test',
        days=list(dict.fromkeys([*manifest.get('days', []), *days])),
        arms=list(dict.fromkeys(slug(a) for a in [*manifest.get('arms', []), *plan])),
    )
    _validate_days(manifest['days'])
    for arm, spec in plan.items():
        arm = slug(arm)
        backend = Path(spec['worktree']).expanduser().resolve() / 'backend'
        overlay_config = build_overlay(backend, spec)
        # Store only a digest. Paths, overlay contents and gateway URLs can be private.
        tree = CodeState(backend.parent).tree_key()
        for day in days:
            key = f'{day}/{arm}'
            day_data = read_json(root / 'corpus' / day / 'day.json')
            inputs = hash_json([key, day_data, str(backend), tree, overlay_config, llm_mode, llm_upstream, budget_usd])
            accepted = manifest['runs'].get(key) or {}
            if accepted.get('status') == 'ok':
                if accepted.get('inputs') != inputs:
                    raise ExperimentError(f'{key}: replay inputs changed or unknown; use a new arm label')
                directory = _run_dir(root, manifest, day, arm)
                if not _complete(directory, day) or run_errors(directory):
                    raise ExperimentError(f'{key}: accepted run missing or no longer usable')
                log(f'SKIP {key} (accepted earlier)')
                continue
            attempts = []
            for attempt in range(retries + 1):
                run_id = f'{slug(day)}-{arm}' + (f'-r{attempt}' if attempt else '')
                if (root / 'runs' / run_id / 'run.json').exists():
                    raise ExperimentError(f'run {run_id} already exists; pick another experiment name or arm label')
                overlay = root / 'overlays' / f'{run_id}.json'
                if attempt == 0:
                    atomic_write_json(path, manifest)
                atomic_write_json(overlay, overlay_config)
                started = time.monotonic()
                code = launch(
                    root=root, backend=backend, day=day, run_id=run_id, overlay=overlay, budget_usd=budget_usd,
                    llm_mode=llm_mode, llm_upstream=llm_upstream, token_file=token_file, timeout_s=timeout_s,
                )  # fmt: skip
                errors = run_errors(root / 'runs' / run_id)
                attempts.append({'run_id': run_id, 'exit_code': code, 'non_200_calls': errors})
                log(f'RUN {run_id} exit={code} non_200={errors} {time.monotonic() - started:.0f}s')
                if code != 0 or errors == 0:
                    break
            last = attempts[-1]
            ok = last['exit_code'] == 0 and last['non_200_calls'] == 0 and _complete(root / 'runs' / run_id, day)
            manifest['runs'][key] = {
                'status': 'ok' if ok else 'failed',
                'run_id': run_id,
                'attempts': attempts,
                'inputs': inputs,
            }
            if not ok:
                manifest['status'] = 'failed'
                atomic_write_json(path, manifest)
                log(
                    f'FAIL {key}: '
                    + ('non-200 LLM calls after retry' if last['non_200_calls'] else 'replay failed or incomplete')
                )
                return manifest
            atomic_write_json(path, manifest)
    manifest['status'] = 'ok'
    if all(
        manifest['runs'].get(f'{day}/{arm}', {}).get('status') == 'ok'
        for day in manifest['days']
        for arm in manifest['arms']
    ):
        manifest['measurement_validity'] = 'valid'
    atomic_write_json(path, manifest)
    return manifest


# ---- compare ------------------------------------------------------------------------------------------------


def _run_dir(root: Path, manifest: Mapping[str, Any] | None, day: str, arm: str) -> Path:
    if manifest is None:
        return root / 'runs' / f'{slug(day)}-{arm}'
    runs = manifest.get('runs')
    accepted = runs.get(f'{day}/{arm}') if isinstance(runs, dict) else None
    if not isinstance(accepted, dict) or not accepted.get('run_id'):
        raise ExperimentError(f'{day}/{arm}: no accepted run in manifest')
    if accepted.get('status') != 'ok':
        raise ExperimentError(f'{day}/{arm} is recorded as {accepted.get("status")}; rerun it before comparing')
    try:
        return root / 'runs' / safe_segment(accepted['run_id'], 'run id')
    except StoreRefused:
        raise ExperimentError('invalid run id') from None


def _complete(directory: Path, day: str) -> bool:
    record = read_json(directory / 'run.json')
    return (
        isinstance(record, dict)
        and record.get('status') == 'complete'
        and record.get('day_id') == day
        and record.get('run_id') == directory.name
        and (directory / 'conversations').is_dir()
    )


def read_ground_truth(path: Path) -> list[dict[str, Any]]:
    text = Path(path).read_text(encoding='utf-8')
    if text.lstrip().startswith('['):
        rows = json.loads(text)
    else:  # a complete input, unlike run logs: a malformed line fails
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not isinstance(rows, list):
        raise ExperimentError('ground truth must be a JSON list or JSONL of {"start", "end"} rows')
    return rows


def arm_totals(
    run_dirs: Iterable[Path], *, cache_root: Path | None, ground_truth: list[dict[str, Any]] | None
) -> dict[str, float]:
    from testing.pipeline_lab.quality_metrics import day_metrics, experiment_metrics

    totals: dict[str, float] = {}
    for run_dir in run_dirs:
        values = {
            **day_metrics(run_dir),
            **experiment_metrics(run_dir, cache_root=cache_root, ground_truth=ground_truth),
        }
        for key in SCORECARD:
            if key in values:
                totals[key] = round(totals.get(key, 0) + values[key], 6)
    if totals.get('speech_hours'):
        totals['cards_per_speech_hour'] = round(totals['live_cards'] / totals['speech_hours'], 3)
    return totals


def compare(
    *,
    root: Path,
    arms: Sequence[str],
    days: Sequence[str],
    baseline: str,
    noise_arm: str | None = None,
    roots: Mapping[str, Path] | None = None,
    name: str | None = None,
    ground_truth: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Per-arm totals over ``days``, each arm's delta against ``baseline`` and the noise floor
    ``|noise_arm - baseline|``. Refuses any run with a non-200 LLM call."""
    _validate_days(days)
    baseline = slug(baseline)
    noise_arm = slug(noise_arm) if noise_arm is not None else None
    if noise_arm == baseline:
        raise ExperimentError('noise arm must differ from baseline')
    arms = list(dict.fromkeys([baseline, *filter(None, [noise_arm]), *_unique(arms, 'arm')]))
    roots = roots or {}
    roots = dict(zip(_unique(roots, 'root arm'), map(Path, roots.values())))
    totals = {}
    seen = set()
    for arm in arms:
        arm_root = roots.get(arm, root)
        manifest = None
        if name is not None:
            path = arm_root / 'experiments' / f'{slug(name)}.json'
            # Only an explicit cross-store arm may come from a store without this manifest.
            if arm_root.resolve() == root.resolve() or path.exists():
                manifest = read_json(path)
                if not isinstance(manifest, dict):
                    raise ExperimentError(f'{arm}: missing experiment manifest')
        dirs = []
        for day in days:
            directory = _run_dir(arm_root, manifest, day, arm)
            if not _complete(directory, day):
                raise ExperimentError(f'missing or incomplete run {directory.name}')
            resolved = directory.resolve()
            if resolved in seen:
                raise ExperimentError(f'{day}/{arm}: duplicate run')
            seen.add(resolved)
            dirs.append(directory)
        totals[arm] = arm_totals(dirs, cache_root=arm_root, ground_truth=ground_truth)
    poisoned = sorted(arm for arm, values in totals.items() if values.get('non_200_calls'))
    if poisoned:
        raise ExperimentError('non-200 LLM calls in arm(s) ' + ', '.join(poisoned) + '; rerun before scoring')
    keys = [key for key in SCORECARD if any(key in values for values in totals.values())]
    base = totals[baseline]
    noise = {key: round(abs(totals[noise_arm].get(key, 0) - base.get(key, 0)), 6) for key in keys} if noise_arm else {}
    deltas = {}
    for arm in arms:
        if arm == baseline:
            continue
        deltas[arm] = {}
        for key in keys:
            delta = round(totals[arm].get(key, 0) - base.get(key, 0), 6)
            deltas[arm][key] = {
                'delta': delta,
                'pct': round(100 * delta / base[key], 1) if base.get(key) else None,
                'beyond_noise': abs(delta) > noise[key] if noise_arm and arm != noise_arm else None,
            }
    return {
        'measurement_validity': 'valid',
        'days': list(days),
        'baseline': baseline,
        'noise_arm': noise_arm,
        'metrics': keys,
        'totals': totals,
        'deltas': deltas,
        'noise': noise,
    }


def format_markdown(card: Mapping[str, Any]) -> str:
    arms = list(card['totals'])
    baseline, noise_arm = card['baseline'], card['noise_arm']
    head = ['metric', *(f'{arm} (base)' if arm == baseline else arm for arm in arms)]
    lines = ['| ' + ' | '.join(head) + ' |', '|' + '---|' + '---:|' * len(arms)]
    for key in card['metrics']:
        cells = [key]
        for arm in arms:
            value = card['totals'][arm].get(key)
            cell = '—' if value is None else f'{value:.6g}'
            if arm != baseline and value is not None:
                delta = card['deltas'][arm][key]
                cell += f' ({delta["delta"]:+.6g}'
                cell += f', {delta["pct"]:+.1f}%' if delta['pct'] is not None else ''
                cell += ')' + (' **' if delta['beyond_noise'] else '')
            cells.append(cell)
        lines.append('| ' + ' | '.join(cells) + ' |')
    days = ', '.join(card['days'])
    note = f'noise floor = |{noise_arm} − {baseline}|; ** marks a delta beyond it' if noise_arm else 'no noise arm'
    return '\n'.join([f'Days: {days}. Deltas vs {baseline}; {note}.', '', *lines])


# ---- CLI ----------------------------------------------------------------------------------------------------


def add_parser(sub: Any, common: Any) -> None:
    experiment = sub.add_parser('experiment', parents=[common], help='hill-climb: run arms, compare to a noise floor')
    experiment_sub = experiment.add_subparsers(dest='experiment_command', required=True)
    run = experiment_sub.add_parser('run', parents=[common], help='replay each arm on each day, fail fast on non-200')
    run.add_argument('--plan', type=Path, required=True, help='JSON {arm: {"worktree", "env", "v3", "overlay"}}')
    run.add_argument('--days', required=True, help='comma-separated corpus days')
    run.add_argument('--name', default='experiment', help='manifest name under <root>/experiments/')
    run.add_argument('--budget-usd', type=float, required=True, help='spend cap for each replay')
    run.add_argument('--llm-mode', choices=('record', 'replay', 'refresh'), default='record')
    run.add_argument('--llm-upstream', help='LLM gateway URL the lab proxy forwards to')
    run.add_argument('--token-file', type=Path, help='0600 gateway token file, read at use')
    run.add_argument('--timeout', type=float, default=5400.0, help='seconds per replay')
    run.add_argument('--retries', type=int, default=1, help='cache-preserving reruns of a non-200 run')
    cmp = experiment_sub.add_parser('compare', parents=[common], help='numbers-only scorecard vs baseline and noise')
    cmp.add_argument('--arms', required=True, help='comma-separated arm labels')
    cmp.add_argument('--days', required=True, help='comma-separated corpus days')
    cmp.add_argument('--baseline', required=True)
    cmp.add_argument('--noise-arm', help='second sample of the baseline (e.g. S2) for the noise floor')
    cmp.add_argument('--root-for', action='append', default=[], metavar='ARM=ROOT', help='an arm stored elsewhere')
    cmp.add_argument('--name', help='experiment manifest to read accepted run ids from')
    cmp.add_argument('--ground-truth', type=Path, help='private JSON/JSONL of confirmed {"start", "end"} intervals')


def main(args: Any, as_json: bool) -> int:
    root = lab_root(getattr(args, 'root', None))
    days = [day.strip() for day in args.days.split(',')]
    try:
        if args.experiment_command == 'run':
            token = args.token_file
            if args.llm_mode != 'replay' and token is not None and not token.is_file():
                raise ExperimentError('token file missing')
            manifest = run_experiment(
                root=root, name=args.name, plan=load_plan(args.plan), days=days, budget_usd=args.budget_usd,
                llm_mode=args.llm_mode, llm_upstream=args.llm_upstream, token_file=token, timeout_s=args.timeout,
                retries=max(0, args.retries),
            )  # fmt: skip
            print(json.dumps(manifest) if as_json else f'experiment {manifest["name"]}: {manifest["status"]}')
            return 0 if manifest['status'] == 'ok' else 2
        roots = {}
        for item in args.root_for:
            arm, _, value = item.partition('=')
            if not value:
                raise ExperimentError('--root-for takes ARM=ROOT')
            if arm in roots:
                raise ExperimentError('duplicate root arm')
            roots[arm] = Path(value).expanduser()
        card = compare(
            root=root, arms=args.arms.split(','), days=days, baseline=args.baseline,
            noise_arm=args.noise_arm, roots=roots, name=args.name,
            ground_truth=read_ground_truth(args.ground_truth) if args.ground_truth else None,
        )  # fmt: skip
        print(json.dumps(card) if as_json else format_markdown(card))
        return 0
    except (ExperimentError, OSError, ValueError) as error:
        # Messages carry arm labels, days and run ids only.
        message = str(error) if isinstance(error, ExperimentError) else type(error).__name__
        print(
            json.dumps({'error': message, 'measurement_validity': 'invalid-test'}) if as_json else f'error: {message}',
            file=sys.stderr,
        )
        return 2
