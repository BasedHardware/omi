from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import config, safety
from dev_harness import cli

REPO_ROOT = Path(__file__).resolve().parents[3]
DEV_HARNESS_ROOT = REPO_ROOT / "scripts" / "dev-harness"


def _prepend_dev_harness_pythonpath(env: dict[str, str]) -> None:
    entries = [str(DEV_HARNESS_ROOT)]
    if existing := env.get("PYTHONPATH"):
        entries.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(entries)


def test_child_pythonpath_uses_the_selected_host_separator(tmp_path: Path) -> None:
    env = {"PYTHONPATH": str(tmp_path / "existing")}
    first = tmp_path / "scripts" / "dev-harness"
    second = tmp_path / "backend"

    cli._prepend_pythonpath(env, first, second)

    assert env["PYTHONPATH"].split(os.pathsep) == [str(first), str(second), str(tmp_path / "existing")]


def test_offline_check_skips_provider_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT)

    missing, warnings = cli.prerequisite_report(cfg)

    assert not any("OPENAI_API_KEY" in item or "DEEPGRAM_API_KEY" in item for item in missing)
    assert any("offline" in item for item in warnings)


def test_real_check_lists_provider_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("agents", encoding="utf-8")
    (repo / ".git").mkdir()
    (repo / "backend").mkdir()
    for key in ("OPENAI_API_KEY", "DEEPGRAM_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PROVIDER_MODE", "real")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(repo)

    missing, warnings = cli.prerequisite_report(cfg)

    assert any("OPENAI_API_KEY" in item for item in missing)
    # Only OpenAI blocks real mode; Deepgram is retired and Gemini/Anthropic are optional.
    assert not any(key in item for item in missing for key in ("DEEPGRAM", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"))
    assert any(item.startswith("GEMINI_API_KEY not set") for item in warnings)
    assert any(item.startswith("ANTHROPIC_API_KEY not set") for item in warnings)


def _real_cfg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> config.HarnessConfig:
    for key in ("OMI_LOCAL_STT", "SONIOX_API_KEY", "OMI_HARNESS_PROFILE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PROVIDER_MODE", "real")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    (repo / "backend").mkdir(parents=True)
    (repo / "AGENTS.md").write_text("agents", encoding="utf-8")
    (repo / ".git").mkdir()
    return config.load_config(repo)


def test_real_mode_needs_a_live_stt_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The backend refuses to start with Soniox in its default chain and no key; say so before dev-up."""
    cfg = _real_cfg(monkeypatch, tmp_path)
    blocker = cli._live_stt_unconfigured(cfg)
    assert blocker is not None and "OMI_LOCAL_STT=parakeet" in blocker and "SONIOX_API_KEY" in blocker

    monkeypatch.setenv("OMI_LOCAL_STT", "parakeet")
    assert cli._live_stt_unconfigured(cfg) is None

    monkeypatch.delenv("OMI_LOCAL_STT")
    monkeypatch.setenv("SONIOX_API_KEY", "soniox-test-key")
    assert cli._live_stt_unconfigured(cfg) is None


def test_offline_mode_has_no_live_stt_blocker(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _real_cfg(monkeypatch, tmp_path)
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    cfg = config.load_config(tmp_path / "repo")
    assert cli._live_stt_unconfigured(cfg) is None


def _fake_java(returncode: int, stderr: str = "") -> object:
    return lambda *_args, **_kwargs: subprocess.CompletedProcess([], returncode, stderr=stderr)


def test_java_stub_that_exits_nonzero_is_not_a_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    """macOS ships /usr/bin/java as a stub that is always on PATH but has no JVM behind it.

    A PATH lookup therefore passes on every Mac, and the missing runtime only surfaces
    ~135s later as an unexplained firestore/auth health-check timeout.
    """
    monkeypatch.setattr(cli, "_which", lambda _name: "/usr/bin/java")
    monkeypatch.setattr(cli.subprocess, "run", _fake_java(1))

    assert cli._java_major_version() is None


def test_java_reports_its_major_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_which", lambda _name: "/usr/bin/java")
    monkeypatch.setattr(
        cli.subprocess, "run", _fake_java(0, 'openjdk version "21.0.12.1" 2026-08-18\n')
    )

    assert cli._java_major_version() == 21


def test_legacy_java_1_8_version_line_reports_major_8(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_which", lambda _name: "/usr/bin/java")
    monkeypatch.setattr(cli.subprocess, "run", _fake_java(0, 'java version "1.8.0_191"\n'))

    assert cli._java_major_version() == 8


def test_missing_java_runtime_is_reported_as_a_prerequisite(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr(cli, "_java_major_version", lambda: None)
    cfg = config.load_config(REPO_ROOT)

    missing, _warnings = cli.prerequisite_report(cfg)

    assert any("java runtime" in item for item in missing)


def test_missing_uvicorn_names_setup_backend(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr(cli, "_python_importable", lambda name: False if name == "uvicorn" else True)
    cfg = config.load_config(REPO_ROOT)

    missing, _warnings = cli.prerequisite_report(cfg)

    assert any("uvicorn" in item and "make lane-backend" in item for item in missing)


def test_pre_21_java_is_reported_as_a_prerequisite(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """firebase-tools rejects JDKs before 21, so the harness must too — not at
    emulator start (45s/90s health-check timeout) but in the prereq report.
    """
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr(cli, "_java_major_version", lambda: 17)
    cfg = config.load_config(REPO_ROOT)

    missing, _warnings = cli.prerequisite_report(cfg)

    assert any("too old" in item and "17" in item and "Java 21" in item for item in missing)


def test_minimum_node_major_reads_the_pinned_firebase_tools_engines_range() -> None:
    assert cli._minimum_node_major_for_firebase_tools(REPO_ROOT) == 20


def test_node_major_version_parses_the_node_version_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, stdout="v18.19.0\n"),
    )

    assert cli._node_major_version() == 18


def test_old_node_on_path_is_reported_as_a_prerequisite(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A contributor with Node 16/18 on PATH passes the bare `_which("node")` check today,

    then only hits an opaque failure once the Firestore emulator tries to start under
    npx-launched firebase-tools, which requires Node >= 20.
    """
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr(cli, "_which", lambda _name: "/usr/bin/node")
    monkeypatch.setattr(cli, "_node_major_version", lambda: 18)
    cfg = config.load_config(REPO_ROOT)

    missing, _warnings = cli.prerequisite_report(cfg)

    assert any("node >= 20" in item and "v18" in item for item in missing)


def test_current_node_on_path_is_not_reported_as_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr(cli, "_which", lambda _name: "/usr/bin/node")
    monkeypatch.setattr(cli, "_node_major_version", lambda: 22)
    cfg = config.load_config(REPO_ROOT)

    missing, _warnings = cli.prerequisite_report(cfg)

    assert not any(item.startswith("node >=") for item in missing)


def test_npx_firebase_tools_does_not_wait_on_an_install_prompt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without --yes, npx asks "Ok to proceed? (y)" on a pipe nothing can answer.

    The emulator runs detached with stdout redirected to a log file, so the prompt
    blocks forever and the failure presents as a health-check timeout instead.
    """
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT, create_layout=True)

    command = cli._firebase_command(cfg)

    assert command[:5] == ["npx", "--prefix", str(REPO_ROOT), "--yes", "firebase-tools@15.22.0"]


def test_firebase_command_ignores_global_cli_and_uses_repo_pin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr(cli, "_which", lambda name: "/opt/homebrew/bin/firebase" if name == "firebase" else None)
    cfg = config.load_config(REPO_ROOT, create_layout=True)

    command = cli._firebase_command(cfg)

    assert command[:5] == ["npx", "--prefix", str(REPO_ROOT), "--yes", "firebase-tools@15.22.0"]


def test_firebase_command_writes_the_configured_emulator_ports(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("OMI_HARNESS_PORT_OFFSET", "321")
    cfg = config.load_config(REPO_ROOT, create_layout=True)
    command = cli._firebase_command(cfg)
    config_path = Path(command[command.index("--config") + 1])
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    assert payload["emulators"]["firestore"]["port"] == 8406
    assert payload["emulators"]["auth"]["port"] == 9420


def test_dev_bind_host_defaults_to_loopback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("OMI_DEV_BIND_HOST", raising=False)
    monkeypatch.delenv("OMI_DEV_HOST", raising=False)
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))

    cfg = config.load_config(REPO_ROOT)

    assert cfg.dev_bind_host == "127.0.0.1"


def test_dev_bind_host_falls_back_to_app_dev_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # #11774: a contributor who follows the documented physical-device setup sets
    # only OMI_DEV_HOST (the build-side var, app/setup.sh:53). The harness must
    # pick that up too, or the app is built to expect a reachable harness that
    # never actually listens anywhere but loopback.
    monkeypatch.delenv("OMI_DEV_BIND_HOST", raising=False)
    monkeypatch.setenv("OMI_DEV_HOST", "192.168.1.50")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))

    cfg = config.load_config(REPO_ROOT)

    # Binds all interfaces rather than the literal LAN address, so loopback
    # callers (health checks, a booted simulator) keep working alongside it.
    assert cfg.dev_bind_host == "0.0.0.0"


def test_dev_bind_host_prefers_explicit_bind_host_over_app_dev_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("OMI_DEV_BIND_HOST", "100.64.1.2")
    monkeypatch.setenv("OMI_DEV_HOST", "192.168.1.50")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))

    cfg = config.load_config(REPO_ROOT)

    assert cfg.dev_bind_host == "0.0.0.0"


def test_dev_bind_host_rejects_a_public_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OMI_DEV_HOST", "203.0.113.5")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))

    with pytest.raises(safety.SafetyError, match="private"):
        config.load_config(REPO_ROOT)


def test_firebase_command_binds_emulators_to_the_resolved_dev_bind_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The Auth emulator is what a physical device's Firebase SDK connects to
    # directly, so it must follow the same bind host as the backend (#11774).
    monkeypatch.setenv("OMI_DEV_HOST", "192.168.1.50")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT, create_layout=True)

    command = cli._firebase_command(cfg)

    config_path = Path(command[command.index("--config") + 1])
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    assert payload["emulators"]["firestore"]["host"] == "0.0.0.0"
    assert payload["emulators"]["auth"]["host"] == "0.0.0.0"


def test_app_services_bind_to_the_resolved_dev_bind_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OMI_DEV_HOST", "192.168.1.50")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT, create_layout=True)

    started: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(
        cli,
        "_start_process",
        lambda cfg, service, command, **kwargs: started.append((service, command)),
    )

    cli._start_app_services(cfg)

    # task-queue listens nowhere; the offline fake LLM (when started) is reached on loopback only.
    # local-stripe binds there too: the phone opens its checkout page.
    assert {service for service, _ in started} - {"fake-llm"} == {
        "local-stripe",
        "task-queue",
        "llm-gateway",
        "backend",
        "desktop-backend",
    }
    for service, command in started:
        if service in ("task-queue", "fake-llm"):
            assert "--host" not in command
            continue
        host_index = command.index("--host") + 1
        assert command[host_index] == "0.0.0.0", f"{service} did not bind to the resolved dev_bind_host"


def test_wait_health_returns_services_that_exhaust_their_deadlines(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT)
    ticks = iter((0.0, 181.0))
    monkeypatch.setattr(cli.time, "time", lambda: next(ticks))
    monkeypatch.setattr(cli, "_process_records", lambda _cfg: [])

    failures = cli._wait_health(cfg)

    assert failures == [
        "firestore: not healthy after 45s at http://127.0.0.1:8085/",
        "auth: not healthy after 90s at http://127.0.0.1:9099/",
        "typesense: not healthy after 45s at http://127.0.0.1:8108/collections",
        "backend: not healthy after 180s at http://127.0.0.1:8000/docs",
        "llm-gateway: not healthy after 60s at http://127.0.0.1:9080/health",
        "desktop-backend: not healthy after 60s at http://127.0.0.1:10201/health",
        "redis: not healthy after 30s at 127.0.0.1:6380",
        "fake-llm: not healthy after 45s at http://127.0.0.1:8007/health",
        "local-stripe: not healthy after 45s at http://127.0.0.1:8006/health",
        "task-queue: not healthy after 45s at its process",
    ]


def test_wait_health_discards_transient_failure_after_recovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT)
    ticks = iter((0.0, 1.0, 2.0))
    monkeypatch.setattr(cli.time, "time", lambda: next(ticks))
    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(cli, "_process_records", lambda _cfg: [{"service": "task-queue", "pid": 4242}])
    monkeypatch.setattr(cli.safety, "process_exists", lambda _pid: True)
    monkeypatch.setattr(cli, "_port_open", lambda _host, _port: True)
    outcomes = iter([(False, "connection refused")] * 8 + [(True, "ok")] * 8)
    monkeypatch.setattr(cli, "_http_ok", lambda _url, headers=None: next(outcomes))

    assert cli._wait_health(cfg) == []


def test_status_health_label_uses_http_probe_and_preserves_degraded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT)

    monkeypatch.setattr(cli, "_port_open", lambda _host, _port: True)
    monkeypatch.setattr(cli, "_http_ok", lambda _url, headers=None: (True, "HTTP 200"))
    assert cli._status_health_label(cfg, "backend", alive=True, port=cfg.backend_port) == "HTTP 200"

    monkeypatch.setattr(cli, "_http_ok", lambda _url, headers=None: (False, "connection refused"))
    assert (
        cli._status_health_label(cfg, "backend", alive=True, port=cfg.backend_port)
        == "degraded (connection refused)"
    )

    monkeypatch.setattr(cli, "_port_open", lambda _host, _port: False)
    assert cli._status_health_label(cfg, "backend", alive=False, port=cfg.backend_port) == "port-closed"


def test_reset_command_is_idempotent_with_temp_state(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PROVIDER_MODE"] = "offline"
    env["OMI_LOCAL_STATE_ROOT"] = str(tmp_path / "state")
    _prepend_dev_harness_pythonpath(env)

    for _ in range(2):
        result = subprocess.run(
            [sys.executable, "-m", "dev_harness.cli", "reset"],
            cwd=REPO_ROOT,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=30,
        )
        assert result.returncode == 0, result.stdout
        assert "Reset complete" in result.stdout

    layout = safety.layout_for_instance(REPO_ROOT, "default", env)
    assert layout.sentinel_path.is_file()
    safety.read_and_validate_sentinel(layout.state_root, repo_root=REPO_ROOT, instance="default")


def test_status_reports_seeded_scenario_and_summary_path(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PROVIDER_MODE"] = "offline"
    env["OMI_LOCAL_STATE_ROOT"] = str(tmp_path / "state")
    _prepend_dev_harness_pythonpath(env)

    seed = subprocess.run(
        [sys.executable, "scripts/dev-harness/seed-memory-scenario.py", "happy_path", "--dry-run"],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=30,
    )
    assert seed.returncode == 0, seed.stdout

    result = subprocess.run(
        [sys.executable, "-m", "dev_harness.cli", "status"],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout
    assert "scenario_id: happy_path" in result.stdout
    assert "seeded_users: alice, bob, local_default_user" in result.stdout
    assert "session_summary_path:" in result.stdout
    assert "PROVIDER_MODE=offline active" in result.stdout


def test_session_summary_is_local_emulator_non_activation(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PROVIDER_MODE"] = "offline"
    env["OMI_LOCAL_STATE_ROOT"] = str(tmp_path / "state")
    _prepend_dev_harness_pythonpath(env)

    seed = subprocess.run(
        [sys.executable, "scripts/dev-harness/seed-memory-scenario.py", "happy_path", "--dry-run"],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=30,
    )
    assert seed.returncode == 0, seed.stdout
    summary = subprocess.run(
        [sys.executable, "-m", "dev_harness.cli", "summary"],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=30,
    )
    assert summary.returncode == 0, summary.stdout
    path = Path(summary.stdout.strip())
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["evidence_class"] == "LOCAL_EMULATOR_DEV"
    assert payload["activation_eligible"] is False
    assert payload["provider_mode"] == "offline"
    assert payload["memory_write_attempt_instrumentation"]["instrumented"] is False
    assert "before_digest" in payload["protected_state_digest"]
    assert any("Not DEV_CLOUD_PROOF" in item for item in payload["non_claims"])


_DETACHED_PORT_HOLDER = """
import socket, sys, time

sock = socket.socket()
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind(("127.0.0.1", {port}))
sock.listen(8)
sys.stdout.write("ready\\n")
sys.stdout.flush()
time.sleep(300)
"""

_SUPERVISED_PARENT = """
import subprocess, sys, time

subprocess.Popen([sys.executable, "-c", {holder!r}], start_new_session=True)
time.sleep(300)
"""

# dev-up exits and leaves the supervisors running, so the process under test is an
# orphan reaped by init — not a child of the caller that would linger as a zombie.
_ORPHANING_LAUNCHER = """
import subprocess, sys

proc = subprocess.Popen(sys.argv[1:], start_new_session=True,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(proc.pid)
"""


def _wait_for_listener(port: int, *, timeout: float = 20.0) -> tuple[int, ...]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        pids = safety.listening_pids(port)
        if pids:
            return pids
        time.sleep(0.1)
    return ()


def test_down_reaps_a_detached_child_still_holding_the_service_port(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The Firestore emulator JVM is spawned detached (its own session), so signalling
    the supervisor's process group never reaches it and it keeps port 8085."""

    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT, create_layout=True)
    port = cfg.firestore_port
    if safety.listening_pids(port):
        pytest.skip(f"port {port} is already in use on this machine")

    env = os.environ.copy()
    _prepend_dev_harness_pythonpath(env)
    marker = cli._marker(cfg, "firestore")
    holder = _DETACHED_PORT_HOLDER.format(port=port)
    launched = subprocess.run(
        [
            sys.executable,
            "-c",
            _ORPHANING_LAUNCHER,
            sys.executable,
            "-m",
            "dev_harness.supervise",
            "--marker",
            marker,
            "--service",
            "firestore",
            "--",
            sys.executable,
            "-c",
            _SUPERVISED_PARENT.format(holder=holder),
        ],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        timeout=30,
    )
    supervisor_pid = int(launched.stdout.strip())
    try:
        cli._save_manifests(
            cfg,
            [
                {
                    "service": "firestore",
                    "pid": supervisor_pid,
                    "process_group": supervisor_pid,
                    "port": port,
                    "endpoint": f"127.0.0.1:{port}",
                    "ownership_marker": marker,
                }
            ],
        )
        assert _wait_for_listener(port), "detached port holder never came up"

        cli._stop_owned(cfg)

        assert safety.listening_pids(port) == (), f"port {port} still held after dev-down"
        assert not safety.process_exists(supervisor_pid), "supervisor survived dev-down"
    finally:
        for pid in safety.listening_pids(port) + (supervisor_pid,):
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


def test_restart_stops_application_services_and_keeps_the_data_services(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    cfg = config.load_config(REPO_ROOT, create_layout=True)
    records = [
        {"service": name, "pid": os.getpid()} for name in ("firestore", "redis", "typesense", "backend", "pusher")
    ]
    signalled: list[str] = []
    saved: list[list[str]] = []
    monkeypatch.setattr(cli, "_process_records", lambda _cfg: records)
    monkeypatch.setattr(safety, "validate_owned_pid", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(safety, "descendant_pids", lambda _pid: ())
    monkeypatch.setattr(cli, "_signal_owned_process_group", lambda _pid, service: signalled.append(service))
    monkeypatch.setattr(cli.os, "killpg", lambda _pid, _sig: None)
    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: None)
    clock = iter(range(0, 10_000, 5))
    monkeypatch.setattr(cli.time, "time", lambda: next(clock))
    monkeypatch.setattr(cli, "_save_manifests", lambda _cfg, items: saved.append([str(r["service"]) for r in items]))

    cli._stop_owned(cfg, keep=cli.INFRASTRUCTURE_SERVICES)

    assert signalled == ["backend", "pusher"]
    # Kept services stay in the manifest, so the next `up` reuses them instead of starting new ones.
    assert saved == [["firestore", "redis", "typesense", "backend", "pusher"]]


def test_docker_app_is_started_and_awaited_on_macos(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "OrbStack.app").mkdir()
    monkeypatch.setattr(cli, "_APPLICATIONS_DIR", tmp_path)
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    monkeypatch.delenv("OMI_DEV_NO_DOCKER_AUTOSTART", raising=False)
    monkeypatch.delenv("OMI_TYPESENSE_RUNTIME", raising=False)
    monkeypatch.setattr(cli.shutil, "which", lambda name: None if name == "typesense-server" else f"/bin/{name}")
    monkeypatch.delenv("OMI_TYPESENSE_SERVER_BIN", raising=False)
    opened: list[list[str]] = []
    health = iter([False, False, True])

    def fake_run(cmd, **_kwargs):
        opened.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    def fake_healthy() -> bool:
        return next(health)

    fake_healthy.cache_clear = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    monkeypatch.setattr(cli, "_docker_daemon_healthy", fake_healthy)
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)

    assert cli.start_docker_app_if_installed(timeout_s=30) == "OrbStack"
    assert opened == [["open", "-a", "OrbStack"]]


def test_docker_autostart_leaves_a_native_typesense_alone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "OrbStack.app").mkdir()
    monkeypatch.setattr(cli, "_APPLICATIONS_DIR", tmp_path)
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    monkeypatch.delenv("OMI_DEV_NO_DOCKER_AUTOSTART", raising=False)
    monkeypatch.delenv("OMI_TYPESENSE_RUNTIME", raising=False)
    monkeypatch.delenv("OMI_TYPESENSE_SERVER_BIN", raising=False)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(cli, "_docker_daemon_healthy", lambda: False)
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: pytest.fail("must not open an app"))

    assert cli.start_docker_app_if_installed() is None


