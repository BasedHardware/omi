# LIFECYCLE: permanent
"""Select whole emulator commands from the same inventory the runner deals."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from backend_import_graph import _scan_file, cached_import_graph

BACKEND = Path(__file__).resolve().parents[1]
PUSHD_PROOF = 'scripts/pushd_recordings_emulator_test.py'
PUSHD_INPUTS = ('backend-go/cmd/pushd/testdata/', 'backend-go/parity/port_goldens/')
PROTECTED = re.compile(
    r'privac|custod|deletion|delete_account|delete_user|erasur|erase|purge|wipe|owner_data|destructive gate|'
    r'record nojob|record replay|lifecycle properties|memory visibility|sealed capture|record dead-letter',
    re.I,
)


def inventory():
    output = subprocess.check_output(
        ['bash', str(BACKEND / 'scripts/run-emulator-proofs.sh'), '--inventory'], text=True
    )
    for line in output.splitlines():
        label, command = line.split('\t')
        files = set()
        for arg in command.split():
            path = arg.split('::')[0]
            if path.endswith('.py'):
                files.add(path)
            elif path.startswith(('scripts.', 'testing.')):
                files.add(path.replace('.', '/') + '.py')
        if PUSHD_PROOF in files:
            files.add('routers/pusher.py')  # Backend unit shards omit the Go tree.
            # The subprocess lives outside the backend graph. Seed it with the
            # backend modules imported by the recorder and its helpers.
            for source in (BACKEND.parent / PUSHD_INPUTS[0]).glob('*.py'):
                _, _, eager, lazy = _scan_file((str(source), source.name, source.stem, False))
                if eager is None:
                    raise ValueError(f'Cannot parse {source}')
                for module in eager | lazy:
                    target = module.replace('.', '/') + '.py'
                    if (BACKEND / target).is_file():
                        files.add(target)
        yield label, files, command


def protected(label, files, command):
    # Some commands run just one node or an explicit disjunction of -k
    # terms. A different privacy test in the same file is not executed.
    if PROTECTED.search(label) or PROTECTED.search(command):
        return True
    terms = command.partition(' -k ')[2]
    for path in files:
        if f'{path}::test_' in command:
            continue
        for name in re.findall(r'(?m)^\s*(?:async )?def (test_\w+)', (BACKEND / path).read_text()):
            if not PROTECTED.search(name):
                continue
            if re.fullmatch(r'\w+(?: or \w+)*', terms) and not any(
                term.lower() in name.lower() for term in terms.split(' or ')
            ):
                continue
            return True
    return False


def select(changed, proofs):
    """Empty output means full suite, including nightly and unknown inputs."""
    if not changed:
        return ''
    candidates = set().union(*(files for _, files, _ in proofs))
    affected = set()
    python_paths = []
    for path in changed:
        if path.startswith(PUSHD_INPUTS):
            affected.add(PUSHD_PROOF)
        if not path.startswith('backend/'):
            if path in {
                'firebase.json',
                'firestore.rules',
                '.github/workflows/backend-emulator-proofs.yml',
            } or path.startswith('.github/actions/ci-tier/'):
                return ''
            continue
        relative = path[len('backend/') :]
        if (
            not path.endswith('.py')
            or path.endswith('/conftest.py')
            or relative in {'scripts/backend_import_graph.py', 'scripts/select_emulator_proofs.py'}
        ):
            return ''
        python_paths.append(relative)
    # A later path can force the full suite. Resolve those cases before
    # parsing the backend, regardless of the order of the group's diff.
    if python_paths:
        graph = cached_import_graph(BACKEND)
    for relative in python_paths:
        if relative not in graph.path_modules or relative in graph.unparseable:
            return ''
        affected.update(graph.dependent_tests(relative, candidates))
    selected = []
    for index, (label, files, command) in enumerate(proofs):
        if not files or not files.isdisjoint(affected) or protected(label, files, command):
            selected.append(str(index))
    return ','.join(selected)


if __name__ == '__main__':
    data = Path(sys.argv[1]).read_bytes()
    paths = data[:-1].decode().split('\0') if data.endswith(b'\0') else []
    print('selection=' + select(paths, list(inventory())))
