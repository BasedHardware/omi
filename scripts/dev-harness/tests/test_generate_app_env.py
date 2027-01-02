from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

from scripts.git_test_env import clean_git_env

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "dev-harness" / "generate-app-env.sh"


def test_generate_app_env_is_non_destructive() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    invocations = [
        line
        for line in text.splitlines()
        if "pub run build_runner" in line and not line.lstrip().startswith("#")
    ]
    assert invocations, "expected a build_runner invocation"
    for line in invocations:
        assert "--delete-conflicting-outputs" not in line
        assert "--build-filter" not in line


def test_generate_app_env_restores_tracked_files_deleted_by_build_runner(tmp_path: Path) -> None:
    env = clean_git_env()
    repo = tmp_path / "repo"
    app = repo / "app" / "lib" / "env"
    app.mkdir(parents=True)
    tracked = repo / "app" / "lib" / "utils" / "manifest"
    tracked.mkdir(parents=True)
    (tracked / "manifest.g.dart").write_text("// tracked\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=repo, env=env, check=True, capture_output=True)
    subprocess.run(["git", "add", "app/lib/utils/manifest/manifest.g.dart"], cwd=repo, env=env, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "track"],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    flutter = bin_dir / "flutter"
    flutter.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        "# Invoked with cwd=app (generate-app-env.sh cds there).\n"
        "rm -f lib/utils/manifest/manifest.g.dart\n"
        "mkdir -p lib/env\n"
        "echo '// generated' > lib/env/dev_env.g.dart\n"
        "echo '// generated' > lib/env/prod_env.g.dart\n",
        encoding="utf-8",
    )
    flutter.chmod(flutter.stat().st_mode | stat.S_IXUSR)

    env["FLUTTER_BIN"] = str(flutter)
    script = SCRIPT.read_text(encoding="utf-8")
    local = repo / "scripts" / "dev-harness"
    local.mkdir(parents=True)
    (local / "generate-app-env.sh").write_text(script, encoding="utf-8")
    (local / "generate-app-env.sh").chmod(0o755)

    completed = subprocess.run(
        ["bash", str(local / "generate-app-env.sh")],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert (tracked / "manifest.g.dart").is_file(), "tracked manifest.g.dart must survive"
    assert (tracked / "manifest.g.dart").read_text(encoding="utf-8") == "// tracked\n"
    assert (app / "dev_env.g.dart").is_file()


def test_app_entrypoints_use_cached_flutter_without_project_link(tmp_path: Path) -> None:
    app = tmp_path / "app"
    (app / "scripts").mkdir(parents=True)
    for name in ("setup.sh", "test.sh", ".fvmrc", "scripts/use_flutter.sh"):
        (app / name).write_bytes((REPO_ROOT / "app" / name).read_bytes())
    # Stand in for unrelated shell and Python checks and an already bootstrapped app.
    for name in (
        "scripts/validate_mobile_build_config_test.sh",
        "scripts/mobile_build_wrapper_test.sh",
        "scripts/build_provenance_dart_defines_test.sh",
        "scripts/check_hermetic_test_env_test.sh",
        "scripts/install_release_firebase_config_test.sh",
        "test/shell/l10n_tool_test.sh",
        "scripts/check_hermetic_test_env.sh",
        "tool/test_wal_receipt_restart.sh",
        "lib/firebase_options_dev.dart",
        "lib/firebase_options_prod.dart",
        "lib/env/dev_env.g.dart",
        "lib/env/prod_env.g.dart",
        "bin/python3",
    ):
        stub = app / name
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text("#!/bin/sh\n")
        stub.chmod(0o755)
    pin = json.loads((app / ".fvmrc").read_text())["flutter"]
    cached = tmp_path / "fvm/versions" / pin / "bin"
    cached.mkdir(parents=True)
    for directory in (cached, app / "bin"):
        flutter = directory / "flutter"
        flutter.write_text('#!/bin/sh\necho "$0"\n')
        flutter.chmod(0o755)
    env = {"HOME": str(tmp_path), "PATH": f"{app}/bin:/usr/bin:/bin"}
    setup = subprocess.check_output(
        ["bash", "-c", "source ./setup.sh >/dev/null && flutter --version"], cwd=app, env=env, text=True
    )
    tests = subprocess.check_output(["bash", "test.sh"], cwd=app, env=env, text=True)
    assert (setup.strip(), tests.splitlines()) == (str(cached / "flutter"), [str(cached / "flutter")] * 2)
