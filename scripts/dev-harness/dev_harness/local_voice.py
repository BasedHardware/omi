"""``OMI_LOCAL_STT=parakeet`` also serves production's speaker-embedding route on the default stack.

The backend gets voice vectors from the diarizer service
(``HOSTED_SPEAKER_EMBEDDING_API_URL`` + ``/v2/embedding``). Without that address
the default stack cannot do either half of voice identity:

* enrollment: ``POST /v3/upload-audio`` answers 503 and stores no voice profile,
  so Home keeps asking the user to teach Omi their voice;
* matching: the listen session and the recorded-audio speaker step never
  compare a voice with the user's profile, so no segment is labelled as the user.

With the switch on, the harness starts ``voice-embedding``
(``dev_harness.voice_embedding``), the process the prod-parity profile runs:
production's own handler (``diarizer.embedding.embedding_endpoint_v2``) and
production's pinned model, ``pyannote/wespeaker-voxceleb-resnet34-LM``, on CPU.
That model is public on Hugging Face (27 MB, no access token), so this is the
production model, not a stand-in. It runs in the model runtime ``local-stt``
already needs (``backend/.venv-eval``), which is why it shares the switch.

``OMI_LOCAL_VOICE_EMBEDDING=off`` keeps local transcripts and leaves voice
identity out, as before.

Only harness-composed child environments change; backend code is unchanged.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Mapping

from . import local_stt, safety, voice_embedding

if TYPE_CHECKING:
    from .config import HarnessConfig

ENV = "OMI_LOCAL_VOICE_EMBEDDING"
_OFF = frozenset({"0", "off", "false", "no", "none"})
SERVICE = "voice-embedding"
# backend port + 9, the same port the prod-parity profile gives this service
# (parity_stack.VOICE_EMBEDDING_PORT_OFFSET); the two profiles never run together.
PORT_OFFSET = 9
BACKEND_URL_ENV = "HOSTED_SPEAKER_EMBEDDING_API_URL"
# First start downloads 27 MB; later starts load the model in a few seconds.
READY_TIMEOUT_S = 300.0
DEFAULT_THREADS = "2"  # clips are seconds long; leave the cores to local-stt
# No HUGGINGFACE_TOKEN: the model is public, and a revoked token would turn its download into a 401.
_PASSTHROUGH_ENV = ("HF_HOME", "HF_HUB_CACHE", "HF_HUB_OFFLINE")


def enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    if not local_stt.enabled(source):
        return False
    return source.get(ENV, "").strip().lower() not in _OFF


def port(cfg: "HarnessConfig") -> int:
    return cfg.backend_port + PORT_OFFSET


def url(cfg: "HarnessConfig") -> str:
    return f"http://127.0.0.1:{port(cfg)}"


def backend_env(cfg: "HarnessConfig") -> dict[str, str]:
    return {BACKEND_URL_ENV: url(cfg)}


def apply_to_backend_env(cfg: "HarnessConfig", child: dict[str, str], env: Mapping[str, str] | None = None) -> None:
    if enabled(env):
        child.update(backend_env(cfg))


def service_env(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> dict[str, str]:
    source = os.environ if env is None else env
    extra = {
        "PYTHONUNBUFFERED": "1",
        voice_embedding.PORT_ENV: str(port(cfg)),
        # Production's handler writes each upload under ./_temp for the length of the request.
        voice_embedding.WORK_DIR_ENV: str(cfg.layout.services_dir / SERVICE),
        voice_embedding.THREADS_ENV: source.get(voice_embedding.THREADS_ENV, DEFAULT_THREADS),
    }
    extra.update({name: source[name] for name in _PASSTHROUGH_ENV if source.get(name)})
    return safety.build_child_env(source, provider_mode=cfg.provider_mode, extra=extra)


def command(cfg: "HarnessConfig") -> list[str]:
    return [str(local_stt.model_python(cfg)), "-m", "dev_harness.voice_embedding"]


def status_line(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> str | None:
    if not enabled(env):
        return None
    return (
        f"voice_embedding: production's /v2/embedding at {url(cfg)} "
        "(pyannote/wespeaker-voxceleb-resnet34-LM on CPU; voice profiles and speaker matching)"
    )
