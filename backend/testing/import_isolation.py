"""Sanctioned import-isolation primitives for backend tests.

WHY this exists: the backend unit suite must run in a single pytest process, and the
old pattern (mutating ``sys.modules`` at module scope) leaks fakes across tests. This
module provides the *only* sanctioned mechanisms for the rare residual cases where
faking a dependency is genuinely required after Tier-1 (import purity) has done its
job. See ``backend/docs/test_isolation.md`` and
``.coordination/test-isolation/DECISIONS.md`` D2.

TWO mechanisms, in priority order:

1. **Preferred: ``monkeypatch.setattr`` on a lazy-held singleton** (Tier 1 + Tier 2).
   If production code defers client construction into a lazy getter, tests inject a
   fake by patching the module attribute — NOT by replacing ``sys.modules``. This is
   pytest-native, auto-restored at fixture teardown, and correct by construction. No
   helper here is required for this path.

2. **Reserve only: ``stub_modules`` context manager** — for the rare case a fake must
   be active *before* the target module imports. It snapshots the affected
   ``sys.modules`` entries and parent-package attributes, installs fakes, and restores
   on exit. It is NOT for module-scope use in test files (the static checker bans
   that); it is for use inside fixtures/functions.

``AutoMockModule`` is a factory for import-complete stub modules (missing attributes
resolve to ``MagicMock``). It is the sanctioned replacement for ad-hoc
``types.ModuleType`` stubs.

NOTE: the legacy ``tests/unit/memory_import_isolation.py`` is deprecated (DECISIONS
D3). Do not extend it; migrate its consumers to the mechanisms here.
"""

from __future__ import annotations

import ctypes
import sys
import sysconfig
from contextlib import contextmanager
from importlib.machinery import ExtensionFileLoader
from itertools import compress, repeat
from operator import attrgetter, is_, is_not
from pathlib import Path
from types import ModuleType
from typing import Any, Iterable, Iterator, Mapping
from unittest.mock import MagicMock

# Stdlib modules that ``stub_modules`` keeps once loaded; see the eviction step.
_ZONEINFO_FAMILY = ("_zoneinfo", "zoneinfo", "zoneinfo._common", "zoneinfo._tzpath")
_STDLIB_DIRS = tuple({Path(sysconfig.get_path(key)).resolve() for key in ("stdlib", "platstdlib")})
_STUB_TYPE_NAMES = frozenset({"AutoMockModule", "MagicMock", "Mock", "AsyncMock", "NonCallableMagicMock"})
# Production synthetic module caches that intentionally have no backing file on disk.
_PRODUCTION_SYNTHETIC_MODULES = frozenset({"utils._async_tasks_metric_cache"})


class AutoMockModule(ModuleType):
    """Import-complete stub module: unknown attributes resolve to ``MagicMock``.

    Unlike a bare ``types.ModuleType`` (which raises ``AttributeError`` on unknown
    attrs), an ``AutoMockModule`` lets a transitively-imported chain succeed without
    the real dependency. Use via ``stub_modules`` or instantiate directly inside a
    fixture scope.
    """

    def __getattr__(self, name: str):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        mock = MagicMock()
        setattr(self, name, mock)
        return mock


def _has_existing_file_origin(module: ModuleType | None) -> bool:
    spec = getattr(module, "__spec__", None)
    origin = getattr(spec, "origin", None) if spec else None
    return isinstance(origin, str) and Path(origin).is_file()


def _is_real_stdlib_module(module: ModuleType | None) -> bool:
    """True for a module the interpreter loaded from its own stdlib; fakes carry no such spec."""
    spec = getattr(module, "__spec__", None)
    origin = getattr(spec, "origin", None) if spec else None
    if origin == "built-in":
        return True
    if not (isinstance(origin, str) and Path(origin).is_file()):
        return False
    resolved = Path(origin).resolve()
    return any(resolved.is_relative_to(stdlib_dir) for stdlib_dir in _STDLIB_DIRS)


def _is_existing_extension_module(module: ModuleType | None) -> bool:
    spec = getattr(module, "__spec__", None)
    loader = getattr(spec, "loader", None) if spec else None
    return isinstance(loader, ExtensionFileLoader) and _has_existing_file_origin(module)


def _is_real_package(module: ModuleType) -> bool:
    pkg_path = getattr(module, "__path__", None)
    if pkg_path is None:
        return False
    try:
        entries = list(pkg_path)
    except (TypeError, KeyError, AttributeError):
        return False
    return bool(entries) and any(isinstance(entry, str) and Path(entry).is_dir() for entry in entries)


