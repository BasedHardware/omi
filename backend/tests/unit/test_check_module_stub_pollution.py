"""The module-stub checker must see helper calls, imported helpers, and patch.dict."""

import ast
from scripts import check_module_stub_pollution as checker


def test_sync_stack_imports_run_apart_from_playback(tmp_path, capsys):
    stack = {'tests/unit/test_sync_cloud_tasks_stack_batch.py', 'tests/unit/test_sync_stack_postgres_hook.py'}
    files = tmp_path / 'files.txt'
    files.write_text('\n'.join([*sorted(stack), 'tests/unit/test_sync_cap_recovery_playback.py']), encoding='utf-8')

    assert checker.main(['--print-isolate-set', '--files', str(files)]) == 0
    assert set(capsys.readouterr().out.splitlines()) == stack


def test_module_level_helper_call_is_an_import_time_offender():
    tree = ast.parse(
        "import sys\n"
        "def _inner(name):\n"
        "    sys.modules[name] = object()\n"
        "def _mod(name):\n"
        "    _inner(name)\n"
        "_mod('database.advice')\n"
    )
    assert checker._import_time_offender_lines(tree)
    assert checker._module_level_offenders(tree) == []


def test_class_method_calling_helper_is_not_flagged_as_import_time():
    tree = ast.parse(
        "import sys\n"
        "def _mod(name):\n"
        "    sys.modules[name] = object()\n"
        "class TestSuite:\n"
        "    def test_one(self):\n"
        "        _mod('database.advice')\n"
    )
    assert checker._import_time_offender_lines(tree) == []


def test_patch_dict_sys_modules_is_an_import_time_offender():
    tree = ast.parse(
        "import sys\n"
        "from unittest.mock import patch\n"
        "with patch.dict(sys.modules, {'routers.wrapped': object()}):\n"
        "    pass\n"
        "with patch.dict('sys.modules', {'x': object()}):\n"
        "    pass\n"
    )
    lines = checker._import_time_offender_lines(tree)
    assert lines
    assert checker._module_level_offenders(tree) == []


def test_module_level_firestore_emulator_env_is_isolated():
    tree = ast.parse("import os\n" "os.environ.setdefault('FIRESTORE_EMULATOR_HOST', 'localhost:8787')\n")
    assert checker._import_time_offender_lines(tree)
    assert checker._module_level_offenders(tree) == []


def test_imported_local_helper_call_is_an_import_time_offender(tmp_path, monkeypatch, capsys):
    root = tmp_path / "repo"
    tests = root / "backend" / "tests" / "unit"
    tests.mkdir(parents=True)
    (tests / "helper_mod.py").write_text(
        "import sys\n" "def install_stub():\n" "    sys.modules['fake.dep'] = object()\n",
        encoding="utf-8",
    )
    (tests / "test_uses_imported.py").write_text(
        "from tests.unit.helper_mod import install_stub\n" "install_stub()\n" "def test_ok():\n" "    assert True\n",
        encoding="utf-8",
    )
    (tests / "test_uses_in_fixture.py").write_text(
        "from tests.unit.helper_mod import install_stub\n" "def test_ok():\n" "    install_stub()\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(checker, "REPO_ROOT", root)
    code = checker.main(["--print-isolate-set", "--root", str(root / "backend")])
    printed = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert code == 0
    assert "tests/unit/test_uses_imported.py" in printed
    assert "tests/unit/test_uses_in_fixture.py" not in printed


def test_print_isolate_set_exits_zero_and_names_offenders(tmp_path, monkeypatch, capsys):
    root = tmp_path / "repo"
    tests = root / "backend" / "tests" / "unit"
    tests.mkdir(parents=True)
    (tests / "test_helper.py").write_text(
        "import sys\n" "def _mod(name):\n" "    sys.modules[name] = object()\n" "_mod('database.advice')\n",
        encoding="utf-8",
    )
    (tests / "test_patch.py").write_text(
        "import sys\n"
        "from unittest.mock import patch\n"
        "with patch.dict(sys.modules, {'routers.wrapped': object()}):\n"
        "    pass\n",
        encoding="utf-8",
    )
    (tests / "test_clean.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (tests / "test_order_sensitive.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    monkeypatch.setattr(checker, "PROCESS_ISOLATED_TESTS", {"backend/tests/unit/test_order_sensitive.py"})
    allow = root / "allowlist"
    allow.write_text("backend/tests/unit/test_helper.py\n", encoding="utf-8")
    monkeypatch.setattr(checker, "REPO_ROOT", root)
    code = checker.main(["--print-isolate-set", "--root", str(root / "backend"), "--allowlist", str(allow)])
    printed = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert code == 0
    assert "tests/unit/test_helper.py" in printed
    assert "tests/unit/test_patch.py" in printed
    assert "tests/unit/test_order_sensitive.py" in printed
    assert "tests/unit/test_clean.py" not in printed


def test_print_isolate_set_is_quiet_enough_for_wc(tmp_path, monkeypatch, capsys):
    root = tmp_path / "repo"
    (root / "backend" / "tests").mkdir(parents=True)
    monkeypatch.setattr(checker, "REPO_ROOT", root)
    code = checker.main(["--print-isolate-set", "--root", str(root / "backend")])
    captured = capsys.readouterr()
    assert code == 0
    assert "Checked" not in captured.out
    assert captured.err == ""


def test_top_level_import_main_and_clean_slate_sys_modules_probes_are_isolated(tmp_path, monkeypatch, capsys):
    root = tmp_path / "repo"
    tests = root / "backend" / "tests" / "unit"
    tests.mkdir(parents=True)
    (tests / "test_imports_main.py").write_text("import main\ndef test_ok():\n    assert main\n", encoding="utf-8")
    (tests / "test_not_in_modules.py").write_text(
        "import sys\ndef test_lazy():\n    assert 'firebase_admin' not in sys.modules\n",
        encoding="utf-8",
    )
    (tests / "test_scans_modules.py").write_text(
        "import sys\ndef test_scan():\n    assert not {n for n in sys.modules if n.startswith('foo')}\n",
        encoding="utf-8",
    )
    (tests / "test_clean.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    file_list = tmp_path / "abs-files.txt"
    file_list.write_text(
        "\n".join(
            str(tests / name)
            for name in (
                "test_imports_main.py",
                "test_not_in_modules.py",
                "test_scans_modules.py",
                "test_clean.py",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(checker, "REPO_ROOT", root)
    code = checker.main(["--print-isolate-set", "--root", str(root / "backend"), "--files", str(file_list)])
    printed = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert code == 0
    assert "tests/unit/test_imports_main.py" in printed
    assert "tests/unit/test_not_in_modules.py" in printed
    assert "tests/unit/test_scans_modules.py" in printed
    assert "tests/unit/test_clean.py" not in printed


def test_process_profiler_needs_clean_interpreter():
    tree = ast.parse("import sys\ndef test_trace():\n    sys.setprofile(trace)\n")
    assert checker._sys_modules_clean_slate_read_lines(tree, {"sys"}, set()) == [3]


def test_parakeet_model_selection_at_collection_is_isolated():
    tree = ast.parse("import os\nos.environ.setdefault('PARAKEET_STREAM_MODEL', 'test-model')\n")
    assert checker._import_time_offender_lines(tree) == [2]
