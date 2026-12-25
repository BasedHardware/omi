from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re
import sys

import pytest
import yaml

TESTS_DIR = Path(__file__).resolve().parents[1]
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
import conftest as backend_conftest


class _Reporter:
    def __init__(self):
        self.messages: list[str] = []

    def section(self, message):
        self.messages.append(message)

    def line(self, message):
        self.messages.append(message)


class _PluginManager:
    def __init__(self, reporter):
        self._reporter = reporter

    def get_plugin(self, name):
        return self._reporter if name == 'terminalreporter' else None


class _Config:
    def __init__(self, reporter):
        self.pluginmanager = _PluginManager(reporter)


class _Session:
    def __init__(self, reporter):
        self.config = _Config(reporter)
        self.exitstatus = 0


def test_fast_unit_duration_guard_warns_without_failing_below_fail_threshold(monkeypatch):
    reporter = _Reporter()
    session = _Session(reporter)

    monkeypatch.setenv('BACKEND_FAST_UNIT_WARN_SECONDS', '0.1')
    monkeypatch.setenv('BACKEND_FAST_UNIT_FAIL_SECONDS', '0.25')
    monkeypatch.setattr(backend_conftest, '_collected_unit_files', {'tests/unit/test_example.py'})
    monkeypatch.setattr(
        backend_conftest,
        '_test_item_cpu',
        defaultdict(float, {'tests/unit/test_example.py::test_near_target': 0.14}),
    )
    monkeypatch.setattr(backend_conftest, '_read_duration_allowlist', lambda: set())

    backend_conftest._enforce_fast_unit_duration_guard(session)

    assert session.exitstatus == 0
    assert any('warnings' in message for message in reporter.messages)
    assert not any('failures' in message for message in reporter.messages)


def test_fast_unit_duration_guard_fails_above_fail_threshold(monkeypatch):
    reporter = _Reporter()
    session = _Session(reporter)

    monkeypatch.setenv('BACKEND_FAST_UNIT_WARN_SECONDS', '0.1')
    monkeypatch.setenv('BACKEND_FAST_UNIT_FAIL_SECONDS', '0.12')
    monkeypatch.setattr(backend_conftest, '_collected_unit_files', {'tests/unit/test_example.py'})
    monkeypatch.setattr(
        backend_conftest,
        '_test_item_cpu',
        defaultdict(float, {'tests/unit/test_example.py::test_slow': 0.14}),
    )
    monkeypatch.setattr(backend_conftest, '_read_duration_allowlist', lambda: set())

    backend_conftest._enforce_fast_unit_duration_guard(session)

    assert session.exitstatus == 1
    assert any('failures' in message for message in reporter.messages)


def test_duration_guard_names_the_failing_file_for_the_runner(monkeypatch):
    """The guard fails no test, so the runner cannot find it in pytest's short summary.

    ``test.sh`` runs the non-legacy files as one parallel pytest session, so per-file
    attribution is recovered by scraping. Without this marker a duration-guard failure
    reaches the developer as "the suite failed" with an empty rerun list.
    """
    reporter = _Reporter()
    session = _Session(reporter)

    monkeypatch.setenv('BACKEND_FAST_UNIT_WARN_SECONDS', '0.1')
    monkeypatch.setenv('BACKEND_FAST_UNIT_FAIL_SECONDS', '0.12')
    monkeypatch.setattr(backend_conftest, '_collected_unit_files', {'tests/unit/test_example.py'})
    monkeypatch.setattr(
        backend_conftest,
        '_test_item_cpu',
        defaultdict(float, {'tests/unit/test_example.py::test_slow': 0.14}),
    )
    monkeypatch.setattr(backend_conftest, '_read_duration_allowlist', lambda: set())

    backend_conftest._enforce_fast_unit_duration_guard(session)

    marker = backend_conftest._FAILED_FILE_MARKER
    assert f'{marker} tests/unit/test_example.py' in reporter.messages
    runner = (TESTS_DIR.parent / 'test.sh').read_text()
    assert marker in runner, 'test.sh no longer reads the marker this guard emits'