def _is_fake_module_entry(name: str, module: object) -> bool:
    """True when a newly-added ``sys.modules`` entry looks like a test stub rather than a real import."""
    if name in _PRODUCTION_SYNTHETIC_MODULES:
        return False
    if not isinstance(module, ModuleType):
        return True
    if type(module).__name__ in _STUB_TYPE_NAMES:
        return True
    if _has_existing_file_origin(module) or _is_real_stdlib_module(module) or _is_real_package(module):
        return False
    # Modules loaded through an import spec/loader (e.g. built-ins, frozen modules,
    # meta_path synthetic importers such as six.moves) are real imports, not test stubs.
    if getattr(module, "__spec__", None) is not None or getattr(module, "__loader__", None) is not None:
        return False
    return True


_MISSING = object()


def same_module_entries(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """True when two ``sys.modules`` copies hold the same names, in order, bound to the same objects."""
    return len(left) == len(right) and list(left) == list(right) and all(map(is_, left.values(), right.values()))


# ``PyDictObject.ma_version_tag`` (PEP 509): CPython gives a dict a new, never reused tag on
# every write, so an equal tag proves an unchanged dict without reading its entries. The field
# follows ob_refcnt, ob_type and ma_used on a normal 64-bit build. It is private and leaves in
# 3.12, so it is used only where the self-check below sees it work.
_VERSION_TAG_OFFSET = 24


def _version_tag(mapping: dict[str, Any]) -> ctypes.c_uint64:
    """A live view of the dict's tag. The caller must keep ``mapping`` alive while using it."""
    return ctypes.c_uint64.from_address(id(mapping) + _VERSION_TAG_OFFSET)


def _version_tags_work() -> bool:
    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 11):
        return False
    if sys.maxsize <= 2**32 or object.__basicsize__ != 16:
        return False
    probe: dict[str, Any] = {"a": 1}
    tag = _version_tag(probe)
    seen = [tag.value]
    probe.get("a")
    if tag.value != seen[0]:
        return False
    for write in (lambda: probe.update(a=2), lambda: probe.update(b=3), lambda: probe.pop("b")):
        write()
        seen.append(tag.value)
    return len(set(seen)) == len(seen)


_VERSION_TAGS_WORK = _version_tags_work()
_read_tag = attrgetter("value")


class _VersionTags:
    """Version tags of several dicts, compared as one value; never equal where tags are unavailable."""

    def __init__(self, mappings: Iterable[dict[str, Any]]) -> None:
        self._mappings = list(mappings)  # keeps every address valid
        self._tags = [_version_tag(mapping) for mapping in self._mappings] if _VERSION_TAGS_WORK else []

    def read(self) -> object:
        return list(map(_read_tag, self._tags)) if self._tags else object()


_copied_modules: dict[str, Any] = {}
_copied_from: Any = None
_copied_tags = _VersionTags([])
_copied_version: object = None


def sys_modules_copy() -> dict[str, Any]:
    """A shared read-only copy of ``sys.modules``: the same object until an entry changes.

    "Changes" is :func:`same_module_entries`: names, order and object identity.
    """
    global _copied_modules, _copied_from, _copied_tags, _copied_version
    live = sys.modules
    if live is not _copied_from:
        _copied_from, _copied_tags, _copied_version = live, _VersionTags([live]), None
    version = _copied_tags.read()  # before the copy, so a concurrent import is seen next time
    if version != _copied_version:
        current = dict(live)
        if not same_module_entries(_copied_modules, current):
            _copied_modules = current
        _copied_version = version
    return _copied_modules


