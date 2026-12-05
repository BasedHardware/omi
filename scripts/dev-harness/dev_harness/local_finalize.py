"""Finished conversations on the default stack: production's finalization dispatch, run locally.

Production ends a recording through one durable path. Whether the app ends it
(``POST /v1/conversations``) or the listen session's silence timeout does,
``lifecycle.request_finalization`` writes a finalization job and enqueues a
Cloud Task on queue ``conversation-finalization``; Cloud Tasks delivers it to
``/v1/conversation-finalization-jobs/run``, which writes the title and summary
(``LISTEN_FINALIZATION_DISPATCH_MODE=cloud_tasks``, ``backend/deploy/runtime_env.yaml``).

The default stack used to leave that setting at its code default, ``inline``.
The app's End then processed in the request, but the silence timeout handed the
conversation to a pusher the default stack does not run, so it stayed in
progress for good. This module gives the default stack production's mode:

* ``task-queue``: the prod-parity profile's Cloud Tasks stand-in
  (``dev_harness.local_task_queue``), one dispatcher over a SQLite queue under
  the instance's state root.
* The backend starts as ``dev_harness.parity_service_app:app``, which hands
  ``utils.cloud_tasks`` that queue in place of the Cloud Tasks client, with
  production's finalization bindings pointing at the backend's own loopback
  port. The worker route keeps its token check (a local secret, as in
  prod-parity).
* Two of production's values the finalizer needs: ``OMI_SHAPED_AGENT_MODE=on``
  (with the code default, ``off``, conversation notes refuse to run at all) and
  ``MEMORY_ENABLED=on`` (unset fences memory intake, so the job fails after the
  summary is written and Cloud Tasks retries it until its attempts run out).
* Production's rate-limit multiplier, ``RATE_LIMIT_BOOST=100`` (set on the live
  ``backend`` service only, ``backend/deploy/ops/live_only.yaml``). Without it the
  stack enforced the base limits, so End (``conversations:create``, 10 an hour per
  user, denied attempts included) answered 429 from the eleventh End in an hour,
  the app showed "Didn't go through", and ``backend.log`` had no line for it.
* Offline only, ``fake-llm``: the pipeline lab's schema-driven fake gateway
  (``backend/testing/pipeline_lab/llm_proxy/fake_upstream.py``), so the
  summary step gets a deterministic answer instead of a refused placeholder
  key. The backend's gateway address and the OpenAI and Anthropic SDKs' base
  addresses point at it; nothing leaves the machine.

The same queue carries recorded-audio sync jobs (``dev_harness.local_sync``).

Only harness-composed environments change; backend code is the production code.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from . import local_task_queue, safety

if TYPE_CHECKING:
    from .config import HarnessConfig

TASK_QUEUE_SERVICE = "task-queue"
FAKE_LLM_SERVICE = "fake-llm"
FAKE_LLM_PORT_OFFSET = 7  # backend port + 7; local-stt is +8, voice-embedding +9, prod-parity +9 and up
BACKEND_APP = "dev_harness.parity_service_app:app"
FAKE_LLM_MODULE = "testing.pipeline_lab.llm_proxy.fake_upstream"

FINALIZATION_QUEUE = "conversation-finalization"
FINALIZATION_ROUTE = "/v1/conversation-finalization-jobs/run"
# Location and attempts are production's (runtime_env.yaml); the project and the
# invoker are the harness's, as prod_parity localizes every *_PROJECT and *_INVOKER_SA.
FINALIZATION_LOCATION = "us-central1"
SHAPED_AGENT_MODE = "on"
MEMORY_ENABLED = "on"
RATE_LIMIT_BOOST = "100"  # what the live backend service serves (backend/deploy/ops/live_only.yaml)


def invoker_sa(cfg: "HarnessConfig") -> str:
    return f"local-tasks-invoker@{cfg.project_id}.iam.gserviceaccount.com"


def fake_llm_enabled(cfg: "HarnessConfig") -> bool:
    return cfg.provider_mode == "offline"


def fake_llm_port(cfg: "HarnessConfig") -> int:
    return cfg.backend_port + FAKE_LLM_PORT_OFFSET


def fake_llm_url(cfg: "HarnessConfig") -> str:
    return f"http://127.0.0.1:{fake_llm_port(cfg)}"


def handler_url(cfg: "HarnessConfig") -> str:
    return f"{cfg.backend_url}{FINALIZATION_ROUTE}"


def _queue_settings(cfg: "HarnessConfig") -> dict[str, local_task_queue.QueueSettings]:
    from . import parity_stack

    concurrency = parity_stack._int_env(local_task_queue.CONCURRENCY_ENV, local_task_queue.DEFAULT_CONCURRENCY)
    return local_task_queue.production_queue_settings(cfg.repo_root, concurrency)


def queue_max_attempts(cfg: "HarnessConfig", queue: str) -> int:
    return _queue_settings(cfg)[queue].max_attempts


def finalization_max_attempts(cfg: "HarnessConfig") -> str:
    """The worker's budget is the queue's, so a job never dead-letters while the queue would still retry."""
    return str(queue_max_attempts(cfg, FINALIZATION_QUEUE))


def task_queue_env(cfg: "HarnessConfig") -> dict[str, str]:
    """The instance's queue: production's queue settings from this checkout, never a production snapshot."""
    from . import parity_stack  # imports config; config does not import this module

    queues = _queue_settings(cfg)
    return {
        local_task_queue.DB_ENV: str(cfg.layout.services_dir / "tasks" / "tasks.sqlite"),
        local_task_queue.SECRET_ENV: parity_stack.task_queue_secret(cfg),
        local_task_queue.SETTINGS_ENV: local_task_queue.encode_settings(queues),
    }


def backend_overrides(cfg: "HarnessConfig") -> dict[str, str]:
    """What the backend process gets on top of the default child environment."""
    env = {
        "OMI_SHAPED_AGENT_MODE": SHAPED_AGENT_MODE,
        "MEMORY_ENABLED": MEMORY_ENABLED,
        "RATE_LIMIT_BOOST": RATE_LIMIT_BOOST,
        "LISTEN_FINALIZATION_DISPATCH_MODE": "cloud_tasks",
        "LISTEN_FINALIZATION_TASKS_QUEUE": FINALIZATION_QUEUE,
        "LISTEN_FINALIZATION_TASKS_HANDLER_URL": handler_url(cfg),
        "LISTEN_FINALIZATION_TASKS_INVOKER_SA": invoker_sa(cfg),
        "LISTEN_FINALIZATION_TASKS_MAX_ATTEMPTS": finalization_max_attempts(cfg),
        "SYNC_TASKS_PROJECT": cfg.project_id,
        "SYNC_TASKS_LOCATION": FINALIZATION_LOCATION,
        **task_queue_env(cfg),
    }
    if fake_llm_enabled(cfg):
        fake = fake_llm_url(cfg)
        env.update(
            {
                "OMI_LLM_GATEWAY_URL": fake,
                "OPENAI_BASE_URL": f"{fake}/v1",
                "ANTHROPIC_BASE_URL": fake,
            }
        )
    return env


def backend_env(cfg: "HarnessConfig") -> dict[str, str]:
    from . import config, local_stripe, local_sync

    env = config.child_env_for(cfg)
    env.update(backend_overrides(cfg))
    # Recorded-audio sync jobs use the same queue (local_sync).
    env.update(local_sync.backend_overrides(cfg))
    local_stripe.apply_to_backend_env(cfg, env)
    return env


def backend_command(cfg: "HarnessConfig") -> list[str]:
    from . import parity_stack

    # The stdlib loop on macOS, as in prod-parity: the sync worker route's deadlines come from
    # time.monotonic(), which uvloop's clock leaves behind after the Mac has slept (parity_stack._loop_args).
    return [
        sys.executable,
        "-m",
        "uvicorn",
        BACKEND_APP,
        "--host",
        cfg.dev_bind_host,
        "--port",
        str(cfg.backend_port),
        *parity_stack._loop_args(),
    ]


def dispatcher_command() -> list[str]:
    return [sys.executable, "-m", "dev_harness.local_task_queue"]


def dispatcher_env(cfg: "HarnessConfig") -> dict[str, str]:
    extra = {"PYTHONUNBUFFERED": "1", **task_queue_env(cfg)}
    return safety.build_child_env(provider_mode=cfg.provider_mode, extra=extra)


def fake_llm_command(cfg: "HarnessConfig") -> list[str]:
    return [sys.executable, "-m", FAKE_LLM_MODULE, "--port", str(fake_llm_port(cfg))]


def fake_llm_env(cfg: "HarnessConfig") -> dict[str, str]:
    return safety.build_child_env(provider_mode=cfg.provider_mode, extra={"PYTHONUNBUFFERED": "1"})


def status_line(cfg: "HarnessConfig") -> str:
    llm = f"; LLM: offline fake at {fake_llm_url(cfg)}" if fake_llm_enabled(cfg) else ""
    return f"finalization: {TASK_QUEUE_SERVICE} delivers {FINALIZATION_QUEUE} to {handler_url(cfg)}{llm}"
