#!/usr/bin/env python3
"""Tier-2 hard gate: ban module-scope ``sys.modules`` mutation in backend tests.

WHY: a single pytest process across all backend unit files fails during collection
because ~100 test files mutate ``sys.modules`` at module scope to paper over
import-time side effects in production code. That mutation is a *symptom*; the
*disease* is production import-time side effects (see
``backend/docs/test_isolation.md``). This checker enforces the test-side discipline
while the production-side cause is fixed incrementally.

WHAT IT DETECTS (at module scope only — fixtures/functions are untouched):
  - ``sys.modules[x] = ...``        (Assign, Subscript target on sys.modules)
  - ``del sys.modules[x]``          (Delete, Subscript target on sys.modules)
  - ``sys.modules.pop(...)``        (Expr/Assign wrapping such a call)
  - ``sys.modules.update(...)``
  - ``sys.modules.setdefault(...)``
  - ``sys.modules.clear()``
  - ``sys.modules.__setitem__(...)``
  - ``sys.modules.popitem(...)``

ALLOWLIST:
  - ``conftest.py`` is always exempt (it is the sanctioned home for session-level
    optional-dependency stubs).
  - The sanctioned reserve helper(s) under ``backend/testing/`` are exempt.
  - A deprecated legacy allowlist (``backend/tests/.module_stub_legacy_allowlist``)
    carries existing offenders during the migration. Its only permitted change is
    to *shrink*; ``--check-allowlist-monotonic <base>`` fails if it grew.

USAGE:
  # full tree (CI authoritative):
  python backend/scripts/check_module_stub_pollution.py
  # changed-files scope (pre-push fast path):
  python backend/scripts/check_module_stub_pollution.py --files <file-list>
  # enforce monotone-shrinking allowlist:
  python backend/scripts/check_module_stub_pollution.py --check-allowlist-monotonic main
  # complete import-time isolate set for test.sh (exit 0; includes allowlisted files):
  python backend/scripts/check_module_stub_pollution.py --print-isolate-set

Exit 1 on any unallowlisted offender or any allowlist growth. See
``.coordination/test-isolation/PLAN.md`` for the spirit and ``DECISIONS.md`` (D4/D7)
for rationale.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterator
from typing import Any, List, cast
from pathlib import Path

MUTATING_ATTRS = frozenset({"pop", "update", "setdefault", "clear", "__setitem__", "popitem"})
# Process-global ADC/emulator env vars that tests/unit/conftest.py locks down at
# session start. A test file mutating these at module scope defeats the no-ADC
# guard for every other file in a shared chunk (causing real gRPC dials + hangs).
ISOLATE_ENV_KEYS = frozenset(
    {
        "FIRESTORE_EMULATOR_HOST",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "CLOUDSDK_CONFIG",
        "PARAKEET_STREAM_MODEL",
    }
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
DEFAULT_ALLOWLIST = BACKEND_DIR / "tests" / ".module_stub_legacy_allowlist"
# CI run 50806378175: these tests rely on import-time bindings which
# restoring sys.modules after each test cannot repair. Keep them selected
# and run them in fresh processes until their fixtures are order-independent.
PROCESS_ISOLATED_TESTS = {
    # The PCM startup check needs histograms untouched by codec calls in other test files.
    "backend/tests/unit/test_audio_pcm_storage.py",
    # The owner-lab snapshot must observe the full registry without another file's rollout thread (run 51015181796).
    "backend/tests/unit/test_batch_final_pass.py",
    # The frame evidence import check needs a process that has never imported merge_conversations.
    "backend/tests/unit/test_conversation_frame_evidence.py",
    "backend/tests/unit/test_go_privacy_push.py",
    # The idle counter assertion requires a registry untouched by other tests' real breaker trips.
    "backend/tests/unit/test_stt_circuit_trip_causes.py",
    # Collecting either imports sync_cloud_tasks_stack.run, which replaces google.auth.default
    # for the whole process and makes unrelated offline tests retry Firestore RPCs.
    "backend/tests/unit/test_sync_cloud_tasks_stack_batch.py",
    "backend/tests/unit/test_sync_stack_postgres_hook.py",
    "backend/tests/unit/test_sync_enrichment_custody.py",
    "backend/tests/unit/test_sync_transcription_prefs.py",
    "backend/tests/unit/test_voice_terminal_notification.py",
}

SANCTIONED_HELPERS = {
    "backend/testing/import_isolation.py",
}


def _is_sys_modules(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "modules"
        and isinstance(node.value, ast.Name)
        and node.value.id == "sys"
    )


def _iter_module_level_stmts(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """Yield every statement that executes at module (import) scope.

    Descends into module-level compound statements (``if``/``for``/``while``/
    ``try``/``with``/``match``) including their ``orelse``/``handlers``/``finalbody``
    bodies, because those branches run during import. Class bodies also execute at
    import time, so they are descended into. Stops at function definitions — their
    bodies are not module scope.
    """
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        yield node
        for field in ("body", "orelse", "finalbody"):
            inner = getattr(node, field, None)
            if isinstance(inner, list):
                yield from _iter_module_level_stmts(cast(List[ast.stmt], inner))
        handlers = getattr(node, "handlers", None)
        if isinstance(handlers, list):
            for handler in cast(List[Any], handlers):
                hbody = getattr(handler, "body", None)
                if isinstance(hbody, list):
                    yield from _iter_module_level_stmts(cast(List[ast.stmt], hbody))
        cases = getattr(node, "cases", None)  # ast.Match (3.10+)
        if isinstance(cases, list):
            for case in cast(List[Any], cases):
                cbody = getattr(case, "body", None)
                if isinstance(cbody, list):
                    yield from _iter_module_level_stmts(cast(List[ast.stmt], cbody))


def _check_sys_modules_write(node: ast.stmt) -> int | None:
    """Return lineno if ``node`` performs a module-scope ``sys.modules`` write, else None.

    Handles Assign / AnnAssign / Delete with ``sys.modules[...]`` targets, and bare
    or assigned calls to ``sys.modules.pop/update/setdefault/clear/__setitem__/popitem``.
    """
    # sys.modules[x] = ...  (plain and annotated assignments)
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Subscript) and _is_sys_modules(target.value):
                return node.lineno
        if isinstance(node, ast.Assign):
            # x = sys.modules.setdefault(...) / .pop(...) etc.
            if isinstance(node.value, ast.Call) and _is_call_on_sys_modules(node.value):
                return node.lineno
        return None
    # del sys.modules[x]
    if isinstance(node, ast.Delete):
        for target in node.targets:
            if isinstance(target, ast.Subscript) and _is_sys_modules(target.value):
                return node.lineno
        return None
    # bare call statement: sys.modules.pop(...) / .update(...) etc.
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        if _is_call_on_sys_modules(node.value):
            return node.lineno
    return None


def _module_level_offenders(tree: ast.Module) -> list[int]:
    """Return line numbers of module-scope ``sys.modules`` mutations.

    Walks all module-scope statements (including those nested inside top-level
    ``if``/``for``/``try``/``with`` blocks, which also run at import time) while
    skipping function/class bodies.
    """
    lines: list[int] = []
    for node in _iter_module_level_stmts(tree.body):
        lineno = _check_sys_modules_write(node)
        if lineno is not None:
            lines.append(lineno)
    return lines


def _is_sys_modules_expr(node: ast.AST, sys_aliases: set[str], modules_aliases: set[str]) -> bool:
    if isinstance(node, ast.Name) and node.id in modules_aliases:
        return True
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "modules"
        and isinstance(node.value, ast.Name)
        and node.value.id in sys_aliases
    )


def _is_call_on_sys_modules_expr(call: ast.Call, sys_aliases: set[str], modules_aliases: set[str]) -> bool:
    f = call.func
    return (
        isinstance(f, ast.Attribute)
        and f.attr in MUTATING_ATTRS
        and _is_sys_modules_expr(f.value, sys_aliases, modules_aliases)
    )


def _is_patch_dict_sys_modules_call(call: ast.Call, sys_aliases: set[str], modules_aliases: set[str]) -> bool:
    """True for ``patch.dict(sys.modules, ...)`` or ``patch.dict("sys.modules", ...)``."""
    if not call.args:
        return False
    func = call.func
    is_dict_call = (isinstance(func, ast.Attribute) and func.attr == "dict") or (
        isinstance(func, ast.Name) and func.id == "patch_dict"
    )
    if not is_dict_call:
        return False
    arg = call.args[0]
    if _is_sys_modules_expr(arg, sys_aliases, modules_aliases):
        return True
    return isinstance(arg, ast.Constant) and arg.value == "sys.modules"


def _iter_expr_nodes(root: ast.AST) -> Iterator[ast.AST]:
    """Walk expression nodes directly attached to a statement, skipping nested statements and lambdas."""
    stack: list[ast.AST] = []
    for field_name, value in ast.iter_fields(root):
        if field_name in ("body", "orelse", "finalbody", "handlers", "cases"):
            continue
        if isinstance(value, ast.AST):
            stack.append(value)
        elif isinstance(value, list):
            for item in cast(List[Any], value):
                if isinstance(item, ast.AST):
                    stack.append(item)
    while stack:
        current = stack.pop()
        if isinstance(current, (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield current
        for child in ast.iter_child_nodes(current):
            stack.append(child)


def _is_os_environ_expr(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "environ"
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
    )


def _stmt_mutates_isolate_env(node: ast.stmt) -> bool:
    """True if a module-scope statement sets/modifies an import-sensitive environment variable."""
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if (
                isinstance(target, ast.Subscript)
                and _is_os_environ_expr(target.value)
                and isinstance(target.slice, ast.Constant)
                and target.slice.value in ISOLATE_ENV_KEYS
            ):
                return True
    elif isinstance(node, ast.Delete):
        for target in node.targets:
            if (
                isinstance(target, ast.Subscript)
                and _is_os_environ_expr(target.value)
                and isinstance(target.slice, ast.Constant)
                and target.slice.value in ISOLATE_ENV_KEYS
            ):
                return True
    for expr in _iter_expr_nodes(node):
        if (
            isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.Attribute)
            and expr.func.attr in MUTATING_ATTRS
            and _is_os_environ_expr(expr.func.value)
            and expr.args
        ):
            arg0 = expr.args[0]
            if isinstance(arg0, ast.Constant) and arg0.value in ISOLATE_ENV_KEYS:
                return True
            if expr.func.attr == "update" and isinstance(arg0, ast.Dict):
                if any(isinstance(k, ast.Constant) and k.value in ISOLATE_ENV_KEYS for k in arg0.keys):
                    return True
    return False


def _stmt_writes_sys_modules(node: ast.stmt, sys_aliases: set[str], modules_aliases: set[str]) -> bool:
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Subscript) and _is_sys_modules_expr(target.value, sys_aliases, modules_aliases):
                return True
    elif isinstance(node, ast.AugAssign):
        if isinstance(node.target, ast.Subscript) and _is_sys_modules_expr(
            node.target.value, sys_aliases, modules_aliases
        ):
            return True
    elif isinstance(node, ast.Delete):
        for target in node.targets:
            if isinstance(target, ast.Subscript) and _is_sys_modules_expr(target.value, sys_aliases, modules_aliases):
                return True
    for expr in _iter_expr_nodes(node):
        if isinstance(expr, ast.Call):
            if _is_call_on_sys_modules_expr(expr, sys_aliases, modules_aliases):
                return True
            if _is_patch_dict_sys_modules_call(expr, sys_aliases, modules_aliases):
                return True
    return False


def _collect_sys_aliases(tree: ast.Module) -> tuple[set[str], set[str]]:
    sys_aliases: set[str] = {"sys"}
    modules_aliases: set[str] = set()
    for node in _iter_module_level_stmts(tree.body):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sys":
                    sys_aliases.add(alias.asname or "sys")
        elif isinstance(node, ast.ImportFrom) and node.module == "sys":
            for alias in node.names:
                if alias.name == "modules":
                    modules_aliases.add(alias.asname or "modules")
        elif isinstance(node, ast.Assign) and _is_sys_modules_expr(node.value, sys_aliases, modules_aliases):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    modules_aliases.add(target.id)
    return sys_aliases, modules_aliases


def _resolve_local_test_module(
    module_name: str | None,
    level: int,
    *,
    current_path: Path | None,
    backend_root: Path,
) -> Path | None:
    if level > 0:
        if current_path is None:
            return None
        base = current_path.parent
        for _ in range(level - 1):
            base = base.parent
        parts = module_name.split(".") if module_name else []
        candidate_base = base.joinpath(*parts)
    else:
        if not module_name:
            return None
        parts = module_name.split(".")
        if parts[0] not in ("tests", "testing"):
            return None
        candidate_base = backend_root.joinpath(*parts)
    py_file = candidate_base.with_suffix(".py")
    if py_file.is_file():
        return py_file.resolve()
    init_file = candidate_base / "__init__.py"
    if init_file.is_file():
        return init_file.resolve()
    return None


def _call_targets_in_exprs(node: ast.AST) -> set[tuple[str | None, str]]:
    """Return ``(module_alias_or_none, func_name)`` pairs called in expression children of ``node``."""
    targets: set[tuple[str | None, str]] = set()
    for expr in _iter_expr_nodes(node):
        if not isinstance(expr, ast.Call):
            continue
        func = expr.func
        if isinstance(func, ast.Name):
            targets.add((None, func.id))
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            targets.add((func.value.id, func.attr))
    return targets


def _node_directly_writes_sys_modules(node: ast.AST, sys_aliases: set[str], modules_aliases: set[str]) -> bool:
    """Check one AST node (non-recursively) for a ``sys.modules`` write or ``patch.dict``."""
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return any(
            isinstance(target, ast.Subscript) and _is_sys_modules_expr(target.value, sys_aliases, modules_aliases)
            for target in targets
        )
    if isinstance(node, ast.AugAssign):
        return isinstance(node.target, ast.Subscript) and _is_sys_modules_expr(
            node.target.value, sys_aliases, modules_aliases
        )
    if isinstance(node, ast.Delete):
        return any(
            isinstance(target, ast.Subscript) and _is_sys_modules_expr(target.value, sys_aliases, modules_aliases)
            for target in node.targets
        )
    if isinstance(node, ast.Call):
        return _is_call_on_sys_modules_expr(node, sys_aliases, modules_aliases) or _is_patch_dict_sys_modules_call(
            node, sys_aliases, modules_aliases
        )
    return False


def _functions_that_write_sys_modules(
    tree: ast.Module,
    *,
    imported_funcs: set[str] | None = None,
    module_aliases: dict[str, set[str]] | None = None,
) -> set[str]:
    """Same-file functions that write ``sys.modules``, transitively across local calls.

    Also counts functions that invoke an imported local helper known to mutate
    ``sys.modules``.
    """
    sys_aliases, modules_aliases = _collect_sys_aliases(tree)
    ext_funcs = imported_funcs or set()
    ext_modules = module_aliases or {}
    defined = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    direct: set[str] = set()
    callers: dict[str, set[str]] = {}
    for func in defined:
        local_calls: set[str] = set()
        mutates = False
        for child in ast.walk(func):
            if _node_directly_writes_sys_modules(child, sys_aliases, modules_aliases):
                mutates = True
                break
            if isinstance(child, ast.Call):
                callee = child.func
                if isinstance(callee, ast.Name):
                    if callee.id in ext_funcs:
                        mutates = True
                        break
                    local_calls.add(callee.id)
                elif isinstance(callee, ast.Attribute) and isinstance(callee.value, ast.Name):
                    if callee.attr in ext_modules.get(callee.value.id, ()):
                        mutates = True
                        break
        callers[func.name] = local_calls
        if mutates:
            direct.add(func.name)
    writers = set(direct)
    while True:
        added = {name for name, called in callers.items() if name not in writers and called & writers}
        if not added:
            break
        writers |= added
    return writers


def _imported_mutators(
    tree: ast.Module,
    *,
    current_path: Path | None,
    backend_root: Path,
    helper_cache: dict[Path, tuple[bool, set[str]]],
    visiting: set[Path],
) -> tuple[set[str], dict[str, set[str]], list[int]]:
    """Inspect imports of local ``tests.*`` / ``testing.*`` helper modules.

    Returns ``(imported_func_names, module_alias_to_mutating_attrs, import_offender_lines)``.
    """
    imported_funcs: set[str] = set()
    module_aliases: dict[str, set[str]] = {}
    import_offenders: list[int] = []

    for node in _iter_module_level_stmts(tree.body):
        if isinstance(node, ast.Import):
            for alias in node.names:
                resolved = _resolve_local_test_module(
                    alias.name, 0, current_path=current_path, backend_root=backend_root
                )
                if resolved is None:
                    continue
                has_import_mutation, mutating_funcs = _analyze_helper_file(
                    resolved, backend_root=backend_root, helper_cache=helper_cache, visiting=visiting
                )
                if has_import_mutation and resolved.name != "conftest.py":
                    import_offenders.append(node.lineno)
                if alias.asname:
                    module_aliases[alias.asname] = mutating_funcs
        elif isinstance(node, ast.ImportFrom):
            resolved = _resolve_local_test_module(
                node.module, node.level, current_path=current_path, backend_root=backend_root
            )
            if resolved is not None:
                has_import_mutation, mutating_funcs = _analyze_helper_file(
                    resolved, backend_root=backend_root, helper_cache=helper_cache, visiting=visiting
                )
                if has_import_mutation and resolved.name != "conftest.py":
                    import_offenders.append(node.lineno)
                for alias in node.names:
                    local_name = alias.asname or alias.name
                    # Deprecated memory_import_isolation install_* helpers assume a clean
                    # interpreter order even when called from a module-scoped fixture; isolate
                    # any file that imports them.
                    if resolved.name == "memory_import_isolation.py" and (
                        alias.name == "*" or alias.name.startswith("install_")
                    ):
                        import_offenders.append(node.lineno)
                    if alias.name == "*":
                        imported_funcs |= mutating_funcs
                    elif alias.name in mutating_funcs:
                        imported_funcs.add(local_name)
                    else:
                        # Handle ``from tests.unit import helper_mod as h``
                        sub_name = f"{node.module}.{alias.name}" if node.module else alias.name
                        sub_resolved = _resolve_local_test_module(
                            sub_name, node.level, current_path=current_path, backend_root=backend_root
                        )
                        if sub_resolved is not None:
                            sub_import_mut, sub_funcs = _analyze_helper_file(
                                sub_resolved, backend_root=backend_root, helper_cache=helper_cache, visiting=visiting
                            )
                            if sub_import_mut and sub_resolved.name != "conftest.py":
                                import_offenders.append(node.lineno)
                            module_aliases[local_name] = sub_funcs
    return imported_funcs, module_aliases, import_offenders


def _analyze_helper_file(
    path: Path,
    *,
    backend_root: Path,
    helper_cache: dict[Path, tuple[bool, set[str]]],
    visiting: set[Path],
) -> tuple[bool, set[str]]:
    if path in helper_cache:
        return helper_cache[path]
    if path in visiting:
        return (False, set())
    visiting.add(path)
    try:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError):
            empty: set[str] = set()
            result: tuple[bool, set[str]] = (True, empty)
            helper_cache[path] = result
            return result
        imported_funcs, module_aliases, _ = _imported_mutators(
            tree,
            current_path=path,
            backend_root=backend_root,
            helper_cache=helper_cache,
            visiting=visiting,
        )
        local_writers = _functions_that_write_sys_modules(
            tree, imported_funcs=imported_funcs, module_aliases=module_aliases
        )
        # Re-exported mutating functions (e.g. conftest re-exporting install_database_client_stub)
        exported_writers = local_writers | imported_funcs
        has_import_mut = bool(
            _import_time_offender_lines(
                tree,
                current_path=path,
                backend_root=backend_root,
                helper_cache=helper_cache,
                visiting=visiting,
                include_meta_path=False,
            )
        )
        result = (has_import_mut, exported_writers)
        helper_cache[path] = result
        return result
    finally:
        visiting.discard(path)


def _is_sys_meta_path_mutation(tree: ast.Module, sys_aliases: set[str]) -> list[int]:
    """Line numbers of any ``sys.meta_path`` mutation anywhere in a test file.

    A test that inserts a custom finder into ``sys.meta_path`` (even inside a
    module-scoped fixture) can intercept imports for every subsequent file in a
    shared chunk if it omits teardown or leaks across module scope.
    """
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            val = node.func.value
            if (
                node.func.attr in ("insert", "append", "extend", "pop", "remove", "clear")
                and isinstance(val, ast.Attribute)
                and val.attr == "meta_path"
                and isinstance(val.value, ast.Name)
                and val.value.id in sys_aliases
            ):
                lines.append(node.lineno)
        elif isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                sub = target.value if isinstance(target, ast.Subscript) else target
                if (
                    isinstance(sub, ast.Attribute)
                    and sub.attr == "meta_path"
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id in sys_aliases
                ):
                    lines.append(node.lineno)
    return lines


def _stmt_imports_app_main(node: ast.stmt) -> bool:
    """True if a module-scope statement imports FastAPI ``main`` eagerly."""
    if isinstance(node, ast.Import):
        return any(alias.name == "main" or alias.name.startswith("main.") for alias in node.names)
    if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
        return node.module == "main" or node.module.startswith("main.")
    return False


def _is_sys_modules_iterable(node: ast.AST, sys_aliases: set[str], modules_aliases: set[str]) -> bool:
    if _is_sys_modules_expr(node, sys_aliases, modules_aliases):
        return True
    if isinstance(node, ast.Call):
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in ("keys", "items", "values")
            and _is_sys_modules_expr(node.func.value, sys_aliases, modules_aliases)
        ):
            return True
        if (
            isinstance(node.func, ast.Name)
            and node.func.id in ("list", "set", "tuple", "frozenset")
            and len(node.args) == 1
            and _is_sys_modules_iterable(node.args[0], sys_aliases, modules_aliases)
        ):
            return True
    return False


def _sys_modules_clean_slate_read_lines(
    tree: ast.Module, sys_aliases: set[str], modules_aliases: set[str]
) -> list[int]:
    """Tests that need a clean interpreter for module inventory or call tracing.

    Lazy-import tests checking ``'mod' not in sys.modules`` or scanning
    ``sys.modules`` for unloaded modules fail if an earlier file in a shared
    chunk legitimately imported that module.
    """
    lines: list[int] = []
    for node in ast.walk(tree):
        # A profile sees hooks installed by other files, including logging
        # callbacks outside the pipeline lab's declared product scope.
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "setprofile"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in sys_aliases
        ):
            lines.append(node.lineno)
        elif isinstance(node, ast.Compare):
            for op, comp in zip(node.ops, node.comparators):
                if isinstance(op, ast.NotIn) and _is_sys_modules_expr(comp, sys_aliases, modules_aliases):
                    lines.append(node.lineno)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            if _is_sys_modules_iterable(node.iter, sys_aliases, modules_aliases):
                lines.append(node.lineno)
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            if any(_is_sys_modules_iterable(gen.iter, sys_aliases, modules_aliases) for gen in node.generators):
                lines.append(node.lineno)
    return sorted(set(lines))


def _function_scope_direct_sys_modules_lines(
    tree: ast.Module, sys_aliases: set[str], modules_aliases: set[str]
) -> list[int]:
    """Line numbers of direct ``sys.modules`` writes inside functions/fixtures.

    Files that manually write ``sys.modules[name] = ...`` inside a function often
    guard creation with ``if name not in sys.modules:`` and then mutate attributes
    directly on pre-loaded real modules in a shared chunk (e.g. overwriting
    ``utils.other.endpoints.get_current_user_uid``). Sanctioned ``stub_modules``
    and ``monkeypatch.setitem`` callers do not trigger this check.
    """
    lines: list[int] = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for child in ast.walk(node):
            if isinstance(child, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
                if _node_directly_writes_sys_modules(child, sys_aliases, modules_aliases):
                    lines.append(child.lineno)
            elif isinstance(child, ast.Call):
                if _is_call_on_sys_modules_expr(child, sys_aliases, modules_aliases):
                    lines.append(child.lineno)
    return sorted(set(lines))


def _import_time_offender_lines(
    tree: ast.Module,
    *,
    current_path: Path | None = None,
    backend_root: Path | None = None,
    helper_cache: dict[Path, tuple[bool, set[str]]] | None = None,
    visiting: set[Path] | None = None,
    include_meta_path: bool = True,
) -> list[int]:
    """Line numbers of import-time ``sys.modules`` mutations.

    Covers direct writes, ``patch.dict(sys.modules / "sys.modules", ...)``,
    module-scope calls to same-file mutating helpers, module-scope calls to
    mutating helpers imported from local ``tests.*`` / ``testing.*`` modules,
    module-scope ADC/emulator env mutations, and ``sys.meta_path`` mutations.
    """
    sys_aliases, modules_aliases = _collect_sys_aliases(tree)
    imported_funcs: set[str] = set()
    module_aliases: dict[str, set[str]] = {}
    lines: list[int] = _is_sys_meta_path_mutation(tree, sys_aliases) if include_meta_path else []
    if backend_root is not None:
        cache: dict[Path, tuple[bool, set[str]]] = helper_cache if helper_cache is not None else {}
        seen: set[Path] = visiting if visiting is not None else set()
        imported_funcs, module_aliases, import_offenders = _imported_mutators(
            tree,
            current_path=current_path,
            backend_root=backend_root,
            helper_cache=cache,
            visiting=seen,
        )
        lines.extend(import_offenders)
    writers = _functions_that_write_sys_modules(tree, imported_funcs=imported_funcs, module_aliases=module_aliases)
    all_local_mutators = writers | imported_funcs
    for node in _iter_module_level_stmts(tree.body):
        if (
            _stmt_writes_sys_modules(node, sys_aliases, modules_aliases)
            or _stmt_mutates_isolate_env(node)
            or _stmt_imports_app_main(node)
        ):
            lines.append(node.lineno)
            continue
        if all_local_mutators or module_aliases:
            targets = _call_targets_in_exprs(node)
            if any(
                (mod is None and name in all_local_mutators)
                or (mod is not None and name in module_aliases.get(mod, ()))
                for mod, name in targets
            ):
                lines.append(node.lineno)
    return sorted(set(lines))


def _is_call_on_sys_modules(call: ast.Call) -> bool:
    f = call.func
    return isinstance(f, ast.Attribute) and f.attr in MUTATING_ATTRS and _is_sys_modules(f.value)


def _load_allowlist(path: Path) -> set[str]:
    if not path.exists():
        return set()
    entries: set[str] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entries.add(line)
    return entries


def _is_exempt(rel_path: str) -> bool:
    if rel_path.endswith("conftest.py"):
        return True
    if rel_path in SANCTIONED_HELPERS:
        return True
    return False


def _candidate_files(root: Path) -> list[Path]:
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        return []
    return sorted(tests_dir.rglob("*.py"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=str(BACKEND_DIR), help="backend root (default: backend/)")
    parser.add_argument("--files", help="path to a file listing repo-relative paths to check (changed-files mode)")
    parser.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST), help="legacy allowlist file")
    parser.add_argument(
        "--check-allowlist-monotonic",
        metavar="BASE_REF",
        help="fail if the allowlist grew relative to BASE_REF (monotone-shrinking ratchet)",
    )
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--print-isolate-set",
        action="store_true",
        help="print one backend-relative path per import-time offender and exit 0, including allowlisted files",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    allowlist_path = Path(args.allowlist).resolve()
    allowlist = _load_allowlist(allowlist_path)

    # Monotone-allowlist check (independent of file scan).
    if args.check_allowlist_monotonic:
        base = args.check_allowlist_monotonic
        rc = _check_monotonic(allowlist_path, base)
        if rc != 0:
            return rc

    # Determine files to scan.
    repo_root_resolved = REPO_ROOT.resolve()
    if args.files:
        listed = Path(args.files).read_text(encoding="utf-8").splitlines()
        files: list[Path] = []
        for raw in listed:
            raw = raw.strip()
            if not raw:
                continue
            # Accept absolute, repo-relative (backend/tests/...), or backend-relative (tests/...) paths.
            cleaned = raw.split("::", 1)[0]
            candidate = Path(cleaned)
            if candidate.is_absolute():
                p = candidate
            else:
                p = REPO_ROOT / cleaned
                if not p.exists():
                    p = root / cleaned
            if p.suffix == ".py" and p.exists():
                files.append(p)
    else:
        files = _candidate_files(root)

    violations: list[str] = []
    checked = 0
    helper_cache: dict[Path, tuple[bool, set[str]]] = {}
    for path in files:
        try:
            rel = path.resolve().relative_to(repo_root_resolved).as_posix()
        except ValueError:
            continue
        # Only police files under backend/tests.
        if not rel.startswith("backend/tests/"):
            continue
        if _is_exempt(rel):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            if args.print_isolate_set:
                printed = rel[len("backend/") :] if rel.startswith("backend/") else rel
                print(printed)
            else:
                violations.append(f"{rel}: SYNTAX ERROR {exc}")
            continue
        if args.print_isolate_set:
            sys_aliases, modules_aliases = _collect_sys_aliases(tree)
            if (
                rel in PROCESS_ISOLATED_TESTS
                or _import_time_offender_lines(
                    tree,
                    current_path=path.resolve(),
                    backend_root=root,
                    helper_cache=helper_cache,
                )
                or _function_scope_direct_sys_modules_lines(tree, sys_aliases, modules_aliases)
                or _sys_modules_clean_slate_read_lines(tree, sys_aliases, modules_aliases)
            ):
                printed = rel[len("backend/") :] if rel.startswith("backend/") else rel
                print(printed)
        else:
            offending_lines = _module_level_offenders(tree)
            if offending_lines and rel not in allowlist:
                joined = ", ".join(f"L{n}" for n in offending_lines)
                violations.append(f"{rel}: module-scope sys.modules mutation at {joined}")

        checked += 1

    if args.print_isolate_set:
        # Complete isolate set for test.sh. Exit 0 even when allowlisted files
        # still offend. The exit-1 gate below stays the direct-write ratchet so
        # this PR does not fail the tree on unmigrated helper calls.
        return 0

    if not args.quiet:
        print(f"Checked {checked} backend test file(s); {len(violations)} violation(s).")

    if violations:
        print("\nModule-scope sys.modules mutation is banned in backend tests.", file=sys.stderr)
        print("Fix the production import-time side effect (Tier 1) or use", file=sys.stderr)
        print("monkeypatch.setattr / FastAPI dependency_overrides (Tier 2).", file=sys.stderr)
        print("See backend/docs/test_isolation.md.\n", file=sys.stderr)
        for v in violations:
            print(f"  {v}", file=sys.stderr)
        return 1

    return 0


def _check_monotonic(allowlist_path: Path, base_ref: str) -> int:
    """Fail if the allowlist has entries not present at BASE_REF (i.e. it grew).

    Creating the file fresh (it did not exist at BASE_REF) is allowed — that is
    seeding, not growth.
    """
    import subprocess

    rel = allowlist_path.relative_to(REPO_ROOT).as_posix()
    exists_at_base = (
        subprocess.run(
            ["git", "cat-file", "-e", f"{base_ref}:{rel}"],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )
    if not exists_at_base:
        return 0  # creation, not growth

    out = subprocess.run(
        ["git", "show", f"{base_ref}:{rel}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    base_entries = {
        line.strip() for line in out.stdout.splitlines() if line.strip() and not line.strip().startswith("#")
    }
    current = _load_allowlist(allowlist_path)
    added = current - base_entries
    if added:
        print(
            f"FAIL: module-stub legacy allowlist grew relative to {base_ref} ({len(added)} new entry/entries):",
            file=sys.stderr,
        )
        for e in sorted(added):
            print(f"  + {e}", file=sys.stderr)
        print("The allowlist may only shrink. See .coordination/test-isolation/PLAN.md (P4).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