class _ParentAttrs:
    """Where each ``pkg.child`` module of one ``sys.modules`` snapshot is bound on its package.

    The bindings are read again whenever a package's ``__dict__`` was written, so a rebinding
    is never missed; only the list of places to look is reused while ``sys.modules`` is
    unchanged. A plain module's attribute lives in its ``__dict__``, so ``map`` reads those
    without a Python-level loop.
    """

    def __init__(self, modules: dict[str, Any]) -> None:
        self.modules = modules
        self.plain: list[tuple[ModuleType, str]] = []
        self.other: list[tuple[ModuleType, str]] = []
        for name in modules:
            parent_name, dot, child_name = name.rpartition(".")
            parent = modules.get(parent_name) if dot else None
            if isinstance(parent, ModuleType):
                (self.plain if type(parent) is ModuleType else self.other).append((parent, child_name))
        self._dicts = [vars(parent) for parent, _ in self.plain]
        self._names = [child_name for _, child_name in self.plain]
        self._tags = _VersionTags({id(namespace): namespace for namespace in self._dicts}.values())
        self._version: object = None
        self._plain_values: list[Any] = []
        self._absent = list(self.plain)  # places whose name is not in the package's ``__dict__``

    def read_plain(self) -> list[Any]:
        """Current ``__dict__`` bindings: the same list object while no package was written."""
        version = self._tags.read()
        if version != self._version:
            values = list(map(dict.get, self._dicts, self._names, repeat(_MISSING)))
            if len(values) != len(self._plain_values) or any(map(is_not, values, self._plain_values)):
                self._plain_values = values
                self._absent = list(compress(self.plain, map(is_, values, repeat(_MISSING))))
            self._version = version
        return self._plain_values

    def read_other(self) -> list[tuple[ModuleType, str, Any]]:
        """Bindings only ``getattr`` can see: module subclasses and module ``__getattr__``.

        Which plain packages need it is known from the last :meth:`read_plain`.
        """
        places = [*self.other, *self._absent]
        found = ((parent, child_name, getattr(parent, child_name, _MISSING)) for parent, child_name in places)
        return [entry for entry in found if entry[2] is not _MISSING]


_parent_attrs = _ParentAttrs({})


@contextmanager
def restore_sys_modules_snapshot() -> Iterator[None]:
    """Snapshot ``sys.modules`` before a test and undo unrestored mutations on teardown.

    Unlike :func:`stub_modules`, cleanly-imported real modules added during the test
    stay cached (avoiding duplicate Prometheus registrations and protobuf/C-extension
    re-execution). Any pre-existing entry that was replaced or deleted is restored,
    any newly-added fake/stub module is evicted, and parent-package attributes are
    restored to the exact object bound at entry (preserving packages such as
    ``email_validator`` where ``pkg.child`` intentionally shadows a submodule with a
    callable).
    """
    global _parent_attrs
    saved_modules = sys_modules_copy()
    saved_meta_path = list(sys.meta_path)
    if _parent_attrs.modules is not saved_modules:
        _parent_attrs = _ParentAttrs(saved_modules)
    parent_attrs = _parent_attrs
    saved_plain = parent_attrs.read_plain()
    saved_other = parent_attrs.read_other()
    try:
        yield
    finally:
        if sys.meta_path != saved_meta_path:
            sys.meta_path[:] = saved_meta_path

        current_modules = sys_modules_copy()
        if current_modules is not saved_modules:
            for extra in current_modules.keys() - saved_modules.keys():
                current = sys.modules.get(extra)
                if _is_fake_module_entry(extra, current):
                    if "." in extra:
                        parent_name, child_name = extra.rsplit(".", 1)
                        parent = sys.modules.get(parent_name)
                        if isinstance(parent, ModuleType) and getattr(parent, child_name, None) is current:
                            try:
                                delattr(parent, child_name)
                            except AttributeError:
                                pass
                    sys.modules.pop(extra, None)

            for name, original in saved_modules.items():
                if sys.modules.get(name) is not original:
                    sys.modules[name] = original

        # Restore parent-package attributes to their exact pre-test bindings after
        # every module object is back in sys.modules (handles child-before-parent
        # swaps, tests whose own teardown restored sys.modules but left a fake on
        # the parent, and packages where parent.child intentionally shadows the
        # submodule with a callable).
        saved_changed: list[tuple[ModuleType, str, Any]] = []
        current_plain = parent_attrs.read_plain()
        if current_plain is not saved_plain:
            changed = map(is_not, current_plain, saved_plain)
            saved_changed = [
                (parent, child_name, original)
                for (parent, child_name), original in compress(zip(parent_attrs.plain, saved_plain), changed)
                if original is not _MISSING
            ]
        for parent, child_name, original in saved_changed + saved_other:
            if getattr(parent, child_name, _MISSING) is not original:
                setattr(parent, child_name, original)


def install_auto_mock_modules(names: Iterable[str]) -> None:
    """Stub each top-level dependency with an ``AutoMockModule`` before an import.

    Module-import-time companion to :func:`stub_modules` for the residual case where
    the module under test imports optional dependencies eagerly and the stub must be
    present before that import runs. Prefer ``stub_modules`` (fixture scope) when the
    import does not need the fakes up front; the static checker bans direct
    module-scope ``sys.modules`` writes in test files, so route through here instead.
    """
    for name in names:
        if name not in sys.modules or not isinstance(sys.modules[name], AutoMockModule):
            sys.modules[name] = AutoMockModule(name)


