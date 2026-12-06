"""OMI_LOCAL_STT=parakeet: switch parsing, composed environments, prerequisites and seeded-account preparation.

Nothing here starts a process or opens a socket beyond an in-test loopback server.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import cli, config, local_stt, safety

REPO_ROOT = Path(__file__).resolve().parents[3]


def _cfg(tmp_path: Path, provider_mode: str = "offline", backend_port: int = 8000) -> config.HarnessConfig:
    return config.HarnessConfig(
        repo_root=tmp_path,
        instance="default",
        provider_mode=provider_mode,
        layout=safety.layout_for_instance(tmp_path, "default"),
        backend_port=backend_port,
    )


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (local_stt.ENV, local_stt.PORT_ENV, "OMI_HARNESS_PROFILE", "HF_HOME"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("value", ["", "off", "0", "false", "none", "  OFF "])
def test_switch_off_values(value: str) -> None:
    assert local_stt.mode({local_stt.ENV: value}) == ""
    assert not local_stt.enabled({local_stt.ENV: value})


def test_switch_on_is_case_insensitive() -> None:
    assert local_stt.enabled({local_stt.ENV: "Parakeet"})


def test_unknown_switch_value_fails_closed() -> None:
    with pytest.raises(safety.SafetyError, match="OMI_LOCAL_STT"):
        local_stt.mode({local_stt.ENV: "whisper"})


def test_port_follows_the_backend_port_and_accepts_an_override(tmp_path: Path) -> None:
    assert local_stt.port(_cfg(tmp_path)) == 8008
    assert local_stt.port(_cfg(tmp_path, backend_port=11000)) == 11008  # an instance with a port offset
    assert local_stt.url(_cfg(tmp_path), {local_stt.PORT_ENV: "18008"}) == "http://127.0.0.1:18008"
    with pytest.raises(safety.SafetyError):
        local_stt.port(_cfg(tmp_path), {local_stt.PORT_ENV: "eighty"})
    with pytest.raises(safety.SafetyError):
        local_stt.port(_cfg(tmp_path), {local_stt.PORT_ENV: "80"})


def test_backend_env_routes_live_and_recorded_parakeet_to_the_loopback_service(tmp_path: Path) -> None:
    env = local_stt.backend_env(_cfg(tmp_path))
    assert env["HOSTED_PARAKEET_API_URL"] == "http://127.0.0.1:8008"
    assert env["STT_SERVICE_MODELS"] == "parakeet"
    assert env["STT_STREAMING_PARAKEET_SLOT_ENABLED"] == "true"
    assert env["STT_GPU_FLEET_OFF"] == "false"
    assert env["STT_PRERECORDED_MODEL"] == "parakeet"
    assert env["LOCAL_PARAKEET_STREAMING_MODEL"] == "nvidia/parakeet-tdt-0.6b-v3"


def test_offline_child_env_without_the_switch_is_unchanged(tmp_path: Path) -> None:
    child = config.child_env_for(_cfg(REPO_ROOT))
    assert "HOSTED_PARAKEET_API_URL" not in child
    assert child["OMI_STT_STUB"] == "1"
    assert "STT_STREAMING_PARAKEET_SLOT_ENABLED" not in child
    assert "LOCAL_PARAKEET_STREAMING_MODEL" not in child


def test_offline_child_env_with_the_switch_uses_real_transcripts(monkeypatch) -> None:
    monkeypatch.setenv(local_stt.ENV, "parakeet")
    cfg = _cfg(REPO_ROOT)
    for child in (config.child_env_for(cfg), config.desktop_backend_child_env_for(cfg)):
        assert child["HOSTED_PARAKEET_API_URL"] == "http://127.0.0.1:8008"
        assert child["STT_SERVICE_MODELS"] == "parakeet"
        assert child["STT_STREAMING_PARAKEET_SLOT_ENABLED"] == "true"
        assert child["PROVIDER_MODE"] == "offline"
        # The self-declaring stub would replace real recorded transcripts.
        assert "OMI_STT_STUB" not in child


def test_real_mode_child_env_with_the_switch_keeps_vendor_keys_out_of_the_live_chain(monkeypatch) -> None:
    monkeypatch.setenv(local_stt.ENV, "parakeet")
    monkeypatch.setattr(config, "provider_secrets_from_file", lambda cfg: {"OPENAI_API_KEY": "sk-test-not-real"})
    child = config.child_env_for(_cfg(REPO_ROOT, provider_mode="real"))
    assert child["STT_SERVICE_MODELS"] == "parakeet"
    assert child["OPENAI_API_KEY"] == "sk-test-not-real"  # LLMs stay on the developer's own key


def test_unavailable_without_the_model_runtime(tmp_path: Path) -> None:
    on = {local_stt.ENV: "parakeet"}
    reason = local_stt.unavailable(_cfg(tmp_path), on)
    assert reason is not None and ".venv-eval" in reason and "requirements-eval.txt" in reason
    assert local_stt.unavailable(_cfg(tmp_path), {}) is None  # switch off: nothing required


def test_available_with_the_model_runtime(tmp_path: Path) -> None:
    python = tmp_path / local_stt.MODEL_PYTHON
    python.parent.mkdir(parents=True)
    python.write_text("")
    assert local_stt.unavailable(_cfg(tmp_path), {local_stt.ENV: "parakeet"}) is None
    assert local_stt.command(_cfg(tmp_path), {}) == [
        str(python),
        "-m",
        "dev_harness.local_stt_service",
        "--port",
        "8008",
    ]


def test_refused_with_the_prod_parity_profile(tmp_path: Path) -> None:
    python = tmp_path / local_stt.MODEL_PYTHON
    python.parent.mkdir(parents=True)
    python.write_text("")
    reason = local_stt.unavailable(_cfg(tmp_path), {local_stt.ENV: "parakeet", "OMI_HARNESS_PROFILE": "prod-parity"})
    assert reason is not None and "prod-parity" in reason


def test_dev_up_lists_the_missing_runtime_as_a_blocker(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv(local_stt.ENV, "parakeet")
    monkeypatch.setattr(local_stt, "model_python", lambda cfg: tmp_path / "absent" / "python")
    missing, _warnings = cli.prerequisite_report(_cfg(REPO_ROOT))
    assert any("OMI_LOCAL_STT=parakeet needs the model runtime" in item for item in missing)


def test_dev_up_reports_an_invalid_switch_as_a_blocker(monkeypatch) -> None:
    monkeypatch.setenv(local_stt.ENV, "vosk")
    missing, _warnings = cli.prerequisite_report(_cfg(REPO_ROOT))
    assert any("OMI_LOCAL_STT must be" in item for item in missing)


def test_service_env_strips_provider_keys_and_passes_the_model_cache(tmp_path: Path) -> None:
    source = {
        "PATH": "/usr/bin",
        "HOME": "/home/dev",
        "HF_HOME": "/models/hf",
        "OPENAI_API_KEY": "sk-should-not-pass",
        "GOOGLE_APPLICATION_CREDENTIALS": "/creds.json",
    }
    env = local_stt.service_env(_cfg(tmp_path), source)
    assert env["HF_HOME"] == "/models/hf"
    assert env["OMI_HARNESS_LOCAL_STT_THREADS"] == local_stt.DEFAULT_THREADS
    assert "OPENAI_API_KEY" not in env
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in env


def test_status_line_only_when_enabled(tmp_path: Path) -> None:
    assert local_stt.status_line(_cfg(tmp_path), {}) is None
    line = local_stt.status_line(_cfg(tmp_path), {local_stt.ENV: "parakeet"})
    assert line is not None and "http://127.0.0.1:8008" in line


def test_declared_streaming_model_is_one_the_backend_policy_knows() -> None:
    policy = (REPO_ROOT / "backend" / "config" / "stt_provider_policy.py").read_text(encoding="utf-8")
    assert f"'{local_stt.STREAMING_MODEL_ENV}'" in policy
    assert f"'{local_stt.SERVED_MODEL}': frozenset(" in policy
    service = (REPO_ROOT / "scripts" / "dev-harness" / "dev_harness" / "local_stt_service.py").read_text()
    assert f'ASR_REPO = "{local_stt.SERVED_MODEL}"' in service


def test_native_library_env_is_macos_only_and_keeps_an_inherited_path() -> None:
    assert config.native_library_env({}, platform="linux") == {}
    inherited = {"DYLD_FALLBACK_LIBRARY_PATH": "/opt/custom/lib"}
    assert config.native_library_env(inherited, platform="darwin") == inherited


def test_up_waits_for_local_stt_when_enabled(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Dropping the health wiring would boot a stack with no live STT while every other test passed."""
    cfg = _cfg(tmp_path)
    monkeypatch.setenv(local_stt.ENV, "parakeet")
    monkeypatch.delenv("OMI_HARNESS_PROFILE", raising=False)
    probed: list[str] = []
    monkeypatch.setattr(cli, "_http_ok", lambda url, headers=None: (probed.append(url) or True, "HTTP 200"))
    monkeypatch.setattr(cli, "_port_open", lambda *_a: True)
    # The default stack's task queue has no port; a live record is its health.
    monkeypatch.setattr(cli, "_process_records", lambda _cfg: [{"service": "task-queue", "pid": 4242}])
    monkeypatch.setattr(cli.safety, "process_exists", lambda _pid: True)

    assert cli._wait_health(cfg) == []
    assert f"{local_stt.url(cfg)}/health" in probed
    assert cli._HEALTH_TIMEOUTS[local_stt.SERVICE] == local_stt.READY_TIMEOUT_S


def test_up_does_not_wait_for_local_stt_when_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    monkeypatch.delenv(local_stt.ENV, raising=False)
    monkeypatch.delenv("OMI_HARNESS_PROFILE", raising=False)
    probed: list[str] = []
    monkeypatch.setattr(cli, "_http_ok", lambda url, headers=None: (probed.append(url) or True, "HTTP 200"))
    monkeypatch.setattr(cli, "_port_open", lambda *_a: True)
    # The default stack's task queue has no port; a live record is its health.
    monkeypatch.setattr(cli, "_process_records", lambda _cfg: [{"service": "task-queue", "pid": 4242}])
    monkeypatch.setattr(cli.safety, "process_exists", lambda _pid: True)

    assert cli._wait_health(cfg) == []
    assert not any(url.startswith(local_stt.url(cfg)) for url in probed)
