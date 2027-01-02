"""Reuse the selector's import graph across pytest processes.

Building the graph parses every backend module (~6,200 files, tens of CPU
seconds), and the unit runner starts many processes that each need it. The
first process builds it for real and stores the edges in pytest's own
per-checkout cache directory; later ones load them.

The file name is a digest of every input: the interpreter version, the graph
builder's source, and the path and content of every backend module. Any edit
changes the digest, so a stale graph cannot be loaded.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from scripts import backend_import_graph as graph_module

_KEEP_ENTRIES = 4


def _inputs_digest(backend_dir: Path) -> str:
    digest = hashlib.sha256(sys.version.encode())
    digest.update(Path(graph_module.__file__).read_bytes())
    for root, dirs, files in os.walk(backend_dir):
        # The builder's own pruning rule, from the builder's own constant.
        dirs[:] = sorted(d for d in dirs if d not in graph_module.SKIP_DIR_NAMES and not d.startswith('.'))
        for name in sorted(files):
            path = Path(root, name)
            relative = path.relative_to(backend_dir).as_posix()
            # The builder's own rule for which files are modules.
            if graph_module.module_name_for(relative) is None:
                continue
            content = path.read_bytes()
            digest.update(f'\0{relative}\0{len(content)}\0'.encode())
            digest.update(content)
    return digest.hexdigest()


def _load(path: Path, backend_dir: Path) -> graph_module.ImportGraph | None:
    try:
        data = json.loads(path.read_bytes())
        modules = data['modules']
        return graph_module.ImportGraph(
            backend_dir=backend_dir,
            modules=modules,
            path_modules={relative: module for module, relative in modules.items()} | data['shadowed_paths'],
            importers={module: set(names) for module, names in data['importers'].items()},
            lazy_importers={module: set(names) for module, names in data['lazy_importers'].items()},
            unparseable=set(data['unparseable']),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None  # Absent or damaged: build it again.


def _store(path: Path, graph: graph_module.ImportGraph) -> None:
    data = {
        'modules': graph.modules,
        # ``pkg.py`` beside ``pkg/__init__.py`` gives two paths for one module name.
        'shadowed_paths': {
            relative: module for relative, module in graph.path_modules.items() if graph.modules[module] != relative
        },
        'importers': {module: sorted(names) for module, names in graph.importers.items()},
        'lazy_importers': {module: sorted(names) for module, names in graph.lazy_importers.items()},
        'unparseable': sorted(graph.unparseable),
    }
    try:
        # Concurrent runners may store the same graph: publish it atomically.
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as handle:
            json.dump(data, handle)
        os.replace(handle.name, path)
        entries = sorted(path.parent.glob('*.json'), key=lambda entry: entry.stat().st_mtime, reverse=True)
        for stale in entries[_KEEP_ENTRIES:]:
            stale.unlink(missing_ok=True)
    except OSError:
        pass  # A read-only or full disk only costs the reuse.


def warm_selector_graph(backend_dir: Path, cache_dir: Path | None) -> graph_module.ImportGraph:
    """``cached_import_graph(backend_dir).warm()``, reusing another process's parse."""
    key = str(Path(backend_dir).resolve())
    if cache_dir is not None and key not in graph_module._GRAPH_CACHE:
        path = cache_dir / f'{_inputs_digest(backend_dir)}.json'
        graph = _load(path, Path(backend_dir))
        if graph is None:
            _store(path, graph_module.cached_import_graph(backend_dir))
        else:
            graph_module._GRAPH_CACHE[key] = graph
    return graph_module.cached_import_graph(backend_dir).warm()