def _set_parent_attr(name: str, module: ModuleType | None) -> None:
    if "." not in name:
        return
    parent_name, child_name = name.rsplit(".", 1)
    parent = sys.modules.get(parent_name)
    if isinstance(parent, ModuleType):
        if module is None:
            if getattr(parent, child_name, None) is not None:
                delattr(parent, child_name)
        else:
            setattr(parent, child_name, module)


def _snapshot_prometheus_collectors() -> tuple[Any, set[int]] | None:
    """Return ``(registry, set_of_collector_ids)`` when ``prometheus_client`` is loaded."""
    prom = sys.modules.get("prometheus_client")
    registry = getattr(prom, "REGISTRY", None) if prom is not None else None
    if registry is None:
        return None
    collector_map = getattr(registry, "_collector_to_names", None)
    if isinstance(collector_map, dict):
        return (registry, {id(c) for c in collector_map})
    name_map = getattr(registry, "_names_to_collectors", None)
    if isinstance(name_map, dict):
        return (registry, {id(c) for c in name_map.values()})
    return None


def _unregister_added_prometheus_collectors(
    before: tuple[Any, set[int]] | None,
    registry_after: Any,
) -> None:
    """Unregister Prometheus collectors added during a ``stub_modules`` block.

    ``stub_modules`` evicts every newly-imported module on teardown. Without
    unregistering collectors added during the block (including anonymous parent
    metrics whose ``.labels(...)`` child is what the module stores), the next
    test in the same chunk fails with ``ValueError: Duplicated timeseries in
    CollectorRegistry`` when it re-imports the module.
    """
    registry = before[0] if before is not None else registry_after
    if registry is None:
        return
    prior_ids = before[1] if before is not None else set()
    collector_map = getattr(registry, "_collector_to_names", None)
    if isinstance(collector_map, dict):
        to_remove = [collector for collector in list(collector_map) if id(collector) not in prior_ids]
        for collector in to_remove:
            try:
                registry.unregister(collector)
            except KeyError:
                pass
        return
    name_map = getattr(registry, "_names_to_collectors", None)
    if isinstance(name_map, dict):
        for metric_name, collector in list(name_map.items()):
            if id(collector) not in prior_ids:
                name_map.pop(metric_name, None)


