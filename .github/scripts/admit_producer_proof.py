#!/usr/bin/env python3
"""Admit batch-pipeline-worker digests by provenance plus the in-image producer-proof contract.

Custody rev 4/5 (SCA-8598, implemented by SCA-8610). The deploy workflow runs this file only from
its trusted ``github.workflow_sha`` checkout, so an old deploy source can neither hide the floor
nor bring an old checker.

- ``floor``: read ``producer-proof-floor.json`` from the trusted checkout. With
  ``PRODUCER_PROOF_FLOOR_REQUIRED=1`` a missing file or ``min_contract < 2`` refuses
  (``floor_missing``). With the flag at ``0`` and no file, admission is unchanged from today.
- ``resolve REPO@DIGEST``: attested builder (``gh attestation verify``, main ref, the deploy
  workflow, no self-hosted runner), then the digest-bound labels, then the revision label must
  be a commit on ``origin/main`` whose tree equals ``omi.release.tree``.
- ``contract REPO@DIGEST``: run the trusted probe inside that exact image, offline and read-only,
  and require every release (R1-R5) and hold (H1-H10) case, both selector checks and both static
  checks to match the table below. ``--source DIR`` runs the same probe on a checkout.
- ``admit``: the floor, then ``resolve`` and ``contract`` on every distinct digest of the Helm
  release rendered with exactly the deploy's arguments (``--render-*``; ``helm template`` only, so
  it reads and never writes), of a rendered file (``--rendered``) or of a named image (``--image``,
  the preserve-live target).
- ``live --context CTX``: the same checks on the images the repair workloads serve now, printing
  one ``SERVING:`` line each (Release runs it on ``ro-prod`` after every batch-worker deploy).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Callable, Sequence

REPO = 'BasedHardware/omi'
SIGNER_WORKFLOW = f'{REPO}/.github/workflows/gcp_diarizer.yml'
SOURCE_REF = 'refs/heads/main'
MIN_CONTRACT = 2
PROBE_TIMEOUT_SECONDS = 15 * 60
DIGEST_REF = re.compile(r'^(?P<repo>[a-z0-9][a-z0-9._/-]*[a-z0-9])@(?P<digest>sha256:[a-f0-9]{64})$')
IMAGE_LINE = re.compile(r'^\s*(?:-\s+)?image:\s*["\']?(?P<ref>[^"\'\s#]+)["\']?\s*$', re.MULTILINE)
REVISION_LABEL = 'org.opencontainers.image.revision'
TREE_LABEL = 'omi.release.tree'
RELEASE = 'prod-omi-batch-pipeline-worker'
WORKLOAD_KINDS = {'Deployment': 'deployment', 'CronJob': 'cronjob'}
# The probe's expected table lives here, in the trusted checkout, never in the candidate image.
EXPECTED_CASES = {
    'R1': True,
    'R2': True,
    'R3': True,
    'R4': True,
    'R5': True,
    'H1': False,
    'H2': False,
    'H3': False,
    'H4': False,
    'H5': False,
    'H6': 'raises',
    'H7': False,
    'H8': False,
    'H9': False,
    'H10': False,
}
EXPECTED_STATIC = {
    'dual_selector': True,
    'pusher_selector': True,
    'repair_uses_dual_reader': True,
    'proof_callers_enumerated': True,
    'only_predicate_reads_pods': True,
}

Runner = Callable[..., subprocess.CompletedProcess]


class Refused(Exception):
    """An admission refusal: ``reason`` is a closed cause, ``detail`` is content-free context."""

    def __init__(self, reason: str, detail: str = ''):
        super().__init__(f'{reason}: {detail}' if detail else reason)
        self.reason = reason


def run(argv: Sequence[str], *, timeout: float = 300, cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout, cwd=cwd, check=False)


def load_floor(path: Path, required: bool) -> int | None:
    """``min_contract`` to enforce, or ``None`` when no floor applies (flag off and no file)."""
    if not path.is_file():
        if required:
            raise Refused('floor_missing', str(path))
        return None
    try:
        floor = json.loads(path.read_text())
        minimum = floor['min_contract']
    except (ValueError, KeyError, TypeError) as error:
        raise Refused('floor_missing', f'unreadable floor: {type(error).__name__}') from error
    if not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < MIN_CONTRACT:
        raise Refused('floor_missing', f'min_contract must be an integer >= {MIN_CONTRACT}')
    return minimum


def split_ref(ref: str) -> tuple[str, str]:
    match = DIGEST_REF.match(ref)
    if not match:
        raise Refused('not_digest_pinned', ref)
    return match['repo'], match['digest']


def _attestation_run(payload: str) -> str:
    try:
        entries = json.loads(payload)
        certificate = entries[0]['verificationResult']['signature']['certificate']
        return str(certificate.get('runInvocationURI') or '')
    except (ValueError, LookupError, TypeError, AttributeError):
        return ''


def resolve(ref: str, *, runner: Runner = run, git_dir: str | None = None) -> dict:
    """Digest -> attested build -> digest-bound labels -> merged commit with the labelled tree."""
    split_ref(ref)
    attested = runner(
        [
            'gh',
            'attestation',
            'verify',
            f'oci://{ref}',
            '--repo',
            REPO,
            '--signer-workflow',
            SIGNER_WORKFLOW,
            '--source-ref',
            SOURCE_REF,
            '--deny-self-hosted-runners',
            '--format',
            'json',
        ]
    )
    if attested.returncode != 0:
        raise Refused('no_provenance', ref)
    inspected = runner(['docker', 'buildx', 'imagetools', 'inspect', ref, '--format', '{{ json .Image.Config.Labels }}'])
    if inspected.returncode != 0:
        raise Refused('labels_unreadable', ref)
    try:
        labels = json.loads(inspected.stdout) or {}
    except ValueError as error:
        raise Refused('labels_unreadable', ref) from error
    revision, tree = labels.get(REVISION_LABEL), labels.get(TREE_LABEL)
    if not (isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{40}', revision or '')):
        raise Refused('revision_not_commit', 'revision label missing or not a full sha')
    if not (isinstance(tree, str) and re.fullmatch(r'[0-9a-f]{40}', tree or '')):
        raise Refused('tree_mismatch', 'tree label missing')
    kind = runner(['git', 'cat-file', '-t', revision], cwd=git_dir)
    if kind.returncode != 0 or kind.stdout.strip() != 'commit':
        raise Refused('revision_not_commit', revision)
    if runner(['git', 'merge-base', '--is-ancestor', revision, 'origin/main'], cwd=git_dir).returncode != 0:
        raise Refused('revision_not_on_main', revision)
    actual = runner(['git', 'rev-parse', f'{revision}^{{tree}}'], cwd=git_dir)
    if actual.returncode != 0 or actual.stdout.strip() != tree:
        raise Refused('tree_mismatch', revision)
    return {'digest': ref, 'revision': revision, 'tree': tree, 'attestation_run': _attestation_run(attested.stdout)}


def compare(result: dict, minimum: int = MIN_CONTRACT) -> list[str]:
    """Every mismatch between a probe result and the trusted table; empty means admitted."""
    problems = []
    contract = result.get('contract')
    if not isinstance(contract, int) or isinstance(contract, bool) or contract < minimum:
        problems.append(f'contract:{contract!r}<{minimum}')
    cases = result.get('cases') or {}
    for name, expected in EXPECTED_CASES.items():
        if name not in cases:
            problems.append(f'case_missing:{name}')
        elif cases[name] != expected or type(cases[name]) is not type(expected):
            problems.append(f'case:{name}:{cases[name]!r}!={expected!r}')
    static = result.get('static') or {}
    for name, expected in EXPECTED_STATIC.items():
        if static.get(name) is not expected:
            problems.append(f'static:{name}:{static.get(name)!r}')
    return problems


def probe_image(ref: str, probe: Path, *, runner: Runner = run) -> dict:
    split_ref(ref)
    completed = runner(
        [
            'docker',
            'run',
            '--rm',
            '--network',
            'none',
            '--read-only',
            '--tmpfs',
            '/tmp',
            '-v',
            f'{probe.resolve()}:/probe.py:ro',
            '--entrypoint',
            'python',
            ref,
            '/probe.py',
            '--app-root',
            '/app',
        ],
        timeout=PROBE_TIMEOUT_SECONDS,
    )
    return _probe_output(completed, ref)


def probe_source(root: Path, probe: Path, *, runner: Runner = run) -> dict:
    completed = runner([sys.executable, str(probe.resolve()), '--app-root', str(root.resolve())], cwd=str(root))
    return _probe_output(completed, str(root))


def _probe_output(completed: subprocess.CompletedProcess, subject: str) -> dict:
    if completed.returncode != 0:
        raise Refused('probe_failed', f'{subject} exit {completed.returncode}')
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    try:
        return json.loads(lines[-1])
    except (ValueError, IndexError) as error:
        raise Refused('probe_failed', f'{subject} printed no result') from error


def contract(result: dict, ref: str, minimum: int = MIN_CONTRACT) -> dict:
    problems = compare(result, minimum)
    if problems:
        raise Refused('contract_mismatch', f'{ref}: ' + ', '.join(problems))
    return {'digest': ref, 'contract': result['contract']}


def rendered_images(text: str) -> list[str]:
    """Distinct images of a rendered release, in order. Every one must be digest-pinned."""
    refs = []
    for match in IMAGE_LINE.finditer(text):
        ref = match['ref']
        split_ref(ref)
        if ref not in refs:
            refs.append(ref)
    if not refs:
        raise Refused('no_images', 'rendered release names no image')
    return refs


def render_release(release: str, chart: str, values: str, namespace: str, digest: str, *, runner: Runner = run) -> str:
    """``helm template`` with the Helm deploy step's exact arguments; a local render, never a cluster call."""
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', digest or ''):
        raise Refused('not_digest_pinned', f'render digest {digest!r}')
    completed = runner(
        ['helm', 'template', release, chart, '-n', namespace, '-f', values, '--set-string', f'image.digest={digest}']
    )
    if completed.returncode != 0:
        raise Refused('render_failed', release)
    return completed.stdout


