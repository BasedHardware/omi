"""Default-stack recorded-audio sync: production's sync-job dispatch through the local task queue.

Nothing here starts a harness process or opens a socket. One test imports the
backend's own dispatch module in a subprocess to check where it sends each lane.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import cli, config, local_finalize, local_stt, local_sync, local_task_queue, safety  # noqa: E402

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
    for name in (local_stt.ENV, "OMI_HARNESS_PROFILE", "OMI_HARNESS_PROD_SNAPSHOT", "OMI_DEV_HOST"):
        monkeypatch.delenv(name, raising=False)


def test_both_lanes_are_queued_to_the_backends_own_worker_route(tmp_path: Path) -> None:
    env = local_sync.backend_overrides(_cfg(tmp_path, backend_port=12000))
    assert env["SYNC_DISPATCH_MODE"] == "cloud_tasks"
    assert env["SYNC_TASKS_QUEUE"] == "sync-jobs-fresh"
    assert env["SYNC_BACKFILL_ROUTING_ENABLED"] == "true"
    assert env["SYNC_BACKFILL_TASKS_QUEUE"] == "sync-backfill-fresh"
    handler = "http://127.0.0.1:12000/v2/sync-jobs/run"
    assert env["SYNC_TASKS_HANDLER_URL"] == env["SYNC_BACKFILL_TASKS_HANDLER_URL"] == handler
    assert env["SYNC_TASKS_INVOKER_SA"] == local_finalize.invoker_sa(_cfg(tmp_path))


def test_playback_audio_builds_are_queued_to_the_backends_merge_route(tmp_path: Path) -> None:
    """Without these, /v1/sync/audio/{id}/urls answers pending forever and the app shows no player."""
    env = local_sync.backend_overrides(_cfg(tmp_path, backend_port=12000))
    assert env["AUDIO_MERGE_TASKS_QUEUE"] == "audio-merge"
    assert env["AUDIO_MERGE_HANDLER_URL"] == "http://127.0.0.1:12000/v2/audio-merge-jobs/run"
    queues = local_task_queue.production_queue_settings(REPO_ROOT, local_task_queue.DEFAULT_CONCURRENCY)
    assert local_sync.AUDIO_MERGE_QUEUE in queues
    route = (REPO_ROOT / "backend/routers/sync.py").read_text()
    assert f'@router.post("{local_sync.AUDIO_MERGE_ROUTE}"' in route


def test_the_backend_process_gets_them_and_other_children_do_not(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    backend = local_finalize.backend_env(cfg)
    assert backend["SYNC_DISPATCH_MODE"] == "cloud_tasks"
    # Same queue, same project and location as conversation finalization.
    assert backend[local_task_queue.DB_ENV] == local_finalize.dispatcher_env(cfg)[local_task_queue.DB_ENV]
    assert backend["SYNC_TASKS_PROJECT"] == cfg.project_id
    assert "SYNC_DISPATCH_MODE" not in config.desktop_backend_child_env_for(cfg)


def test_queue_names_are_productions_backend_sync_values_and_the_local_queue_knows_them(tmp_path: Path) -> None:
    yaml = pytest.importorskip("yaml")
    ops = yaml.safe_load((REPO_ROOT / "backend" / "deploy" / "ops" / "prod.yaml").read_text(encoding="utf-8"))
    sync = ops["cloud_run"]["backend-sync"]["env"]
    env = local_sync.backend_overrides(_cfg(tmp_path))
    assert env["SYNC_TASKS_QUEUE"] == sync["SYNC_TASKS_QUEUE"]
    assert env["SYNC_BACKFILL_TASKS_QUEUE"] == sync["SYNC_BACKFILL_TASKS_QUEUE"]
    queues = local_task_queue.production_queue_settings(REPO_ROOT, local_task_queue.DEFAULT_CONCURRENCY)
    assert {local_sync.FRESH_QUEUE, local_sync.BACKFILL_QUEUE} <= set(queues)
    assert env["SYNC_TASKS_MAX_ATTEMPTS"] == str(queues[local_sync.FRESH_QUEUE].max_attempts)


@pytest.mark.skipif(not BACKEND_PYTHON.is_file(), reason="backend/.venv is not set up")
def test_backends_own_router_sends_each_lane_to_its_queue(tmp_path: Path) -> None:
    """utils.cloud_tasks decides which queue a job enters; a backfill job must not fall back to fresh."""
    overrides = local_sync.backend_overrides(_cfg(tmp_path))
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(REPO_ROOT / "backend"),
        "SYNC_TASKS_PROJECT": "demo-omi-local",
        "SYNC_TASKS_LOCATION": "us-central1",
        **overrides,
    }
    script = """
