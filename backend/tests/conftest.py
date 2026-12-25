"""Shared pytest hooks for the whole backend test tree."""

from collections import defaultdict
import gc
from functools import lru_cache
from importlib.machinery import PathFinder
from itertools import repeat
import os
import subprocess
import sys
from pathlib import Path
from threading import local
import time
import pytest
from types import ModuleType

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)
# Product tests exercise the normal universal write-enabled deployment. Tests
# for the global incident fence override this explicitly to ``off``.
os.environ.setdefault('MEMORY_ENABLED', 'on')
# Legacy vector-path tests run with Pinecone on; Pinecone Exit tests set
# OMI_PINECONE_ENABLED=false explicitly (the production default).
os.environ.setdefault('OMI_PINECONE_ENABLED', 'true')

# Some unit tests exercise canonical-memory LLM call paths. Provide a fake key
# so client construction remains hermetic when those tests invoke it.
os.environ.setdefault('OPENAI_API_KEY', 'fake-key-for-hermetic-tests')
os.environ.setdefault('PERPLEXITY_API_KEY', 'fake-key-for-hermetic-tests')
# The gateway readiness check requires the managed systemone provider key.
os.environ.setdefault('OPENROUTER_API_KEY', 'fake-key-for-hermetic-tests')

# Some unit tests exercise token counting. Stub tiktoken before any test
# triggers an encoding lookup, avoiding a download in hermetic CI.
if 'tiktoken' not in sys.modules:
    _tiktoken_stub = ModuleType('tiktoken')
    _Encoding = type('Encoding', (), {'encode': lambda self, text: list(text)})
    _Encoding.encode_ordinary = _Encoding.encode  # Match tiktoken's token-counting API without downloads.
    _tiktoken_stub.encoding_for_model = lambda model: _Encoding()
    _tiktoken_stub.get_encoding = lambda name: _Encoding()
    sys.modules['tiktoken'] = _tiktoken_stub

from testing.fast_collect import pytest_collect_directory  # noqa: F401
from testing.hermetic_network import block_local_redis, block_outbound_network
from testing.import_isolation import sys_modules_copy


@pytest.fixture
def luna_model() -> str:
    """Canonical Luna model id. Backend tests use this instead of a versioned literal."""
    from utils.llm.model_config import LUNA_MODEL

    return LUNA_MODEL


_network_guard = None
_redis_guard = None
_test_file_durations = defaultdict(float)
_test_item_durations = defaultdict(float)
_test_item_cpu = defaultdict(float)
_test_item_imports = {}
_import_call = local()
_cpu_time = time.process_time
_timing_recheck_dir = None
_timing_result = None
_file_failed_marker = None
_rechecked_node = None
_failed_timing_nodes = set()
_collected_unit_files = set()

_UNIT_TEST_ROOTS = (
    BACKEND_DIR / 'tests' / 'unit',
    BACKEND_DIR / 'tests' / 'services',
    BACKEND_DIR / 'tests' / 'routers',
)
_FAST_UNIT_ALLOWLIST = BACKEND_DIR / 'tests' / 'fast_unit_duration_allowlist.txt'
_ACCOUNT_DELETION_AUTHORITY_TESTS = {
    'tests/unit/test_account_deletion_auth_fence.py',
    'tests/unit/test_account_deletion_marker_memo.py',
    'tests/unit/test_conversation_quiet_finalization.py',
    'tests/unit/test_firestore_read_site_attribution.py',
    'tests/unit/test_fsr_s4_caches.py',
    'tests/unit/test_privacy_ttl_cache.py',
}


def _env_enabled(name, default='1'):
    return os.environ.get(name, default).lower() not in {'0', 'false', 'no', 'off'}


@lru_cache(maxsize=None)
def _located(path, cwd):
    """``path`` below the backend, or None, and whether it is in a unit root. Asked several times for every test."""
    resolved = Path(cwd, path).resolve()
    relative = resolved.relative_to(BACKEND_DIR).as_posix() if resolved.is_relative_to(BACKEND_DIR) else None
    return relative, any(resolved.is_relative_to(root) for root in _UNIT_TEST_ROOTS)


def _backend_relative(path):
    return _located(os.fspath(path), os.getcwd())[0]


def _is_unit_test_path(path):
    return _located(os.fspath(path), os.getcwd())[1]


