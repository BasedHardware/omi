"""Unit tests for ghost connection prevention in the pusher WebSocket handler.

The root cause of the memory leak: when a background task (GCS upload, webhook,
diarizer call) hangs after the WebSocket disconnects, asyncio.gather() for all
5 main tasks blocks forever, preventing cleanup.  The gauge is never decremented
and ~15 MB per ghost connection is leaked.

These tests check the structure of the pusher and listen handlers. The supervise and drain
behaviour itself is covered by test_async_tasks.py.
"""

import ast
from pathlib import Path

import pytest

PUSHER_SRC = Path(__file__).resolve().parents[2] / 'routers' / 'pusher.py'
LISTEN_RUNTIME_SRC = Path(__file__).resolve().parents[2] / 'routers' / 'listen' / 'runtime.py'
LISTEN_CONTRACTS_SRC = Path(__file__).resolve().parents[2] / 'routers' / 'listen' / 'contracts.py'


def _read_source(path: Path) -> str:
    return path.read_text(encoding='utf-8')


def _parse_constant(name: str) -> float:
    """Extract a module-level constant from pusher.py without importing it."""
    tree = ast.parse(_read_source(PUSHER_SRC))
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return ast.literal_eval(node.value)
    raise ValueError(f'{name} not found in {PUSHER_SRC}')


WS_RECEIVE_TIMEOUT = _parse_constant('WS_RECEIVE_TIMEOUT')
BG_DRAIN_TIMEOUT = _parse_constant('BG_DRAIN_TIMEOUT')
SPEAKER_SAMPLE_MIN_AGE = _parse_constant('SPEAKER_SAMPLE_MIN_AGE')


class TestConstants:
    def test_receive_timeout_is_positive(self):
        assert WS_RECEIVE_TIMEOUT > 0

    def test_receive_timeout_exact_value(self):
        assert WS_RECEIVE_TIMEOUT == 300.0, f"WS_RECEIVE_TIMEOUT should be 300s, got {WS_RECEIVE_TIMEOUT}"

    def test_receive_timeout_longer_than_heartbeat_interval(self):
        assert WS_RECEIVE_TIMEOUT >= 60

    def test_drain_timeout_is_positive(self):
        assert BG_DRAIN_TIMEOUT > 0

    def test_drain_timeout_exact_value(self):
        assert BG_DRAIN_TIMEOUT == 30.0, f"BG_DRAIN_TIMEOUT should be 30s, got {BG_DRAIN_TIMEOUT}"

    def test_drain_timeout_shorter_than_receive_timeout(self):
        assert BG_DRAIN_TIMEOUT < WS_RECEIVE_TIMEOUT

    def test_speaker_sample_min_age_exists(self):
        assert SPEAKER_SAMPLE_MIN_AGE > 0


@pytest.mark.slow
class TestSupervisorBehavior:
    """Verify the supervisor detects bg task crashes during active sessions."""

    @pytest.mark.asyncio
    async def test_task_names_assigned(self):
        """Verify tasks get names for production debugging."""
        src = _read_source(PUSHER_SRC)
        assert 'name=f"ws:{' in src, "Tasks must have name= with uid for production debugging"


