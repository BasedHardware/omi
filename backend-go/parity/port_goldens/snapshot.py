"""Corpus files and the Firestore emulator's REST API.

Everything the recorder reads or writes on disk goes through `canonical`, so a case recorded
twice has identical bytes. Documents use the Firestore REST `Value` encoding on both sides of
the harness: the Go runner (backend-go/tools/parity) seeds and reads the same shapes.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

RECORDER_VERSION = 'port-goldens/1'
CASE_SCHEMA = 'parity-case/v1'
MANIFEST_SCHEMA = 'parity-manifest/v1'
SERVER_TIME = '<server-timestamp>'
NOT_CASES = {'MANIFEST.json', 'openapi.json'}

REPO_ROOT = Path(__file__).resolve().parents[3]
PARITY_DIR = REPO_ROOT / 'backend-go' / 'parity'


def canonical(value: Any) -> str:
    """Sorted keys, LF, UTF-8, one trailing newline. Keep full catalog snapshots compact."""
    if isinstance(value, dict) and value.get('schema') in (CASE_SCHEMA, MANIFEST_SCHEMA) and value.get('unit') in {
        'marketplace', 'app-installs', 'app-keys', 'app-notification', 'app-oauth', 'app-pending',
        'app-reauthorize', 'app-removal', 'app-reviews', 'app-summary', 'app-tasks', 'app-thumbnails', 'app-token',
        'integration-callback', 'integration-state', 'integration-url',
    }:
        return compact(value).decode('utf-8') + '\n'
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + '\n'


def compact(value: Any) -> bytes:
    """The form effect bodies are hashed in, so a client's whitespace and key order do not matter."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_registry() -> dict:
    # The recorder's own registry: archcheck reads parity/units.json as the design-note map.
    return json.loads((Path(__file__).parent / 'units.json').read_text(encoding='utf-8'))


def unit_entry(unit: str) -> dict:
    units = load_registry()['units']
    if unit not in units:
        raise SystemExit(f'port_goldens: unit {unit!r} is not in backend-go/parity/port_goldens/units.json')
    return units[unit]


def corpus_dir(unit: str) -> Path:
    return PARITY_DIR / 'corpus' / unit


def case_files(directory: Path) -> list[Path]:
    return sorted(p for p in directory.glob('*.json') if p.name not in NOT_CASES)


def load_case(path: Path, unit: str) -> dict:
    case = json.loads(path.read_text(encoding='utf-8'))
    problems = []
    if case.get('schema') != CASE_SCHEMA:
        problems.append(f'schema must be {CASE_SCHEMA!r}')
    if case.get('unit') != unit:
        problems.append(f'unit must be {unit!r}')
    if case.get('id') != path.stem or not str(case.get('id', '')).startswith(unit + '-'):
        problems.append(f'id must equal the file name and start with {unit + "-"!r}')
    if not isinstance(case.get('given'), dict) or not isinstance(case.get('when'), dict):
        problems.append('given and when must be objects')
    if not isinstance(case.get('rules'), list) or not case.get('rules'):
        problems.append('rules must name at least one rule id')
    if problems:
        raise SystemExit(f'port_goldens: {path.name}: ' + '; '.join(problems))
    return case


def source_digest(rel: str) -> str:
    """sha256 of a file, or of a directory's files by sorted path; the Go runner computes the same."""
    path = REPO_ROOT / rel
    if not path.exists():
        return 'missing'
    if path.is_file():
        return sha256_hex(path.read_bytes())
    lines = []
    for child in sorted(p for p in path.rglob('*') if p.is_file()):
        if '__pycache__' in child.parts or child.suffix == '.pyc' or child.name == '.DS_Store':
            continue
        name = child.relative_to(REPO_ROOT).as_posix()
        lines.append(f'{name}\x00{sha256_hex(child.read_bytes())}\n')
    return sha256_hex(''.join(sorted(lines)).encode('utf-8'))


