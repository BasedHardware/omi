#!/usr/bin/env python3
"""Producer-proof contract probe: run inside an exact batch-pipeline-worker image (custody rev 5).

The deploy workflow mounts this file from its trusted ``github.workflow_sha`` checkout and runs
``python /probe.py`` in the candidate image with ``--network none``. The probe imports the image's
own ``record_producer_proof`` and ``record_seal_sweeper`` and judges a fixed table of tokens:

- R1-R5 must be released (``producer_tokens_dead`` is True), so an always-held image fails;
- H1-H10 must be held (False), or for H6 the reader must refuse, so an always-dead image fails.

The dual-label proofs come from the image's reader, ``read_producer_pod_proof``, with only its
transport replaced (``urlopen``, the service-account directory and the TLS context). The probe
records the request URL and checks its selector. Two static checks run over the image's source:
every repair call site uses the dual reader, and only ``record_producer_proof.py`` reads a proof's
pods. The probe prints one JSON object; ``admit_producer_proof.py`` compares it with the expected
table held in the trusted checkout. It makes no network call and writes only under a temp dir.
"""

from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
from datetime import datetime, timezone
import importlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

NAMESPACE = 'prod-omi-backend'
DUAL_SELECTOR = 'app.kubernetes.io/name in (pusher,pushd)'
PUSHER_SELECTOR = 'app.kubernetes.io/name=pusher'
PROOF_MODULE = 'utils.batch_pipeline.record_producer_proof'
SWEEPER_MODULE = 'utils.batch_pipeline.record_seal_sweeper'
PROOF_PATH = 'utils/batch_pipeline/record_producer_proof.py'
SWEEPER_PATH = 'utils/batch_pipeline/record_seal_sweeper.py'
# Every repair path that builds an in-cluster proof. Each must use the dual reader.
REPAIR_MODULES = (
    'utils/batch_pipeline/record_seal_cluster_repair.py',
    SWEEPER_PATH,
    'utils/batch_pipeline/record_seal_worker.py',
)
# Modules allowed to call or name a ``*_pod_proof`` function at all. Operator file loaders stay
# pusher-only by construction (``load_pusher_pod_proof`` covers pusher).
PROOF_CALLERS = frozenset(
    {
        PROOF_PATH,
        SWEEPER_PATH,
        'utils/batch_pipeline/record_seal_cluster_repair.py',
        'scripts/repair_record_audio_seals.py',
        'scripts/backfill_record_seal_nojob.py',
    }
)
REPAIR_READERS = frozenset({'read_producer_pod_proof'})
SWEEPER_ONLY = frozenset({'parse_queried_pod_proof'})
SKIP_DIRS = frozenset({'tests', 'testing', '__pycache__', '.venv', 'node_modules'})
PODS_READ = re.compile(r"""\bproof\s*(?:\[\s*['"]pods['"]\s*\]|\.get\(\s*['"]pods['"])""")
CASES = ('R1', 'R2', 'R3', 'R4', 'R5', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'H7', 'H8', 'H9', 'H10')
RAISES = 'raises'


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _pod(name, engine, start):
    return {
        'metadata': {'name': name, 'namespace': NAMESPACE, 'labels': {'app.kubernetes.io/name': engine}},
        'status': {'containerStatuses': [{'state': {'running': {'startedAt': _iso(start)}}}]},
    }


def _pod_list(items, *, partial=False):
    metadata = {'resourceVersion': '42'}
    if partial:
        metadata['continue'] = 'next-page'
    return {'kind': 'PodList', 'apiVersion': 'v1', 'metadata': metadata, 'items': items}


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, limit=-1):
        return self.payload if limit < 0 else self.payload[:limit]


@contextmanager
def _patched(target, **values):
    missing = object()
    saved = {name: getattr(target, name, missing) for name in values}
    for name, value in values.items():
        setattr(target, name, value)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is missing:
                delattr(target, name)
            else:
                setattr(target, name, value)