class TestListenRuntimeSupervisor:
    """Verify the extracted listen runtime distinguishes finite and lifetime tasks."""

    def test_runtime_uses_session_state_object(self):
        src = _read_source(LISTEN_CONTRACTS_SRC)
        assert 'class ListenSessionState' in src
        runtime = _read_source(LISTEN_RUNTIME_SRC)
        assert 'self.state = ListenSessionState()' in runtime

    def test_runtime_lifetime_task_triggers_teardown(self):
        """Lifetime task handling is routed through WebSocketTaskSupervisor."""
        src = _read_source(LISTEN_RUNTIME_SRC)
        assert 'self.task_supervisor.create_lifetime_task' in src
        assert 'result = await self.task_supervisor.supervise(' in src

    def test_runtime_uses_supervisor_utility(self):
        src = _read_source(LISTEN_RUNTIME_SRC)
        assert 'WebSocketTaskSupervisor' in src
        assert 'drain_tasks' in src

    def test_runtime_has_finite_task_creation(self):
        src = _read_source(LISTEN_RUNTIME_SRC)
        assert 'self.task_supervisor.create_finite_task' in src
        assert "name='pending_convos'" in src
        assert "name='speaker_id'" in src

    def test_runtime_has_receive_timeout(self):
        src = _read_source(Path(__file__).resolve().parents[2] / 'routers' / 'listen' / 'receiver.py')
        assert 'ws_receive_timeout' in src

    def test_runtime_supervisor_session_is_torn_down_in_finally(self):
        tree = ast.parse(_read_source(LISTEN_RUNTIME_SRC))
        runtime_class = None
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == 'ListenSessionRuntime':
                runtime_class = node
                break
        assert runtime_class is not None, 'ListenSessionRuntime class not found'
        methods = {
            sub.name: sub for sub in runtime_class.body if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        run_wrapper = methods.get('run')
        assert run_wrapper is not None, 'ListenSessionRuntime.run not found'
        delegates = any(
            isinstance(node, ast.Await)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and isinstance(node.value.func.value, ast.Name)
            and node.value.func.value.id == 'self'
            and node.value.func.attr == '_run'
            for node in ast.walk(run_wrapper)
        )
        assert delegates, 'ListenSessionRuntime.run must await self._run()'
        handler = methods.get('_run')
        assert handler is not None, 'ListenSessionRuntime._run not found'

        found_start_in_try = False
        found_end_in_finally = False
        for node in ast.walk(handler):
            if isinstance(node, ast.Try):
                try_calls = []
                for sub in ast.walk(ast.Module(body=node.body, type_ignores=[])):
                    if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                        try_calls.append(sub.func.attr)
                finally_calls = []
                if node.finalbody:
                    for sub in ast.walk(ast.Module(body=node.finalbody, type_ignores=[])):
                        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                            finally_calls.append(sub.func.attr)
                if 'start_session' in try_calls:
                    found_start_in_try = True
                if '_teardown' in finally_calls:
                    teardown = methods.get('_teardown')
                    if teardown is not None:
                        for sub in ast.walk(teardown):
                            if not (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)):
                                continue
                            called = methods.get(sub.func.attr)
                            if called is not None and any(
                                isinstance(leaf, ast.Call)
                                and isinstance(leaf.func, ast.Attribute)
                                and leaf.func.attr == 'end_session'
                                for leaf in ast.walk(called)
                            ):
                                found_end_in_finally = True

        assert found_start_in_try, "task_supervisor.start_session() must be in try body"
        assert found_end_in_finally, "task_supervisor.end_session() must be reachable from the finally teardown chain"
        assert 'await self._teardown()' in _read_source(LISTEN_RUNTIME_SRC)
        assert 'self.task_supervisor.end_session()' in _read_source(LISTEN_RUNTIME_SRC)

    def test_runtime_supervisor_before_drain(self):
        src = _read_source(LISTEN_RUNTIME_SRC)
        supervise_pos = src.find('result = await self.task_supervisor.supervise(')
        drain_pos = src.find('await self.task_supervisor.drain_monitored(')
        assert supervise_pos != -1
        assert drain_pos != -1
        assert supervise_pos < drain_pos, "supervise_tasks must appear before bg drain in transcribe.py"

    def test_runtime_no_session_start_before_try(self):
        """Session start must NOT appear before the main try block to prevent leak on early return."""
        src = _read_source(LISTEN_RUNTIME_SRC)
        lines = src.split('\n')
        in_run = False
        try_line = None
        start_lines = []
        for i, line in enumerate(lines, 1):
            if 'async def run(' in line:
                in_run = True
            if in_run:
                if line.strip().startswith('try:') and try_line is None:
                    try_line = i
                if 'self.task_supervisor.start_session()' in line:
                    start_lines.append(i)
        assert try_line is not None, "try block not found in ListenSessionRuntime.run"
        assert start_lines, "No session start found in ListenSessionRuntime.run"
        for start_line in start_lines:
            assert start_line > try_line, (
                f"Session start at line {start_line} must be after try at line {try_line} "
                "to prevent leak on early return"
            )