def _read_duration_allowlist():
    if not _FAST_UNIT_ALLOWLIST.exists():
        return set()
    entries = set()
    for line in _FAST_UNIT_ALLOWLIST.read_text().splitlines():
        entry = line.split('#', 1)[0].strip()
        if entry:
            entries.add(entry.removeprefix('backend/'))
    return entries


_INSTALLED_PREFIXES = tuple(os.path.join(prefix, '') for prefix in {sys.prefix, sys.base_prefix})
_namespace_modules = {}
_plain_namespaces = []
_other_namespaces = []


def _is_installed_module(module):
    """True for a module loaded from the interpreter or its site-packages, not from this repository."""
    origin = getattr(getattr(module, '__spec__', None), 'origin', None)
    return isinstance(origin, str) and (origin == 'built-in' or origin.startswith(_INSTALLED_PREFIXES))


def _account_deletion_predicates():
    """Every repository module's current ``account_deletion_blocks_user_work``.

    The namespaces to read are listed again only when ``sys.modules`` changes. The name
    is read from each of them for every test, so a rebinding is never missed. Installed
    packages, about three quarters of a full app process, never bind it and are not read.
    """
    global _namespace_modules, _plain_namespaces, _other_namespaces
    modules = sys_modules_copy()
    if _namespace_modules is not modules:
        namespaces = [
            getattr(module, '__dict__', None) for module in modules.values() if not _is_installed_module(module)
        ]
        _plain_namespaces = [namespace for namespace in namespaces if type(namespace) is dict]
        # For example a class, whose __dict__ is a mappingproxy.
        _other_namespaces = [
            namespace for namespace in namespaces if namespace is not None and type(namespace) is not dict
        ]
        _namespace_modules = modules
    name = 'account_deletion_blocks_user_work'
    found = [predicate for predicate in map(dict.get, _plain_namespaces, repeat(name)) if predicate is not None]
    return found + [namespace.get(name) for namespace in _other_namespaces]


def _stub_unrelated_account_deletion_reads(item):
    """Keep unrelated unit tests hermetic while worker fences default to active users.

    The production predicate intentionally fails closed when its data-plane marker
    cannot be read. Most tests exercise unrelated worker behavior with fake UIDs,
    so they must not accidentally reach Firestore. Fence and marker-reader tests use
    explicit status fakes and are left untouched.
    """
    test_file = _backend_relative(item.path)
    if not _is_unit_test_path(item.path) or test_file in _ACCOUNT_DELETION_AUTHORITY_TESTS:
        return []

    originals = []
    seen = set()
    for predicate in _account_deletion_predicates():
        if getattr(predicate, '__module__', None) != 'database.account_deletion_marker':
            continue
        function_globals = getattr(predicate, '__globals__', None)
        if function_globals is None or id(function_globals) in seen:
            continue
        status_reader = function_globals.get('get_user_deletion_wipe_status')
        if not callable(status_reader):
            continue
        seen.add(id(function_globals))
        originals.append((function_globals, status_reader))
        function_globals['get_user_deletion_wipe_status'] = lambda _uid, **_kwargs: None
    return originals


class _ImportTimingLoader:
    def __init__(self, loader):
        self.loader = loader

    def __getattr__(self, name):
        return getattr(self.loader, name)

    def exec_module(self, module):
        # Keep the original loader visible to the module and resource APIs.
        if module.__loader__ is self:
            module.__loader__ = self.loader
        if module.__spec__.loader is self:
            module.__spec__.loader = self.loader
        imports = getattr(_import_call, 'entries', None)
        if imports is None:
            self.loader.exec_module(module)
            return
        _import_call.entries = None
        started = _cpu_time()
        try:
            self.loader.exec_module(module)
        finally:
            imports.append((module.__name__, _cpu_time() - started))
            _import_call.entries = imports


class _ImportTimingFinder:
    def __getattr__(self, name):
        # PathFinder also resolves distribution metadata and invalidates caches.
        return getattr(PathFinder, name)

    @staticmethod
    def find_spec(fullname, path=None, target=None):
        spec = PathFinder.find_spec(fullname, path, target)
        # Wrap only cold path-based imports on the test call thread. Disabling
        # tracking during exec_module counts the entire nested graph exactly once.
        if (
            spec is not None
            and target is None
            and getattr(_import_call, 'entries', None) is not None
            and hasattr(spec.loader, 'exec_module')
        ):
            spec.loader = _ImportTimingLoader(spec.loader)
        return spec


