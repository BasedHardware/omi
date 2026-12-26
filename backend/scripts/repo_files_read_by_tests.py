"""Find literal paths joined by backend tests, including paths built through named directories.

A path mentioned only as a string, such as an example in a table, does not count. The CI scope step
runs before dependencies are installed, so this module uses only the standard library.
"""

from __future__ import annotations

import ast


def named_paths(source: str) -> tuple[set[str], set[str]]:
    """(files, directories) a module joins from literals. Directories include glob roots and parents of variable filenames."""
    names: dict[str, str] = {}
    files: set[str] = set()
    folders: set[str] = set()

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

    class Reader(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            nonlocal names
            outer = names
            names = outer.copy()
            self.generic_visit(node)
            names = outer

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_arg(self, node: ast.arg) -> None:
            names.pop(node.arg, None)

        def visit_Assign(self, node: ast.Assign) -> None:
            # Resolve the right side before replacing a binding, including root = root / 'lib'.
            self.visit(node.value)
            path = joined(node.value) if isinstance(node.value, (ast.BinOp, ast.Name)) else None
            for target in node.targets:
                if isinstance(target, ast.Name):
                    if path:
                        names[target.id] = path
                    else:
                        names.pop(target.id, None)

        def visit_Call(self, node: ast.Call) -> None:
            # Select the reader even for removed fixtures that no longer match on disk.
            if isinstance(node.func, ast.Attribute) and node.func.attr == 'glob':
                if (folder := joined(node.func.value)) and '/' in folder:
                    folders.add(folder)
            self.generic_visit(node)

        def visit_BinOp(self, node: ast.BinOp) -> None:
            if isinstance(node.op, ast.Div):
                if path := joined(node):
                    files.add(path)
                elif joined(node.right) is None and (parent := joined(node.left)) and '/' in parent:
                    folders.add(parent)
            self.generic_visit(node)

    Reader().visit(ast.parse(source))
    return files, folders
