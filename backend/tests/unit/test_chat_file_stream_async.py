"""Structural test: the streaming chat-with-file path offloads its blocking Firestore read.

FileChatTool.process_chat_with_file_stream in utils/other/chat_file.py is an async method on the
chat-with-file streaming path. It read the attached files' metadata through the synchronous
chat_db.get_chat_files_desc (a Firestore read in database/chat.py), which blocks the event loop for
the duration of that call. This test parses the source (no import, so no heavy openai/PIL deps) and
asserts the read is routed through an awaited run_blocking(db_executor, chat_db.get_chat_files_desc, ...)
and never called directly. The await check guards against a dangling coroutine (offloaded but not awaited).
"""

import ast
from pathlib import Path

from tests.support.offload_ast import awaited_run_blocking_offloads, direct_calls

BACKEND_DIR = Path(__file__).resolve().parents[2]
CHAT_FILE = BACKEND_DIR / 'utils' / 'other' / 'chat_file.py'
TARGET_FN = 'process_chat_with_file_stream'
BLOCKING_CALL = 'get_chat_files_desc'


def _load_function(name):
    tree = ast.parse(CHAT_FILE.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.name == name:
            return node
    raise AssertionError(f'{name} not found in {CHAT_FILE}')


def test_files_read_is_not_called_directly():
    fn = _load_function(TARGET_FN)
    assert (
        direct_calls(fn, BLOCKING_CALL) == []
    ), f'{BLOCKING_CALL} is called directly in {TARGET_FN}; it must be offloaded via run_blocking'


def test_files_read_is_offloaded_and_awaited():
    fn = _load_function(TARGET_FN)
    targets = [target for _executor, target in awaited_run_blocking_offloads(fn)]
    assert BLOCKING_CALL in targets, (
        f'{BLOCKING_CALL} must be offloaded via an AWAITED run_blocking(db_executor, '
        f'chat_db.{BLOCKING_CALL}, ...); awaited run_blocking targets found: {targets}'
    )


def test_files_read_offload_uses_db_executor():
    fn = _load_function(TARGET_FN)
    pools = [executor for executor, target in awaited_run_blocking_offloads(fn) if target == BLOCKING_CALL]
    assert pools == ['db_executor'], (
        f'{BLOCKING_CALL} is a Firestore read and must be offloaded on db_executor (Firestore/Redis '
        f'CRUD pool); executors found: {pools}'
    )