def admit(refs: Sequence[str], probe: Path, minimum: int, *, runner: Runner = run, git_dir: str | None = None):
    receipts = []
    for ref in dict.fromkeys(refs):
        identity = resolve(ref, runner=runner, git_dir=git_dir)
        checked = contract(probe_image(ref, probe, runner=runner), ref, minimum)
        receipts.append({**identity, 'contract': checked['contract']})
    return receipts


def release_workloads(manifest: str) -> list[tuple[str, str]]:
    """``(kind, name)`` of every Deployment and CronJob in a Helm release manifest."""
    found = []
    for document in re.split(r'^---\s*$', manifest, flags=re.MULTILINE):
        kind = re.search(r'^kind:\s*(\S+)\s*$', document, re.MULTILINE)
        name = re.search(r'^metadata:\s*\n(?:[ \t]+.*\n)*?[ \t]+name:\s*["\']?([^"\'\s]+)', document, re.MULTILINE)
        if kind and name and kind[1] in WORKLOAD_KINDS:
            found.append((WORKLOAD_KINDS[kind[1]], name[1]))
    return found


def live_images(context: str, namespace: str, *, runner: Runner = run) -> list[tuple[str, str]]:
    """``(workload, image)`` for every container the release's workloads serve now.

    The workload list comes from the release, the images from the live objects, so a
    ``kubectl set image`` bypass of the deploy workflow is what this reads.
    """
    manifest = runner(['helm', '--kube-context', context, '-n', namespace, 'get', 'manifest', RELEASE])
    if manifest.returncode != 0:
        raise Refused('live_unreadable', f'helm release {RELEASE}')
    workloads = release_workloads(manifest.stdout)
    if not workloads:
        raise Refused('live_unreadable', 'release has no Deployment or CronJob')
    found = []
    for kind, name in workloads:
        path = (
            '{.spec.jobTemplate.spec.template.spec.containers[*].image}'
            if kind == 'cronjob'
            else '{.spec.template.spec.containers[*].image}'
        )
        completed = runner(
            ['kubectl', '--context', context, '-n', namespace, 'get', kind, name, '-o', f'jsonpath={path}']
        )
        if completed.returncode != 0:
            raise Refused('live_unreadable', f'{kind}/{name}')
        found.extend((f'{kind}/{name}', image) for image in completed.stdout.split())
    return found