def test_fast_unit_duration_guard_rejects_fail_threshold_below_warn_threshold(monkeypatch):
    reporter = _Reporter()
    session = _Session(reporter)

    monkeypatch.setenv('BACKEND_FAST_UNIT_WARN_SECONDS', '0.2')
    monkeypatch.setenv('BACKEND_FAST_UNIT_FAIL_SECONDS', '0.1')
    monkeypatch.setattr(backend_conftest, '_collected_unit_files', {'tests/unit/test_example.py'})
    monkeypatch.setattr(
        backend_conftest,
        '_test_item_cpu',
        defaultdict(float, {'tests/unit/test_example.py::test_fast': 0.01}),
    )

    backend_conftest._enforce_fast_unit_duration_guard(session)

    assert session.exitstatus == 1
    assert any('configuration error' in message for message in reporter.messages)


# The guard measures CPU time because wall-clock inflates under parallel load. CPU
# time inflates too, just less: contention stall cycles are charged to the process,
# so identical work reads higher CPU when the file-isolated runner saturates the
# machine. Measured on an idle vs saturated 8-core host, one file's slowest test read
# 0.03s CPU idle (3 of 3 runs) and 0.05-0.06s saturated -- about 2x. A calibration
# probe cannot cancel this: a cache-resident CPU loop does not inflate at all
# (0.49ms -> 0.46ms median), so the inflation is memory-bound and workload-specific.
# The blocking budget must therefore keep headroom over the warn target, or a test
# that meets the target fails whenever the machine happens to be busy.
_MEASURED_CONTENTION_FACTOR = 2.0


def _shipped_local_thresholds():
    """Read the defaults ``test.sh`` ships so this tracks what developers actually run."""
    runner = (TESTS_DIR.parent / 'test.sh').read_text()
    warn = re.search(r'BACKEND_FAST_UNIT_WARN_SECONDS="\$\{BACKEND_FAST_UNIT_WARN_SECONDS:-([0-9.]+)\}"', runner)
    fail = re.search(r'BACKEND_FAST_UNIT_FAIL_SECONDS="\$\{BACKEND_FAST_UNIT_FAIL_SECONDS:-([0-9.]+)\}"', runner)
    assert warn is not None and fail is not None, 'test.sh no longer declares default fast-unit thresholds'
    return float(warn.group(1)), float(fail.group(1))


def test_shipped_local_budget_survives_contention_inflation(monkeypatch):
    """Regression: the local lane failed a moving set of files under parallel load.

    Two full ``test.sh`` runs on one machine disagreed on 15 files, in both
    directions, and every one of them passed in isolation -- all 15 were duration
    guard failures clustered just above the budget. A test that meets the CPU
    target must not fail merely because the runner was busy.
    """
    warn_limit, fail_limit = _shipped_local_thresholds()
    at_target_under_contention = warn_limit * _MEASURED_CONTENTION_FACTOR

    reporter = _Reporter()
    session = _Session(reporter)
    monkeypatch.setenv('BACKEND_FAST_UNIT_WARN_SECONDS', str(warn_limit))
    monkeypatch.setenv('BACKEND_FAST_UNIT_FAIL_SECONDS', str(fail_limit))
    monkeypatch.setattr(backend_conftest, '_collected_unit_files', {'tests/unit/test_example.py'})
    monkeypatch.setattr(
        backend_conftest,
        '_test_item_cpu',
        defaultdict(float, {'tests/unit/test_example.py::test_at_target': at_target_under_contention}),
    )
    monkeypatch.setattr(backend_conftest, '_read_duration_allowlist', lambda: set())

    backend_conftest._enforce_fast_unit_duration_guard(session)

    assert session.exitstatus == 0, (
        f'a test meeting the {warn_limit}s CPU target measures '
        f'{at_target_under_contention:.2f}s under {_MEASURED_CONTENTION_FACTOR}x contention, '
        f'which the shipped {fail_limit}s local budget fails'
    )


_DEFINITION = re.compile(r'^\s*(?:async\s+def|def|class)\s+(\w+)', re.MULTILINE)


