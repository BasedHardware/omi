"""Default-stack conversation finalization: composed environments, processes and the probe's finish checks.

Nothing here starts a harness process or opens a socket. One test imports the
backend's own dispatch module in a subprocess to check the bindings it accepts.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import cli, config, listen_probe, local_finalize, local_task_queue, safety  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_PYTHON = REPO_ROOT / "backend" / ".venv" / "bin" / "python"


def _cfg(tmp_path: Path, provider_mode: str = "offline", backend_port: int = 8000) -> config.HarnessConfig:
    return config.HarnessConfig(
        repo_root=REPO_ROOT,
        instance="default",
        provider_mode=provider_mode,
        layout=safety.layout_for_instance(REPO_ROOT, "default", {"OMI_LOCAL_STATE_ROOT": str(tmp_path / "state")}),
        backend_port=backend_port,
    )


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("OMI_LOCAL_STT", "OMI_HARNESS_PROFILE", "OMI_HARNESS_PROD_SNAPSHOT", "OMI_DEV_HOST"):
        monkeypatch.delenv(name, raising=False)


def test_backend_gets_productions_finalization_dispatch_on_its_own_loopback_port(tmp_path: Path) -> None:
    env = local_finalize.backend_overrides(_cfg(tmp_path, backend_port=12000))
    assert env["LISTEN_FINALIZATION_DISPATCH_MODE"] == "cloud_tasks"
    assert env["LISTEN_FINALIZATION_TASKS_QUEUE"] == "conversation-finalization"
    assert env["LISTEN_FINALIZATION_TASKS_HANDLER_URL"] == (
        "http://127.0.0.1:12000/v1/conversation-finalization-jobs/run"
    )
    assert env["LISTEN_FINALIZATION_TASKS_INVOKER_SA"] == "local-tasks-invoker@demo-omi-local.iam.gserviceaccount.com"
    assert env["SYNC_TASKS_PROJECT"] == "demo-omi-local"  # an emulator project, never production's
    # Production values the finalizer needs (backend/deploy/runtime_env.yaml).
    assert env["OMI_SHAPED_AGENT_MODE"] == "on"
    assert env["MEMORY_ENABLED"] == "on"


def _declared(node, name: str, found: set[str]) -> set[str]:
    """Every literal ``value`` runtime_env.yaml declares for ``name``, in any service."""
    if isinstance(node, dict):
        for key, child in node.items():
            if key == name and isinstance(child, dict) and "value" in child:
                found.add(str(child["value"]))
            _declared(child, name, found)
    elif isinstance(node, list):
        for child in node:
            _declared(child, name, found)
    return found


def test_overrides_are_values_production_declares(tmp_path: Path) -> None:
    import yaml

    document = yaml.safe_load((REPO_ROOT / "backend" / "deploy" / "runtime_env.yaml").read_text(encoding="utf-8"))
    overrides = local_finalize.backend_overrides(_cfg(tmp_path, provider_mode="real"))
    for name in (
        "LISTEN_FINALIZATION_DISPATCH_MODE",
        "LISTEN_FINALIZATION_TASKS_QUEUE",
        "LISTEN_FINALIZATION_TASKS_MAX_ATTEMPTS",
        "SYNC_TASKS_LOCATION",
        "OMI_SHAPED_AGENT_MODE",
        "MEMORY_ENABLED",
    ):
        assert overrides[name] in _declared(document, name, set()), name


def test_task_queue_env_is_shared_and_its_secret_stays_owner_only(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    backend = local_finalize.backend_overrides(cfg)
    dispatcher = local_finalize.dispatcher_env(cfg)
    for name in (local_task_queue.DB_ENV, local_task_queue.SECRET_ENV, local_task_queue.SETTINGS_ENV):
        assert backend[name] == dispatcher[name]
    assert Path(backend[local_task_queue.DB_ENV]).is_relative_to(cfg.layout.state_root)
    secret = cfg.layout.services_dir / "tasks" / "secret"
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    queues = json.loads(backend[local_task_queue.SETTINGS_ENV])
    assert queues["conversation-finalization"][0] == 5  # production's attempts


def test_offline_backend_talks_to_the_fake_llm_and_never_a_vendor(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    env = local_finalize.backend_env(cfg)
    assert env["OMI_LLM_GATEWAY_URL"] == "http://127.0.0.1:8007"
    assert env["OPENAI_BASE_URL"] == "http://127.0.0.1:8007/v1"
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:8007"
    assert env["OPENAI_API_KEY"].endswith("not-real")
    assert env["OMI_ENV_STAGE"] == "offline"
    assert local_finalize.fake_llm_command(cfg)[-3:] == [local_finalize.FAKE_LLM_MODULE, "--port", "8007"]
    module = REPO_ROOT / "backend" / Path(*local_finalize.FAKE_LLM_MODULE.split("."))
    assert module.with_suffix(".py").is_file()


def test_real_mode_keeps_the_llm_gateway_and_the_developers_keys(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(config, "provider_secrets_from_file", lambda cfg: {"OPENAI_API_KEY": "sk-test-not-real"})
    cfg = _cfg(tmp_path, provider_mode="real")
    env = local_finalize.backend_env(cfg)
    assert not local_finalize.fake_llm_enabled(cfg)
    assert env["OMI_LLM_GATEWAY_URL"] == cfg.llm_gateway_url
    assert "OPENAI_BASE_URL" not in env and "ANTHROPIC_BASE_URL" not in env
    assert env["OPENAI_API_KEY"] == "sk-test-not-real"
    assert env["LISTEN_FINALIZATION_DISPATCH_MODE"] == "cloud_tasks"


def test_offline_safety_admits_the_queue_secret_and_still_refuses_provider_secrets() -> None:
    child = safety.build_child_env({}, provider_mode="offline", extra={local_task_queue.SECRET_ENV: "local"})
    assert child[local_task_queue.SECRET_ENV] == "local"
    with pytest.raises(safety.SafetyError, match="OPENAI_API_KEY"):
        safety.build_child_env({}, provider_mode="offline", extra={"OPENAI_API_KEY": "sk-real"})


def test_dispatcher_env_carries_no_provider_credentials(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-ambient-not-real")
    env = local_finalize.dispatcher_env(_cfg(tmp_path))
    assert "OPENAI_API_KEY" not in env
    assert local_finalize.dispatcher_command()[-2:] == ["-m", "dev_harness.local_task_queue"]


@pytest.mark.skipif(not BACKEND_PYTHON.is_file(), reason="backend/.venv is not set up")
def test_end_gets_productions_rate_limit_not_the_base_one(tmp_path: Path) -> None:
    """Production's backend serves RATE_LIMIT_BOOST=100, a live-only key (backend/deploy/ops/live_only.yaml).

    Without it the stack enforced conversations:create's base 10 an hour, so the app's End answered
    429 ("Didn't go through") from the eleventh End in an hour while production allows a thousand.
    """
    import yaml

    live_only = yaml.safe_load((REPO_ROOT / "backend" / "deploy" / "ops" / "live_only.yaml").read_text())
    assert "backend" in live_only["prod"]["review"]["RATE_LIMIT_BOOST"]
    overrides = local_finalize.backend_overrides(_cfg(tmp_path))
    assert overrides["RATE_LIMIT_BOOST"] == "100"
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(REPO_ROOT / "backend"), **overrides}
    script = (
        "from utils.rate_limit_config import get_effective_limit as g;"
        " print(g('conversations:create')[0], g('dev:conversations')[0])"
    )
    result = subprocess.run(
        [str(BACKEND_PYTHON), "-c", script], env=env, capture_output=True, text=True, timeout=120, check=True
    )
    end, exempt = (int(value) for value in result.stdout.split())
    assert end == 1000
    assert exempt == 25  # boost-exempt ceilings keep their base value, as in production


@pytest.mark.skipif(not BACKEND_PYTHON.is_file(), reason="backend/.venv is not set up")
def test_backends_own_validator_accepts_the_bindings(tmp_path: Path) -> None:
    """utils.cloud_tasks decides whether End and the silence timeout take the durable route."""
    overrides = local_finalize.backend_overrides(_cfg(tmp_path))
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(REPO_ROOT / "backend"), **overrides}
    script = (
        "import json, utils.cloud_tasks as c; print(json.dumps([c.is_listen_finalization_dispatch_configured(),"
        " c.is_listen_finalization_tasks_configured(), c.listen_finalization_binding()]))"
    )
    result = subprocess.run(
        [str(BACKEND_PYTHON), "-c", script], env=env, capture_output=True, text=True, timeout=120, check=True
    )
    dispatch, tasks, binding = json.loads(result.stdout.strip().splitlines()[-1])
    assert dispatch and tasks
    assert binding["audience"] == binding["handler"] == overrides["LISTEN_FINALIZATION_TASKS_HANDLER_URL"]


def test_default_profile_starts_the_queue_the_fake_llm_and_the_queue_aware_backend(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT, create_layout=True)
    started: dict[str, dict] = {}
    monkeypatch.setattr(
        cli, "_start_process", lambda cfg, service, command, **kwargs: started.update({service: {**kwargs, "command": command}})
    )

    cli._start_app_services(cfg)

    assert list(started) == ["fake-llm", "local-stripe", "task-queue", "llm-gateway", "backend", "desktop-backend"]
    assert started["task-queue"]["port"] == 0  # listens nowhere; health is "process alive"
    assert started["fake-llm"]["port"] == cfg.backend_port + local_finalize.FAKE_LLM_PORT_OFFSET
    backend = started["backend"]
    assert local_finalize.BACKEND_APP in backend["command"]
    assert backend["env"]["LISTEN_FINALIZATION_DISPATCH_MODE"] == "cloud_tasks"


def test_real_mode_starts_no_fake_llm(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PROVIDER_MODE", "real")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr(config, "provider_secrets_from_file", lambda cfg: {})
    cfg = config.load_config(REPO_ROOT, create_layout=True)
    started: list[str] = []
    monkeypatch.setattr(cli, "_start_process", lambda cfg, service, command, **kwargs: started.append(service))

    cli._start_app_services(cfg)

    assert "fake-llm" not in started and "task-queue" in started


def test_status_line_names_the_queue_route_and_the_fake(tmp_path: Path) -> None:
    line = local_finalize.status_line(_cfg(tmp_path))
    assert "conversation-finalization" in line and "/v1/conversation-finalization-jobs/run" in line
    assert "offline fake at http://127.0.0.1:8007" in line
    assert "fake" not in local_finalize.status_line(_cfg(tmp_path, provider_mode="real"))


# ---- listen probe: finding and judging the finished conversation ---------------------------


def test_holding_conversation_is_the_one_storing_the_streamed_segments() -> None:
    rows = [
        {"id": "older", "transcript_segments": [{"id": "s0"}]},
        {"id": "this", "transcript_segments": [{"id": "s1"}, {"id": "s2"}]},
    ]
    assert listen_probe.holding_conversation_id(rows, {"s2"}) == "this"
    assert listen_probe.holding_conversation_id(rows, {"missing"}) is None
    assert listen_probe.holding_conversation_id([{"transcript_segments": [{"id": "s1"}]}], {"s1"}) is None


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"status": "completed", "structured": {"title": "T", "overview": "O"}}, True),
        ({"status": "processing", "structured": {"title": "T", "overview": "O"}}, False),
        ({"status": "completed", "structured": {"title": " ", "overview": "O"}}, False),
        ({"status": "completed", "structured": {"title": "T", "overview": ""}}, False),
        ({"status": "completed"}, False),
        (None, False),
        ([], False),
    ],
)
def test_finished_means_completed_with_a_title_and_an_overview(row, expected) -> None:
    assert listen_probe.finished(row) is expected


def test_poll_stops_when_done_and_returns_the_last_value_at_the_deadline() -> None:
    now = {"t": 0.0}
    values = iter(["in_progress", "processing", "completed", "never"])
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now["t"] += seconds

    assert listen_probe.poll(lambda: next(values), lambda v: v == "completed", 60, clock=lambda: now["t"], sleep=sleep) == (
        "completed"
    )
    assert sleeps == [listen_probe.FINISH_POLL_S] * 2

    now["t"] = 0.0
    stuck = listen_probe.poll(lambda: "processing", lambda v: False, 5, interval=2, clock=lambda: now["t"], sleep=sleep)
    assert stuck == "processing" and now["t"] >= 5


def test_finish_end_posts_the_apps_end_and_waits_for_the_summary(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []
    reads = iter(
        [
            {"id": "c1", "status": "processing", "structured": {"title": ""}},
            {"id": "c1", "status": "completed", "structured": {"title": "Wizard", "overview": "A complaint."}},
        ]
    )

    def api(_backend, _uid, path, *, method="GET", body=None):
        calls.append((method, path))
        if path.startswith("/v1/conversations?"):
            return 200, [{"id": "c1", "transcript_segments": [{"id": "seg"}]}]
        if method == "POST":
            return 200, {"conversation": {"id": "c1", "status": "processing"}}
        return 200, next(reads)

    monkeypatch.setattr(listen_probe, "api", api)
    monkeypatch.setattr(listen_probe.time, "sleep", lambda _s: None)

    result = listen_probe.finish_conversation("http://127.0.0.1:8000", "alice", "end", [{"id": "seg"}], None, 30)

    assert result["finished"] is True
    assert result["end_http"] == 200 and result["end_answer_status"] == "processing"
    assert result["conversation"]["title"] == "Wizard"
    assert ("POST", "/v1/conversations") in calls


def test_a_discarded_conversation_stops_the_wait_and_says_why(monkeypatch) -> None:
    """A real model may discard a short clip; the probe fails at once with the reason, not after the deadline."""
    row = {"id": "c1", "status": "completed", "discarded": True, "structured": {"title": "", "overview": ""}}
    reads: list[int] = []

    def api(_backend, _uid, path, *, method="GET", body=None):
        if method == "POST":
            return 200, {"conversation": {"id": "c1", "status": "processing"}}
        reads.append(1)
        return 200, row

    monkeypatch.setattr(listen_probe, "api", api)
    monkeypatch.setattr(listen_probe.time, "sleep", lambda _s: pytest.fail("must not wait for a discarded row"))

    result = listen_probe.finish_conversation("http://127.0.0.1:8000", "alice", "end", [], "c1", 120)

    assert result["finished"] is False
    assert result["conversation"]["discarded"] is True
    assert "discarded" in result["reason"] and "--wav" in result["reason"]
    assert len(reads) == 1


def test_a_conversation_that_leaves_the_users_view_stops_the_wait_and_says_why(monkeypatch) -> None:
    """Failed finalization hides the row (404): the probe stops after two misses instead of the full wait."""
    statuses = iter([(200, {"id": "c1", "status": "processing"}), (404, None), (404, None)])
    sleeps: list[float] = []

    def api(_backend, _uid, path, *, method="GET", body=None):
        if method == "POST":
            return 200, {"conversation": {"id": "c1", "status": "processing"}}
        return next(statuses)

    monkeypatch.setattr(listen_probe, "api", api)
    monkeypatch.setattr(listen_probe.time, "sleep", sleeps.append)

    result = listen_probe.finish_conversation("http://127.0.0.1:8000", "alice", "end", [], "c1", 120)

    assert result["finished"] is False
    assert "404" in result["reason"] and "failed" in result["reason"]
    assert len(sleeps) == 2  # three reads, no more


def test_a_single_404_is_a_blip_not_an_ending(monkeypatch) -> None:
    statuses = iter(
        [
            (404, None),
            (200, {"id": "c1", "status": "completed", "structured": {"title": "Plan", "overview": "Beta launch."}}),
        ]
    )

    def api(_backend, _uid, path, *, method="GET", body=None):
        if method == "POST":
            return 200, {"conversation": {"id": "c1", "status": "processing"}}
        return next(statuses)

    monkeypatch.setattr(listen_probe, "api", api)
    monkeypatch.setattr(listen_probe.time, "sleep", lambda _s: None)

    result = listen_probe.finish_conversation("http://127.0.0.1:8000", "alice", "end", [], "c1", 120)

    assert result["finished"] is True and "reason" not in result


def test_finish_silence_does_not_end_it_and_reports_a_missing_conversation(monkeypatch) -> None:
    monkeypatch.setattr(listen_probe, "api", lambda *_a, **_k: (200, []))
    result = listen_probe.finish_conversation("http://127.0.0.1:8000", "alice", "silence", [{"id": "s"}], None, 1)
    assert result["finished"] is False and "end_http" not in result


def test_a_backend_started_before_the_upgrade_is_restarted_not_reused(tmp_path: Path, monkeypatch) -> None:
    """A healthy `uvicorn main:app` from an older checkout must not satisfy the new default profile."""
    cfg = _cfg(tmp_path)
    old = {"service": "backend", "pid": 1, "command": ["uvicorn", "main:app"]}
    stopped: list[dict] = []
    monkeypatch.setattr(cli, "_service_record", lambda _cfg, _service: old)
    monkeypatch.setattr(cli, "_service_health", lambda *_a: (True, "HTTP 200"))
    monkeypatch.setattr(cli, "_stop_single_service", lambda _cfg, record: stopped.append(record))
    class _ReachedStart(Exception):
        pass

    def _reached(*_a):
        raise _ReachedStart

    monkeypatch.setattr(cli, "_require_port_available_or_owned", _reached)

    with pytest.raises(_ReachedStart):  # went on to start a new process instead of returning early
        cli._start_process(cfg, "backend", ["uvicorn", local_finalize.BACKEND_APP], cwd=tmp_path, log_name="b.log", port=1)
    assert stopped == [old]


def test_the_same_running_command_is_still_reused(tmp_path: Path, monkeypatch, capsys) -> None:
    cfg = _cfg(tmp_path)
    command = ["uvicorn", local_finalize.BACKEND_APP]
    monkeypatch.setattr(cli, "_service_record", lambda *_a: {"service": "backend", "pid": 1, "command": command})
    monkeypatch.setattr(cli, "_service_health", lambda *_a: (True, "HTTP 200"))
    monkeypatch.setattr(cli, "_stop_single_service", lambda *_a: pytest.fail("must not restart"))

    cli._start_process(cfg, "backend", list(command), cwd=tmp_path, log_name="b.log", port=1)
    assert "already recorded as running" in capsys.readouterr().out


def test_up_waits_for_the_task_queue(tmp_path: Path, monkeypatch) -> None:
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(cli, "_http_ok", lambda *_a, **_k: (True, "HTTP 200"))
    monkeypatch.setattr(cli, "_port_open", lambda *_a: True)
    monkeypatch.setattr(cli.safety, "process_exists", lambda _pid: True)
    monkeypatch.setattr(
        cli, "_process_records", lambda _cfg: [{"service": local_finalize.TASK_QUEUE_SERVICE, "pid": 4242}]
    )
    assert cli._wait_health(cfg) == []

    monkeypatch.setattr(cli, "_process_records", lambda _cfg: [])
    monkeypatch.setattr(cli, "_HEALTH_TIMEOUTS", {**cli._HEALTH_TIMEOUTS, local_finalize.TASK_QUEUE_SERVICE: 0.0})
    assert any(item.startswith(local_finalize.TASK_QUEUE_SERVICE) for item in cli._wait_health(cfg))


def test_worker_attempts_follow_the_queue_settings(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    queue = local_task_queue.production_queue_settings(REPO_ROOT, local_task_queue.DEFAULT_CONCURRENCY)
    expected = str(queue[local_finalize.FINALIZATION_QUEUE].max_attempts)
    assert local_finalize.backend_overrides(cfg)["LISTEN_FINALIZATION_TASKS_MAX_ATTEMPTS"] == expected
