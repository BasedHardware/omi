from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import config, providers, safety

REPO_ROOT = Path(__file__).resolve().parents[3]
OPENAI_FAKE_RELATIVE_PATH = Path("backend") / "testing" / "e2e" / "fakes" / "llm.py"


def _real_env(api_key: str = "sk-local-dev-test-key") -> dict[str, str]:
    return {
        "PROVIDER_MODE": "real",
        "OPENAI_API_KEY": api_key,
        "GEMINI_API_KEY": "gemini-local-dev-test-key",
        "ANTHROPIC_API_KEY": "sk-ant-local-dev-test-key",
    }


def test_credential_checker_real_and_offline_modes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    for key in _real_env():
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PROVIDER_MODE", "real")

    real_missing = providers.provider_preflight(REPO_ROOT)

    assert not real_missing.ok
    assert any("OPENAI_API_KEY" in item for item in real_missing.missing)
    assert not any("OMI_LOCAL_" in item for item in real_missing.missing)

    monkeypatch.setenv("PROVIDER_MODE", "offline")
    offline = providers.provider_preflight(REPO_ROOT)

    assert offline.ok
    assert offline.enabled_external_providers == ()
    assert "openai" in offline.offline_fake_sources
    assert Path(offline.offline_fake_sources["openai"]).relative_to(REPO_ROOT) == OPENAI_FAKE_RELATIVE_PATH


def test_real_mode_reports_fingerprints_without_leaking_secrets() -> None:
    env = _real_env()
    report = providers.provider_preflight(REPO_ROOT, env=env)

    assert report.ok
    assert set(report.enabled_external_providers) == {
        "openai",
        "gemini",
        "anthropic",
        "hosted-ml-local-http",
    }
    assert report.fingerprints["openai"] == providers.secret_fingerprint(env["OPENAI_API_KEY"])
    rendered = "\n".join(providers.status_lines(report))
    assert env["OPENAI_API_KEY"] not in rendered
    assert env["GEMINI_API_KEY"] not in rendered
    assert env["ANTHROPIC_API_KEY"] not in rendered
    assert "sha256:" in rendered


def test_production_vendors_are_optional_until_a_profile_requires_them() -> None:
    """The default stack starts without the speech vendors' keys; a profile's own list decides otherwise."""
    report = providers.provider_preflight(REPO_ROOT, env=_real_env())
    assert report.ok
    for optional in ("MODULATE_API_KEY", "SONIOX_API_KEY", "OPENROUTER_API_KEY"):
        assert any(optional in warning for warning in report.warnings), optional
    assert not {"modulate", "soniox", "openrouter"} & set(report.enabled_external_providers)

    required = ("OPENAI_API_KEY", "MODULATE_API_KEY", "SONIOX_API_KEY")
    env = {"PROVIDER_MODE": "real", "OPENAI_API_KEY": "sk-local-dev-test-key", "MODULATE_API_KEY": "modulate-test-key"}
    profile = providers.provider_preflight(REPO_ROOT, env=env, required_credentials=required)
    assert not profile.ok
    assert [item for item in profile.missing if "API_KEY" in item] == [
        item for item in profile.missing if "SONIOX" in item
    ]
    # With a profile's list, a provider outside it never blocks startup.
    assert not any("ANTHROPIC_API_KEY" in item or "GEMINI_API_KEY" in item for item in profile.missing)
    complete = providers.provider_preflight(
        REPO_ROOT, env={**env, "SONIOX_API_KEY": "soniox-test-key"}, required_credentials=required
    )
    assert complete.ok
    assert {"openai", "modulate", "soniox"} <= set(complete.enabled_external_providers)
    rendered = "\n".join(providers.status_lines(complete))
    assert "modulate-test-key" not in rendered and "soniox-test-key" not in rendered


