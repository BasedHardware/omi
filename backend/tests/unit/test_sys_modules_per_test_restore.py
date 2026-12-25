"""Function-scope sys.modules writes must not leak into subsequent tests in the same process."""

import sys
from types import ModuleType
from unittest.mock import MagicMock

_SENTINEL = object()
_PRIOR_CLIENT: object = _SENTINEL


def test_first_stubs_database_client_without_cleanup():
    global _PRIOR_CLIENT
    _PRIOR_CLIENT = sys.modules.get("database._client", _SENTINEL)

    fake_client = ModuleType("database._client")
    fake_client._per_test_restore_marker = True  # type: ignore[attr-defined]
    sys.modules["database._client"] = fake_client

    fake_ephemeral = MagicMock()
    sys.modules["_omi_ephemeral_per_test_stub"] = fake_ephemeral

    assert sys.modules["database._client"] is fake_client
    assert sys.modules["_omi_ephemeral_per_test_stub"] is fake_ephemeral


def test_second_does_not_see_leaked_stubs_or_stale_parent_attr():
    assert "_omi_ephemeral_per_test_stub" not in sys.modules

    import database

    assert not getattr(getattr(database, "_client", None), "_per_test_restore_marker", False)
    current = sys.modules.get("database._client", _SENTINEL)
    assert not getattr(current, "_per_test_restore_marker", False)
    if _PRIOR_CLIENT is _SENTINEL:
        assert current is _SENTINEL
    else:
        assert current is _PRIOR_CLIENT
        database_pkg = sys.modules.get("database")
        if database_pkg is not None and hasattr(database_pkg, "_client"):
            assert getattr(database_pkg, "_client") is _PRIOR_CLIENT


def test_stub_modules_unregisters_prometheus_collectors_from_evicted_modules():
    """Evicting a newly-imported module inside stub_modules must not leave duplicate collectors."""
    from prometheus_client import Counter
    from testing.import_isolation import stub_modules

    metric_name = "_omi_stub_modules_evict_test_total"
    mod_name = "_omi_stub_modules_prom_evict_probe"

    def _load_once():
        with stub_modules({}):
            mod = ModuleType(mod_name)
            # Mirror modules that keep only a .labels() child on module globals.
            mod.LABELED = Counter(metric_name, "test counter", ["env"]).labels("unit")  # type: ignore[attr-defined]
            sys.modules[mod_name] = mod

    _load_once()
    assert mod_name not in sys.modules
    # A second load in the same process must not raise ValueError: Duplicated timeseries.
    _load_once()
    assert mod_name not in sys.modules


def test_first_mutates_root_logging_disable_and_level():
    import logging

    logging.disable(logging.CRITICAL)
    logging.getLogger().setLevel(logging.DEBUG)
    assert logging.getLogger().manager.disable == logging.CRITICAL


def test_second_sees_restored_root_logging_state():
    import logging

    assert logging.getLogger().manager.disable < logging.CRITICAL
    assert logging.getLogger().level != logging.DEBUG


def test_restore_snapshot_preserves_callable_shadowing_submodule():
    """Packages like email_validator expose a function on the same name as a submodule."""
    from testing.import_isolation import restore_sys_modules_snapshot

    pkg_name = "_omi_shadow_pkg"
    sub_name = f"{pkg_name}.validate"
    pkg = ModuleType(pkg_name)
    sub = ModuleType(sub_name)
    fn = lambda value: f"ok:{value}"  # noqa: E731
    pkg.validate = fn  # type: ignore[attr-defined]
    sys.modules[pkg_name] = pkg
    sys.modules[sub_name] = sub
    try:
        with restore_sys_modules_snapshot():
            assert pkg.validate("a") == "ok:a"
        assert pkg.validate is fn
        assert pkg.validate("b") == "ok:b"
    finally:
        sys.modules.pop(sub_name, None)
        sys.modules.pop(pkg_name, None)


def test_restore_snapshot_handles_broken_namespace_path_keyerror():
    """Namespace packages whose parent was popped raise KeyError on list(__path__)."""
    from testing.import_isolation import restore_sys_modules_snapshot

    class _BrokenNamespacePath:
        def __iter__(self):
            raise KeyError("google.cloud")

    ns_name = "_omi_broken_ns_pkg"
    ns_mod = ModuleType(ns_name)
    ns_mod.__path__ = _BrokenNamespacePath()  # type: ignore[attr-defined]
    try:
        with restore_sys_modules_snapshot():
            sys.modules[ns_name] = ns_mod
        assert ns_name not in sys.modules
    finally:
        sys.modules.pop(ns_name, None)