_import_timing_finder = _ImportTimingFinder()


_clock_canary = None


def pytest_addoption(parser):
    parser.addoption(
        '--shift-clock',
        default=os.environ.get('BACKEND_TEST_CLOCK_SHIFT') or None,
        help='Clock canary: run with the wall clock at +Nd or an ISO instant (needs time-machine); '
        'see scripts/clock_canary.py. Also BACKEND_TEST_CLOCK_SHIFT.',
    )


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # Opt-in only: an unset option never imports time-machine, so normal runs are unaffected.
    global _clock_canary
    spec = config.getoption('--shift-clock')
    if spec and _clock_canary is None:
        from scripts.clock_canary import start_clock_shift

        try:
            _clock_canary = start_clock_shift(spec)
        except RuntimeError as exc:
            raise pytest.UsageError(str(exc)) from exc


def pytest_sessionstart(session):
    global _network_guard, _timing_recheck_dir, _timing_result, _file_failed_marker, _rechecked_node
    # These files belong to this pytest session. Child test subprocesses must
    # not register unrelated timings with the enclosing CI shard.
    _timing_recheck_dir = os.environ.pop('BACKEND_UNIT_TIMING_RECHECK_DIR', None)
    _timing_result = os.environ.pop('BACKEND_UNIT_TIMING_RESULT', None)
    # test.sh lets a file killed at the wall pass on merge_group/main push only
    # if no test in it had failed first; this marker records that failure.
    _file_failed_marker = os.environ.pop('BACKEND_UNIT_FILE_FAILED_MARKER', None)
    # The CI event's timing policy is the shard's, never a runner test's child.
    os.environ.pop('BACKEND_UNIT_TIMING_ENFORCE', None)
    _rechecked_node = None
    _failed_timing_nodes.clear()
    _network_guard = block_outbound_network()
    _network_guard.__enter__()
    sys.meta_path[sys.meta_path.index(PathFinder)] = _import_timing_finder
    session.config._backend_test_start_time = time.perf_counter()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_collection(session):
    """Keep the collector off the modules that collection imports and that live until exit.

    Every full collection walks each imported module and collected test again and frees
    nothing: 15 to 30% of the suite's CPU. Collection therefore runs with the collector
    off, and what it leaves moves to the permanent generation. Objects made by tests and
    fixtures are collected as before, automatically and by ``gc.collect()``.
    """
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        return (yield)
    finally:
        gc.freeze()
        if was_enabled:
            gc.enable()


def pytest_collection_finish(session):
    _collected_unit_files.clear()
    for item in session.items:
        if _is_unit_test_path(item.path):
            test_file = _backend_relative(item.path)
            if test_file is not None:
                _collected_unit_files.add(test_file)
    # Unit roots are hermetic by contract (CI runs them with no Redis at all),
    # so a session that collects only unit-root files must not reach a Redis
    # that happens to listen on the developer machine: rate-limited routes
    # would consume real ``rl:*`` quota for fixed test uids, and that state
    # persists across runs for the policy window. Sessions that also collect
    # integration/e2e files keep real service access.
    global _redis_guard
    if session.items and all(_is_unit_test_path(item.path) for item in session.items):
        _redis_guard = block_local_redis()
        _redis_guard.__enter__()


def pytest_runtest_logreport(report):
    if report.when not in {'setup', 'call', 'teardown'}:
        return
    global _rechecked_node
    if report.failed and _timing_recheck_dir:
        _failed_timing_nodes.add(report.nodeid)
    if report.failed and _file_failed_marker:
        Path(_file_failed_marker).touch()
    if report.when == 'call' and report.passed and _timing_result:
        _rechecked_node = report.nodeid
    test_file = _backend_relative(report.fspath)
    if test_file is not None and test_file in _collected_unit_files:
        _test_file_durations[test_file] += report.duration
        _test_item_durations[report.nodeid] += report.duration


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    """Measure per-test call CPU after subtracting cold module execution."""
    originals = _stub_unrelated_account_deletion_reads(item)
    measure = _is_unit_test_path(item.path)
    imports = []
    if measure:
        _import_call.entries = imports
        started = _cpu_time()
    try:
        yield
    finally:
        if measure:
            elapsed = _cpu_time() - started
            _import_call.entries = None
            import_cpu = sum(seconds for _, seconds in imports)
            _test_item_cpu[item.nodeid] += max(0.0, elapsed - import_cpu)
            if imports:
                _test_item_imports[item.nodeid] = (elapsed, import_cpu, ', '.join(name for name, _ in imports))
        for function_globals, status_reader in originals:
            function_globals['get_user_deletion_wipe_status'] = status_reader