def test_docker_autostart_can_be_turned_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "OrbStack.app").mkdir()
    monkeypatch.setattr(cli, "_APPLICATIONS_DIR", tmp_path)
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    monkeypatch.setenv("OMI_DEV_NO_DOCKER_AUTOSTART", "1")
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: pytest.fail("must not open an app"))

    assert cli.start_docker_app_if_installed() is None


def test_reset_onboarding_clears_the_users_onboarding_field_and_admission(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    config.load_config(REPO_ROOT).layout.state_root.mkdir(parents=True)
    monkeypatch.setattr(cli.safety, "read_and_validate_sentinel", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_http_ok", lambda *_a, **_k: (True, "HTTP 200"))
    calls: list[tuple[str, str, bytes | None]] = []

    def fake_request(url: str, method: str, body: bytes | None = None) -> int:
        calls.append((url, method, body))
        return 200

    monkeypatch.setattr(cli, "_firestore_emulator_request", fake_request)

    assert cli.main(["reset-onboarding", "--uid", "tester-1"]) == 0
    patch, delete = calls
    assert patch[1] == "PATCH"
    assert "/documents/users/tester-1?updateMask.fieldPaths=onboarding&currentDocument.exists=true" in patch[0]
    assert patch[0].startswith("http://127.0.0.1:")
    assert delete[1] == "DELETE"
    assert delete[0].endswith("/documents/users/tester-1/onboarding_admission/current")


def test_reset_onboarding_refuses_a_path_like_uid(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    config.load_config(REPO_ROOT).layout.state_root.mkdir(parents=True)
    monkeypatch.setattr(cli.safety, "read_and_validate_sentinel", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_firestore_emulator_request", lambda *a, **k: pytest.fail("must not write"))

    assert cli.main(["reset-onboarding", "--uid", "../users/other"]) == 2


def test_reset_onboarding_encodes_the_uid_as_one_path_segment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    config.load_config(REPO_ROOT).layout.state_root.mkdir(parents=True)
    monkeypatch.setattr(cli.safety, "read_and_validate_sentinel", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_http_ok", lambda *_a, **_k: (True, "HTTP 200"))
    urls: list[str] = []
    monkeypatch.setattr(cli, "_firestore_emulator_request", lambda url, *_a, **_k: urls.append(url) or 200)

    assert cli.main(["reset-onboarding", "--uid", "a?b#c"]) == 0
    assert "/documents/users/a%3Fb%23c?updateMask" in urls[0]
    assert urls[1].endswith("/documents/users/a%3Fb%23c/onboarding_admission/current")


def test_reset_onboarding_without_a_stack_names_the_remedy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "missing"))
    monkeypatch.setattr(cli, "_firestore_emulator_request", lambda *a, **k: pytest.fail("must not write"))

    assert cli.main(["reset-onboarding"]) == 1
    assert "make dev-up" in capsys.readouterr().out
