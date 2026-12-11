"""pushd custody rollback inventory: the marker on every token-map write and the 24 h zero gate."""

import ast
from pathlib import Path

from google.cloud import firestore
import pytest

from database.record_producer_marker import PUSHD_TOKENS_HELD, holds_pushd_token, pushd_marker_patch
from utils.batch_pipeline.record_pushd_rollback import pushd_rollback_ready

NOW = 2_000_000.0
HOUR = 3600.0
PUSHD = {'pod': 'pushd-a', 'process_started_at': 900, 'producer_engine': 'pushd'}
PUSHER = {'pod': 'pusher-a', 'process_started_at': 900}


def hourly(hours, *, count=0, pods=0, end=NOW - 60):
    return [{'captured_at': end - h * HOUR, 'count': count, 'pushd_pods': pods} for h in range(hours, -1, -1)]


FINAL = {'captured_at': NOW - 60, 'count': 0, 'pushd_pods': 0}


def ready(receipts, final=FINAL, replicas_zero=True):
    return pushd_rollback_ready(receipts, NOW, final, replicas_zero=replicas_zero)


def test_allowed_after_24h_zero_with_fresh_final_check():
    assert ready(hourly(24))


def test_denied_while_pushd_replicas_nonzero():
    assert not ready(hourly(30), replicas_zero=False)


def test_denied_when_any_receipt_lists_pushd_pod():
    receipts = hourly(30)
    receipts[-3]['pushd_pods'] = 1
    assert not ready(receipts)


def test_denied_on_receipt_gap_over_75_min():
    receipts = [r for r in hourly(30) if r['captured_at'] != NOW - 60 - 10 * HOUR]
    receipts = [r for r in receipts if r['captured_at'] != NOW - 60 - 11 * HOUR]
    assert not ready(receipts)
    assert ready(hourly(36)[:-1] + [hourly(36)[-1]])  # Hourly cadence alone is fine.


@pytest.mark.parametrize(
    'bad', [{'captured_at': NOW - 5 * HOUR}, {'captured_at': NOW - 5 * HOUR, 'count': True, 'pushd_pods': 0}, {}]
)
def test_denied_on_failed_or_stale_inventory(bad):
    assert not ready(hourly(30) + [bad])
    assert not ready(hourly(30, end=NOW - 2 * HOUR))  # The window must end within 75 min.
    assert not ready(hourly(30), final={**FINAL, 'captured_at': NOW - 11 * 60})
    assert not ready(hourly(30), final=None)


def test_denied_when_only_gauge_reads_zero():
    assert not ready([])


def test_nonzero_count_restarts_window():
    receipts = hourly(30)
    receipts[-20]['count'] = 2  # 19 h of zeros since: not yet 24 h.
    assert not ready(receipts)
    assert ready(hourly(50)[:20] + hourly(24))


def test_pushd_marker_set_in_the_same_patch_as_the_map():
    assert pushd_marker_patch({}, {'t': PUSHD}) == {PUSHD_TOKENS_HELD: True}


def test_python_clear_keeps_marker_while_pushd_token_remains():
    row = {PUSHD_TOKENS_HELD: True}
    assert pushd_marker_patch(row, {'d': PUSHD})[PUSHD_TOKENS_HELD] is True
    assert pushd_marker_patch(row, {'p': PUSHER})[PUSHD_TOKENS_HELD] is firestore.DELETE_FIELD
    assert pushd_marker_patch(row, {})[PUSHD_TOKENS_HELD] is firestore.DELETE_FIELD


def test_rows_without_pushd_tokens_are_written_exactly_as_before():
    assert pushd_marker_patch({}, {'p': PUSHER}) == {}
    assert pushd_marker_patch({'record_upload_sessions': {'p': PUSHER}}, {}) == {}
    assert not holds_pushd_token({'t': True, 'p': PUSHER, 'o': {**PUSHD, 'producer_engine': 'other'}})


BACKEND = Path(__file__).resolve().parents[2]
SESSIONS = 'record_upload_sessions'


def _marker_call(node):
    return isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'pushd_marker_patch'


def _writes(tree):
    """``(dict_or_assign, enclosing_function)`` for every token-map write in a module."""
    found = []

    def visit(node, function):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node
        if isinstance(node, ast.Dict) and any(isinstance(k, ast.Constant) and k.value == SESSIONS for k in node.keys):
            found.append((node, function))
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == SESSIONS
            for t in node.targets
        ):
            found.append((node, function))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(tree, None)
    return found


def test_every_upload_sessions_writer_uses_marker_helper():
    """A token-map write without the marker beside it would leave the rollback inventory stale."""
    offenders = []
    for root in ('database', 'utils', 'routers'):
        for path in sorted((BACKEND / root).rglob('*.py')):
            source = path.read_text()
            if SESSIONS not in source or path.name == 'record_producer_marker.py':
                continue
            for node, function in _writes(ast.parse(source)):
                if isinstance(node, ast.Dict):
                    covered = any(k is None and _marker_call(v) for k, v in zip(node.keys, node.values))
                else:
                    covered = function is not None and any(_marker_call(n) for n in ast.walk(function))
                if not covered:
                    offenders.append(f'{path.relative_to(BACKEND)}:{node.lineno}')
    assert offenders == []


def test_marker_guard_sees_every_known_writer():
    seen = set()
    for rel in (
        'database/record_audio.py',
        'database/record_custody_append.py',
        'database/record_partial.py',
        'utils/batch_pipeline/record_seal_nojob.py',
        'utils/batch_pipeline/record_seal_repair.py',
    ):
        if _writes(ast.parse((BACKEND / rel).read_text())):
            seen.add(rel)
    assert len(seen) == 5