def test_openai_alone_starts_real_mode_and_names_what_stays_off() -> None:
    """Every phone path runs on OpenAI; Gemini and Anthropic only gate named secondary routes."""
    report = providers.provider_preflight(REPO_ROOT, env={"PROVIDER_MODE": "real", "OPENAI_API_KEY": "sk-local-dev-test-key"})

    assert report.ok, report.missing
    assert set(report.enabled_external_providers) == {"openai", "hosted-ml-local-http"}
    gemini = next(warning for warning in report.warnings if warning.startswith("GEMINI_API_KEY"))
    anthropic = next(warning for warning in report.warnings if warning.startswith("ANTHROPIC_API_KEY"))
    assert "/v2/tts/synthesize" in gemini
    assert "/v2/chat/completions" in anthropic
    for warning in (gemini, anthropic):
        assert "phone" in warning and "OpenAI" in warning


def test_deepgram_is_not_a_provider() -> None:
    """Deepgram was retired from the backend (2026-08-27); the harness neither requires nor admits it."""
    names = {spec.name for spec in providers.default_provider_specs(REPO_ROOT)}
    assert "deepgram" not in names
    report = providers.provider_preflight(REPO_ROOT, env={"PROVIDER_MODE": "real", "OPENAI_API_KEY": "sk-local-dev-test-key"})
    assert not any("DEEPGRAM" in line for line in (*report.missing, *report.warnings))
    assert "DEEPGRAM_API_KEY" not in config.SECRETS_FILE_ALLOWED_KEYS


def test_endpoint_and_capability_allowlists() -> None:
    broker = providers.ProviderBroker(REPO_ROOT, env=_real_env())

    broker.check_request(
        providers.ProviderRequest(
            provider="openai",
            capability="llm.chat",
            endpoint="https://api.openai.com/v1/chat/completions",
            estimated_cost_usd=0.01,
        )
    )

    with pytest.raises(providers.ProviderPolicyError, match="Capability"):
        broker.check_request(
            providers.ProviderRequest(
                provider="openai",
                capability="llm.finetune",
                endpoint="https://api.openai.com/v1/chat/completions",
                estimated_cost_usd=0.01,
            )
        )
    with pytest.raises(providers.ProviderPolicyError, match="Endpoint"):
        broker.check_request(
            providers.ProviderRequest(
                provider="openai",
                capability="llm.chat",
                endpoint="https://api.evil.example/v1/chat/completions",
                estimated_cost_usd=0.01,
            )
        )
    with pytest.raises(providers.ProviderPolicyError, match="estimated cost"):
        broker.check_request(
            providers.ProviderRequest(
                provider="openai",
                capability="llm.chat",
                endpoint="https://api.openai.com/v1/chat/completions",
            )
        )


def test_hosted_vector_and_external_state_writes_are_rejected() -> None:
    broker = providers.ProviderBroker(REPO_ROOT, env=_real_env())

    with pytest.raises(providers.ProviderPolicyError, match="vector/index writes"):
        broker.check_request(
            providers.ProviderRequest(
                provider="openai",
                capability="embedding.read",
                endpoint="https://api.openai.com/v1/embeddings",
                estimated_cost_usd=0.01,
                uses_vector_or_index_write=True,
            )
        )
    with pytest.raises(providers.ProviderPolicyError, match="durable external side effects"):
        broker.check_request(
            providers.ProviderRequest(
                provider="openai",
                capability="llm.chat",
                endpoint="https://api.openai.com/v1/chat/completions",
                estimated_cost_usd=0.01,
                uses_webhook=True,
            )
        )
    with pytest.raises(providers.ProviderPolicyError, match="replay"):
        broker.check_request(
            providers.ProviderRequest(
                provider="openai",
                capability="llm.chat",
                endpoint="https://api.openai.com/v1/chat/completions",
                estimated_cost_usd=0.01,
                replay_after_restart=True,
            )
        )


