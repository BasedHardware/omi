"""Shared setup for tests that statically scan the checkout.

Several suites parse thousands of backend modules in a module fixture. These
helpers remove repeated work from that setup; they never cache a verdict.
"""

from __future__ import annotations

import ast
import gc
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

# Keyed by source text, so a tree can never be stale: an edited, staged or
# mutated file has different text and is parsed again. Every user of
# ``runtime_image_contracts`` in one pytest process can share it.
SHARED_IMPORT_TREES: dict[str, ast.Module] = {}


@contextmanager
def cyclic_gc_paused() -> Iterator[None]:
    """Pause cyclic collection while a scan allocates millions of AST nodes.

    AST nodes hold no reference cycles, so reference counting still frees them;
    the collector would only re-traverse every live node again and again.
    """
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


@contextmanager
def module_walks_reused() -> Iterator[None]:
    """Let consecutive ``ast.walk`` calls over one module share its node list.

    For scanners that only read the tree but walk it once per question. Nodes
    come back in ``ast.walk``'s own order; only the latest module is held.
    """
    real_walk = ast.walk
    latest: tuple[ast.AST | None, list[ast.AST]] = (None, [])

    def walk(node: ast.AST) -> Iterator[ast.AST]:
        nonlocal latest
        if not isinstance(node, ast.Module):
            return real_walk(node)
        if latest[0] is not node:
            latest = (node, list(real_walk(node)))
        return iter(latest[1])

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ast, 'walk', walk)
        yield


class ImportTreesByPath(dict[Path, ast.Module]):
    """``third_party_dependency_modules(_trees=...)`` backed by import-only trees.

    That walk reads nothing but ``Import``/``ImportFrom`` nodes, which
    ``runtime_image_contracts._import_tree`` keeps in full (nested ones
    included), so both closure walks can share one parse of each module.
    """

    def __init__(self, import_tree: Callable[[Path, dict[str, ast.Module]], ast.Module]):
        super().__init__()
        self._import_tree = import_tree

    def get(self, path, default=None):
        return self._import_tree(path, SHARED_IMPORT_TREES)