def _parse_handler_ast(name='_websocket_util_trigger'):
    """Select the socket accounting entry or its supervised core explicitly."""
    tree = ast.parse(_read_source(PUSHER_SRC))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise ValueError(f'{name} not found in pusher.py')


def _find_try_blocks(func_node):
    """Find all Try nodes (direct and nested) within a function."""
    blocks = []
    for node in ast.walk(func_node):
        if isinstance(node, ast.Try):
            blocks.append(node)
    return blocks


def _find_calls_in_body(body):
    """Find all function/attribute call names in a list of AST statements."""
    calls = []
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                calls.append(node.func.attr)
            elif isinstance(node.func, ast.Name):
                calls.append(node.func.id)
    return calls


class TestStructuralIntegrity:
    """Verify the pusher source has the expected patterns."""

    def test_source_has_receive_timeout(self):
        src = _read_source(PUSHER_SRC)
        assert 'asyncio.wait_for(websocket.receive_bytes()' in src

    def test_source_has_drain_timeout(self):
        src = _read_source(PUSHER_SRC)
        assert 'BG_DRAIN_TIMEOUT' in src

    def test_source_uses_supervisor_utility(self):
        """The supervisor uses supervise_tasks() from async_tasks to detect bg crashes."""
        src = _read_source(PUSHER_SRC)
        assert 'supervise_tasks(' in src
        assert 'drain_tasks(' in src

    def test_source_does_not_gather_all_five_tasks(self):
        """The old pattern gathered all 5 tasks — verify it's gone."""
        src = _read_source(PUSHER_SRC)
        assert 'receive_task,\n' not in src or 'await asyncio.gather(\n            receive_task,' not in src

    def test_source_has_speaker_shutdown_drain(self):
        """Verify the speaker sample queue skips age check on shutdown."""
        src = _read_source(PUSHER_SRC)
        assert 'is_shutdown' in src


