"""Structural test: the Twilio TwiML voice webhook offloads its blocking quota calls.

twiml_voice_webhook in routers/phone_calls.py is the async handler Twilio POSTs to when a VoIP call
starts, so it sits on the real-time call path. It reads the caller's verified number, snapshots
quota state, and reserves free-tier quota through synchronous helpers that touch Firestore/Redis.
This test parses the source (no import) and asserts those calls are routed through an awaited
run_blocking(db_executor, ...) and never called directly. The await check guards against a dangling
coroutine (offloaded but not awaited).
"""

import ast
from pathlib import Path

from tests.support.offload_ast import awaited_run_blocking_offloads, direct_calls

BACKEND_DIR = Path(__file__).resolve().parents[2]
PHONE_CALLS = BACKEND_DIR / 'routers' / 'phone_calls.py'
TARGET_FN = 'twiml_voice_webhook'
BLOCKING_CALLS = ('get_primary_phone_number', 'get_quota_snapshot', 'reserve_phone_call_quota')


def _load_function(name):
    tree = ast.parse(PHONE_CALLS.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.name == name:
            return node
    raise AssertionError(f'{name} not found in {PHONE_CALLS}')


def test_firestore_calls_are_not_called_directly():
    fn = _load_function(TARGET_FN)
    for callee in BLOCKING_CALLS:
        assert (
            direct_calls(fn, callee) == []
        ), f'{callee} is called directly in {TARGET_FN}; it must be offloaded via run_blocking'


def test_firestore_calls_are_offloaded_and_awaited():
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
                f'{target} is a Firestore call and must be offloaded on db_executor (Firestore/Redis '
                f'CRUD pool); found executor {executor}'
            )
