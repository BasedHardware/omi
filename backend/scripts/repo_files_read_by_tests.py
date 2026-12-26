"""Find literal paths joined by backend tests, including paths built through named directories.

A path mentioned only as a string, such as an example in a table, does not count. The CI scope step
runs before dependencies are installed, so this module uses only the standard library.
"""

from __future__ import annotations

import ast


def named_paths(source: str) -> tuple[set[str], set[str]]:
    """(files, directories) a module joins from literals. A directory is one that is joined with a variable."""
    tree = ast.parse(source)
    names: dict[str, str] = {}

    def joined(node: ast.expr) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value.strip('/')
        if isinstance(node, ast.Name):
            return names.get(node.id)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left, right = joined(node.left), joined(node.right)
            if right is not None:
                return right if left is None else f'{left}/{right}'
        return None

    joins = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.BinOp):
            path = joined(node.value)
            for target in node.targets:
                if path and isinstance(target, ast.Name):
                    names[target.id] = path
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            joins.append(node)
    files = {path for node in joins if (path := joined(node))}
    folders = {path for node in joins if joined(node.right) is None and (path := joined(node.left)) and '/' in path}
    return files, folders
