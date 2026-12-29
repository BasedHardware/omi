"""Keep policy pure and make every new caller an explicit contract change."""

import ast
import os
from pathlib import Path

from utils import cloud_admission

BACKEND = Path(__file__).resolve().parents[2]
ADAPTER = 'utils/subscription.py'
CALLERS = {
    ADAPTER,
    'routers/users.py',
    'routers/sync.py',
    'routers/stt.py',
    'routers/budget_choice.py',
    'routers/listen/runtime.py',  # tells an unread allowance from a used-up one
    'utils/batch_pipeline/go_native_record.py',
    'utils/batch_pipeline/go_paid_release.py',
    'utils/funded_processing.py',
    'utils/listen_session_bootstrap.py',
    'utils/stt_cap_dispatch.py',
    'utils/locked_content_recovery.py',
    'utils/conversations/paid_lock_recovery.py',
}


def test_only_adapter_calls_gate_and_only_known_consumers_use_adapter():
    for root, dirs, files in os.walk(BACKEND):
        # Prune excluded trees before enumerating every installed dependency.
        if Path(root) == BACKEND:
            dirs[:] = [d for d in dirs if not d.startswith('.') and d not in {'tests', 'testing', 'node_modules'}]
        for filename in files:
            if filename.endswith('.py'):
                _check_caller(Path(root) / filename)


def _check_caller(path):
    relative = path.relative_to(BACKEND)
    if path == Path(cloud_admission.__file__):
        return
    source = path.read_text()
    if not any(name in source for name in ('cloud_admission', 'admit_cloud', 'resolve_transcription_allowance')):
        return
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            assert (node.module or '').split('.')[-1] != 'cloud_admission' or str(relative) == ADAPTER, relative
        match node:
            case ast.Name(id=name) | ast.Attribute(attr=name) | ast.alias(name=name):
                symbol = name.split('.')[-1]
                if symbol in {'cloud_admission', 'admit_cloud'}:
                    assert str(relative) == ADAPTER, relative
                if symbol == 'resolve_transcription_allowance':
                    assert str(relative) in CALLERS, relative


def test_gate_has_no_io_clock_or_calendar_inputs():
    source = Path(cloud_admission.__file__).read_text()
    assert not any(word in source.lower() for word in ('month', 'rollover', 'period', 'strftime', 'getenv', '.now('))
    for node in ast.walk(ast.parse(source)):
        assert not isinstance(node, ast.Import)
        if isinstance(node, ast.ImportFrom):
            assert node.module in {'dataclasses', 'enum'} and not node.level
        if isinstance(node, ast.Attribute):
            assert node.attr != 'EXPLICIT_USER_CLICK'