def _import_timing_note(nodeid):
    if nodeid not in _test_item_imports:
        return ''
    elapsed, import_cpu, names = _test_item_imports[nodeid]
    return f' ({elapsed:.2f} s call, {import_cpu:.2f} s of it first-time imports of {names})'


_xdist_duration_failures = []

# Contract with backend/test.sh: the runner's parallel partition is one pytest process
# for many files, so it recovers per-file failures by reading pytest's short summary.
# A duration-guard failure never appears there (the tests themselves passed), which
# would leave the runner's rerun list empty. Emitting this marker keeps "the suite told
# me exactly which file to re-run" true for the guard too. test.sh greps for the prefix.
_FAILED_FILE_MARKER = 'BACKEND-UNIT-FAILED-FILE'


def _report_failed_files(terminalreporter, offenders):
    if terminalreporter is None:
        return
    for test_id in sorted({str(test_id).split('::', 1)[0] for test_id, _ in offenders}):
        terminalreporter.line(f'{_FAILED_FILE_MARKER} {test_id}')


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_unconfigure(config):
    """Collect once while pytest still reports unraisable errors, then stop walking live modules.

    pytest collects five more times after this hook and the interpreter does so again at exit.
    """
    global _clock_canary
    result = yield
    if _clock_canary is not None:
        _clock_canary.stop()
        _clock_canary = None
    gc.collect()
    gc.freeze()
    return result


def pytest_sessionfinish(session, exitstatus):
    global _network_guard, _redis_guard
    if _import_timing_finder in sys.meta_path:
        sys.meta_path[sys.meta_path.index(_import_timing_finder)] = PathFinder
    original_status = session.exitstatus
    failures = _enforce_fast_unit_duration_guard(session, confirming=bool(_timing_recheck_dir or _timing_result))
    # Under xdist the guard runs inside a worker, and a worker's ``session.exitstatus``
    # is discarded by the controller -- the run's status comes from test outcomes alone.
    # Without this handoff the fast-unit duration budget would stop blocking the moment
    # the runner batched files into a parallel session: a gate that silently stops
    # gating. Workers ship their offenders over ``workeroutput``; the controller
    # collects them in ``pytest_testnodedown`` and fails the session itself.
    workeroutput = getattr(session.config, 'workeroutput', None)
    if workeroutput is not None:
        workeroutput['backend_fast_unit_duration_failures'] = list(failures)
    elif _xdist_duration_failures:
        terminalreporter = session.config.pluginmanager.get_plugin('terminalreporter')
        if terminalreporter is not None:
            terminalreporter.section('Backend fast unit duration guard failures (CPU time, parallel workers)')
            for test_id, seconds in sorted(_xdist_duration_failures, key=lambda item: item[1], reverse=True):
                terminalreporter.line(f'{seconds:7.2f}s  {test_id}')
            terminalreporter.line(f'Allow intentional exceptions in {_FAST_UNIT_ALLOWLIST.relative_to(BACKEND_DIR)}.')
            _report_failed_files(terminalreporter, _xdist_duration_failures)
        session.exitstatus = 1
        failures = [*failures, *_xdist_duration_failures]
    if workeroutput is None:
        _publish_timing_recheck(session, original_status, failures)
    if _redis_guard is not None:
        _redis_guard.__exit__(None, None, None)
        _redis_guard = None
    if _network_guard is not None:
        _network_guard.__exit__(None, None, None)
        _network_guard = None


def _publish_timing_recheck(session, original_status, failures):
    if (
        _timing_recheck_dir
        and original_status in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED)
        and failures
        and _GUARD_CONFIG_ERROR[0] not in failures
    ):
        retry_nodes = [(nodeid, cpu) for nodeid, cpu in failures if nodeid not in _failed_timing_nodes]
        if retry_nodes:
            # Separate files keep writes from parallel pytest processes independent.
            Path(_timing_recheck_dir, f'{os.getpid()}.tsv').write_text(
                ''.join(f'{cpu:.6f}\t{nodeid}\n' for nodeid, cpu in retry_nodes), encoding='utf-8'
            )
            session.exitstatus = original_status

    if (
        _timing_result
        and original_status == pytest.ExitCode.OK
        and _rechecked_node in _test_item_cpu
        and (
            session.exitstatus == pytest.ExitCode.OK or failures == [(_rechecked_node, _test_item_cpu[_rechecked_node])]
        )
    ):
        Path(_timing_result).write_text(f'{_test_item_cpu[_rechecked_node]:.6f}\t{_rechecked_node}\n', encoding='utf-8')