def python_commit(sources: list[str]) -> str:
    """The last commit that changed the unit's Python sources: stable across unrelated commits."""
    out = subprocess.run(
        ['git', '-C', str(REPO_ROOT), 'log', '-1', '--format=%H', '--', *sources],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if len(out) != 40:
        raise SystemExit('port_goldens: cannot find the commit of the unit python_sources (is this a full clone?)')
    return out


def write_manifest(directory: Path, unit: str, commit: str) -> None:
    entry = unit_entry(unit)
    cases = []
    for path in case_files(directory):
        case = json.loads(path.read_text(encoding='utf-8'))
        if case.get('then') is None:
            continue
        cases.append({'id': case['id'], 'sha256': sha256_hex(path.read_bytes())})
    manifest = {
        'schema': MANIFEST_SCHEMA,
        'unit': unit,
        'python': {'commit': commit, 'recorder': RECORDER_VERSION},
        'python_sources': {rel: source_digest(rel) for rel in sorted(entry['python_sources'])},
        'cases': cases,
    }
    (directory / 'MANIFEST.json').write_text(canonical(manifest), encoding='utf-8')


class Emulator:
    """One private project on a loopback Firestore emulator, over REST with the owner bypass."""

    def __init__(self, host: str, project: str):
        name, _, port = host.rpartition(':')
        if name not in {'127.0.0.1', 'localhost', '[::1]'} or not port.isdigit():
            raise SystemExit(f'port_goldens: FIRESTORE_EMULATOR_HOST={host!r} is not a loopback emulator')
        self.base = f'http://{host}'
        self.project = project
        self.documents = f'projects/{project}/databases/(default)/documents'

    def _call(self, method: str, url: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode('utf-8')
        request = urllib.request.Request(
            url, data=data, method=method, headers={'Authorization': 'Bearer owner', 'Content-Type': 'application/json'}
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise RuntimeError(f'emulator {method} {url}: {error.code} {error.read()[:300]!r}') from error
        return json.loads(raw) if raw.strip() else None

    def clear(self) -> None:
        self._call('DELETE', f'{self.base}/emulator/v1/projects/{self.project}/databases/(default)/documents')

    def seed(self, documents: dict[str, dict]) -> None:
        writes = [
            {'update': {'name': f'{self.documents}/{path}', 'fields': self._absolute(doc.get('fields', {}))}}
            for path, doc in sorted(documents.items())
        ]
        for start in range(0, len(writes), 400):
            self._call('POST', f'{self.base}/v1/{self.documents}:commit', {'writes': writes[start : start + 400]})

    def dump(self) -> dict[str, dict]:
        rows = self._call(
            'POST',
            f'{self.base}/v1/{self.documents}:runQuery',
            {'structuredQuery': {'from': [{'allDescendants': True}]}},
        )
        out: dict[str, dict] = {}
        for row in rows or []:
            document = row.get('document')
            if document:
                path = document['name'].split('/documents/', 1)[1]
                out[path] = {'fields': self._relative(document.get('fields', {}))}
        return out

    def _absolute(self, value: Any) -> Any:
        return _map_references(value, lambda ref: ref if ref.startswith('projects/') else f'{self.documents}/{ref}')

    def _relative(self, value: Any) -> Any:
        return _map_references(value, lambda ref: ref.split('/documents/', 1)[1] if '/documents/' in ref else ref)


def _map_references(value: Any, change) -> Any:
    """A referenceValue names its project; cases store the document path only."""
    if isinstance(value, dict):
        return {
            key: change(child) if key == 'referenceValue' and isinstance(child, str) else _map_references(child, change)
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [_map_references(child, change) for child in value]
    return value


def changed_documents(before: dict[str, dict], after: dict[str, dict]) -> dict[str, Any]:
    """Only documents that differ; a deleted document is null."""
    out: dict[str, Any] = {}
    for path, document in after.items():
        if before.get(path) != document:
            out[path] = document
    for path in before:
        if path not in after:
            out[path] = None
    return out


def loopback_emulator_host() -> str:
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        raise SystemExit(
            'port_goldens: FIRESTORE_EMULATOR_HOST is not set. Run through the wrapper: '
            'cd backend-go && make parity-record UNIT=<id>'
        )
    Emulator(host, 'demo-parity-check')
    return host
