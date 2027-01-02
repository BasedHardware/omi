"""Firestore retry state belongs to one invocation, even on concurrent calls."""

import pkgutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from importlib import import_module
from threading import Barrier

import pytest
from google.cloud import firestore, firestore_v1
from google.cloud.firestore_v1.transaction import _Transactional

import database
from database import sync_ledger
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

_EXTRA_TRANSACTIONAL_MODULES = (
    'utils.memory.canonical_required_processing',
    'utils.email.lifecycle',
)
# Read-only admin-API helper; importing firestore_admin_v1 collides in shared pytest chunks after google.cloud stubs.
_SKIP_DATABASE_MODULES = frozenset({'chunk_diagnostics'})


def test_sdk_decorator_has_mutable_retry_state():
    wrapper = firestore.transactional(lambda transaction: None)
    assert isinstance(wrapper, _Transactional)
    assert hasattr(wrapper, 'retry_id')


def test_no_shared_sdk_wrappers():
    module_names = ['database'] + sorted(
        f'database.{info.name}'
        for info in pkgutil.iter_modules(database.__path__)
        if not info.ispkg and info.name not in _SKIP_DATABASE_MODULES
    )
    module_names.extend(_EXTRA_TRANSACTIONAL_MODULES)

    violations = []
    for mod_name in module_names:
        module = import_module(mod_name)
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
