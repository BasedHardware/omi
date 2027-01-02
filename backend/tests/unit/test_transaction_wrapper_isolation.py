"""Firestore retry state belongs to one invocation, even on concurrent calls."""

import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path
from threading import Barrier

import pytest
from google.cloud import firestore, firestore_v1
from google.cloud.firestore_v1.transaction import _Transactional

from database import sync_ledger
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

DATABASE = Path(__file__).resolve().parents[2] / 'database'


def test_sdk_decorator_has_mutable_retry_state():
    wrapper = firestore.transactional(lambda transaction: None)
    assert isinstance(wrapper, _Transactional)
    assert hasattr(wrapper, 'retry_id')


def test_no_module_scope_sdk_decorators():
    violations = []
    for source in sorted(DATABASE.glob('*.py')):
        tree = ast.parse(source.read_text())
        sdk_names = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and (node.module or '').startswith('google.cloud.firestore')
            for alias in node.names
            if alias.name == 'transactional'
        }
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for decorator in node.decorator_list:
                    if (isinstance(decorator, ast.Attribute) and decorator.attr == 'transactional') or (
                        isinstance(decorator, ast.Name) and decorator.id in sdk_names
                    ):
                        violations.append(f'{source.name}:{decorator.lineno}')
    assert not violations


def test_no_shared_sdk_wrappers():
    violations = []
    for source in sorted(DATABASE.glob('*.py')):
        module = import_module('database' if source.stem == '__init__' else f'database.{source.stem}')
        for name, value in vars(module).items():
            if isinstance(value, _Transactional):
                violations.append(f'{module.__name__}.{name}')
    assert not violations


@pytest.mark.parametrize('sdk', [firestore, firestore_v1])
def test_concurrent_claims_isolate_transaction_ids(monkeypatch, sdk):
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    client = StrictFirestore()
    ref = sync_ledger.sync_content_reference(client, 'user', 'content')
    ref.create({'status': 'processing', 'job_id': 'owner', 'updated_at': datetime.now(timezone.utc)})
    monkeypatch.setattr(sync_ledger, 'get_sync_job', lambda job_id: {'job_id': job_id})
    barrier = Barrier(2, timeout=5)
    wrappers = []

    class StatefulTransaction:
        def __init__(self, func):
            self.func = func
            wrappers.append(self)

        def __call__(self, transaction, *args, **kwargs):
            self.current_id = self.retry_id = id(transaction)
            barrier.wait()
            result = self.func(transaction, *args, **kwargs)
            assert self.current_id == self.retry_id == id(transaction)
            return result

    monkeypatch.setattr(sdk, 'transactional', StatefulTransaction)

    def claim(job):
        return sync_ledger.claim_sync_content('user', 'content', job, 'sync', firestore_client=client)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(claim, ('a', 'b'))) == [{'outcome': 'busy', 'job_id': 'owner'}] * 2
    assert len(wrappers) == 2 and wrappers[0] is not wrappers[1]
    assert wrappers[0].retry_id != wrappers[1].retry_id