@contextmanager
def stub_modules(mapping: dict[str, ModuleType | None]) -> Iterator[None]:
    """Temporarily install fake modules into ``sys.modules`` and restore on exit.

    Snapshots the prior state of each name (present/absent) and the parent package's
    attribute, installs the provided modules, and restores everything on exit —
    including deleting entries that were absent before and repairing parent attrs.

    It ALSO snapshots the FULL ``sys.modules`` mapping (key -> object) at entry and
    restores it on teardown: newly-added keys are evicted except for exact names in
    the explicit import-safety allowlist, and existing keys whose object was swapped
    (e.g. by ``load_module_fresh`` re-exec'ing a module against the fakes) are
    restored to the original object. Explicit fakes are restored and backend-owned
    modules are always evicted, so a stub-fed backend copy never leaks to later
    test files.

    Use ONLY inside a function/fixture scope (never at module scope in a test file —
    the static checker bans that). For most test seams prefer ``monkeypatch.setattr``
    on a lazy-held singleton instead (see module docstring).

    Example::

        with stub_modules({"database.vector_db": AutoMockModule("database.vector_db")}):
            from routers.memories import router  # picks up the fake
    """
    # Explicit per-name state for the requested fakes (presence + parent attr).
    saved: dict[str, ModuleType | None] = {name: sys.modules.get(name) for name in mapping}
    saved_parent_attrs: dict[str, ModuleType | None] = {name: _get_parent_attr(name) for name in mapping}
    # Full-process snapshot so we can also restore *objects* that were swapped in
    # place (load_module_fresh) — not just absent keys.
    saved_modules: dict[str, ModuleType] = dict(sys.modules)
    saved_keys: set[str] = set(saved_modules)
    saved_prometheus = _snapshot_prometheus_collectors()
    # Parent-attr values for every submodule present at entry, so that attrs added
    # during the block (for keys absent at entry) can be distinguished and cleared.
    saved_submodule_attrs: dict[str, ModuleType | None] = {
        name: _get_parent_attr(name) for name in saved_keys if "." in name
    }
    try:
        for name, module in mapping.items():
            if module is None:
                sys.modules.pop(name, None)
                # Also drop the parent-package attribute so ``pkg.child`` does not
                # resolve to the original module via attribute access.
                _set_parent_attr(name, None)
            else:
                sys.modules[name] = module
                _set_parent_attr(name, module)
        yield
    finally:
        # 1. Restore each explicitly-faked name + its parent attr.
        for name in mapping:
            original = saved.get(name)
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
            prior_parent = saved_parent_attrs.get(name)
            if prior_parent is None:
                _set_parent_attr(name, None)
            else:
                _set_parent_attr(name, prior_parent)
        # 2. Evict any module keys that appeared during the block (e.g. a module
        #    exec'd via load_module_fresh against the fakes) and clear the parent
        #    attribute each one set, so a stub-fed version never leaks to later files.
        # Preserve only these exact families. Jiter's source package must remain
        # paired with its extension because its initializer binds the child module;
        # the listed Google modules register descriptors in protobuf's global pool.
        # Add future native families explicitly rather than discovering .so files.
        _extension_family_companions = {
            "google": (
                "google._upb._message",
                "proto",
                "google.ai.generativelanguage_v1beta.types.cache_service",
                "google.ai.generativelanguage_v1beta.types.cached_content",
                "google.ai.generativelanguage_v1beta.types.citation",
                "google.ai.generativelanguage_v1beta.types.content",
                "google.ai.generativelanguage_v1beta.types.discuss_service",
                "google.ai.generativelanguage_v1beta.types.file",
                "google.ai.generativelanguage_v1beta.types.file_service",
                "google.ai.generativelanguage_v1beta.types.generative_service",
                "google.ai.generativelanguage_v1beta.types.model",
                "google.ai.generativelanguage_v1beta.types.model_service",
                "google.ai.generativelanguage_v1beta.types.permission",
                "google.ai.generativelanguage_v1beta.types.permission_service",
                "google.ai.generativelanguage_v1beta.types.prediction_service",
                "google.ai.generativelanguage_v1beta.types.retriever",
                "google.ai.generativelanguage_v1beta.types.retriever_service",
                "google.ai.generativelanguage_v1beta.types.safety",
                "google.ai.generativelanguage_v1beta.types.text_service",
                "google.ai.generativelanguage_v1beta.types.tuned_model",
            ),
            "jiter": ("jiter", "jiter.jiter"),
        }
        extra_names = list(sys.modules.keys() - saved_keys)
        preserve_for_import_safety: set[str] = set()
        extra_name_set = set(extra_names)
        google_extension_loaded = _is_existing_extension_module(sys.modules.get("google._upb._message"))
        jiter_extension_loaded = _is_existing_extension_module(sys.modules.get("jiter.jiter"))
        if google_extension_loaded:
            for companion_name in _extension_family_companions["google"]:
                if companion_name in extra_name_set and _has_existing_file_origin(sys.modules.get(companion_name)):
                    preserve_for_import_safety.add(companion_name)
        if jiter_extension_loaded:
            for companion_name in _extension_family_companions["jiter"]:
                if companion_name not in extra_name_set:
                    continue
                companion = sys.modules.get(companion_name)
                if companion_name == "jiter.jiter":
                    if _is_existing_extension_module(companion):
                        preserve_for_import_safety.add(companion_name)
                elif _has_existing_file_origin(companion):
                    preserve_for_import_safety.add(companion_name)
        # CPython 3.11's _zoneinfo frees its module globals when its module object is
        # collected, but the static ZoneInfo type lives on in every module that imported
        # it. An evicted copy collected after a later re-import nulls the globals under
        # the live type, and ZoneInfo(...) raises "null argument to internal routine".
        preserve_for_import_safety.update(
            name
            for name in _ZONEINFO_FAMILY
            if name in extra_name_set and _is_real_stdlib_module(sys.modules.get(name))
        )
        prom_after = sys.modules.get("prometheus_client")
        registry_after = getattr(prom_after, "REGISTRY", None) if prom_after is not None else None
        for extra in extra_names:
            if extra in preserve_for_import_safety:
                continue
            _clear_parent_attr_if_added(extra, saved_submodule_attrs)
            sys.modules.pop(extra, None)
        if extra_names:
            _unregister_added_prometheus_collectors(saved_prometheus, registry_after)
        # 3. Restore existing keys whose object was swapped in place (load_module_fresh
        #    overwrites sys.modules[name] for a key that already existed at entry).
        for name, original in saved_modules.items():
            current = sys.modules.get(name)
            if current is not None and current is not original:
                sys.modules[name] = original
        # 4. Rebind submodules on the now-restored parent package objects.
        #
        # A mapping may replace both ``pkg.child`` and ``pkg`` in that order.
        # Installing the child first mutates the original ``pkg.child`` attribute;
        # restoring that attribute before restoring ``pkg`` only repairs the fake
        # parent and leaves the original parent pointing at the fake child.  String
        # monkeypatch targets then resolve through the stale parent attribute even
        # though ``sys.modules["pkg.child"]`` is correct.  Do this final pass only
        # after every module object is back in ``sys.modules``.
        for name, original_parent_attr in saved_submodule_attrs.items():
            _set_parent_attr(name, original_parent_attr)
        for name, original_parent_attr in saved_parent_attrs.items():
            _set_parent_attr(name, original_parent_attr)


