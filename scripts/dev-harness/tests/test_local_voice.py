"""OMI_LOCAL_STT=parakeet serves production's speaker-embedding route on the default stack.

Nothing here starts a process or loads a model.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import cli, config, local_stt, local_voice, parity_stack, safety, voice_embedding  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]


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
    for name in (local_stt.ENV, local_voice.ENV, "OMI_HARNESS_PROFILE", "HF_HOME", "HUGGINGFACE_TOKEN"):
        monkeypatch.delenv(name, raising=False)


def test_on_with_local_stt_and_off_without_it() -> None:
    assert local_voice.enabled({local_stt.ENV: "parakeet"})
    assert not local_voice.enabled({})
    assert not local_voice.enabled({local_voice.ENV: "on"})  # needs local-stt's model runtime and switch


@pytest.mark.parametrize("value", ["0", "off", "false", "OFF", "no"])
def test_can_be_turned_off_while_keeping_local_transcripts(value: str) -> None:
    assert not local_voice.enabled({local_stt.ENV: "parakeet", local_voice.ENV: value})


def test_listens_where_prod_parity_runs_the_same_service(tmp_path: Path) -> None:
    assert local_voice.PORT_OFFSET == parity_stack.VOICE_EMBEDDING_PORT_OFFSET
    assert local_voice.url(_cfg(tmp_path, backend_port=15000)) == "http://127.0.0.1:15009"
    # Its neighbours on the default stack: fake LLM +7, local-stt +8.
    assert len({local_voice.PORT_OFFSET, local_stt.PORT_OFFSET, 7}) == 3


def test_backend_and_desktop_backend_get_the_route_only_when_on(monkeypatch, tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    for child in (config.child_env_for(cfg), config.desktop_backend_child_env_for(cfg)):
        assert local_voice.BACKEND_URL_ENV not in child
    monkeypatch.setenv(local_stt.ENV, "parakeet")
    for child in (config.child_env_for(cfg), config.desktop_backend_child_env_for(cfg)):
        assert child[local_voice.BACKEND_URL_ENV] == "http://127.0.0.1:8009"
    monkeypatch.setenv(local_voice.ENV, "off")
    assert local_voice.BACKEND_URL_ENV not in config.child_env_for(cfg)


def test_runs_productions_launcher_in_the_local_stt_model_runtime(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    assert local_voice.command(cfg) == [str(local_stt.model_python(cfg)), "-m", "dev_harness.voice_embedding"]


def test_service_env_strips_provider_keys_and_passes_the_model_cache(tmp_path: Path) -> None:
    source = {
        "PATH": "/usr/bin",
        "HOME": "/home/dev",
        "HF_HOME": "/models/hf",
        "OPENAI_API_KEY": "sk-should-not-pass",
        "GOOGLE_APPLICATION_CREDENTIALS": "/creds.json",
        "HUGGINGFACE_TOKEN": "hf_revoked_token_would_401_the_public_download",
    }
    cfg = _cfg(tmp_path)
    env = local_voice.service_env(cfg, source)
    assert env[voice_embedding.PORT_ENV] == "8009"
    assert env[voice_embedding.WORK_DIR_ENV] == str(cfg.layout.services_dir / "voice-embedding")
    assert env[voice_embedding.THREADS_ENV] == local_voice.DEFAULT_THREADS
    assert env["HF_HOME"] == "/models/hf"
    assert "OPENAI_API_KEY" not in env
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in env
    assert "HUGGINGFACE_TOKEN" not in env  # the model is public; a stale token breaks its download


def test_launcher_starts_without_a_model_access_token(monkeypatch, tmp_path: Path) -> None:
    """Production's /v2 model is public: the launcher must reach its server without HUGGINGFACE_TOKEN."""
    started: list[int] = []

    def server(port, embed, ready):
        started.append(port)
        raise SystemExit(0)  # stop before the model loads

    monkeypatch.setenv(voice_embedding.PORT_ENV, "18009")
    monkeypatch.setenv(voice_embedding.WORK_DIR_ENV, str(tmp_path / "work"))
    monkeypatch.chdir(tmp_path)  # main() moves into the work directory; this restores the test's
    monkeypatch.setattr(voice_embedding, "build_server", server)
    with pytest.raises(SystemExit):
        voice_embedding.main()
    assert started == [18009]


def test_dev_up_starts_it_after_local_stt_and_before_the_backend(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv(local_stt.ENV, "parakeet")
    cfg = config.load_config(REPO_ROOT, create_layout=True)
    started: dict[str, dict] = {}
    monkeypatch.setattr(
        cli, "_start_process", lambda cfg, service, command, **kwargs: started.update({service: {**kwargs, "command": command}})
    )

    cli._start_app_services(cfg)

    order = list(started)
    assert order.index(local_stt.SERVICE) < order.index(local_voice.SERVICE) < order.index("backend")
    service = started[local_voice.SERVICE]
    assert service["port"] == local_voice.port(cfg)
    assert service["command"] == local_voice.command(cfg)
    assert started["backend"]["env"][local_voice.BACKEND_URL_ENV] == local_voice.url(cfg)


def test_dev_up_without_the_switch_starts_no_embedding_service(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    cfg = config.load_config(REPO_ROOT, create_layout=True)
    started: list[str] = []
    monkeypatch.setattr(cli, "_start_process", lambda cfg, service, command, **kwargs: started.append(service))

    cli._start_app_services(cfg)

    assert local_voice.SERVICE not in started


def test_up_waits_for_it_when_enabled(monkeypatch, tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    monkeypatch.setenv(local_stt.ENV, "parakeet")
    probed: list[str] = []
    monkeypatch.setattr(cli, "_http_ok", lambda url, headers=None: (probed.append(url) or True, "HTTP 200"))
    monkeypatch.setattr(cli, "_port_open", lambda *_a: True)
    monkeypatch.setattr(cli, "_process_records", lambda _cfg: [{"service": "task-queue", "pid": 4242}])
    monkeypatch.setattr(cli.safety, "process_exists", lambda _pid: True)

    assert cli._wait_health(cfg) == []
    assert f"{local_voice.url(cfg)}/health" in probed
    assert cli._HEALTH_TIMEOUTS[local_voice.SERVICE] == local_voice.READY_TIMEOUT_S


def test_status_names_the_route_and_model_only_when_enabled(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    assert local_voice.status_line(cfg, {}) is None
    line = local_voice.status_line(cfg, {local_stt.ENV: "parakeet"})
    assert line is not None and "/v2/embedding" in line and "http://127.0.0.1:8009" in line
    assert "wespeaker-voxceleb-resnet34-LM" in line


def test_served_model_is_productions_pinned_one() -> None:
    """The status line and docs claim production's model; the launcher runs production's loader."""
    handler = (REPO_ROOT / "backend" / "diarizer" / "embedding.py").read_text(encoding="utf-8")
    assert '"pyannote/wespeaker-voxceleb-resnet34-LM"' in handler
    launcher = (REPO_ROOT / "scripts" / "dev-harness" / "dev_harness" / "voice_embedding.py").read_text()
    assert "production._get_inference(2)" in launcher
    assert "production.embedding_endpoint_v2" in launcher
