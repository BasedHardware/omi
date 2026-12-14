import ast
import os
from pathlib import Path
import re
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import firebase_admin
import pytest

from database import _client, operator_firestore


@pytest.mark.parametrize(
    'project, emulator, database, expected',
    [
        ('based-hardware', '', None, 'omi-uc1'),
        ('based-hardware', '', ' ', 'omi-uc1'),
        ('based-hardware', '', ' omi-uc1 ', 'omi-uc1'),
        ('based-hardware-dev', '', None, '(default)'),
        ('based-hardware-dev', '', '(default)', '(default)'),
        ('based-hardware-dev', '', 'staging', 'staging'),
        ('based-hardware', '127.0.0.1:8081', None, '(default)'),
        ('based-hardware', '127.0.0.1:8081', '(default)', '(default)'),
        ('demo-local', '127.0.0.1:8081', 'custom', 'custom'),
    ],
)
def test_operator_database_resolution(monkeypatch, project, emulator, database, expected):
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', emulator)
    monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    if database is not None:
        monkeypatch.setenv('FIRESTORE_DATABASE_ID', database)
    assert operator_firestore.operator_firestore_database(project) == expected


@pytest.mark.parametrize('bad_database', [' (default) ', 'omi-uc-1', 'omi_uc1'])
def test_operator_rejects_unlisted_production_database(monkeypatch, bad_database):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setenv('FIRESTORE_DATABASE_ID', bad_database)
    with pytest.raises(ValueError, match='FIRESTORE_DATABASE_ID'):
        operator_firestore.operator_firestore_database('based-hardware')


def test_operator_resolves_missing_project_from_env_or_adc(monkeypatch):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'based-hardware')
    assert operator_firestore.resolve_operator_project(None) == 'based-hardware'
    assert operator_firestore.operator_firestore_database(None) == 'omi-uc1'

    monkeypatch.delenv('GOOGLE_CLOUD_PROJECT', raising=False)
    monkeypatch.delenv('GCLOUD_PROJECT', raising=False)
    monkeypatch.setattr('google.auth.default', lambda: (None, 'based-hardware'))
    assert operator_firestore.resolve_operator_project(None) == 'based-hardware'
    assert operator_firestore.operator_firestore_database(None) == 'omi-uc1'


def test_migration_preserves_the_firebase_app_identity(monkeypatch):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    constructor = Mock()
    monkeypatch.setattr(operator_firestore.firestore, 'Client', constructor)
    app = SimpleNamespace(project_id='based-hardware', credential=Mock())

    assert operator_firestore.migration_firestore_client(app) is constructor.return_value
    constructor.assert_called_once_with(
        project='based-hardware',
        credentials=app.credential.get_credential.return_value,
        database='omi-uc1',
    )


@pytest.mark.parametrize('runtime_database', ['omi-uc1', '(default)'])
def test_protection_migration_binds_runtime_helpers_before_scanning(monkeypatch, runtime_database):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    # Track environment changes made by the legacy CLI and restore them after the test.
    monkeypatch.setenv('FIRESTORE_DATABASE_ID', '')
    monkeypatch.setattr(firebase_admin, 'initialize_app', Mock())
    monkeypatch.setattr(firebase_admin, 'get_app', Mock())
    scan_client = Mock(project='based-hardware', _database='omi-uc1')
    scan_client.collection.return_value.stream.return_value = []
    monkeypatch.setattr(operator_firestore, 'migration_firestore_client', lambda app: scan_client)
    runtime = SimpleNamespace(project='based-hardware', _database=runtime_database)
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: runtime)
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: runtime)
    path = Path(__file__).resolve().parents[2] / 'migrations' / '001_enhanced_protection_default.py'
    monkeypatch.setattr(sys, 'argv', [str(path)])
    with monkeypatch.context() as paths:
        paths.setattr(sys, 'path', list(sys.path))
        main = runpy.run_path(str(path))['main']
    if runtime_database != 'omi-uc1':
        with pytest.raises(SystemExit, match='2'):
            main()
        scan_client.collection.assert_not_called()
    else:
        main()
        scan_client.collection.assert_called_once_with('users')
    assert os.environ['FIRESTORE_DATABASE_ID'] == 'omi-uc1'


def test_operator_clients_select_their_database():
    backend = Path(__file__).resolve().parents[2]
    emulator_only = {
        'scripts/batch_pipeline_projection_repair.py',
        'scripts/migrate_pinecone_partitions.py',
        'scripts/qualify_pinecone_partitions.py',
    }
    sdk_modules = {'google.cloud.firestore', 'google.cloud.firestore_v1', 'firebase_admin.firestore'}
    selectors = {'Client': 'database', 'AsyncClient': 'database', 'client': 'database_id'}
    constructor = re.compile(r'\b(?:Client|AsyncClient|client)\s*(?:\(|as\s+)')
    missing = []
    for directory in ('scripts', 'migrations'):
        for path in sorted((backend / directory).rglob('*.py')):
            relative = path.relative_to(backend).as_posix()
            if relative in emulator_only or path.name.endswith('_emulator_test.py'):
                continue
            source = path.read_text()
            if 'firestore' not in source or not constructor.search(source):
                continue
            nodes = list(ast.walk(ast.parse(source, filename=relative)))
            targets = {f'{module}.{name}': keyword for module in sdk_modules for name, keyword in selectors.items()}
            for node in nodes:
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        module = f'{node.module}.{alias.name}'
                        if module in sdk_modules:
                            targets.update(
                                {f'{alias.asname or alias.name}.{name}': keyword for name, keyword in selectors.items()}
                            )
                        elif node.module in sdk_modules and alias.name in selectors:
                            targets[alias.asname or alias.name] = selectors[alias.name]
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name in sdk_modules and alias.asname:
                            targets.update({f'{alias.asname}.{name}': keyword for name, keyword in selectors.items()})
            # Also track simple aliases such as `fs = cast(Any, firestore)` or `factory = firestore.Client`.
            for node in nodes:
                value = None
                names: list[str] = []
                if isinstance(node, ast.Assign):
                    value = node.value
                    names = [t.id for t in node.targets if isinstance(t, ast.Name)]
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    value = node.value
                    names = [node.target.id]
                if value is None or not names:
                    continue
                if (
                    isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Name)
                    and value.func.id == 'cast'
                    and len(value.args) == 2
                ):
                    value = value.args[1]
                rhs = ast.unparse(value)
                for local_name in names:
                    if rhs in targets:
                        targets[local_name] = targets[rhs]
                    elif any(f'{rhs}.{sel}' in targets for sel in selectors):
                        for sel, keyword in selectors.items():
                            if f'{rhs}.{sel}' in targets:
                                targets[f'{local_name}.{sel}'] = keyword
            for node in nodes:
                if not isinstance(node, ast.Call):
                    continue
                function = node.func
                if isinstance(function, ast.Name):
                    selector = targets.get(function.id)
                elif isinstance(function, ast.Attribute) and function.attr in selectors:
                    selector = targets.get(ast.unparse(function))
                else:
                    continue
                if selector and not any(kw.arg in (selector, None) for kw in node.keywords):
                    missing.append(f'{relative}:{node.lineno} needs {selector}=')
    assert not missing, '\n'.join(missing)
