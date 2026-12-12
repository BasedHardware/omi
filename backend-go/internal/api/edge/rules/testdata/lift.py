"""What every vector generator here shares: lifting pure Python definitions out of a source
file by name, so nothing imports Redis or Firestore, and writing a vector file."""

import ast
import json
import pathlib
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[6]
OUT = pathlib.Path(__file__).resolve().parent


def lift(path: str, names: set[str], namespace: dict[str, Any]) -> None:
    """Execute the named top-level definitions and assignments of one source file."""
    tree = ast.parse((ROOT / path).read_text())
    keep: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names:
            keep.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in node.targets):
            keep.append(node)
    found = {getattr(n, 'name', None) or n.targets[0].id for n in keep}  # type: ignore[attr-defined]
    missing = names - found
    if missing:
        raise SystemExit(f'{path}: not found: {sorted(missing)}')
    exec(compile(ast.Module(body=keep, type_ignores=[]), path, 'exec'), namespace)


def write(name: str, rows: Any) -> None:
    (OUT / name).write_text(json.dumps(rows, indent=1, sort_keys=True) + '\n')