try:  # pragma: no cover - depends on whether pytest-xdist is installed
    import xdist  # noqa: F401
except ImportError:  # pytest rejects unknown ``pytest_*`` hook names, so only define it
    pass  # when the plugin that owns the hook is actually present.
else:

    def pytest_testnodedown(node, error):
        output = getattr(node, 'workeroutput', None) or {}
        for entry in output.get('backend_fast_unit_duration_failures', ()):
            _xdist_duration_failures.append((entry[0], entry[1]))


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not _env_enabled('BACKEND_PYTEST_TIMING_SUMMARY'):
        return
    if len(_collected_unit_files) <= 1:
        return
    if not _test_file_durations:
        return

    limit = int(os.environ.get('BACKEND_PYTEST_SLOW_FILE_LIMIT', '10'))
    item_limit = int(os.environ.get('BACKEND_PYTEST_SLOW_TEST_LIMIT', '10'))
    if _test_item_durations:
        terminalreporter.section('Backend unit test durations')
        slow_items = sorted(_test_item_durations.items(), key=lambda item: item[1], reverse=True)[:item_limit]
        for test_id, seconds in slow_items:
            terminalreporter.line(f'{seconds:7.2f}s  {test_id}')

    terminalreporter.section('Backend unit test file durations')
    slow_files = sorted(_test_file_durations.items(), key=lambda item: item[1], reverse=True)[:limit]
    for test_file, seconds in slow_files:
        terminalreporter.line(f'{seconds:7.2f}s  {test_file}')

    session_start = getattr(config, '_backend_test_start_time', None)
    if session_start is not None:
        terminalreporter.line(f'{time.perf_counter() - session_start:7.2f}s  total pytest session wall time')


_GUARD_CONFIG_ERROR = [('fast unit duration guard configuration error', 0.0)]


