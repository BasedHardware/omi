#!/usr/bin/env python3
"""Require an exact module and operation inventory of conversation readers.

--inventory lists the references, including callables passed to executors. The
registry documents where disclosure is enforced, not an exemption from it.
"""

import argparse
import ast
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / 'backend/docs/conversations-v3-readers.json'
POLICIES = {'conversations', 'both', 'storage', 'operator'}
DISCLOSURES = {'shared_read_rule', 'storage_metadata_only', 'operator_private', 'export_reader', 'retiring'}
READERS = {
    '_chat_views',
    'get_mcp_conversation_cards',
    'get_mcp_conversation_cards_page',
    'get_mcp_conversation_ingest_page',
    'get_conversation_ids',
    'get_conversations_from',
    'get_newest_conversation',
    'get_first_conversations',
    'iter_conversations_seen',
    'get_shared_speech_snapshot',
    'get_conversation_screen_frames',
    'get_conversation_screen_frame_doc',
    'get_conversations',
    'get_conversations_to_id',
    'get_conversations_without_photos',
    'get_conversations_count',
    'get_conversations_finished_after',
    'get_conversations_in_folder',
    'get_conversations_to_migrate',
    'get_home_hybrid_conversations',
    'search_conversations',
    'read_transcript_search_page',
    'get_conversation',
    'get_conversation_for_capture_check',
    'get_conversation_raw_snapshot',
    'get_conversations_by_id',
    'get_conversations_by_id_without_photos',
    '_get_conversations_by_id',
    '_get_conversation_with_photos',
    'get_mcp_conversations_by_id',
    'get_sync_redirected_conversation',
    'get_public_shared_conversation_bounded',
    'get_closest_conversation_to_timestamps',
    'get_closest_fenced_conversation_to_timestamps',
    'get_last_completed_conversation',
    'get_conversation_photos',
    'get_conversation_transcripts_by_model',
    'iter_all_conversation_photos',
    'iter_all_conversations',
    'get_in_progress_conversation',
    'get_processing_conversations',
    'user_conversations',
}
FIRESTORE = {'collection', 'collection_group', 'document'}
OPERATIONS = READERS | FIRESTORE


def _paths(node, constants):
    if isinstance(node, ast.Name):
        if node.id in constants:
            yield constants[node.id]
        elif node.id in ('conversations_collection', 'CONVERSATIONS_COLLECTION'):
            yield 'conversations'
    elif isinstance(node, ast.Attribute):
        if node.attr in ('conversations_collection', 'CONVERSATIONS_COLLECTION'):
            yield 'conversations'
        elif ast.unparse(node) in constants:
            yield constants[ast.unparse(node)]
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {'format', 'join'}:
        yield from _paths(node.func.value, constants)
        for arg in node.args:
            yield from _paths(arg, constants)
    elif isinstance(node, (ast.JoinedStr, ast.BinOp, ast.List, ast.Tuple, ast.FormattedValue)):
        for child in ast.iter_child_nodes(node):
            yield from _paths(child, constants)


def _callable(node, aliases):
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'getattr':
        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            return node.args[1].value
    return None


def _operations(tree, exports):
    aliases = {}
    constants = {}
    nodes = list(ast.walk(tree))
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            for item in node.names:
                local = item.asname or item.name
                if item.name in OPERATIONS:
                    aliases[local] = item.name
                if item.name in ('conversations_collection', 'CONVERSATIONS_COLLECTION'):
                    constants[local] = 'conversations'
                module = node.module or ''
                if item.name in exports.get(module, {}):
                    constants[local] = exports[module][item.name]
                for name, value in exports.get(module + '.' + item.name, {}).items():
                    constants[local + '.' + name] = value
        if isinstance(node, ast.Import):
            for item in node.names:
                for name, value in exports.get(item.name, {}).items():
                    constants[(item.asname or item.name) + '.' + name] = value
    for node in nodes:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if not isinstance(target, ast.Name):
                    continue
                method = _callable(node.value, aliases)
                if method in FIRESTORE:
                    aliases[target.id] = method
                for value in _paths(node.value, constants):
                    if {'conversations', 'photos'}.intersection(value.split('/')):
                        constants[target.id] = value
                        break
    for node in nodes:
        if isinstance(node, ast.Attribute) and node.attr in READERS and isinstance(node.ctx, ast.Load):
            yield node.attr, node.lineno
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and aliases.get(node.id) in READERS:
            yield aliases[node.id], node.lineno
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in READERS and node.func.id not in aliases:
                yield node.func.id, node.lineno
            if (method := _callable(node, aliases)) in READERS:
                yield method, node.lineno
            name = _callable(node.func, aliases)
            if name not in FIRESTORE:
                continue
            args = [*node.args, *(kw.value for kw in node.keywords)]
            parts = {item for arg in args for path in _paths(arg, constants) for item in path.split('/')}
            if 'photos' in parts:
                yield 'photos', node.lineno
            if 'conversations' in parts:
                yield 'document_path' if name == 'document' else name, node.lineno


def references(root=ROOT):
    backend = root / 'backend'
    paths = []
    for directory, dirs, files in os.walk(backend):
        dirs[:] = [
            d for d in dirs if not d.startswith('.') and d not in {'node_modules', 'tests', 'testing', '__pycache__'}
        ]
        paths.extend(Path(directory) / name for name in files if name.endswith('.py'))
    exports = {}
    for path in paths:
        source = path.read_text()
        if not any(word in source for word in ('conversations', 'photos')):
            continue
        module = '.'.join(path.relative_to(backend).with_suffix('').parts)
        for node in ast.parse(source, filename=str(path)).body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant):
                value = node.value.value
                if isinstance(value, str) and {'conversations', 'photos'}.intersection(value.split('/')):
                    for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                        if isinstance(target, ast.Name):
                            exports.setdefault(module, {})[target.id] = value
    for path in sorted(paths):
        relative = path.relative_to(backend)
        if relative.as_posix() == 'scripts/check_conversation_readers.py':
            continue
        source = path.read_text()
        if not any(
            word in source.lower()
            for word in ('conversation', 'collection', 'document', 'photos', '_chat_views', 'getattr')
        ):
            continue
        for operation, line in _operations(ast.parse(source, filename=str(relative)), exports):
            yield path.relative_to(root).as_posix(), operation, line


def check(registry, *, root=ROOT, inventory=False):
    errors = []
    seen = set()
    count = 0
    for path, operation, line in references(root):
        key = path + ':' + operation
        rule = registry.get(key)
        seen.add(key)
        count += 1
        if (
            not isinstance(rule, dict)
            or not isinstance(rule.get('policy'), str)
            or rule.get('policy') not in POLICIES
            or not isinstance(rule.get('disclosure'), str)
            or rule.get('disclosure') not in DISCLOSURES
            or not isinstance(rule.get('reason'), str)
            or not rule['reason'].strip()
        ):
            errors.append(f'{path}:{line} unclassified {operation} (check policy, disclosure and reason)')
        elif inventory:
            print(f'{path}:{line} {operation}: {rule["policy"]} / {rule["disclosure"]} — {rule["reason"]}')
    errors.extend(f'{key} stale reader' for key in sorted(registry.keys() - seen))
    if errors:
        print('\n'.join(errors))
        return 1
    print(f'PASS: {count} conversation reader references classified ({len(seen)} entries)')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory', action='store_true')
    args = parser.parse_args()
    return check(json.loads(REGISTRY.read_text()), inventory=args.inventory)


if __name__ == '__main__':
    raise SystemExit(main())