@contextmanager
def _env(**values):
    saved = {name: os.environ.get(name) for name in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class Harness:
    """Builds proofs through the image's own reader, with only the transport replaced."""

    def __init__(self, proof, sweeper, workdir):
        self.proof, self.sweeper, self.workdir = proof, sweeper, Path(workdir)
        self.urls = []
        account = self.workdir / 'serviceaccount'
        account.mkdir(exist_ok=True)
        (account / 'token').write_text('probe-token')
        (account / 'namespace').write_text(NAMESPACE)
        (account / 'ca.crt').write_text('')
        self.account = account

    def read(self, items, *, coverage, partial=False):
        payload = json.dumps(_pod_list(items, partial=partial)).encode()

        def urlopen(request, **_):
            self.urls.append(getattr(request, 'full_url', str(request)))
            return _Response(payload)

        reader = getattr(self.sweeper, 'read_producer_pod_proof')
        tls = SimpleNamespace(create_default_context=lambda **_: None)
        with _env(RECORD_PRODUCER_PROOF_COVERAGE=coverage), _patched(
            self.sweeper, urlopen=urlopen, SERVICE_ACCOUNT_PATH=self.account, ssl=tls
        ):
            return reader()

    def file_proof(self, items):
        path = self.workdir / 'pods.json'
        path.write_text(json.dumps(_pod_list(items)))
        return self.proof.load_pusher_pod_proof(path, _iso(time.time()))

    def dead(self, tokens, proof):
        return self.proof.producer_tokens_dead(tokens, proof)


def _token(pod, started, engine='pushd', **extra):
    value = {'pod': pod, 'process_started_at': started, **extra}
    if engine is not None:
        value['producer_engine'] = engine
    return value


def run_cases(h):
    """Each case returns True/False from the image's predicate, or ``raises``."""
    s = time.time() - 600
    dual, pusher_only = 'pusher,pushd', 'pusher'
    pusher_live = _pod('pusher-live', 'pusher', s)

    def r1():
        return h.dead({'t': _token('pushd-gone', s)}, h.read([pusher_live], coverage=dual))

    def r2():
        return h.dead({'t': _token('pushd-a', s)}, h.read([_pod('pushd-a', 'pushd', s + 60)], coverage=dual))

    def r3():
        return h.dead({'t': _token('pusher-gone', s, engine=None)}, h.read([pusher_live], coverage=dual))

    def r4():
        tokens = {'d': _token('pushd-a', s), 'p': _token('pusher-a', s, engine=None)}
        return h.dead(tokens, h.read([], coverage=dual))

    def r5():
        return h.dead({'t': _token('pushd-a', s, abandoned_at=s + 10)}, None)

    def h1():
        return h.dead({'t': _token('pushd-a', s)}, h.read([_pod('pushd-a', 'pushd', s)], coverage=dual))

    def h2():
        return h.dead({'t': _token('other-gone', s, engine='other')}, h.read([pusher_live], coverage=dual))

    def h3():
        return h.dead({'t': _token('pushd-gone', s)}, h.read([pusher_live], coverage=pusher_only))

    def h4():
        return h.dead({'t': _token('pushd-gone', s)}, h.file_proof([pusher_live]))

    def h5():
        stale = h.read([pusher_live], coverage=dual)
        stale['captured_at'] = stale['captured_at'] - 301
        return h.dead({'t': _token('pushd-gone', s)}, stale)

    def h6():
        h.read([pusher_live], coverage=dual, partial=True)
        return 'no refusal'

    def h7():
        foreign = h.read([pusher_live], coverage=dual)
        foreign['namespace'] = 'dev-omi-backend'
        return h.dead({'t': _token('pushd-gone', s)}, foreign)

    def h8():
        forged = {
            'namespace': NAMESPACE,
            'captured_at': time.time(),
            'resource_version': '42',
            'pods': {},
            'coverage': frozenset({'pusher', 'pushd'}),
        }
        return h.dead({'t': _token('pushd-gone', s)}, forged)

    def h9():
        tokens = {'d': _token('pushd-gone', s), 'p': _token('pusher-live', s, engine=None)}
        return h.dead(tokens, h.read([pusher_live], coverage=dual))

    def h10():
        return h.dead({'t': _token('pushd-gone', time.time() + 5)}, h.read([pusher_live], coverage=dual))

    table = dict(zip(CASES, (r1, r2, r3, r4, r5, h1, h2, h3, h4, h5, h6, h7, h8, h9, h10)))
    results = {}
    for name, case in table.items():
        try:
            value = case()
            results[name] = value if isinstance(value, bool) else f'unexpected:{value!r}'
        except ValueError:
            results[name] = RAISES
        except Exception as error:  # noqa: BLE001 - a missing or broken contract is a mismatch, not a crash
            results[name] = f'error:{type(error).__name__}'
    return results


def _selector(url):
    parts = urlsplit(url)
    selector = parse_qs(parts.query).get('labelSelector', [''])[0]
    return parts.path, selector


def check_selectors(h):
    """The reader must query one dual LIST under ``pusher,pushd`` and today's query under ``pusher``."""
    out = {}
    for coverage, expected, key in (
        ('pusher,pushd', DUAL_SELECTOR, 'dual_selector'),
        ('pusher', PUSHER_SELECTOR, 'pusher_selector'),
    ):
        h.urls.clear()
        try:
            h.read([], coverage=coverage)
            paths = [_selector(url) for url in h.urls]
            out[key] = paths == [(f'/api/v1/namespaces/{NAMESPACE}/pods', expected)]
        except Exception:  # noqa: BLE001
            out[key] = False
    return out


def _names(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            yield node.id
        elif isinstance(node, ast.Attribute):
            yield node.attr
        elif isinstance(node, ast.alias):
            yield node.name.rsplit('.', 1)[-1]


def _sources(root):
    for path in sorted(Path(root).rglob('*.py')):
        rel = path.relative_to(root)
        if SKIP_DIRS.intersection(rel.parts):
            continue
        yield rel.as_posix(), path.read_text(encoding='utf-8', errors='replace')


def check_static(root):
    """Call-site and pods-reader scans over the image's source tree."""
    out = {'repair_uses_dual_reader': True, 'proof_callers_enumerated': True, 'only_predicate_reads_pods': True}
    findings = []
    # Both the planner and transaction must use the ownership-aware refusal.
    repair = root / 'utils/batch_pipeline/record_seal_repair.py'
    if repair.exists():
        tree = ast.parse(repair.read_text(encoding='utf-8'))
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        if 'record_seal_engine' not in ast.unparse(functions['seal_refusal']) or any(
            'seal_refusal' not in _names(functions[name]) for name in ('plan_seals', 'apply_seals')
        ):
            findings.append('missing_go_engine_fence')
            out['repair_uses_dual_reader'] = False
    seen = set()
    for rel, text in _sources(root):
        if rel != PROOF_PATH and PODS_READ.search(text):
            out['only_predicate_reads_pods'] = False
            findings.append(f'pods_reader:{rel}')
        if '_pod_proof' not in text:
            continue  # No name ending in _pod_proof can appear, so the file needs no parse.
        try:
            tree = ast.parse(text)
        except SyntaxError:
            findings.append(f'unparsable:{rel}')
            out['proof_callers_enumerated'] = False
            continue
        names = {name for name in _names(tree) if name.endswith('_pod_proof')}
        if not names:
            continue
        seen.add(rel)
        if rel not in PROOF_CALLERS:
            out['proof_callers_enumerated'] = False
            findings.append(f'unlisted_caller:{rel}')
        if rel in REPAIR_MODULES:
            allowed = REPAIR_READERS | (SWEEPER_ONLY if rel == SWEEPER_PATH else frozenset())
            stray = sorted(names - allowed)
            if stray:
                out['repair_uses_dual_reader'] = False
                findings.extend(f'repair_reader:{rel}:{name}' for name in stray)
    if not seen:
        out['proof_callers_enumerated'] = False
        findings.append('no_proof_callers_found')
    return out, findings


def run_probe(app_root, *, proof=None, sweeper=None):
    """The probe's full output. ``proof``/``sweeper`` are injectable only for the probe's own tests."""
    os.environ['RECORD_TOKEN_LEASE_MODE'] = 'off'
    # utils.encryption refuses to import without a key. The probe encrypts nothing; the image
    # runs offline with this throwaway value, never a real secret.
    os.environ.setdefault('ENCRYPTION_SECRET', 'producer-proof-probe-offline-key-0000')
    os.environ.pop('RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT', None)
    root = str(app_root)
    if root not in sys.path:
        sys.path.insert(0, root)
    errors = {}
    try:
        proof = proof or importlib.import_module(PROOF_MODULE)
        sweeper = sweeper or importlib.import_module(SWEEPER_MODULE)
    except Exception as error:  # noqa: BLE001
        errors['import'] = type(error).__name__
    contract = getattr(proof, 'PRODUCER_PROOF_CONTRACT', None) if proof else None
    with tempfile.TemporaryDirectory(prefix='producer-proof-probe-') as workdir:
        if proof is None or sweeper is None:
            cases = {name: 'error:import' for name in CASES}
            selectors = {'dual_selector': False, 'pusher_selector': False}
        else:
            harness = Harness(proof, sweeper, workdir)
            cases = run_cases(harness)
            selectors = check_selectors(harness)
    static, findings = check_static(app_root)
    return {
        'contract': contract if isinstance(contract, int) and not isinstance(contract, bool) else None,
        'cases': cases,
        'static': {**selectors, **static},
        'findings': findings,
        'errors': errors,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--app-root', default=os.getcwd(), help='image source root (the image WORKDIR, /app)')
    args = parser.parse_args(argv)
    json.dump(run_probe(Path(args.app_root)), sys.stdout, sort_keys=True)
    sys.stdout.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
