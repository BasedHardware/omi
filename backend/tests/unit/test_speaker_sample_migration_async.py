"""Structural test: the speaker-sample migrations offload their blocking Firestore calls.

migrate_person_samples_v1_to_v2 and migrate_person_samples_v2_to_v3 in
utils/speaker_sample_migration.py are async helpers. They already offload their storage and embedding
work to run_blocking, but the person-record reads and writes still went through the synchronous
users_db.get_person / clear_person_speaker_embedding / update_person_speech_samples_version /
update_person_speech_samples_after_migration (Firestore calls in database/users.py) directly on the
event loop. A sync Firestore call on the loop blocks it for the duration of the call, stalling health
checks and every other connection sharing the loop. This test parses the source (no import) and asserts
each of those calls is routed through an awaited run_blocking(db_executor, ...) and never called
directly. The await check guards against a dangling coroutine (offloaded but not awaited).
"""

import ast
from pathlib import Path

from tests.support.offload_ast import awaited_run_blocking_offloads, direct_calls

BACKEND_DIR = Path(__file__).resolve().parents[2]
MIGRATION = BACKEND_DIR / 'utils' / 'speaker_sample_migration.py'

_USERS_DB_CALLS = (
    'get_person',
    'clear_person_speaker_embedding',
    'update_person_speech_samples_version',
    'update_person_speech_samples_after_migration',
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


def test_users_db_calls_are_not_called_directly():
    for fn_name, blocking in TARGETS.items():
        fn = _load_function(fn_name)
        for callee in blocking:
            assert (
                direct_calls(fn, callee) == []
            ), f'{callee} is called directly in {fn_name}; it must be offloaded via run_blocking'


def test_users_db_calls_are_offloaded_and_awaited():
    for fn_name, blocking in TARGETS.items():
        fn = _load_function(fn_name)
        targets = [target for _executor, target in awaited_run_blocking_offloads(fn)]
        for callee in blocking:
            assert callee in targets, (
                f'{callee} must be offloaded via an AWAITED run_blocking(db_executor, {callee}, ...) '
                f'in {fn_name}; awaited run_blocking targets found: {targets}'
            )


def test_offloads_use_db_executor():
    for fn_name in TARGETS:
        fn = _load_function(fn_name)
        for executor, target in awaited_run_blocking_offloads(fn):
            if target in _USERS_DB_CALLS:
                assert executor == 'db_executor', (
                    f'{target} is a Firestore call and must be offloaded on db_executor (Firestore/Redis '
                    f'CRUD pool); found executor {executor} in {fn_name}'
                )
