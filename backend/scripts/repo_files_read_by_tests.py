"""Find the repository paths that a Python module reads, from the literal parts it joins.

A path mentioned only as a string, such as an example in a table, does not count. The CI scope step
runs before dependencies are installed, so this module uses only the standard library.
"""

from __future__ import annotations

import ast
import functools
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

# Cheap test for a recursive scan before parsing. ast.walk is not one.
TREE_SCAN = re.compile(r"""\brglob\(|\bos\.walk\(|\bi?glob\([^)\n]*\*\*""")


@dataclass
class RepoReads:
    files: set[str] = field(default_factory=set)
    # Parents of variable filenames and roots of flat globs: only direct children count.
    folders: set[str] = field(default_factory=set)
    # (root, filename pattern) of recursive scans: a matching descendant counts, also one no longer on disk.
    trees: set[tuple[str, str]] = field(default_factory=set)

    def match(self, paths: set[str]) -> bool:
        return any(
            path in self.files
            or path.rpartition('/')[0] in self.folders
            or any(
                path.startswith(f'{root}/') and fnmatchcase(path.rpartition('/')[2], pattern)
                for root, pattern in self.trees
            )
            for path in paths
        )


@functools.lru_cache(maxsize=None)
def repo_reads(source: str, module: str = '') -> RepoReads:
    """`module` is the path inside backend/. It resolves roots such as `Path(__file__).parents[3]`."""
    reads = RepoReads()
    # A name holds every path it can stand for: a loop over a literal list has several.
    names: dict[str, set[str]] = {}
    literal_paths: set[str] = set()
    unbounded: set[str] = set()

    def parents(paths: set[str], levels: int) -> set[str]:
        parts = [path.split('/') for path in paths]
        return {'/'.join(part[:-levels]) for part in parts if part != [''] and len(part) >= levels}

    def product(left: set[str], right: set[str]) -> set[str]:
        # An unknown left side is a root imported from another module.
        return {f'{a}/{b}' if a else b for a in left or {''} for b in right}

    def paths(node: ast.expr) -> set[str]:
        """The paths an expression can stand for. Empty when unknown, {''} for the repository root."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value.strip('/')}
        if isinstance(node, ast.Name):
            return {f'backend/{module}'} if node.id == '__file__' and module else names.get(node.id, set())
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return set().union(*map(paths, node.elts))
        if isinstance(node, ast.Attribute) and node.attr == 'parent':
            return parents(paths(node.value), 1)
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == 'parents':
            if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int):
                return parents(paths(node.value.value), node.slice.value + 1)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return product(paths(node.left), paths(node.right))
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
            if name in {'Path', 'str', 'sorted'} and node.args:
                return paths(node.args[0])
            if name in {'resolve', 'absolute'} and isinstance(node.func, ast.Attribute):
                return paths(node.func.value)
            if name in {'join', 'joinpath'} and node.args and isinstance(node.func, ast.Attribute):
                parts = [paths(arg) for arg in node.args]
                if name == 'joinpath':
                    parts.insert(0, paths(node.func.value))
                if all(parts[1:]):
                    result = parts[0]
                    for part in parts[1:]:
                        result = product(result, part)
                    return result
        return set()

    def bind(target: ast.expr, value: set[str]) -> None:
        if isinstance(target, ast.Name):
            if value:
                names[target.id] = value
            else:
                names.pop(target.id, None)

    class Reader(ast.NodeVisitor):
        def generic_visit(self, node: ast.AST) -> None:
            # The standard walk without the nodes that hold no path. They are half of a tree.
            for name in node._fields:
                value = getattr(node, name, None)
                for child in value if isinstance(value, list) else (value,):
                    if isinstance(child, ast.AST) and not isinstance(child, (ast.Name, ast.expr_context, ast.operator)):
                        self.visit(child)

        def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            nonlocal names
            outer = names
            names = outer.copy()
            self.generic_visit(node)
            names = outer

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_arg(self, node: ast.arg) -> None:
            names.pop(node.arg, None)

        def visit_Constant(self, node: ast.Constant) -> None:
            if isinstance(node.value, str) and re.fullmatch(r'/?[\w.+-]+(?:/[\w.+-]+)+/?', node.value):
                literal_paths.add(node.value.strip('/'))

        def visit_Assign(self, node: ast.Assign) -> None:
            # Resolve the right side before replacing a binding, including root = root / 'lib'.
            self.visit(node.value)
            for target in node.targets:
                bind(target, paths(node.value))

        def visit_For(self, node: ast.For) -> None:
            bind(node.target, paths(node.iter))
            self.generic_visit(node)

        def visit_comprehension(self, node: ast.comprehension) -> None:
            bind(node.target, paths(node.iter))
            self.generic_visit(node)

        def comprehend(self, node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp) -> None:
            # The loops come after the expression they feed.
            for loop in node.generators:
                self.visit(loop)
            self.generic_visit(node)

        visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = comprehend

        def visit_Call(self, node: ast.Call) -> None:
            if isinstance(node.func, ast.Attribute):
                name, library = node.func.attr, getattr(node.func.value, 'id', '')
                owner = paths(node.func.value)
                first = paths(node.args[0]) if node.args else set()
                recursive = name in {'glob', 'iglob'} and any('**' in pattern for pattern in first)
                # An unknown pattern, such as f'*{suffix}', can match any file.
                filenames = {path.rpartition('/')[2] or '*' for path in first} if library != 'os' else set()
                filenames = {'*' if filename == '**' else filename for filename in filenames} or {'*'}
                # Select the reader even for removed fixtures that no longer match on disk.
                if name == 'rglob' or recursive or (library, name) == ('os', 'walk'):
                    roots = {path.split('**')[0].strip('/') for path in first} if library in {'os', 'glob'} else owner
                    # A scan of the whole repository has its own check in .github/checks-manifest.yaml.
                    reads.trees |= {(root, filename) for root in roots if root for filename in filenames}
                    if not roots:
                        unbounded.update(filenames)
                elif name == 'glob':
                    reads.folders |= {path for path in owner if '/' in path}
                elif name in {'join', 'joinpath'}:
                    reads.files |= paths(node)
            self.generic_visit(node)

        def visit_BinOp(self, node: ast.BinOp) -> None:
            if isinstance(node.op, ast.Div) and paths(node.right):
                reads.files |= paths(node)
            left: ast.expr = node
            while isinstance(left, ast.BinOp) and isinstance(left.op, ast.Div):
                # The start of a longer path is not itself read, unless a variable name follows it.
                if not paths(left.right):
                    reads.folders |= {path for path in paths(left.left) if '/' in path}
                self.visit(left.right)
                left = left.left
            if isinstance(left, ast.BinOp):
                self.generic_visit(left)
            else:
                self.visit(left)

    Reader().visit(ast.parse(source))
    # A scan can start at a value from elsewhere. Then any path this module names can be its root.
    roots = {path for path in reads.files | literal_paths if '/' in path}
    reads.trees |= {(root, filename) for root in roots for filename in unbounded}
    return reads


def module_reference(module: str) -> Callable[[str], bool]:
    """Tells whether a source loads this backend file (for example tests/support/x.py), by import or by path."""
    dotted = module.removesuffix('.py').removesuffix('/__init__').replace('/', '.')
    name = dotted.rpartition('.')[2]
    parent, _, stem = (re.escape(part) for part in dotted.rpartition('.'))
    forms = [
        rf'^[ \t]*(?:import|from)[ \t]+{re.escape(dotted)}\b',
        rf'^[ \t]*from[ \t]+(?:{parent}|\.+)[ \t]+import[ \t]+(?:\([^)]*|[^\n(]*)\b{stem}\b',
        rf'^[ \t]*from[ \t]+\.+{stem}[ \t]+import\b',
    ]
    if not module.endswith('/__init__.py'):
        forms.append(rf"""['"/]{re.escape(module.rpartition('/')[2])}['"]""")
    search = re.compile('|'.join(forms), re.MULTILINE).search
    # Every form contains the name. The substring test skips the regex for almost all sources.
    return lambda source: name in source and search(source) is not None