def test_restore_snapshot_sees_parent_rebound_while_sys_modules_is_unchanged():
    """The places to read are reused between snapshots; the bindings found there never are."""
    from testing.import_isolation import restore_sys_modules_snapshot

    pkg_name = "_omi_rebound_pkg"
    sub_name = f"{pkg_name}.child"
    pkg = ModuleType(pkg_name)
    sub = ModuleType(sub_name)
    pkg.child = sub  # type: ignore[attr-defined]
    sys.modules[pkg_name] = pkg
    sys.modules[sub_name] = sub
    try:
        with restore_sys_modules_snapshot():
            pass
        rebound = object()
        pkg.child = rebound  # type: ignore[attr-defined]
        with restore_sys_modules_snapshot():
            pkg.child = object()  # type: ignore[attr-defined]
        assert pkg.child is rebound

        with restore_sys_modules_snapshot():
            del pkg.child
        assert pkg.child is rebound

        # An attribute that was absent at entry was never this fixture's to remove.
        del pkg.child
        added = object()
        with restore_sys_modules_snapshot():
            pkg.child = added  # type: ignore[attr-defined]
        assert pkg.child is added
    finally:
        sys.modules.pop(sub_name, None)
        sys.modules.pop(pkg_name, None)


def test_restore_snapshot_covers_parents_whose_attributes_are_not_in_their_dict():
    """Module subclasses and module ``__getattr__`` answer ``getattr`` without a ``__dict__`` entry."""
    from testing.import_isolation import restore_sys_modules_snapshot

    original = object()

    class _ComputedPackage(ModuleType):
        def __getattr__(self, name):
            if name == "child":
                return original
            raise AttributeError(name)

    lazy = ModuleType("_omi_lazy_pkg")
    lazy.__getattr__ = lambda name: original  # type: ignore[attr-defined]
    parents = [_ComputedPackage("_omi_computed_pkg"), lazy]
    names = [name for parent in parents for name in (parent.__name__, f"{parent.__name__}.child")]
    try:
        for parent in parents:
            sys.modules[parent.__name__] = parent
            sys.modules[f"{parent.__name__}.child"] = ModuleType(f"{parent.__name__}.child")
        with restore_sys_modules_snapshot():
            for parent in parents:
                parent.child = object()  # type: ignore[attr-defined]
        assert [parent.child for parent in parents] == [original, original]
    finally:
        for name in names:
            sys.modules.pop(name, None)


def test_restore_snapshot_restores_replaced_and_deleted_modules_in_one_test():
    from testing.import_isolation import restore_sys_modules_snapshot

    names = ["_omi_restore_replaced", "_omi_restore_deleted"]
    originals = [ModuleType(name) for name in names]
    try:
        for name, module in zip(names, originals):
            sys.modules[name] = module
        with restore_sys_modules_snapshot():
            sys.modules[names[0]] = ModuleType(names[0])
            del sys.modules[names[1]]
            sys.modules["_omi_restore_added"] = ModuleType("_omi_restore_added")
        assert [sys.modules[name] for name in names] == originals
        assert "_omi_restore_added" not in sys.modules
    finally:
        for name in (*names, "_omi_restore_added"):
            sys.modules.pop(name, None)


def test_deletion_predicates_are_read_again_from_unchanged_modules():
    """The cached list of namespaces must not hide a predicate bound after it was built."""
    from tests import conftest as backend_conftest

    name = "_omi_deletion_predicate_probe"
    module = ModuleType(name)
    sys.modules[name] = module
    try:
        backend_conftest._account_deletion_predicates()
        predicate = object()
        module.account_deletion_blocks_user_work = predicate  # type: ignore[attr-defined]
        assert predicate in backend_conftest._account_deletion_predicates()

        late = ModuleType(f"{name}_late")
        late.account_deletion_blocks_user_work = late  # type: ignore[attr-defined]
        sys.modules[late.__name__] = late
        assert late in backend_conftest._account_deletion_predicates()
        del module.account_deletion_blocks_user_work
        assert predicate not in backend_conftest._account_deletion_predicates()
    finally:
        sys.modules.pop(name, None)
        sys.modules.pop(f"{name}_late", None)
