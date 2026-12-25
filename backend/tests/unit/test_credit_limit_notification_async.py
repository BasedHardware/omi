"""Structural test: the credit-limit notification offloads its blocking Redis calls.

send_credit_limit_notification in utils/notifications.py is an async helper. It read and wrote the
notification dedup state through the synchronous has_credit_limit_notification_been_sent and
set_credit_limit_notification_sent (Redis calls in database/redis_db.py), which block the event loop
for the duration of each call. This test parses the source (no import) and asserts both are routed
through an awaited run_blocking(db_executor, ...) and never called directly. The await check guards
against a dangling coroutine (offloaded but not awaited).
"""

import ast
from pathlib import Path

from tests.support.offload_ast import awaited_run_blocking_offloads, direct_calls

BACKEND_DIR = Path(__file__).resolve().parents[2]
NOTIFICATIONS = BACKEND_DIR / 'utils' / 'notifications.py'
TARGET_FN = 'send_credit_limit_notification'
BLOCKING_CALLS = ('has_credit_limit_notification_been_sent', 'set_credit_limit_notification_sent')


def _load_function(name):
    tree = ast.parse(NOTIFICATIONS.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.name == name:
            return node
    raise AssertionError(f'{name} not found in {NOTIFICATIONS}')


def test_redis_calls_are_not_called_directly():
    fn = _load_function(TARGET_FN)
    for callee in BLOCKING_CALLS:
        assert (
            direct_calls(fn, callee) == []
        ), f'{callee} is called directly in {TARGET_FN}; it must be offloaded via run_blocking'


def test_redis_calls_are_offloaded_and_awaited():
    fn = _load_function(TARGET_FN)
    targets = [target for _executor, target in awaited_run_blocking_offloads(fn)]
    for callee in BLOCKING_CALLS:
        assert callee in targets, (
            f'{callee} must be offloaded via an AWAITED run_blocking(db_executor, {callee}, ...); '
            f'awaited run_blocking targets found: {targets}'
        )


def test_offloads_use_db_executor():
    fn = _load_function(TARGET_FN)
    for executor, target in awaited_run_blocking_offloads(fn):
        if target in BLOCKING_CALLS:
            assert executor == 'db_executor', (
                f'{target} is a Redis call and must be offloaded on db_executor (Firestore/Redis '
                f'CRUD pool); found executor {executor}'
            )