class TestProductionFlowStructure:
    """AST-based verification of the actual production code flow in _websocket_util_trigger.

    These tests parse the real pusher.py source and verify structural invariants
    that prevent ghost connections — not reimplementations, but proofs about the
    actual code paths.
    """

    def test_handler_exists(self):
        handler = _parse_handler_ast()
        assert handler.name == '_websocket_util_trigger'

    def test_entry_delegates_to_supervised_core_and_closes_accounting_synchronously(self):
        handler = _parse_handler_ast()
        wrappers = [node for node in handler.body if isinstance(node, ast.Try)]
        assert len(wrappers) == 1
        assert '_run_websocket_util_trigger' in _find_calls_in_body(wrappers[0].body)
        finalizer = ast.Module(body=wrappers[0].finalbody, type_ignores=[])
        assert not any(isinstance(node, ast.Await) for node in ast.walk(finalizer))
        assert any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == 'observation'
            and node.func.attr == 'close'
            for node in ast.walk(finalizer)
        )

    def test_gauge_inc_in_try_dec_in_finally(self):
        """PUSHER_ACTIVE_WS_CONNECTIONS.inc() must be in try body,
        .dec() must be in finally — this is the core gauge-leak prevention."""
        handler = _parse_handler_ast('_run_websocket_util_trigger')
        try_blocks = _find_try_blocks(handler)

        found_inc_in_try = False
        found_dec_in_finally = False

        for tb in try_blocks:
            try_calls = _find_calls_in_body(tb.body)
            finally_calls = _find_calls_in_body(tb.finalbody) if tb.finalbody else []

            if 'inc' in try_calls:
                found_inc_in_try = True
            if 'dec' in finally_calls:
                found_dec_in_finally = True

        assert found_inc_in_try, "PUSHER_ACTIVE_WS_CONNECTIONS.inc() must be in try body"
        assert found_dec_in_finally, "PUSHER_ACTIVE_WS_CONNECTIONS.dec() must be in finally block"

    def test_supervisor_before_bg_drain(self):
        """supervise_tasks() must appear before drain_tasks() — supervisor-then-drain ordering."""
        handler = _parse_handler_ast('_run_websocket_util_trigger')
        # Helper definitions precede supervision in source but do not execute
        # there. Verify call order in the actual supervising try body instead.
        for block in [node for node in handler.body if isinstance(node, ast.Try)]:
            calls = [_find_calls_in_body([statement]) for statement in block.body]
            supervised = [index for index, names in enumerate(calls) if 'supervise_tasks' in names]
            drained = [index for index, names in enumerate(calls) if 'drain_socket_tasks' in names]
            if supervised and drained:
                assert min(supervised) < min(drained)
                helper = next(
                    node
                    for node in handler.body
                    if isinstance(node, ast.AsyncFunctionDef) and node.name == 'drain_socket_tasks'
                )
                assert 'drain_tasks' in _find_calls_in_body(helper.body)
                return
        pytest.fail('supervised core must call supervision before its background drain')

    def test_receive_task_not_in_gather_with_bg_tasks(self):
        """receive_task must NOT appear in the same gather() as bg_main_tasks.
        This was the root cause of ghost connections."""
        src = _read_source(PUSHER_SRC)
        lines = src.split('\n')

        for i, line in enumerate(lines):
            if 'asyncio.gather(' in line:
                gather_block = '\n'.join(lines[i : i + 6])
                assert not (
                    'receive_task' in gather_block and 'bg_main_tasks' in gather_block
                ), f"receive_task must not be gathered with bg_main_tasks (line {i + 1})"

    def test_drain_tasks_used_for_bg_cleanup(self):
        """drain_tasks() must be used with BG_DRAIN_TIMEOUT for bg task cleanup."""
        src = _read_source(PUSHER_SRC)
        assert 'drain_tasks(' in src, "drain_tasks must be used for bg task cleanup"
        assert 'BG_DRAIN_TIMEOUT' in src, "BG_DRAIN_TIMEOUT must be passed to drain_tasks"

    def test_finally_drains_remaining_tasks(self):
        """The finally block must drain any remaining un-done tasks via drain_tasks()."""
        handler = _parse_handler_ast('_run_websocket_util_trigger')
        try_blocks = _find_try_blocks(handler)

        found_drain_in_finally = False
        for tb in try_blocks:
            if tb.finalbody:
                finally_calls = _find_calls_in_body(tb.finalbody)
                if 'drain_tasks' in finally_calls:
                    found_drain_in_finally = True

        assert found_drain_in_finally, "finally block must use drain_tasks for cleanup"

    def test_bg_main_tasks_has_four_tasks(self):
        """bg_main_tasks list literal should have exactly 4 tasks (not 5 — receive is separate)."""
        src = _read_source(PUSHER_SRC)
        lines = src.split('\n')

        in_bg_list = False
        task_count = 0
        for line in lines:
            stripped = line.strip()
            if stripped.startswith('bg_main_tasks = [') and stripped != 'bg_main_tasks = []':
                in_bg_list = True
                continue
            if in_bg_list:
                if 'create_named_task(' in stripped or 'create_task(' in stripped:
                    task_count += 1
                if ']' in stripped:
                    break

        assert task_count == 4, f"bg_main_tasks should have 4 tasks (receive separate), found {task_count}"

    def test_is_shutdown_guards_speaker_sample_age_check(self):
        """In process_speaker_sample_queue, is_shutdown must be checked
        in the same conditional as SPEAKER_SAMPLE_MIN_AGE."""
        src = _read_source(PUSHER_SRC)
        lines = src.split('\n')

        for line in lines:
            if 'is_shutdown' in line and 'SPEAKER_SAMPLE_MIN_AGE' in line:
                return
        pytest.fail("is_shutdown must guard the SPEAKER_SAMPLE_MIN_AGE check in process_speaker_sample_queue")

    def test_drain_tasks_handles_timeout_logging(self):
        """drain_tasks utility handles timeout logging — verify it's used in pusher."""
        src = _read_source(PUSHER_SRC)
        assert 'drain_tasks(' in src, "drain_tasks must be used in pusher for orderly cleanup"