def _get_parent_attr(name: str) -> ModuleType | None:
    if "." not in name:
        return None
    parent_name, child_name = name.rsplit(".", 1)
    parent = sys.modules.get(parent_name)
    if isinstance(parent, ModuleType):
        return getattr(parent, child_name, None)
    return None


def _clear_parent_attr_if_added(name: str, saved_submodule_attrs: dict[str, ModuleType | None]) -> None:
    """Delete a parent-package child attribute that was added during a stub block.

    ``name`` is a module key that was absent at entry (being evicted), so its parent
    attribute was absent too under normal Python import semantics. Clear it so the
    submodule does not leak via attribute access. ``saved_submodule_attrs`` records
    per-submodule parent attrs at entry; absent entries mean "was not present" → safe
    to delete.
    """
    if "." not in name:
        return
    parent_name, child_name = name.rsplit(".", 1)
    parent = sys.modules.get(parent_name)
    if not isinstance(parent, ModuleType):
        return
    entry_attr = saved_submodule_attrs.get(name)
    current = getattr(parent, child_name, None)
    if current is None or current is entry_attr:
        return
    try:
        delattr(parent, child_name)
    except AttributeError:
        pass


def _is_hand_built_stub(module: object) -> bool:
    """A plain ModuleType stub: unknown names raise, and no __path__ means no submodules."""
    return type(module) is ModuleType


def _top_level_import_froms(body: list) -> Iterator:
    import ast

    for node in body:
        if isinstance(node, ast.ImportFrom):
            yield node
        elif isinstance(node, (ast.If, ast.Try)):
            yield from _top_level_import_froms(node.body)
            yield from _top_level_import_froms(node.orelse)
            for handler in getattr(node, 'handlers', []):
                yield from _top_level_import_froms(handler.body)
            yield from _top_level_import_froms(getattr(node, 'finalbody', []))


def stub_import_gaps(name: str, path: str, mapping: Mapping[str, object]) -> list[str]:
    """Top-level ``from X import n`` lines in ``path`` that a hand-built stub in ``mapping`` cannot serve.

    Guard for FC-hand-built-module-stub-misses-new-import. Covers a name missing from a plain
    ModuleType stub, and a submodule of a stub that has no ``__path__``. Auto-attribute stubs
    (AutoMockModule, MagicMock) serve any name and are skipped. Call it with the same mapping
    the suite passes to stub_modules() and load_module_fresh(), before loading.
    """
    import ast

    tree = ast.parse(Path(path).read_text(), filename=path)
    package = name.rpartition('.')[0]
    gaps: list[str] = []
    for node in _top_level_import_froms(tree.body):
        if node.level:
            base = package.split('.') if package else []
            base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
            target = '.'.join([*base, node.module] if node.module else base)
        else:
            target = node.module or ''
        stub = mapping.get(target)
        if stub is not None:
            if _is_hand_built_stub(stub):
                for alias in node.names:
                    if alias.name != '*' and not hasattr(stub, alias.name) and f'{target}.{alias.name}' not in mapping:
                        gaps.append(f'{target}.{alias.name}')
            continue
        parts = target.split('.')
        for end in range(len(parts) - 1, 0, -1):
            parent = mapping.get('.'.join(parts[:end]))
            if parent is not None:
                if _is_hand_built_stub(parent) and not hasattr(parent, '__path__'):
                    gaps.append(f'{target} (stub parent {".".join(parts[:end])} is not a package)')
                break
    return gaps


