"""Conversation visibility gates must keep the quarantine and deletion-tombstone checks.

Three fixes in one week restored a check a visibility gate had dropped:

- bbea7080250 (#28822, pre-fix tree 99d3c5a34a6): pre-pairing quarantined audio reached Home
  because the visibility predicates never called ``is_pre_pairing_quarantined`` and the
  field projections feeding them never read ``pre_pairing_quarantined``.
- bfeeda10afc (#29027, pre-fix tree 47bf99e13d2): a conversation whose delete wrote its
  tombstone but kept its row still served its public share link and shared chat.
- 826f99a4fbc (#28716, pre-fix tree 72336307c97): held audio of a deleted conversation
  surfaced as a 500 instead of a 404 because ``BatchPrivacyReason.CONVERSATION_DELETED``
  was not handled.

Each named gate must still reference its check, and a projection in the listed modules
that reads ``home_hidden`` must also read ``pre_pairing_quarantined``: the predicate can
only refuse a quarantined row whose quarantine field was fetched. Renaming a gate fails
this check until the contract below names the new function.
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
QUARANTINE_CALL = 'is_pre_pairing_quarantined'
QUARANTINE_FIELD = 'pre_pairing_quarantined'
HOME_HIDDEN_FIELD = 'home_hidden'
TOMBSTONE_CALL = 'is_deleted'
DELETED_REASON = 'CONVERSATION_DELETED'

# (path, function qualname, name it must reference, incident)
GATES: tuple[tuple[str, str, str, str], ...] = (
    ('backend/database/conversations.py', 'is_visible_conversation', QUARANTINE_CALL, '#28822'),
    ('backend/database/conversations.py', '_Scout.hidden', QUARANTINE_CALL, '#28822'),
    ('backend/database/home_visibility_index.py', 'visible', QUARANTINE_CALL, '#28822'),
    ('backend/utils/conversations/shared_chat.py', 'resolve_shared_public_conversation', TOMBSTONE_CALL, '#29027'),
    ('backend/routers/conversations.py', 'get_shared_conversation_by_id', TOMBSTONE_CALL, '#29027'),
    ('backend/routers/screen_frames.py', 'get_shared_conversation_screenshots', TOMBSTONE_CALL, '#29027'),
    ('backend/utils/sync/held_local_replay.py', 'fetch_held_unit_audio', DELETED_REASON, '#28716'),
)

# Modules whose field projections feed the visibility predicates (#28822 widened each).
# home_visibility_index.FLAGS is not listed: it names the stamped index flags, and that
# module's quarantine check is its ``visible`` gate above.
PROJECTION_MODULES: tuple[str, ...] = (
    'backend/database/conversations.py',
    'backend/database/home_feed.py',
    'backend/database/conversation_visibility_counts.py',
    'backend/database/mcp_read_queries.py',
)


def _functions(tree: ast.Module) -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found[prefix + child.name] = child
            elif isinstance(child, ast.ClassDef):
                visit(child, f'{prefix}{child.name}.')

    visit(tree, '')
    return found


def _references(node: ast.AST, name: str) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id == name:
            return True
        if isinstance(child, ast.Attribute) and child.attr == name:
            return True
    return False


def gate_findings(path: str, source: str, gates=GATES) -> list[str]:
    functions = _functions(ast.parse(source))
    problems = []
    for gate_path, qualname, required, incident in gates:
        if gate_path != path:
            continue
        function = functions.get(qualname)
        if function is None:
            problems.append(
                f'{path}: visibility gate {qualname} is missing; if it moved, update GATES in '
                'backend/scripts/check_conversation_visibility_contract.py'
            )
        elif not _references(function, required):
            problems.append(
                f'{path}:{function.lineno}: {qualname} no longer references {required} ({incident} regression)'
            )
    return problems


def projection_findings(path: str, source: str) -> list[str]:
    problems = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.Set, ast.List, ast.Tuple)):
            continue
        fields = {elt.value for elt in node.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)}
        if HOME_HIDDEN_FIELD in fields and QUARANTINE_FIELD not in fields:
            problems.append(
                f'{path}:{node.lineno}: field projection reads {HOME_HIDDEN_FIELD!r} without '
                f'{QUARANTINE_FIELD!r}; the visibility predicate cannot refuse a quarantined row it did not fetch'
            )
    return problems


def run(root: Path) -> list[str]:
    problems: list[str] = []
    for path in sorted({gate[0] for gate in GATES} | set(PROJECTION_MODULES)):
        file = root / path
        if not file.is_file():
            problems.append(f'{path}: missing; update backend/scripts/check_conversation_visibility_contract.py')
            continue
        source = file.read_text(encoding='utf-8')
        problems.extend(gate_findings(path, source))
        if path in PROJECTION_MODULES:
            problems.extend(projection_findings(path, source))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', type=Path, default=REPO_ROOT, help='repository root to scan')
    args = parser.parse_args(argv)
    problems = run(args.root)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f'conversation visibility contract: {len(problems)} problem(s)', file=sys.stderr)
        return 1
    print('conversation visibility contract: ok')
    return 0


if __name__ == '__main__':
    sys.exit(main())
