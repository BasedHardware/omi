"""The shortcuts that make the suite cheap must not hide a change from the per-test guards."""

import gc
import sys
import threading
import types
import weakref

import pytest

from testing import import_isolation
from tests import conftest as suite_conftest
from tests.unit import conftest as unit_conftest


@pytest.fixture(params=['version tags', 'full comparison'])
def isolation(request, monkeypatch):
    if request.param == 'full comparison':
        monkeypatch.setattr(import_isolation, '_VERSION_TAGS_WORK', False)
    import_isolation._copied_from = None  # start from a new copy, in this mode
    return import_isolation


def test_a_changed_module_table_is_copied_again(isolation, monkeypatch):
    first, second = types.ModuleType('suite_probe'), types.ModuleType('suite_probe')
    monkeypatch.setitem(sys.modules, 'suite_probe', first)
    before = isolation.sys_modules_copy()
    assert isolation.sys_modules_copy() is before
    sys.modules['suite_probe'] = second
    after = isolation.sys_modules_copy()
    assert (before['suite_probe'], after['suite_probe']) == (first, second)
    del sys.modules['suite_probe']
    assert 'suite_probe' not in isolation.sys_modules_copy()


def test_a_rebound_submodule_is_put_back(isolation, monkeypatch):
    package, child = types.ModuleType('suite_probe'), types.ModuleType('suite_probe.child')
    package.child = child
    monkeypatch.setitem(sys.modules, 'suite_probe', package)
    monkeypatch.setitem(sys.modules, 'suite_probe.child', child)
    for _ in range(2):  # the second pass starts from the reused bindings
        with isolation.restore_sys_modules_snapshot():
            package.child = object()
            sys.modules['suite_probe.child'] = types.ModuleType('suite_probe.child')
        assert package.child is child
        assert sys.modules['suite_probe.child'] is child


def test_a_predicate_rebound_on_a_known_module_is_found(monkeypatch):
    module = types.ModuleType('suite_probe')
    monkeypatch.setitem(sys.modules, 'suite_probe', module)
    marker = object()
    assert marker not in suite_conftest._account_deletion_predicates()
    module.account_deletion_blocks_user_work = marker
    assert marker in suite_conftest._account_deletion_predicates()


def test_objects_made_by_a_test_are_still_collected():
    class Node:
        pass

    assert gc.isenabled() and gc.get_freeze_count() > 0
    node = Node()
    node.itself = node
    alive = weakref.ref(node)
    del node
    gc.collect()
    assert alive() is None


def test_shared_state_counts_as_reset_only_while_nothing_changed():
    shared = types.SimpleNamespace(_lock=threading.Lock(), scores={}, trips=0)
    assert not unit_conftest._still_reset(shared)
    unit_conftest._remember_reset(shared)
    try:
        assert unit_conftest._still_reset(shared)
        shared.scores['provider'] = 1
        assert not unit_conftest._still_reset(shared)
        shared.scores.clear()
        shared.trips = 1
        assert not unit_conftest._still_reset(shared)
    finally:
        del unit_conftest._reset_states[id(shared)]