def test_offline_mode_uses_hermetic_shared_fake_provider_wrapper() -> None:
    registry = providers.OfflineProviderRegistry(REPO_ROOT)
    fake_paths = registry.fake_source_paths()

    assert Path(fake_paths["openai"]).relative_to(REPO_ROOT) == OPENAI_FAKE_RELATIVE_PATH
    llm_fake = registry.load_fake("openai")
    response = llm_fake.make_openai_chat_response()
    assert response["id"] == "chatcmpl-fake-e2e-test"

    offline_broker = providers.ProviderBroker(REPO_ROOT, env={"PROVIDER_MODE": "offline"})
    offline_broker.check_request(
        providers.ProviderRequest(
            provider="openai",
            capability="llm.chat",
            endpoint="https://api.openai.com/v1/chat/completions",
            estimated_cost_usd=0.0,
        )
    )


def test_provider_secrets_injected_into_child_env(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    backend = repo / "backend"
    backend.mkdir(parents=True)
    (repo / "AGENTS.md").write_text("agents", encoding="utf-8")
    (repo / ".git").mkdir()
    secret = "sk-super-secret-local-provider-key"
    (backend / ".env.local-dev").write_text(
        "\n".join(
            [
                "PROVIDER_MODE=real",
                f"OPENAI_API_KEY={secret}",
                "DEEPGRAM_API_KEY=dg-local-dev-test-key",
                "GEMINI_API_KEY=gemini-local-dev-test-key",
                "ANTHROPIC_API_KEY=sk-ant-local-dev-test-key",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["OMI_LOCAL_STATE_ROOT"] = str(tmp_path / "state")
    pythonpath = [str(REPO_ROOT / "scripts" / "dev-harness")]
    if existing := env.get("PYTHONPATH"):
        pythonpath.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(pythonpath)
    for key in ("OPENAI_API_KEY", "DEEPGRAM_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "PROVIDER_MODE"):
        env.pop(key, None)

    cfg = config.load_config(repo, env=env, create_layout=True)
    child = config.child_env_for(cfg)
    desktop_child = config.desktop_backend_child_env_for(cfg)
    parsed = config.parse_secrets_file(cfg)
    for key in ("OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        expected = parsed.secrets[key]
        assert child.get(key) == expected
        assert desktop_child.get(key) == expected
    # A leftover Deepgram key is reported as ignored and never reaches a child process.
    assert "DEEPGRAM_API_KEY" in parsed.ignored_keys
    assert "DEEPGRAM_API_KEY" not in child and "DEEPGRAM_API_KEY" not in desktop_child
    assert secret not in "\n".join(
        providers.status_lines(providers.provider_preflight(repo, env=config.preflight_env(cfg)))
    )


def test_placeholder_secret_rejected() -> None:
    env = _real_env()
    env["OPENAI_API_KEY"] = "changeme"
    report = providers.provider_preflight(REPO_ROOT, env=env)
    assert not report.ok
    assert any("placeholder" in item.lower() for item in report.missing)


def test_parse_secrets_file_ignores_non_secret_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    backend = repo / "backend"
    backend.mkdir(parents=True)
    (repo / "AGENTS.md").write_text("agents", encoding="utf-8")
    (repo / ".git").mkdir()
    (backend / ".env.local-dev").write_text(
        "OPENAI_API_KEY=sk-file-key\nFIREBASE_PROJECT_ID=evil-project\nBASE_API_URL=http://evil\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("OMI_LOCAL_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.delenv("PROVIDER_MODE", raising=False)
    cfg = config.load_config(repo, create_layout=True)
    parsed = config.parse_secrets_file(cfg)
    assert "FIREBASE_PROJECT_ID" in parsed.ignored_keys
    assert parsed.secrets.get("OPENAI_API_KEY") == "sk-file-key"
    child = config.child_env_for(cfg)
    assert child["FIREBASE_PROJECT_ID"] == safety.DEFAULT_LOCAL_FIREBASE_PROJECT_ID


def test_offline_child_env_rejects_provider_credentials() -> None:
    parent = {"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-secret", "PROVIDER_MODE": "offline"}
    env = safety.build_child_env(parent, provider_mode="offline")
    assert "OPENAI_API_KEY" not in env

    with pytest.raises(safety.SafetyError, match="provider credential"):
        safety.build_child_env(parent, provider_mode="offline", extra={"OPENAI_API_KEY": "sk-secret"})
