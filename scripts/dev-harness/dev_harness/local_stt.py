"""``OMI_LOCAL_STT=parakeet``: keyless live transcripts on the default stack.

Without a vendor key the default stack serves no live speech-to-text: offline
mode pins the live chain to ``parakeet`` but has no Parakeet service to reach,
so a phone or pendant session records audio and never gets words. With this
switch the harness starts ``local-stt`` (``local_stt_service.py``: production's
pinned Parakeet checkpoint on CPU, behind the Parakeet service's own routes)
and points the backend's existing Parakeet client at it.

Only harness-composed child environments change. The backend runs its normal
``parakeet`` live path and Parakeet pre-recorded path; nothing in backend code
knows the service is local. Recorded audio reaches it with production's
pre-recorded language guard off (see ``backend_env``), and the same switch
starts production's speaker-embedding route (``local_voice``; ``OMI_LOCAL_VOICE_EMBEDDING=off`` leaves it out).

Production's policy ties the streaming slot's languages to its deployed model,
the English-only RNNT, and the app asks for ``multi`` unless the user picked a
language. This service answers the streaming route with the multilingual batch
checkpoint instead, and says so through ``LOCAL_PARAKEET_STREAMING_MODEL``,
which ``config/stt_provider_policy.py`` honours on local and offline stages only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Mapping

from . import prod_parity, safety

if TYPE_CHECKING:
    from .config import HarnessConfig

ENV = "OMI_LOCAL_STT"
PARAKEET = "parakeet"
_OFF = frozenset({"", "0", "off", "false", "none"})
PORT_ENV = "OMI_HARNESS_LOCAL_STT_PORT"
PORT_OFFSET = 8  # backend port + 8; prod-parity uses +9 and up, and the two never run together
SERVICE = "local-stt"
# The checkpoint local_stt_service.py loads (diarizer.batch_pipeline_startup's pinned revision);
# a key of config/stt_provider_policy.py PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL.
SERVED_MODEL = "nvidia/parakeet-tdt-0.6b-v3"
STREAMING_MODEL_ENV = "LOCAL_PARAKEET_STREAMING_MODEL"
MODEL_PYTHON = Path("backend") / ".venv-eval" / "bin" / "python"
REQUIREMENTS = "backend/scripts/diarization_eval/requirements-eval.txt"
# First start downloads the 2.5 GB checkpoint; later starts load it in about 15 s.
READY_TIMEOUT_S = 900.0
DEFAULT_THREADS = "4"
# Hugging Face cache location, passed through when the developer has moved it.
_PASSTHROUGH_ENV = ("HF_HOME", "HF_HUB_CACHE", "HF_HUB_OFFLINE")


def mode(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    value = source.get(ENV, "").strip().lower()
    if value in _OFF:
        return ""
    if value != PARAKEET:
        raise safety.SafetyError(f"{ENV} must be '{PARAKEET}' or unset, got {value!r}")
    return value


def enabled(env: Mapping[str, str] | None = None) -> bool:
    return mode(env) == PARAKEET


def port(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> int:
    source = os.environ if env is None else env
    raw = source.get(PORT_ENV, "").strip()
    if not raw:
        return cfg.backend_port + PORT_OFFSET
    try:
        value = int(raw)
    except ValueError as exc:
        raise safety.SafetyError(f"{PORT_ENV} must be an integer, got {raw!r}") from exc
    if not 1024 <= value <= 65535:
        raise safety.SafetyError(f"{PORT_ENV} must be between 1024 and 65535, got {value}")
    return value


def url(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> str:
    return f"http://127.0.0.1:{port(cfg, env)}"


def model_python(cfg: "HarnessConfig") -> Path:
    return cfg.repo_root / MODEL_PYTHON


def unavailable(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> str | None:
    """Why ``local-stt`` cannot start here, or None. Never a silent fallback: dev-up refuses instead."""
    if not enabled(env):
        return None
    if prod_parity.enabled(env):
        return (
            f"{ENV}={PARAKEET} is for the default stack; the prod-parity profile runs production's own "
            "speech-to-text chain (unset one of the two)"
        )
    if not model_python(cfg).is_file():
        return (
            f"{ENV}={PARAKEET} needs the model runtime at {MODEL_PYTHON}; build it once with: "
            f"uv venv backend/.venv-eval --python 3.11 && "
            f"uv pip install --python {MODEL_PYTHON} -r {REQUIREMENTS}"
        )
    return None


def backend_env(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Settings that route the backend's live and recorded Parakeet clients to ``local-stt``."""
    return {
        "HOSTED_PARAKEET_API_URL": url(cfg, env),
        # The live chain is the plain streaming Parakeet slot, which production keeps behind a rollback switch.
        "STT_SERVICE_MODELS": PARAKEET,
        "STT_STREAMING_PARAKEET_SLOT_ENABLED": "true",
        "STT_GPU_FLEET_OFF": "false",
        # The streaming route answers with the batch checkpoint, which takes `multi` and 25 languages.
        STREAMING_MODEL_ENV: SERVED_MODEL,
        # Recorded audio (offline sync, uploads) goes to the same service.
        "STT_PRERECORDED_MODEL": PARAKEET,
        # The app records in `multi` unless the user picked a language. For recorded audio in an
        # undeclared language, production's guard asks a language probe (a vendor's detector,
        # then the self-hosted one) and sends the audio to the multilingual vendor unless the
        # probe proves a Parakeet language. This stack has neither probe (local-stt's
        # /v2/language answers 503) nor that vendor, so every sync segment ended at Modulate's
        # config error. Its one recognizer is the multilingual checkpoint, which detects its
        # 25 languages itself; with the guard off, `multi` is routed to it.
        "STT_PRERECORDED_LANGUAGE_GUARD_ENABLED": "false",
    }


def apply_to_backend_env(cfg: "HarnessConfig", child: dict[str, str], env: Mapping[str, str] | None = None) -> None:
    if not enabled(env):
        return
    child.update(backend_env(cfg, env))
    # Real transcripts replace offline mode's self-declaring stub for recorded audio.
    child.pop("OMI_STT_STUB", None)


def service_env(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> dict[str, str]:
    source = os.environ if env is None else env
    extra = {
        "PYTHONUNBUFFERED": "1",
        "OMI_HARNESS_LOCAL_STT_THREADS": source.get("OMI_HARNESS_LOCAL_STT_THREADS", DEFAULT_THREADS),
    }
    extra.update({name: source[name] for name in _PASSTHROUGH_ENV if source.get(name)})
    return safety.build_child_env(source, provider_mode=cfg.provider_mode, extra=extra)


def command(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> list[str]:
    return [str(model_python(cfg)), "-m", "dev_harness.local_stt_service", "--port", str(port(cfg, env))]


def status_line(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> str | None:
    if not enabled(env):
        return None
    return f"local_stt: {PARAKEET} at {url(cfg, env)} (live and recorded transcripts on CPU; no vendor key)"