import json, utils.cloud_tasks as c
calls = []
c.enqueue_named_task = lambda queue, url, task_id, payload, **kw: calls.append([queue, url])
print(json.dumps([c.is_cloud_tasks_dispatch_enabled(), c.is_sync_backfill_routing_enabled()]))
for lane in ("fresh", "backfill"):
    c._enqueue_sync_job_routed({"job_id": lane, "lane": lane}, lane, None)
print(json.dumps(calls))
"""
    result = subprocess.run(
        [str(BACKEND_PYTHON), "-c", script], env=env, capture_output=True, text=True, timeout=120, check=True
    )
    lines = result.stdout.strip().splitlines()
    assert json.loads(lines[-2]) == [True, True]
    handler = overrides["SYNC_TASKS_HANDLER_URL"]
    assert json.loads(lines[-1]) == [["sync-jobs-fresh", handler], ["sync-backfill-fresh", handler]]


@pytest.mark.parametrize(("platform", "loop"), [("darwin", ["--loop", "asyncio"]), ("linux", [])])
def test_backend_uses_the_stdlib_loop_on_macos(monkeypatch, tmp_path: Path, platform: str, loop: list[str]) -> None:
    """On macOS uvloop's clock runs ahead of time.monotonic() after sleep; the worker route's deadlines
    would already be past and every delivery would be answered 409 handler_preamble_expired."""
    monkeypatch.setattr(sys, "platform", platform)
    command = local_finalize.backend_command(_cfg(tmp_path))
    assert command[:4] == [sys.executable, "-m", "uvicorn", local_finalize.BACKEND_APP]
    assert command[4:] == ["--host", "127.0.0.1", "--port", "8000", *loop]


def test_status_line_names_both_queues_and_the_route(tmp_path: Path) -> None:
    line = local_sync.status_line(_cfg(tmp_path))
    assert "sync-jobs-fresh" in line and "sync-backfill-fresh" in line
    assert "http://127.0.0.1:8000/v2/sync-jobs/run" in line


def test_print_config_reports_it_on_the_default_stack(monkeypatch, tmp_path: Path, capsys) -> None:
    cli.print_config(_cfg(tmp_path))
    assert "sync: task-queue delivers sync-jobs-fresh" in capsys.readouterr().out


# ---- OMI_LOCAL_STT=parakeet: recorded audio reaches the local recognizer ---------------------


def test_local_stt_turns_the_prerecorded_language_guard_off(tmp_path: Path) -> None:
    env = local_stt.backend_env(_cfg(tmp_path))
    assert env["STT_PRERECORDED_LANGUAGE_GUARD_ENABLED"] == "false"
    assert env["STT_PRERECORDED_MODEL"] == "parakeet"


def test_the_guard_stays_productions_without_local_stt(tmp_path: Path) -> None:
    assert "STT_PRERECORDED_LANGUAGE_GUARD_ENABLED" not in local_finalize.backend_env(_cfg(tmp_path))


@pytest.mark.skipif(not BACKEND_PYTHON.is_file(), reason="backend/.venv is not set up")
def test_backends_selector_routes_the_apps_multi_to_local_parakeet(tmp_path: Path) -> None:
    """With the guard on (production) `multi` goes to the multilingual vendor; with local-stt's settings it is Parakeet."""
    stage = {
        "OMI_ENV_STAGE": "offline",
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(REPO_ROOT / "backend"),
        "ENCRYPTION_SECRET": config.child_env_for(_cfg(tmp_path))["ENCRYPTION_SECRET"],  # the harness's test secret
    }
    script = """
import json
from utils.stt.pre_recorded import get_prerecorded_service
try:
    print(json.dumps(list(get_prerecorded_service('multi'))))
except Exception as error:
    print(json.dumps(['raised', type(error).__name__]))
"""

    def selected(env: dict[str, str]) -> list:
        result = subprocess.run(
            [str(BACKEND_PYTHON), "-c", script], env={**stage, **env}, capture_output=True, text=True, timeout=120,
            check=True,
        )
        return json.loads(result.stdout.strip().splitlines()[-1])

    local = local_stt.backend_env(_cfg(tmp_path))
    assert selected(local)[0] == "parakeet"
    without_guard_setting = {k: v for k, v in local.items() if k != "STT_PRERECORDED_LANGUAGE_GUARD_ENABLED"}
    assert selected(without_guard_setting)[0] != "parakeet"  # the failure this setting fixes