def _floor_args(args) -> int | None:
    required = os.environ.get('PRODUCER_PROOF_FLOOR_REQUIRED', '0').strip() == '1'
    return load_floor(Path(args.floor), required)


def main(argv: Sequence[str] | None = None, *, runner: Runner = run) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    floor = sub.add_parser('floor')
    floor.add_argument('--floor', required=True)
    resolve_cmd = sub.add_parser('resolve')
    resolve_cmd.add_argument('ref')
    resolve_cmd.add_argument('--git-dir')
    contract_cmd = sub.add_parser('contract')
    contract_cmd.add_argument('ref', nargs='?')
    contract_cmd.add_argument('--source')
    contract_cmd.add_argument('--probe', required=True)
    admit_cmd = sub.add_parser('admit')
    admit_cmd.add_argument('--floor', required=True)
    admit_cmd.add_argument('--probe', required=True)
    admit_cmd.add_argument('--rendered')
    admit_cmd.add_argument('--image', action='append', default=[])
    for flag in ('release', 'chart', 'values', 'namespace', 'digest'):
        admit_cmd.add_argument(f'--render-{flag}')
    admit_cmd.add_argument('--git-dir')
    live_cmd = sub.add_parser('live')
    live_cmd.add_argument('--context', required=True)
    live_cmd.add_argument('--namespace', default='prod-omi-backend')
    live_cmd.add_argument('--probe', required=True)
    live_cmd.add_argument('--git-dir')
    args = parser.parse_args(argv)
    try:
        if args.command == 'floor':
            minimum = _floor_args(args)
            print(json.dumps({'floor': 'absent' if minimum is None else 'enforced', 'min_contract': minimum}))
        elif args.command == 'resolve':
            print(json.dumps(resolve(args.ref, runner=runner, git_dir=args.git_dir), sort_keys=True))
        elif args.command == 'contract':
            if bool(args.ref) == bool(args.source):
                parser.error('contract takes exactly one of REF or --source')
            probe = Path(args.probe)
            if args.source:
                result = probe_source(Path(args.source), probe, runner=runner)
            else:
                result = probe_image(args.ref, probe, runner=runner)
            print(json.dumps(contract(result, args.ref or args.source), sort_keys=True))
        elif args.command == 'admit':
            minimum = _floor_args(args)
            refs = list(args.image)
            if args.rendered:
                refs.extend(rendered_images(Path(args.rendered).read_text()))
            render = (args.render_release, args.render_chart, args.render_values, args.render_namespace)
            if any(render) or args.render_digest:
                if not all(render) or not args.render_digest:
                    parser.error('--render-* needs release, chart, values, namespace and digest')
                refs.extend(rendered_images(render_release(*render, args.render_digest, runner=runner)))
            if not refs:
                raise Refused('no_images', 'admit needs --rendered or --image')
            if minimum is None:
                print(json.dumps({'floor': 'absent', 'admission': 'unchanged', 'images': len(set(refs))}))
                return 0
            for receipt in admit(refs, Path(args.probe), minimum, runner=runner, git_dir=args.git_dir):
                print(json.dumps({'admitted': receipt}, sort_keys=True))
        elif args.command == 'live':
            probe = Path(args.probe)
            for workload, image in live_images(args.context, args.namespace, runner=runner):
                identity = resolve(image, runner=runner, git_dir=args.git_dir)
                checked = contract(probe_image(image, probe, runner=runner), image)
                print(f"SERVING: {workload} {image} {identity['revision']} contract={checked['contract']}")
    except Refused as refusal:
        print(f'::error::producer-proof admission refused ({refusal.reason}): {refusal}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