def load_module_fresh(name: str, path: str) -> ModuleType:
    """Execute a module from ``path`` into ``sys.modules[name]`` fresh.

    Use inside a ``stub_modules`` block when the target module binds a dependency at
    import time (e.g. ``from database._client import db``) and must therefore be
    re-exec'd against the fake. Drops any prior cached instance first so the exec
    always runs against the current (faked) ``sys.modules``.

    Example::

        with stub_modules({"database._client": fake_client, "google.cloud.firestore": fake}):
            goals = load_module_fresh("database.goals", "database/goals.py")
    """
    import importlib.util

    if name == "utils.llm.goals" and "models.goal" not in sys.modules:
        models_pkg = sys.modules.get("models")
        if isinstance(models_pkg, ModuleType) and getattr(models_pkg, "__path__", None) == []:
            goal_path = Path(path).resolve().parents[2] / "models" / "goal.py"
            if goal_path.is_file():
                models_pkg.__path__ = [str(goal_path.parent)]  # type: ignore[attr-defined]

    sys.modules.pop(name, None)
    # Do NOT pass submodule_search_locations: passing it (even []) marks the module
    # as a package, which corrupts ``__package__`` and breaks relative imports
    # (e.g. ``from ._client import db`` in database/*.py would resolve to the wrong
    # dotted name). A regular module load inherits the correct parent package.
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# Stdlib-only relevance policy that sync intake and the pipeline import at module
# scope. Harnesses that replace ``utils.conversations`` with a stub register the
# real files so the policy under test is production's, never a copy.
PURE_RELEVANCE_MODULES = (
    'utils.conversations.processing_trigger',
    'utils.conversations.relevance_circuit',
    'utils.conversations.relevance_rules',
    'utils.conversations.relevance',
    'utils.conversations.fragment_visibility',
)


def register_pure_relevance_modules(saved_modules: dict[str, ModuleType | None]) -> None:
    """Exec the real relevance modules into ``sys.modules``, saving priors for restore."""
    backend = Path(__file__).resolve().parents[1]
    for name in PURE_RELEVANCE_MODULES:
        saved_modules.setdefault(name, sys.modules.get(name))
        load_module_fresh(name, str(backend.joinpath(*name.split('.')).with_suffix('.py')))


def fake_firestore_transactional(func):
    """Firestore ``transactional`` replacement for unit-test fake transactions.

    The production fallback in ``database.memory_non_active_routes`` exists only for
    environments where Firestore is unavailable. Tests that load the module against a
    fake Firestore module need the same transaction lifecycle contract without
    copying the wrapper body into each test file.
    """

    def wrapper(transaction, *args, **kwargs):
        if hasattr(transaction, "_begin"):
            transaction._begin()
        try:
            result = func(transaction, *args, **kwargs)
            if hasattr(transaction, "_commit"):
                transaction._commit()
            return result
        except Exception:
            if hasattr(transaction, "_rollback"):
                transaction._rollback()
            raise
        finally:
            if hasattr(transaction, "_clean_up"):
                transaction._clean_up()

    return wrapper


def _dotted_parts(package: str) -> list[str]:
    """Split a dotted package name, rejecting path-escape and non-identifier segments."""

    parts = package.split(".")
    if not parts or any(not part.isidentifier() for part in parts):
        raise LookupError(f"package_submodule_stubs: {package!r} is not a dotted package name")
    return parts


def _package_directory(package: str) -> Path:
    """Resolve a dotted package to its directory on disk, ignoring ``sys.modules``.

    Deliberately does NOT use ``importlib.util.find_spec``: inside a ``stub_modules``
    block the package may already be a stub whose ``__spec__`` is ``None``, so spec
    lookup would report the fake instead of the real tree. This file lives at
    ``backend/testing/import_isolation.py``, so ``parent.parent`` is the backend root
    and joining the dotted name is the honest source — independent of cwd and of
    whatever is currently in ``sys.modules``.
    """

    backend_root = Path(__file__).resolve().parent.parent
    return backend_root.joinpath(*_dotted_parts(package))


def _skip_directory_entry(name: str) -> bool:
    """Skip hidden and dunder entries; keep ``_``-prefixed modules.

    A router can ``from pkg._private import X``. Treating an underscore as an opt-out
    would recreate the hand-list failure for those modules. ``__init__.py`` and
    ``__pycache__`` still drop out because they start with ``__``.
    """

    return name.startswith(".") or name.startswith("__")


