"""Collect only the files named on the pytest command line.

For every file argument, stock pytest lists the file's directory again and builds a
``Module`` node for each entry before it keeps the one that was asked for.
``tests/unit`` has about 3,500 entries, so each file argument cost about 0.46 s of CPU.
Every entry it drops was never requested, so this hook gives a directory exactly the
children that lead to a command-line argument.

A directory that is itself an argument, or lies inside one, keeps pytest's own listing.
``tests/conftest.py`` registers the hook. ``BACKEND_FAST_COLLECT=0`` turns it off.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from functools import partial
from pathlib import Path

import pytest


def _requested_children(directory: Path, initial_paths: Iterable[Path]) -> list[Path] | None:
    """Children of ``directory`` that lead to an argument; None when it must be listed in full."""
    children: set[Path] = set()
    for requested in initial_paths:
        if directory.is_relative_to(requested):
            return None
        if requested.is_relative_to(directory):
            children.add(directory / requested.relative_to(directory).parts[0])
    return sorted(children) or None


def _collect_requested(node: pytest.Directory, children: list[Path]) -> Iterator[pytest.Item | pytest.Collector]:
    """``Dir.collect``/``Package.collect`` over ``children``.

    pytest never applies ignore rules to a path named on the command line, or to its
    parents, so there is no ``pytest_ignore_collect`` call to repeat here.
    """
    for path in children:
        if path.is_dir():
            collector = node.ihook.pytest_collect_directory(path=path, parent=node)
            if collector is not None:
                yield collector
        elif path.is_file():
            yield from node.ihook.pytest_collect_file(file_path=path, parent=node)


@pytest.hookimpl(wrapper=True)
def pytest_collect_directory(path: Path, parent: pytest.Collector):
    # Keep the node pytest chose (Dir or Package): its type, setup and node id are unchanged.
    node = yield
    if os.environ.get('BACKEND_FAST_COLLECT', '1') == '0' or type(node) not in (pytest.Dir, pytest.Package):
        return node
    # Private, and set before collection starts. Without it, collection is pytest's own.
    children = _requested_children(path, getattr(parent.session, '_initialpaths', ()))
    if children is not None:
        node.collect = partial(_collect_requested, node, children)
    return node