def _enforce_fast_unit_duration_guard(session, *, confirming=False):
    """Fail the session on per-test CPU budget overruns; return the offenders.

    The return value is what lets the guard survive xdist: a worker's exitstatus is
    thrown away, so ``pytest_sessionfinish`` ships these entries to the controller.
    """
    raw_warn_limit = os.environ.get('BACKEND_FAST_UNIT_WARN_SECONDS')
    raw_fail_limit = os.environ.get('BACKEND_FAST_UNIT_FAIL_SECONDS')
    if (not raw_warn_limit and not raw_fail_limit) or not _collected_unit_files:
        return []

    terminalreporter = session.config.pluginmanager.get_plugin('terminalreporter')
    warn_limit = _parse_fast_unit_limit(raw_warn_limit, 'BACKEND_FAST_UNIT_WARN_SECONDS', terminalreporter)
    fail_limit = _parse_fast_unit_limit(raw_fail_limit, 'BACKEND_FAST_UNIT_FAIL_SECONDS', terminalreporter)
    if warn_limit is None and raw_warn_limit:
        session.exitstatus = 1
        return list(_GUARD_CONFIG_ERROR)
    if fail_limit is None and raw_fail_limit:
        session.exitstatus = 1
        return list(_GUARD_CONFIG_ERROR)

    if warn_limit is None:
        warn_limit = fail_limit
    if fail_limit is not None and warn_limit is not None and fail_limit < warn_limit:
        terminalreporter = session.config.pluginmanager.get_plugin('terminalreporter')
        if terminalreporter is not None:
            terminalreporter.section('Backend fast unit duration guard configuration error')
            terminalreporter.line(
                'BACKEND_FAST_UNIT_FAIL_SECONDS must be greater than or equal to ' 'BACKEND_FAST_UNIT_WARN_SECONDS.'
            )
        session.exitstatus = 1
        return list(_GUARD_CONFIG_ERROR)

    # The guard measures per-test CPU time (``_test_item_cpu``), not wall-clock, because
    # wall-clock inflates unpredictably under parallel contention. CPU time is the better
    # signal but not an immune one: it still inflated ~2x on a saturated host, so the budget
    # relies on headroom rather than on the measurement being exact. A calibration probe
    # cannot correct for this -- a cache-resident CPU loop does not inflate at all, so the
    # inflation is memory-bound and workload-specific. Sleep/wait-based
    # slowness (real asyncio sleeps, network, stress) is excluded from the PR unit lane via
    # ``slow``/``integration`` markers, so CPU time is the right signal here. The advisory
    # timing summary in pytest_terminal_summary still reports wall-clock for visibility.
    # The warning threshold is the target for fast unit tests. The failure threshold is the
    # blocking budget; local pre-push stays strict, while CI uses a broad sanity ceiling so
    # cross-machine CPU differences do not make unrelated pull requests flaky.

    allowlist = _read_duration_allowlist()
    unit_test_items = {
        nodeid: seconds
        for nodeid, seconds in _test_item_cpu.items()
        if nodeid.split('::', 1)[0] in _collected_unit_files
    }
    warning_offenders = [
        (test_id, seconds)
        for test_id, seconds in sorted(unit_test_items.items(), key=lambda item: item[1], reverse=True)
        if (
            warn_limit is not None
            and seconds > warn_limit
            and (fail_limit is None or seconds <= fail_limit)
            and not _duration_allowlisted(test_id, allowlist)
        )
    ]
    failure_offenders = [
        (test_id, seconds)
        for test_id, seconds in sorted(unit_test_items.items(), key=lambda item: item[1], reverse=True)
        if fail_limit is not None and seconds > fail_limit and not _duration_allowlisted(test_id, allowlist)
    ]
    if not warning_offenders and not failure_offenders:
        return []

    if terminalreporter is not None:
        if warning_offenders:
            terminalreporter.section('Backend fast unit duration guard warnings (CPU time)')
            for test_id, seconds in warning_offenders:
                terminalreporter.line(f'{seconds:7.2f}s > {warn_limit:.2f}s  {test_id}{_import_timing_note(test_id)}')
        if failure_offenders:
            heading = 'overruns pending confirmation' if confirming else 'failures'
            terminalreporter.section(f'Backend fast unit duration guard {heading} (CPU time)')
            for test_id, seconds in failure_offenders:
                terminalreporter.line(f'{seconds:7.2f}s > {fail_limit:.2f}s  {test_id}{_import_timing_note(test_id)}')
        terminalreporter.line(
            f'(CPU time, call phase only; warn limit = {warn_limit:.2f}s'
            + (f', fail limit = {fail_limit:.2f}s.)' if fail_limit is not None else '.)')
        )
        terminalreporter.line(f'Allow intentional exceptions in {_FAST_UNIT_ALLOWLIST.relative_to(BACKEND_DIR)}.')
        if not confirming:
            _report_failed_files(terminalreporter, failure_offenders)
    if failure_offenders:
        session.exitstatus = 1
    return failure_offenders


def _parse_fast_unit_limit(raw_value, name, terminalreporter):
    if raw_value is None or raw_value == '':
        return None
    try:
        return float(raw_value)
    except ValueError:
        if terminalreporter is not None:
            terminalreporter.section('Backend fast unit duration guard configuration error')
            terminalreporter.line(f'Invalid {name} value: {raw_value}')
        return None


def _duration_allowlisted(test_id, allowlist):
    test_file = test_id.split('::', 1)[0]
    return test_id in allowlist or test_file in allowlist


@pytest.fixture
def isolated_git_env(monkeypatch):
    """Keep disposable Git repositories independent of a hook's caller."""
    local_vars = subprocess.check_output(['git', 'rev-parse', '--local-env-vars'], text=True).split()
    for name in [*local_vars, 'GIT_NAMESPACE']:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope='module', autouse=True)
def _warm_backend_unit_selector_graph(request):
    """Parse the backend import graph in setup for modules that drive the selector.

    The changed-file selector builds a static import graph of ~6,200 modules
    once per process. Without this, the first test in each selector-driving
    file pays that parse in its call phase and trips the per-test CPU guard.
    Other test modules skip it (one read of their own source).
    """
    module_file = getattr(request.module, '__file__', None)
    try:
        source = Path(module_file).read_text(encoding='utf-8') if module_file else ''
    except OSError:
        source = ''
    if 'select_backend_unit_tests' in source or 'backend_import_graph' in source:
        from scripts.backend_import_graph import cached_import_graph

        cached_import_graph(BACKEND_DIR).warm()
    yield