def _enumerate_submodules(package: str, directory: Path) -> dict[str, bool]:
    """Map dotted child names to ``is_package``, walking nested packages.

    Sub-packages are included so a later ``from pkg.child.leaf import X`` can resolve
    against stubs in ``sys.modules``. They must present as packages (empty ``__path__``)
    *and* have their children stubbed: empty ``__path__`` prevents the import system
    from loading the real nested module off disk.
    """

    found: dict[str, bool] = {}
    for entry in sorted(directory.iterdir(), key=lambda path: path.name):
        if _skip_directory_entry(entry.name):
            continue
        if entry.is_dir():
            child = f"{package}.{entry.name}"
            nested = _enumerate_submodules(child, entry)
            if nested or (entry / "__init__.py").is_file():
                found[child] = True
                found.update(nested)
        elif entry.is_file() and entry.suffix == ".py":
            found[f"{package}.{entry.stem}"] = False
    return found


def package_submodule_stubs(
    package: str,
    *,
    extra: Iterable[str] = (),
    include_package: bool = True,
    directory: Path | None = None,
) -> dict[str, ModuleType]:
    """Derive a stub set from a package's real submodules instead of hand-listing them.

    WHY this exists: a hand-maintained list of module names drifts silently. The next
    module added to the package is absent from the list, and every suite that stubs
    that package fails at *collection* with ``ModuleNotFoundError`` — which reads as a
    product bug rather than a stale fixture, and which the module's author discovers in
    CI rather than the fixture's owner discovering it locally. This is
    ``FC-hand-listed-test-isolation-membership`` in the backend.

    The membership is derived from the source signal — what actually sits in the
    package directory — and then unioned with ``extra``, so naming something
    explicitly is still allowed but omitting it is not an opt-out.

    Submodules are enumerated from disk and never imported, so no package side effect
    runs. Sub-packages are stubbed with an empty ``__path__`` so they present as
    packages and can themselves parent further stubs, without the import system
    searching the real tree.

    ``directory`` overrides the on-disk location (tests); the dotted ``package`` is
    still the stub identity. The default resolves under the backend root without
    consulting ``sys.modules``.

    Example::

        fakes = package_submodule_stubs("utils.conversations")
        with stub_modules(fakes):
            from routers.conversations import router
    """

    _dotted_parts(package)
    package_dir = directory if directory is not None else _package_directory(package)
    if not package_dir.is_dir():
        raise LookupError(f"package_submodule_stubs: {package!r} is not a package directory ({package_dir})")

    stubs: dict[str, ModuleType] = {}

    def _stub(name: str, *, is_package: bool) -> ModuleType:
        module = AutoMockModule(name)
        if is_package:
            module.__path__ = []  # type: ignore[attr-defined]
        return module

    if include_package:
        stubs[package] = _stub(package, is_package=True)

    for name, is_package in _enumerate_submodules(package, package_dir).items():
        stubs[name] = _stub(name, is_package=is_package)

    for name in extra:
        if name not in stubs:
            stubs[name] = _stub(name, is_package=False)

    return stubs


def install_package_submodule_stubs(
    package: str,
    saved_modules: dict[str, Any],
    *,
    overrides: Mapping[str, ModuleType] | None = None,
    directory: Path | None = None,
) -> None:
    """Bind every on-disk submodule under a package stub whose ``__path__`` is empty.

    An empty ``__path__`` stops the import system from reading the real tree, so a
    hand-listed child set drifts: the next module added to ``package`` raises
    ``ModuleNotFoundError`` at collection. Membership comes from
    ``package_submodule_stubs``. ``overrides`` replace the auto-mock (harness spies).
    A child already loaded from a real file stays in ``sys.modules`` and is attached
    to the parent, so telemetry retained before the package stub survives.

    The parent must already sit in ``sys.modules``. Each name this function writes
    is recorded with ``setdefault``, so a caller that snapshotted the name earlier
    keeps that original for restore.
    """

    parent = sys.modules.get(package)
    if not isinstance(parent, ModuleType):
        raise LookupError(f"install_package_submodule_stubs: {package!r} is not an installed module")

    chosen = dict(overrides or {})
    for name in chosen:
        if not name.startswith(package + "."):
            raise LookupError(f"install_package_submodule_stubs: {name!r} is not a child of {package!r}")

    modules = package_submodule_stubs(package, include_package=False, directory=directory)
    modules.update(chosen)
    for name, module in modules.items():
        if name not in chosen:
            existing = sys.modules.get(name)
            if _has_existing_file_origin(existing):
                _set_parent_attr(name, existing)
                continue
        saved_modules.setdefault(name, sys.modules.get(name))
        sys.modules[name] = module
        _set_parent_attr(name, module)


__all__ = [
    "AutoMockModule",
    "stub_modules",
    "restore_sys_modules_snapshot",
    "load_module_fresh",
    "fake_firestore_transactional",
    "package_submodule_stubs",
    "install_package_submodule_stubs",
]
