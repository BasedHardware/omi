"""Structural test: the speaker-sample migrations offload their blocking Firestore calls.

migrate_person_samples_v1_to_v2 and migrate_person_samples_v2_to_v3 in
utils/speaker_sample_migration.py are async helpers. They offload their storage, embedding,
and person-record Firestore reads/writes (users_db.get_person and
users_db.update_person_speech_samples_after_migration in database/users.py) via
run_blocking(db_executor, ...). A sync Firestore call on the loop blocks it for the duration
of the call, stalling health checks and every other connection sharing the loop. This test
parses the source (no import) and asserts each of those calls is routed through an awaited
run_blocking(db_executor, ...) and never called directly. The await check guards against a
dangling coroutine (offloaded but not awaited).
"""

import ast
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
MIGRATION = BACKEND_DIR / 'utils' / 'speaker_sample_migration.py'

_USERS_DB_CALLS = (
    'get_person',
    'update_person_speech_samples_after_migration',
)
_NON_TRANSACTIONAL_USERS_DB_CALLS = (
    'clear_person_speaker_embedding',
    'update_person_speech_samples_version',
)
TARGETS = {
    'migrate_person_samples_v1_to_v2': _USERS_DB_CALLS,
    'migrate_person_samples_v2_to_v3': _USERS_DB_CALLS,
}


def _load_function(name):
    tree = ast.parse(MIGRATION.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.name == name:
            return node
    raise AssertionError(f'{name} not found in {MIGRATION}')


def _ref_name(node):
    """Name for an ast.Name (.id) or ast.Attribute (.attr); None otherwise."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _direct_calls(fn_node, callee):
    return [n for n in ast.walk(fn_node) if isinstance(n, ast.Call) and _ref_name(n.func) == callee]


def _awaited_run_blocking_offloads(fn_node):
    """Yield (executor_name, target_name) for each AWAITED run_blocking(executor, target, ...) call.

    Only awaited calls count: a bare run_blocking(...) without await is a dangling coroutine that
    never runs, so the offload would silently do nothing.
    """
    for node in ast.walk(fn_node):
        if not isinstance(node, ast.Await):
            continue
        call = node.value
        if not isinstance(call, ast.Call) or _ref_name(call.func) != 'run_blocking':
            continue
        if len(call.args) >= 2:
            yield _ref_name(call.args[0]), _ref_name(call.args[1])


def test_users_db_calls_are_not_called_directly():
    for fn_name, blocking in TARGETS.items():
        fn = _load_function(fn_name)
        for callee in (*blocking, *_NON_TRANSACTIONAL_USERS_DB_CALLS):
            assert (
                _direct_calls(fn, callee) == []
            ), f'{callee} is called directly in {fn_name}; it must be offloaded via run_blocking'
        offloaded_targets = [target for _executor, target in _awaited_run_blocking_offloads(fn)]
        for legacy_callee in _NON_TRANSACTIONAL_USERS_DB_CALLS:
            assert legacy_callee not in offloaded_targets, (
                f'{legacy_callee} is non-transactional and must not be used in {fn_name}; '
                f'use update_person_speech_samples_after_migration instead'
            )


def test_users_db_calls_are_offloaded_and_awaited():
    for fn_name, blocking in TARGETS.items():
        fn = _load_function(fn_name)
        targets = [target for _executor, target in _awaited_run_blocking_offloads(fn)]
        for callee in blocking:
            assert callee in targets, (
                f'{callee} must be offloaded via an AWAITED run_blocking(db_executor, {callee}, ...) '
                f'in {fn_name}; awaited run_blocking targets found: {targets}'
            )


def test_offloads_use_db_executor():
    for fn_name in TARGETS:
        fn = _load_function(fn_name)
        for executor, target in _awaited_run_blocking_offloads(fn):
            if target in _USERS_DB_CALLS:
                assert executor == 'db_executor', (
                    f'{target} is a Firestore call and must be offloaded on db_executor (Firestore/Redis '
                    f'CRUD pool); found executor {executor} in {fn_name}'
                )
