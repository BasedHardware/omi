"""``testing.fast_collect`` must collect exactly what stock pytest collects, from fewer directory entries."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from testing import fast_collect

BACKEND_DIR = Path(__file__).resolve().parents[2]

_TREE = {
    "pytest.ini": "[pytest]\nmarkers = slow: slow\n",
    # Records every file pytest builds a collector for.
    "conftest.py": (
        "import os\n"
        "def pytest_collect_file(file_path):\n"
        "    with open(os.environ['COLLECT_LOG'], 'a') as log:\n"
        "        log.write(file_path.name + '\\n')\n"
    ),
    "suite/__init__.py": "",
    "suite/conftest.py": "import pytest\n@pytest.fixture\ndef outer():\n    return 1\n",
    "suite/unit/__init__.py": "",
    "suite/unit/conftest.py": (
        "import pytest\n@pytest.fixture\ndef inner(outer):\n    return outer + 1\n"
        "collect_ignore = ['test_ignored.py']\n"
    ),
    "suite/unit/test_a.py": (
        "import pytest\n"
        "def test_one(inner):\n    assert inner == 2\n"
        "@pytest.mark.slow\ndef test_slow():\n    pass\n"
        "@pytest.mark.parametrize('value', [1, 2])\ndef test_many(value):\n    pass\n"
        "class TestGroup:\n    def test_method(self):\n        pass\n"
    ),
    "suite/unit/test_b.py": "def test_b():\n    pass\n",
    "suite/unit/test_ignored.py": "def test_ignored():\n    pass\n",
    "suite/unit/test_unrequested.py": "def test_unrequested():\n    pass\n",
    "suite/unit/helper_named.py": "def test_helper():\n    pass\n",
    "suite/unit/nested/test_nested.py": "def test_nested():\n    pass\n",
    "suite/plain/test_plain.py": "def test_plain():\n    pass\n",
}


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "tree"
    for name, source in _TREE.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return root


def _run(root: Path, enabled: bool, *args: str) -> tuple[int, str, list[str]]:
    log = root.parent / f"collected-{int(enabled)}.log"
    log.unlink(missing_ok=True)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "testing.fast_collect", "-p", "no:cacheprovider", *args],
        cwd=root,
        env=os.environ
        | {
            "BACKEND_FAST_COLLECT": "1" if enabled else "0",
            "COLLECT_LOG": str(log),
            "PYTHONPATH": str(BACKEND_DIR),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )
    # Drop the elapsed time, the only part of the report that may differ.
    report = "\n".join(line.split(" in ")[0].strip("= ") for line in result.stdout.splitlines()) + result.stderr
    return result.returncode, report, log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.mark.parametrize(
    ("args", "expected_exit"),
    [
        (["suite/unit/test_b.py", "suite/unit/test_a.py", "suite/plain/test_plain.py"], 0),
        (["suite/unit/test_a.py::test_one", "suite/unit/test_a.py::TestGroup::test_method"], 0),
        (["suite/unit/test_a.py::test_many[2]", "suite/unit/test_b.py"], 0),
        (["suite/unit/test_a.py", "suite/unit/test_a.py"], 0),
        (["suite/unit"], 0),
        ([], 0),
        (["suite/unit/test_b.py", "suite/unit"], 0),
        (["suite/unit/nested", "suite/unit/test_b.py"], 0),
        (["suite/unit/test_ignored.py", "suite/unit/helper_named.py"], 0),
        (["-m", "not slow", "suite/unit/test_a.py", "suite/unit/test_b.py"], 0),
        (["-m", "slow", "suite/unit/test_b.py"], 5),
        (["suite/unit/test_a.py::test_absent", "suite/unit/test_b.py"], 4),
        (["suite/unit/test_absent.py"], 4),
    ],
)
def test_collection_matches_stock_pytest(tree, args, expected_exit):
    stock = _run(tree, False, "--collect-only", *args)
    fast = _run(tree, True, "--collect-only", *args)

    assert fast[:2] == stock[:2]
    assert fast[0] == expected_exit, fast[1]


def test_a_real_run_passes_and_lists_only_the_requested_files(tree):
    args = ["-v", "suite/unit/test_a.py", "suite/unit/test_b.py"]
    stock = _run(tree, False, *args)
    fast = _run(tree, True, *args)

    assert fast[:2] == stock[:2]
    assert "6 passed" in fast[1]
    assert set(fast[2]) == {"test_a.py", "test_b.py"}
    # The kill switch really is stock pytest, which visits every entry again.
    assert "test_unrequested.py" in stock[2]


def test_the_shared_conftest_registers_the_hook(pytestconfig):
    hooks = [getattr(plugin, "pytest_collect_directory", None) for plugin in pytestconfig.pluginmanager.get_plugins()]
    assert fast_collect.pytest_collect_directory in hooks


def test_requested_children_lists_a_directory_in_full_only_when_it_was_asked_for():
    root = Path("/repo/tests")
    requested = [root / "unit/test_b.py", root / "unit/test_a.py", root / "services"]

    assert fast_collect._requested_children(root, requested) == [root / "services", root / "unit"]
    assert fast_collect._requested_children(root / "unit", requested) == [
        root / "unit/test_a.py",
        root / "unit/test_b.py",
    ]
    assert fast_collect._requested_children(root / "services", requested) is None
    assert fast_collect._requested_children(root / "services/deep", requested) is None
    assert fast_collect._requested_children(root / "routers", requested) is None