def _stale_duration_allowlist_entries(entries, backend_dir):
    """Entries whose test file is gone or that name a function or class the file no longer defines."""
    definitions: dict[Path, set[str]] = {}
    stale = []
    for entry in sorted(entries):
        test_file, *names = entry.split('::')
        path = backend_dir / test_file
        if not path.is_file():
            stale.append(entry)
            continue
        if path not in definitions:
            definitions[path] = set(_DEFINITION.findall(path.read_text(encoding='utf-8')))
        if any(name.split('[', 1)[0] not in definitions[path] for name in names):
            stale.append(entry)
    return stale


def test_stale_duration_allowlist_detection(tmp_path):
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_kept.py').write_text(
        'class TestGroup:\n    async def test_method(self):\n        pass\n\ndef test_param(value):\n    pass\n'
    )
    entries = {
        'tests/test_kept.py',
        'tests/test_kept.py::TestGroup::test_method',
        'tests/test_kept.py::test_param[a-b]',
        'tests/test_kept.py::test_renamed',
        'tests/test_gone.py::test_anything',
    }
    assert _stale_duration_allowlist_entries(entries, tmp_path) == [
        'tests/test_gone.py::test_anything',
        'tests/test_kept.py::test_renamed',
    ]


def test_duration_allowlist_has_no_stale_entries():
    stale = _stale_duration_allowlist_entries(
        backend_conftest._read_duration_allowlist(), backend_conftest._FAST_UNIT_ALLOWLIST.parents[1]
    )
    assert not stale, (
        'These fast_unit_duration_allowlist.txt entries no longer match a test; delete them so the list only '
        'shrinks:\n  ' + '\n  '.join(stale)
    )


# tests/unit/conftest.py parses YAML with libyaml so large manifests stay inside the CPU budget above.
YAML_DOCUMENT = """
defaults: &defaults {enabled: yes, ratio: 0.5, octal: 0o17, empty: }
service:
  <<: *defaults
  day: 2026-12-23
  text: |
    línea
"""


@pytest.fixture(params=[True, False], ids=['libyaml', 'python'])
def expected_yaml_loader(request, monkeypatch):
    if request.param and not yaml.__with_libyaml__:
        pytest.skip('PyYAML was built without libyaml')
    monkeypatch.setattr(yaml, '__with_libyaml__', request.param)
    return yaml.CSafeLoader if request.param else yaml.SafeLoader


def test_unit_yaml_safe_loads_pick_the_available_loader(expected_yaml_loader, monkeypatch):
    used = []

    def construct(loader, node):
        used.append(type(loader))
        return loader.construct_scalar(node)

    # monkeypatch the copied dict so the probe tag never leaks into other tests.
    monkeypatch.setattr(
        expected_yaml_loader, 'yaml_constructors', {**expected_yaml_loader.yaml_constructors, '!probe': construct}
    )

    assert yaml.safe_load('!probe a') == 'a'
    assert list(yaml.safe_load_all('--- !probe a\n--- !probe b\n')) == ['a', 'b']
    assert used == [expected_yaml_loader] * 3


def test_unit_yaml_safe_loads_keep_safeloader_values(expected_yaml_loader):
    expected = yaml.load(YAML_DOCUMENT, Loader=yaml.SafeLoader)

    assert yaml.safe_load(YAML_DOCUMENT) == expected
    assert yaml.safe_load(YAML_DOCUMENT.encode()) == expected
    assert list(yaml.safe_load_all(f'{YAML_DOCUMENT}\n---\n2\n')) == [expected, 2]
    assert yaml.safe_load('') is None


@pytest.mark.parametrize(
    'source, error',
    [
        ('a: b: c', yaml.scanner.ScannerError),
        ('a: [1, 2', yaml.parser.ParserError),
        ('a: *missing', yaml.composer.ComposerError),
        ("!!python/object/apply:builtins.str ['unsafe']", yaml.constructor.ConstructorError),
    ],
)
def test_unit_yaml_safe_loads_keep_error_types(expected_yaml_loader, source, error):
    with pytest.raises(error) as raised:
        yaml.safe_load(source)

    assert isinstance(raised.value, yaml.YAMLError)
    assert raised.value.problem_mark is not None
