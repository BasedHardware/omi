"""CLI implementation for top-level local dev harness make commands."""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Iterable

from . import config, local_finalize, local_stripe, local_stripe_prices, local_stt, local_sync, local_voice, parity_stack, prod_parity, providers, safety, memory_scenarios

OWNERSHIP_PREFIX = "omi-dev-harness"
# Keys the secrets file may still hold that the harness neither reads nor injects.
_IGNORED_KEY_NOTES = {"DEEPGRAM_API_KEY": "Deepgram is retired; not read or forwarded"}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _repo_root() -> Path:
    return config.repo_root_from(Path.cwd())


def _marker(cfg: config.HarnessConfig, service: str) -> str:
    token = os.environ.get("OMI_HARNESS_OWNERSHIP_TOKEN", "").strip()
    return (
        f"{OWNERSHIP_PREFIX}:{cfg.instance}:{service}:{token}"
        if token
        else f"{OWNERSHIP_PREFIX}:{cfg.instance}:{service}"
    )


def _load_json(path: Path, default: dict[str, object]) -> dict[str, object]:
    if not path.is_file():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default
    return data if isinstance(data, dict) else default


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _json_digest(data: object) -> str:
    payload = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _process_records(cfg: config.HarnessConfig) -> list[dict[str, object]]:
    records = _load_json(cfg.layout.process_manifest, {"processes": []}).get("processes", [])
    return records if isinstance(records, list) else []


def _port_records(cfg: config.HarnessConfig) -> list[dict[str, object]]:
    records = _load_json(cfg.layout.port_manifest, {"ports": []}).get("ports", [])
    return records if isinstance(records, list) else []


def _save_manifests(cfg: config.HarnessConfig, records: list[dict[str, object]]) -> None:
    live = [record for record in records if safety.process_exists(int(record.get("pid", -1)))]
    _write_json(cfg.layout.process_manifest, {"schema_version": 1, "updated_at": _now(), "processes": live})
    ports = [
        {"service": record["service"], "port": record["port"], "pid": record["pid"], "endpoint": record.get("endpoint")}
        for record in live
        if "port" in record
    ]
    _write_json(cfg.layout.port_manifest, {"schema_version": 1, "updated_at": _now(), "ports": ports})


def _port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _service_record(cfg: config.HarnessConfig, service: str) -> dict[str, object] | None:
    for record in _process_records(cfg):
        if record.get("service") == service and safety.process_exists(int(record.get("pid", -1))):
            return record
    return None


def _native_typesense_binary() -> str | None:
    override = os.environ.get("OMI_TYPESENSE_SERVER_BIN", "").strip()
    if override:
        binary = Path(override)
        if not binary.is_file():
            raise SystemExit(f"OMI_TYPESENSE_SERVER_BIN points to a missing binary: {override}")
        if not os.access(binary, os.X_OK):
            raise SystemExit(
                f"OMI_TYPESENSE_SERVER_BIN points to a file that is not executable: {override}; "
                "make it executable (for example, chmod +x on macOS/Linux) or choose another binary"
            )
        return override
    return shutil.which("typesense-server")


@functools.lru_cache(maxsize=1)
def _docker_daemon_healthy() -> bool:
    """A docker CLI without a responding daemon must not win auto-detection."""
    if not shutil.which("docker"):
        return False
    try:
        probe = subprocess.run(
            ["docker", "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0


def typesense_runtime() -> str:
    """How the harness runs Typesense: "docker" (historical default) or "native".

    OMI_TYPESENSE_RUNTIME pins the choice; unset, a healthy Docker daemon wins,
    then a native typesense-server binary (so Docker-less or broken-Docker
    machines — ephemeral CI Macs, minimal runners — still run the hermetic
    stack), and a docker CLI without either keeps the historical docker error
    ownership. Resolution is announced at `up` so evidence logs record the mode.
    """
    explicit = os.environ.get("OMI_TYPESENSE_RUNTIME", "").strip().lower()
    if explicit:
        if explicit not in ("docker", "native"):
            raise SystemExit(f"OMI_TYPESENSE_RUNTIME must be 'docker' or 'native', got {explicit!r}")
        return explicit
    if _docker_daemon_healthy():
        return "docker"
    if _native_typesense_binary():
        return "native"
    return "docker"


def _typesense_container_running(cfg: config.HarnessConfig) -> bool:
    if typesense_runtime() != "docker":
        return False
    result = subprocess.run(
        [
            "docker",
            "ps",
            "--filter",
            f"name={_typesense_container_name(cfg)}",
            "--filter",
            "status=running",
            "-q",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    return bool(result.stdout.strip())


def _service_health(cfg: config.HarnessConfig, service: str) -> tuple[bool, str]:
    if service == "redis":
        if _port_open("127.0.0.1", cfg.redis_port):
            return True, "port-open"
        return False, "port-closed"
    if service == "firestore":
        return _http_ok(f"http://{cfg.firestore_host}/")
    if service == "auth":
        return _http_ok(f"http://{cfg.auth_host}/")
    if service == "typesense":
        url = f"http://127.0.0.1:{cfg.typesense_port}/collections"
        headers = {"X-TYPESENSE-API-KEY": config.LOCAL_TYPESENSE_API_KEY}
        ok, detail = _http_ok(url, headers=headers)
        if ok:
            return True, detail
        if typesense_runtime() == "docker" and not _typesense_container_running(cfg):
            return False, "container-not-running"
        return False, detail
    if service == "backend":
        return _http_ok(f"{cfg.backend_url}/docs")
    if service == "llm-gateway":
        return _http_ok(f"{cfg.llm_gateway_url}/health")
    if service == "desktop-backend":
        return _http_ok(f"{cfg.desktop_backend_url}/health")
    if service == local_stt.SERVICE:
        return _http_ok(f"{local_stt.url(cfg)}/health")
    if service == local_voice.SERVICE:
        return _http_ok(f"{local_voice.url(cfg)}/health")
    if service == local_finalize.FAKE_LLM_SERVICE:
        return _http_ok(f"{local_finalize.fake_llm_url(cfg)}/health")
    if service == local_stripe.SERVICE:
        return _http_ok(f"{local_stripe.url(cfg)}/health")
    if service == "pusher" or service in parity_stack.SERVICE_PROCESSES.values():
        url, _headers = parity_stack.health_checks(cfg)[service]
        return _http_ok(str(url))
    if parity_stack.is_process(service):
        record = _service_record(cfg, service)
        alive = record is not None and safety.process_exists(int(record.get("pid", -1)))
        return (True, "running") if alive else (False, "not running")
    return False, f"unknown service {service!r}"


def _status_health_label(
    cfg: config.HarnessConfig,
    service: str,
    *,
    alive: bool,
    port: int,
) -> str:
    """Report the same HTTP/auth health checks as startup wait, with a degraded label.

    Port-open alone is not healthy for HTTP services. When the owned process is
    still alive and the port accepts TCP but the authenticated/HTTP probe fails,
    surface ``degraded (...)`` so manual QA can tell a wedged service from a
    clean stop.
    """
    ok, detail = _service_health(cfg, service)
    if ok:
        return detail
    port_listening = bool(port) and _port_open("127.0.0.1", port)
    if alive and port_listening:
        return f"degraded ({detail})"
    if port and not port_listening:
        return "port-closed"
    return detail


def _stop_single_service(cfg: config.HarnessConfig, record: dict[str, object]) -> None:
    pid = int(record.get("pid", -1))
    service = str(record.get("service"))
    if not safety.process_exists(pid):
        return
    descendants = safety.descendant_pids(pid)
    try:
        safety.validate_owned_pid(pid, process_manifest=cfg.layout.process_manifest, service=service)
        _signal_owned_process_group(pid, service)
    except safety.SafetyError as exc:
        print(f"{service}: not stopped before restart: {exc}")
        return
    if service == "typesense":
        _remove_stale_typesense_container(cfg)
    deadline = time.time() + 8
    while time.time() < deadline and safety.process_exists(pid):
        time.sleep(0.25)
    if safety.process_exists(pid):
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    _reap_detached_port_holders(record, descendants)
    remaining = [entry for entry in _process_records(cfg) if entry.get("service") != service]
    _save_manifests(cfg, remaining)


def _require_port_available_or_owned(cfg: config.HarnessConfig, service: str, port: int) -> None:
    if not _port_open("127.0.0.1", port):
        return
    record = _service_record(cfg, service)
    if record is None:
        raise RuntimeError(
            f"Port {port} for {service} is already in use by a foreign process. Stop it or set a separate local harness state/port before retrying."
        )
    safety.validate_port_owner(
        port,
        pid=int(record["pid"]),
        port_manifest=cfg.layout.port_manifest,
        process_manifest=cfg.layout.process_manifest,
        service=service,
    )


def _http_ok(url: str, timeout: float = 1.0, headers: dict[str, str] | None = None) -> tuple[bool, str]:
    try:
        request = urllib.request.Request(url, headers=headers or {})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status < 500, f"HTTP {response.status}"
    except urllib.error.HTTPError as exc:
        return exc.code < 500, f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001 - health output should be actionable, not typed
        return False, str(exc)


def _which(name: str) -> bool:
    return shutil.which(name) is not None


def _python_importable(module: str) -> bool:
    return (
        subprocess.run(
            [sys.executable, "-c", f"import {module}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ).returncode
        == 0
    )


# firebase-tools refuses to start the emulators on a JDK older than 21
# ("firebase-tools no longer supports Java version before 21"), so the harness
# rejects it at prereq time instead of failing firestore/auth health checks.
FIREBASE_EMULATORS_MIN_JAVA_MAJOR = 21


def _java_major_version() -> int | None:
    """Major JDK version `java -version` reports, or None when unusable.

    macOS ships a stub at /usr/bin/java that is always present and exits 1 with
    "Unable to locate a Java Runtime" when no JDK is installed, so a PATH lookup
    passes on every Mac. Running the binary and parsing its version line is the
    only check that distinguishes the stub from a real runtime — and reports the
    version firebase-tools would otherwise reject only at emulator start.
    """
    if not _which("java"):
        return None
    try:
        proc = subprocess.run(["java", "-version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    match = re.search(r'version "([0-9][0-9._]*)', proc.stderr)
    if not match:
        return None
    parts = match.group(1).split(".")  # "21.0.1" → 21; legacy "1.8.0_191" → 8
    if parts[0] == "1" and len(parts) > 1:
        return int(parts[1])
    return int(parts[0])


# Docker engines a Mac developer commonly has installed but not running.
_MACOS_DOCKER_APPS = ("OrbStack", "Docker")
_APPLICATIONS_DIR = Path("/Applications")


def start_docker_app_if_installed(timeout_s: float = 90.0) -> str | None:
    """On macOS, start OrbStack or Docker Desktop when the docker CLI has no daemon.

    Only when Typesense would run in Docker (no native typesense-server), the daemon is down, and one of the apps is
    installed. Waits for `docker info` to answer. Returns the app started, or None.
    Opt out with OMI_DEV_NO_DOCKER_AUTOSTART=1.
    """
    if sys.platform != "darwin" or os.environ.get("OMI_DEV_NO_DOCKER_AUTOSTART", "").strip() == "1":
        return None
    if not shutil.which("docker") or _docker_daemon_healthy():
        return None
    # A native typesense-server already wins runtime auto-detection over a stopped daemon.
    if os.environ.get("OMI_TYPESENSE_RUNTIME", "").strip().lower() == "native" or _native_typesense_binary():
        return None
    for app in _MACOS_DOCKER_APPS:
        if not (_APPLICATIONS_DIR / f"{app}.app").is_dir():
            continue
        print(f"Docker is not running; starting {app}…")
        if subprocess.run(["open", "-a", app], check=False).returncode != 0:
            continue
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            _docker_daemon_healthy.cache_clear()
            if _docker_daemon_healthy():
                return app
            time.sleep(2)
        _docker_daemon_healthy.cache_clear()
        return None
    return None


def _node_major_version() -> int | None:
    try:
        result = subprocess.run(
            ["node", "--version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, text=True
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    match = re.match(r"v(\d+)", result.stdout.strip())
    return int(match.group(1)) if match else None


def _minimum_node_major_for_firebase_tools(repo_root: Path) -> int | None:
    """Read the minimum Node major version pinned firebase-tools declares via `engines.node`.

    package-lock.json is the source of truth for the resolved firebase-tools version (see
    package.json); its `engines.node` range (e.g. ">=20.0.0 || >=22.0.0 || >=24.0.0") lists
    the lowest major first, so the lowest `>=N` bound is the minimum this repo requires.
    """
    try:
        data = json.loads((repo_root / "package-lock.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    node_range = data.get("packages", {}).get("node_modules/firebase-tools", {}).get("engines", {}).get("node")
    if not node_range:
        return None
    majors = [int(major) for major in re.findall(r">=\s*(\d+)", node_range)]
    return min(majors) if majors else None


def _required_credentials() -> tuple[str, ...] | None:
    """The active profile's own credential list; None keeps each provider's default."""
    return prod_parity.REQUIRED_CREDENTIALS if parity_stack.enabled() else None


def _live_stt_unconfigured(cfg: config.HarnessConfig) -> str | None:
    """Real mode's live chain: local Parakeet, or the backend's default chain, which lists Soniox.

    Offline pins a keyless chain and prod-parity requires its own vendors, so
    only the default real stack can reach the backend's startup refusal
    (``validate_streaming_stt_env``: Soniox listed, no key).
    """
    if cfg.provider_mode == "offline" or parity_stack.enabled():
        return None
    try:
        if local_stt.enabled():
            return None
    except safety.SafetyError:
        return None  # local_stt.unavailable already reported the bad value
    if config.preflight_env(cfg).get("SONIOX_API_KEY", "").strip():
        return None
    return (
        "live speech-to-text: export OMI_LOCAL_STT=parakeet (local Parakeet, no key) or set SONIOX_API_KEY "
        "in backend/.env.local-dev (the backend refuses to start with Soniox in its chain and no key)"
    )


def prerequisite_report(cfg: config.HarnessConfig) -> tuple[list[str], list[str]]:
    missing: list[str] = []
    warnings: list[str] = []
    if not _which("node"):
        missing.append("node (required by Firebase emulator CLI)")
    else:
        node_major = _node_major_version()
        min_major = _minimum_node_major_for_firebase_tools(cfg.repo_root)
        if node_major is not None and min_major is not None and node_major < min_major:
            missing.append(
                f"node >= {min_major} (found v{node_major}; required by the pinned firebase-tools "
                "version in package-lock.json)"
            )
    if not (_which("firebase") or _which("npx")):
        missing.append(
            "firebase-tools CLI or npx (install with npm install, npm install -g firebase-tools, or use npx)"
        )
    java_major = _java_major_version()
    if java_major is None:
        missing.append(
            "java runtime (required by the Firestore and Auth emulators; "
            "install one with `brew install --cask temurin` or from https://adoptium.net)"
        )
    elif java_major < FIREBASE_EMULATORS_MIN_JAVA_MAJOR:
        missing.append(
            f"java {java_major} is too old for the Firebase emulators (firebase-tools requires "
            f"Java {FIREBASE_EMULATORS_MIN_JAVA_MAJOR}+; install e.g. `brew install openjdk@21` "
            "and put it first on PATH)"
        )
    if not _which("redis-server"):
        missing.append("redis-server (required for local Redis on loopback)")
    runtime = typesense_runtime()
    if runtime == "docker":
        if not _which("docker"):
            missing.append(
                "docker (required for local Typesense on loopback; "
                "or install typesense-server and set OMI_TYPESENSE_RUNTIME=native)"
            )
        elif not _docker_daemon_healthy():
            missing.append(
                "docker daemon (docker CLI present but `docker info` failed; "
                "start Docker/colima or install typesense-server for OMI_TYPESENSE_RUNTIME=native)"
            )
    elif not _native_typesense_binary():
        missing.append(
            f"typesense-server {config.TYPESENSE_PINNED_VERSION} "
            "(required for OMI_TYPESENSE_RUNTIME=native; set OMI_TYPESENSE_SERVER_BIN or add to PATH)"
        )
    if not (cfg.repo_root / "firebase.json").is_file():
        missing.append("firebase.json at repo root")
    if not (cfg.repo_root / "firestore.rules").is_file():
        missing.append("firestore.rules at repo root")
    if not (cfg.repo_root / "firestore.indexes.json").is_file():
        missing.append("firestore.indexes.json at repo root")
    if not (cfg.repo_root / "backend" / "main.py").is_file():
        missing.append("backend/main.py")
    if not _python_importable("uvicorn"):
        missing.append("Python package uvicorn (run: make lane-backend)")
    provider_report = providers.provider_preflight(
        cfg.repo_root, env=config.preflight_env(cfg), required_credentials=_required_credentials()
    )
    missing.extend(provider_report.missing)
    warnings.extend(provider_report.warnings)
    if cfg.provider_mode == "offline":
        warnings.append(
            "PROVIDER_MODE=offline: external-provider credentials are stripped from child processes; local stack shape is preserved."
        )
    try:
        local_stt_blocker = local_stt.unavailable(cfg)
    except safety.SafetyError as exc:
        local_stt_blocker = str(exc)
    if local_stt_blocker:
        missing.append(local_stt_blocker)
    if stt_blocker := _live_stt_unconfigured(cfg):
        missing.append(stt_blocker)
    if parity_stack.enabled():
        if cfg.provider_mode == "offline":
            missing.append(
                f"PROVIDER_MODE=real ({prod_parity.PROFILE_ENV}={prod_parity.PROD_PARITY} runs real providers)"
            )
        for package in ("yaml", "croniter", "cryptography", "websockets"):
            if not _python_importable(package):
                missing.append(f"Python package {package} (run: make setup-backend)")
    return missing, warnings


def print_config(cfg: config.HarnessConfig) -> None:
    print(f"instance: {cfg.instance}")
    print(f"provider_mode: {cfg.provider_mode}")
    print(f"state_root: {cfg.layout.state_root}")
    print(f"firebase_project: {cfg.project_id}")
    print(f"firestore_database: {cfg.database_id}")
    print(f"firestore_emulator: {cfg.firestore_host}")
    print(f"firebase_auth_emulator: {cfg.auth_host}")
    print(f"redis: {cfg.redis_host}:{cfg.redis_port}")
    print(f"typesense: 127.0.0.1:{cfg.typesense_port}")
    print(f"llm_gateway: {cfg.llm_gateway_url}")
    print(f"backend: {cfg.backend_url}")
    print(f"desktop_backend: {cfg.desktop_backend_url}")
    if parity_stack.enabled():
        print(f"profile: {prod_parity.PROD_PARITY} (backend is the edge router; one process per production service)")
    if line := local_stt.status_line(cfg):
        print(line)
    if line := local_voice.status_line(cfg):
        print(line)
    if not parity_stack.enabled():
        print(local_finalize.status_line(cfg))
        print(local_sync.status_line(cfg))
    if line := local_stripe.status_line(cfg):
        print(line)
    if cfg.dev_bind_host != "127.0.0.1":
        print(f"dev_bind_host: {cfg.dev_bind_host} (set via {config.DEV_BIND_HOST_ENV} or {config.APP_DEV_HOST_ENV})")


def print_provider_status(cfg: config.HarnessConfig) -> providers.ProviderPreflight:
    parsed = config.parse_secrets_file(cfg)
    report = providers.provider_preflight(
        cfg.repo_root, env=config.preflight_env(cfg), required_credentials=_required_credentials()
    )
    print("provider_status:")
    for line in providers.status_lines(report):
        print(f"  {line}")
    if parsed.ignored_keys:
        print("secrets_file_ignored_keys:")
        for key in parsed.ignored_keys:
            print(f"  - {key} ({_IGNORED_KEY_NOTES.get(key, 'harness injects this')}; remove from backend/.env.local-dev)")
    if parsed.sources:
        print("provider_credential_sources:")
        for key in sorted(parsed.sources):
            if key == "PROVIDER_MODE":
                print(f"  {key}: {parsed.sources[key]}")
            elif key in config.CORE_PROVIDER_ENV:
                print(f"  {key}: {parsed.sources[key]}")
    return report


def _git_metadata(repo_root: Path) -> dict[str, object]:
    def run_git(args: list[str]) -> str:
        result = subprocess.run(
            ["git", *args], cwd=repo_root, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5
        )
        return result.stdout.strip() if result.returncode == 0 else "unknown"

    return {"commit": run_git(["rev-parse", "HEAD"]), "dirty": bool(run_git(["status", "--porcelain"]))}


def _current_scenario_manifest(cfg: config.HarnessConfig) -> dict[str, object] | None:
    current = cfg.layout.state_root / "manifests" / "memory-scenario-current.json"
    if current.is_file():
        data = _load_json(current, {})
        if data:
            return data
    manifests = sorted((cfg.layout.state_root / "manifests").glob("memory-scenario-*-seed.json"))
    if not manifests:
        return None
    latest = max(manifests, key=lambda path: path.stat().st_mtime)
    return _load_json(latest, {})


def _scenario_users_from_seed_manifest(cfg: config.HarnessConfig) -> list[str]:
    manifests = sorted((cfg.layout.state_root / "manifests").glob("memory-scenario-*-seed.json"))
    if not manifests:
        return []
    latest = max(manifests, key=lambda path: path.stat().st_mtime)
    data = _load_json(latest, {})
    operations = data.get("operations", [])
    if not isinstance(operations, list):
        return []
    users = [
        str(op.get("target"))
        for op in operations
        if isinstance(op, dict) and op.get("kind") == "auth" and op.get("action") == "upsert"
    ]
    return sorted(set(users))


def _summary_path(cfg: config.HarnessConfig) -> Path:
    return cfg.layout.reports_dir / "local-emulator-memory-session-summary.json"


def build_session_summary(cfg: config.HarnessConfig, provider_report: providers.ProviderPreflight) -> dict[str, object]:
    scenario = _current_scenario_manifest(cfg) or {}
    config_digest = _load_json(cfg.layout.config_digest_path, {})
    endpoints = {
        "firestore": cfg.firestore_host,
        "firebase_auth": cfg.auth_host,
        "redis": f"{cfg.redis_host}:{cfg.redis_port}",
        "typesense": f"127.0.0.1:{cfg.typesense_port}",
        "backend": cfg.backend_url,
        "desktop_backend": cfg.desktop_backend_url,
    }
    return {
        "schema_version": 1,
        "evidence_class": "LOCAL_EMULATOR_DEV",
        "activation_eligible": False,
        "watermark": "NOT_ACTIVATION_EVIDENCE",
        "generated_at": _now(),
        "instance": cfg.instance,
        "state_root": str(cfg.layout.state_root),
        "firebase_project_id": cfg.project_id,
        "firestore_database_id": cfg.database_id,
        "provider_mode": cfg.provider_mode,
        "enabled_external_providers": list(provider_report.enabled_external_providers),
        "credential_fingerprints": dict(provider_report.fingerprints),
        "offline_fake_sources": dict(provider_report.offline_fake_sources),
        "local_endpoints": endpoints,
        "scenario_id": scenario.get("scenario_id"),
        "scenario_digest": scenario.get("scenario_digest"),
        "selected_user": scenario.get("selected_user"),
        "seeded_users": _scenario_users_from_seed_manifest(cfg),
        "git": _git_metadata(cfg.repo_root),
        "config_digest": _json_digest(config_digest) if config_digest else None,
        "session_budget": {
            "session_usd": providers.DEFAULT_SESSION_BUDGET_USD,
            "day_usd": providers.DEFAULT_DAILY_BUDGET_USD,
            "concurrency": providers.DEFAULT_MAX_CONCURRENCY,
        },
        "external_provider_call_summary": {
            "instrumented": False,
            "placeholder": "Provider broker policy is present; live per-call accounting is not wired in this manual-QA slice.",
        },
        "memory_write_attempt_instrumentation": {
            "instrumented": False,
            "placeholder": "Firestore adapter/client-boundary write-attempt counters are reserved for the live desktop/backend instrumentation slice.",
            "attempted_write_count": None,
            "blocked_write_count": None,
        },
        "protected_state_digest": {
            "computed": False,
            "before_digest": None,
            "after_digest": None,
            "placeholder": "Protected-collection before/after digests are not computed unless a live emulator readback instrumenter is added.",
        },
        "manual_qa": {
            "framing": "Exploratory product-use workflow; not a deterministic long-lived pass/fail product test suite.",
            "status": "not_asserted_by_harness",
            "notes": [],
        },
        "non_claims": [
            "Not DEV_CLOUD_PROOF.",
            "Not production, dev-cloud, IAM, deployed index, telemetry sink, rollback, or activation proof.",
            "Does not imply prod/dev-cloud memory activation eligibility.",
        ],
    }


def write_session_summary(cfg: config.HarnessConfig, provider_report: providers.ProviderPreflight) -> Path:
    path = _summary_path(cfg)
    _write_json(path, build_session_summary(cfg, provider_report))
    return path


def cmd_check(args: argparse.Namespace) -> int:
    cfg = config.load_config(_repo_root(), create_layout=False)
    missing, warnings = prerequisite_report(cfg)
    print("Omi local dev harness prerequisite check")
    print_config(cfg)
    print_provider_status(cfg)
    if warnings:
        print("\nWarnings:")
        for item in warnings:
            print(f"  - {item}")
    if missing:
        print("\nMissing prerequisites:")
        for item in missing:
            print(f"  - {item}")
        return 1
    print("\nAll required prerequisites for this mode are present.")
    return 0


def _prepend_pythonpath(env: dict[str, str], *entries: Path) -> None:
    values = [str(path) for path in entries]
    if existing := env.get("PYTHONPATH"):
        values.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(values)


def _start_process(
    cfg: config.HarnessConfig,
    service: str,
    command: list[str],
    *,
    cwd: Path,
    log_name: str,
    port: int,
    env: dict[str, str] | None = None,
    backend_import: bool = False,
) -> None:
    existing = _service_record(cfg, service)
    if existing is not None and existing.get("command") not in (None, command):
        # A stack started before an upgrade: same service, different command (the default backend
        # moved to parity_service_app). Reusing it would silently keep the old behavior.
        print(f"{service}: recorded process runs a different command; restarting with this checkout's")
        _stop_single_service(cfg, existing)
        existing = None
    if existing is not None:
        healthy, detail = _service_health(cfg, service)
        if healthy:
            print(f"{service}: already recorded as running")
            return
        print(f"{service}: recorded process unhealthy ({detail}); restarting")
        _stop_single_service(cfg, existing)
    _require_port_available_or_owned(cfg, service, port)
    marker = _marker(cfg, service)
    log_path = cfg.layout.logs_dir / log_name
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = log_path.open("ab")
    child_env = config.child_env_for(cfg) if env is None else env
    python_paths = [cfg.repo_root / "scripts" / "dev-harness"]
    if service == "backend" or backend_import:
        python_paths.append(cfg.repo_root / "backend")
    _prepend_pythonpath(child_env, *python_paths)
    supervised = [
        sys.executable,
        "-m",
        "dev_harness.supervise",
        "--marker",
        marker,
        "--service",
        service,
        "--",
        *command,
    ]
    proc = subprocess.Popen(
        supervised, cwd=str(cwd), env=child_env, stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True
    )
    records = [record for record in _process_records(cfg) if record.get("service") != service]
    records.append(
        {
            "service": service,
            "pid": proc.pid,
            "process_group": proc.pid,
            "port": port,
            "endpoint": f"127.0.0.1:{port}",
            "log": str(log_path),
            "ownership_marker": marker,
            "started_at": _now(),
            "command": command,
        }
    )
    _save_manifests(cfg, records)
    print(f"{service}: started pid={proc.pid} log={log_path}")


def _firebase_command(cfg: config.HarnessConfig) -> list[str]:
    config_path = cfg.layout.services_dir / "firebase" / "firebase.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        payload = json.loads((cfg.repo_root / "firebase.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot load firebase.json for harness: {exc}") from exc
    emulators = payload.setdefault("emulators", {})
    for name, port in (("firestore", cfg.firestore_port), ("auth", cfg.auth_port)):
        emulator = emulators.setdefault(name, {})
        # The Auth emulator is what a physical device's Firebase SDK connects to
        # directly (not through the backend), so it must bind wherever the
        # backend does for device reachability to work at all (#11774).
        emulator["host"] = cfg.dev_bind_host
        emulator["port"] = port
    firestore = payload.setdefault("firestore", {})
    firestore["rules"] = str(cfg.repo_root / "firestore.rules")
    firestore["indexes"] = str(cfg.repo_root / "firestore.indexes.json")
    _write_json(config_path, payload)
    # Always invoke the exact repo-pinned CLI through npx. A globally installed
    # Firebase CLI can silently drift from package.json (and commonly runs under an
    # unsupported Node version), leaving the detached emulator stuck until health
    # checks time out. `--yes` prevents an install prompt and `--prefix` scopes
    # resolution to this checkout instead of global state.
    package = _load_json(cfg.repo_root / "package.json", {})
    dev_dependencies = package.get("devDependencies", {})
    pinned = dev_dependencies.get("firebase-tools") if isinstance(dev_dependencies, dict) else None
    if not isinstance(pinned, str) or not pinned or any(marker in pinned for marker in ("^", "~", "*", ">", "<")):
        raise RuntimeError("package.json must pin an exact firebase-tools version")
    base = ["npx", "--prefix", str(cfg.repo_root), "--yes", f"firebase-tools@{pinned}"]
    return [
        *base,
        "emulators:start",
        "--config",
        str(config_path),
        "--only",
        "firestore,auth",
        "--project",
        cfg.project_id,
        "--import",
        str(cfg.layout.services_dir / "firebase-export"),
        "--export-on-exit",
        str(cfg.layout.services_dir / "firebase-export"),
    ]


def _typesense_container_name(cfg: config.HarnessConfig) -> str:
    return f"{OWNERSHIP_PREFIX}-{cfg.instance}-typesense"


def _remove_stale_typesense_container(cfg: config.HarnessConfig) -> None:
    if typesense_runtime() != "docker":
        return
    container = _typesense_container_name(cfg)
    subprocess.run(
        ["docker", "rm", "-f", container],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def _typesense_command(cfg: config.HarnessConfig) -> list[str]:
    typesense_dir = cfg.layout.services_dir / "typesense"
    typesense_dir.mkdir(parents=True, exist_ok=True)
    if typesense_runtime() == "native":
        binary = _native_typesense_binary()
        if not binary:
            raise SystemExit(
                "OMI_TYPESENSE_RUNTIME=native requires typesense-server on PATH "
                f"(expected {config.TYPESENSE_PINNED_VERSION}) or OMI_TYPESENSE_SERVER_BIN"
            )
        return [
            binary,
            "--data-dir",
            str(typesense_dir),
            "--api-address",
            "127.0.0.1",
            "--api-port",
            str(cfg.typesense_port),
            "--api-key",
            config.LOCAL_TYPESENSE_API_KEY,
            "--enable-cors",
        ]
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        _typesense_container_name(cfg),
        "-p",
        f"127.0.0.1:{cfg.typesense_port}:{config.TYPESENSE_CONTAINER_PORT}",
        "-v",
        f"{typesense_dir}:/data",
        f"typesense/typesense:{config.TYPESENSE_PINNED_VERSION}",
        "--data-dir",
        "/data",
        "--api-key",
        config.LOCAL_TYPESENSE_API_KEY,
        "--enable-cors",
    ]


# Infrastructure services (firestore, auth, redis, typesense) start first so the
# Python backend can connect to them immediately on boot.  The brief settle delay
# prevents a port-binding race on resource-constrained runners (e.g. M1 Studio
# under qualification load) where the backend starts before the emulator has
# finished binding its port.
_INFRA_SETTLE_DELAY = 2.0


def _start_infrastructure(cfg: config.HarnessConfig) -> None:
    cfg.layout.logs_dir.mkdir(parents=True, exist_ok=True)
    _start_process(
        cfg,
        "firestore",
        _firebase_command(cfg),
        cwd=cfg.repo_root,
        log_name="firebase-emulators.log",
        port=cfg.firestore_port,
    )
    redis_dir = cfg.layout.services_dir / "redis"
    redis_dir.mkdir(parents=True, exist_ok=True)
    _start_process(
        cfg,
        "redis",
        [
            "redis-server",
            "--bind",
            "127.0.0.1",
            "--port",
            str(cfg.redis_port),
            "--dir",
            str(redis_dir),
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        cwd=cfg.repo_root,
        log_name="redis.log",
        port=cfg.redis_port,
    )
    print(f"typesense runtime: {typesense_runtime()}")
    _remove_stale_typesense_container(cfg)
    _start_process(
        cfg,
        "typesense",
        _typesense_command(cfg),
        cwd=cfg.repo_root,
        log_name="typesense.log",
        port=cfg.typesense_port,
    )


def _start_prod_parity_services(cfg: config.HarnessConfig) -> None:
    """Start one process per production service plus the stack's stand-ins (see parity_stack)."""
    for note in parity_stack.start_notes(cfg):
        print(note)
    # Services read the rollout document while they boot.
    print(parity_stack.seed_rollout_ramp(cfg))
    for process in parity_stack.processes(cfg):
        _start_process(
            cfg,
            process.name,
            process.command,
            cwd=process.cwd,
            log_name=f"{process.name}.log",
            port=process.port,
            env=process.env,
            backend_import=process.backend_import,
        )


def _process_gone(pid: int) -> bool:
    """True once a process has exited, including one this invocation started and nobody has reaped yet.

    A finished child stays in the process table until its parent collects it, and a
    signal-0 probe still finds it there.
    """
    if os.name != "nt":
        try:
            return os.waitpid(pid, os.WNOHANG)[0] == pid
        except ChildProcessError:
            pass  # started by an earlier invocation
    return not safety.process_exists(pid)


def _exited_prod_parity_processes(cfg: config.HarnessConfig) -> list[str]:
    """Workers with no health route that have already exited (a model that cannot load, a port in use).

    The process manifest keeps live processes only, so the plan is what says which ones are missing.
    """
    running = {
        str(record.get("service")) for record in _process_records(cfg) if not _process_gone(int(record.get("pid", -1)))
    }
    return [
        f"{process.name}: exited after start; the stack runs without it. "
        f"Check {cfg.layout.logs_dir / (process.name + '.log')}"
        for process in parity_stack.processes(cfg)
        if parity_stack.is_process(process.name) and process.name not in running
    ]


def _start_app_services(cfg: config.HarnessConfig) -> None:
    """Start the isolated gateway, backend, and desktop-backend."""
    if parity_stack.enabled():
        _start_prod_parity_services(cfg)
        return
    if local_stt.enabled():
        # Started first: the model loads while the backend boots.
        _start_process(
            cfg,
            local_stt.SERVICE,
            local_stt.command(cfg),
            cwd=cfg.repo_root / "backend",
            log_name=f"{local_stt.SERVICE}.log",
            port=local_stt.port(cfg),
            env=local_stt.service_env(cfg),
            backend_import=True,
        )
    if local_voice.enabled():
        # Production's speaker-embedding route, in the same model runtime (dev_harness.local_voice).
        _start_process(
            cfg,
            local_voice.SERVICE,
            local_voice.command(cfg),
            cwd=cfg.repo_root / "backend",
            log_name=f"{local_voice.SERVICE}.log",
            port=local_voice.port(cfg),
            env=local_voice.service_env(cfg),
            backend_import=True,
        )
    if local_finalize.fake_llm_enabled(cfg):
        _start_process(
            cfg,
            local_finalize.FAKE_LLM_SERVICE,
            local_finalize.fake_llm_command(cfg),
            cwd=cfg.repo_root / "backend",
            log_name=f"{local_finalize.FAKE_LLM_SERVICE}.log",
            port=local_finalize.fake_llm_port(cfg),
            env=local_finalize.fake_llm_env(cfg),
            backend_import=True,
        )
    if local_stripe.enabled():
        # Before the backend: its startup price check calls Stripe.
        _start_process(
            cfg,
            local_stripe.SERVICE,
            local_stripe.command(cfg),
            cwd=cfg.repo_root / "backend",
            log_name=f"{local_stripe.SERVICE}.log",
            port=local_stripe.port(cfg),
            env=local_stripe.service_env(cfg),
        )
    _start_process(
        cfg,
        local_finalize.TASK_QUEUE_SERVICE,
        local_finalize.dispatcher_command(),
        cwd=cfg.repo_root / "backend",
        log_name=f"{local_finalize.TASK_QUEUE_SERVICE}.log",
        port=0,
        env=local_finalize.dispatcher_env(cfg),
        backend_import=True,
    )
    _start_process(
        cfg,
        "llm-gateway",
        [
            sys.executable,
            "-m",
            "uvicorn",
            "llm_gateway.main:app",
            "--host",
            cfg.dev_bind_host,
            "--port",
            str(cfg.llm_gateway_port),
        ],
        cwd=cfg.repo_root / "backend",
        log_name="llm-gateway.log",
        port=cfg.llm_gateway_port,
    )
    _start_process(
        cfg,
        "backend",
        local_finalize.backend_command(cfg),
        cwd=cfg.repo_root / "backend",
        log_name="backend.log",
        port=cfg.backend_port,
        env=local_finalize.backend_env(cfg),
    )
    _start_process(
        cfg,
        "desktop-backend",
        [
            sys.executable,
            "-m",
            "uvicorn",
            "desktop_backend:app",
            "--host",
            cfg.dev_bind_host,
            "--port",
            str(cfg.desktop_backend_port),
        ],
        cwd=cfg.repo_root / "backend",
        log_name="desktop-backend.log",
        port=cfg.desktop_backend_port,
        env=config.desktop_backend_child_env_for(cfg),
    )


def _start_services(cfg: config.HarnessConfig) -> None:
    _start_infrastructure(cfg)
    # Give infrastructure services a brief head start so the Python backend can
    # bind connections to Redis, Firestore, and Typesense immediately on boot.
    # Without this, on a loaded runner the backend may retry connections during
    # its startup window, extending boot time beyond the health-check deadline.
    time.sleep(_INFRA_SETTLE_DELAY)
    _start_app_services(cfg)


# Per-service health-check deadlines (seconds).  The Python backend needs the
# longest window: it imports heavy ML/NLP modules and initialises connections to
# every infrastructure service.  On an M1 Studio runner under qualification load,
# 45 s (the old flat deadline shared across *all* services) is not enough.
_HEALTH_TIMEOUTS: dict[str, float] = {
    "firestore": 45.0,
    # The combined Firebase process can report Firestore ready before Auth has
    # finished its cold startup on the qualification runner.
    "auth": 90.0,
    "typesense": 45.0,
    "backend": 180.0,
    "llm-gateway": 60.0,
    "desktop-backend": 60.0,
    "pusher": 120.0,
    "redis": 30.0,
    local_stt.SERVICE: local_stt.READY_TIMEOUT_S,
    local_voice.SERVICE: local_voice.READY_TIMEOUT_S,
}


def _wait_health(
    cfg: config.HarnessConfig,
    *,
    timeout: float | None = None,
) -> list[str]:
    """Wait for all harness services to become healthy.

    Each service has its own deadline (see ``_HEALTH_TIMEOUTS``) measured from
    the moment the wait begins.  If a recorded process dies before its deadline,
    the service is marked unhealthy immediately instead of polling uselessly.
    Pass ``timeout`` to override the backend deadline for backwards-compat callers.
    """
    typesense_headers = {"X-TYPESENSE-API-KEY": config.LOCAL_TYPESENSE_API_KEY}
    checks = {
        "firestore": (f"http://{cfg.firestore_host}/", None),
        "auth": (f"http://{cfg.auth_host}/", None),
        "typesense": (f"http://127.0.0.1:{cfg.typesense_port}/collections", typesense_headers),
        "backend": (f"{cfg.backend_url}/docs", None),
        "llm-gateway": (f"{cfg.llm_gateway_url}/health", None),
        "desktop-backend": (f"{cfg.desktop_backend_url}/health", None),
        "redis": (None, None),  # port-based check
    }
    if parity_stack.enabled():
        checks.pop("desktop-backend")  # not part of the production recording path
        checks.update(parity_stack.health_checks(cfg))
    else:
        if local_stt.enabled():
            checks[local_stt.SERVICE] = (f"{local_stt.url(cfg)}/health", None)
        if local_voice.enabled():
            checks[local_voice.SERVICE] = (f"{local_voice.url(cfg)}/health", None)
        if local_finalize.fake_llm_enabled(cfg):
            checks[local_finalize.FAKE_LLM_SERVICE] = (f"{local_finalize.fake_llm_url(cfg)}/health", None)
        if local_stripe.enabled():
            checks[local_stripe.SERVICE] = (f"{local_stripe.url(cfg)}/health", None)
        # No port: alive is healthy. Every finished conversation goes through it.
        checks[local_finalize.TASK_QUEUE_SERVICE] = (None, None)
    pending = dict(checks)
    start = time.time()
    # Per-service deadlines; ``timeout`` overrides the backend deadline only.
    deadlines: dict[str, float] = {}
    for service in pending:
        base = _HEALTH_TIMEOUTS.get(service, 45.0)
        if service in parity_stack.SERVICE_PROCESSES.values():
            base = _HEALTH_TIMEOUTS["backend"]  # the same application, started once per production service
        if timeout is not None and service == "backend":
            base = timeout
        deadlines[service] = start + base
    failures: dict[str, str] = {}
    process_records = {r["service"]: r for r in _process_records(cfg)}
    while pending:
        now = time.time()
        # Expire services whose per-service deadline has passed.
        for service in list(pending):
            if now >= deadlines[service]:
                url = pending[service][0]
                endpoint = url or (f"127.0.0.1:{cfg.redis_port}" if service == "redis" else "its process")
                failures[service] = f"not healthy after {deadlines[service] - start:.0f}s at {endpoint}"
                pending.pop(service)
        if not pending:
            break
        for service, (url, headers) in list(pending.items()):
            # Fail fast if the process died — no point polling a dead service.
            record = process_records.get(service)
            if record:
                pid_val = int(record.get("pid", -1))
                if not safety.process_exists(pid_val):
                    failures[service] = f"process exited (pid={pid_val}); check log: {record.get('log', '?')}"
                    pending.pop(service)
                    print(f"{service}: {failures[service]}")
                    continue
            if service == local_finalize.TASK_QUEUE_SERVICE:
                if record:
                    print(f"{service}: healthy (running)")
                    pending.pop(service)
                    failures.pop(service, None)
                continue
            if service == "redis":
                if _port_open("127.0.0.1", cfg.redis_port):
                    print("redis: healthy (port-open)")
                    pending.pop(service)
                    failures.pop(service, None)
                continue
            ok, detail = _http_ok(url, headers=headers)
            if ok:
                print(f"{service}: healthy ({detail})")
                pending.pop(service)
                failures.pop(service, None)
            else:
                failures[service] = detail
        if pending:
            time.sleep(0.75)
    return [f"{service}: {detail}" for service, detail in failures.items()]


def cmd_up(args: argparse.Namespace) -> int:
    cfg = config.load_config(_repo_root(), create_layout=True)
    docker_app = start_docker_app_if_installed()
    missing, warnings = prerequisite_report(cfg)
    if docker_app is not None:
        warnings.append(f"started {docker_app} for Docker (set OMI_DEV_NO_DOCKER_AUTOSTART=1 to turn this off)")
    print("Omi local dev harness startup")
    print_config(cfg)
    provider_report = print_provider_status(cfg)
    for item in warnings:
        print(f"warning: {item}")
    if missing:
        print("\nCannot start; missing prerequisites:")
        for item in missing:
            print(f"  - {item}")
        return 1
    _write_json(
        cfg.layout.config_digest_path,
        {
            "schema_version": 1,
            "updated_at": _now(),
            "project_id": cfg.project_id,
            "database_id": cfg.database_id,
            "provider_mode": cfg.provider_mode,
            "enabled_external_providers": list(provider_report.enabled_external_providers),
            "credential_fingerprints": dict(provider_report.fingerprints),
            "offline_fake_sources": dict(provider_report.offline_fake_sources),
            "provider_budgets": {
                "session_usd": providers.DEFAULT_SESSION_BUDGET_USD,
                "day_usd": providers.DEFAULT_DAILY_BUDGET_USD,
                "concurrency": providers.DEFAULT_MAX_CONCURRENCY,
                "idempotent_retries": providers.DEFAULT_IDEMPOTENT_RETRIES,
                "non_idempotent_retries": providers.DEFAULT_NON_IDEMPOTENT_RETRIES,
                "automatic_replay_after_restart": False,
            },
            "instance": cfg.instance,
            "state_root": str(cfg.layout.state_root),
            "endpoints": {
                "firestore": cfg.firestore_host,
                "auth": cfg.auth_host,
                "redis": f"{cfg.redis_host}:{cfg.redis_port}",
                "typesense": f"127.0.0.1:{cfg.typesense_port}",
                "backend": cfg.backend_url,
                "desktop_backend": cfg.desktop_backend_url,
            },
        },
    )
    try:
        _start_services(cfg)
        failures = _wait_health(cfg)
    except Exception as exc:  # noqa: BLE001
        print(f"dev-up failed: {exc}")
        return 1
    if failures:
        print("\nHealth checks failed:")
        for failure in failures:
            print(f"  - {failure}")
        print(f"Inspect logs with: make dev-logs OMI_LOCAL_STATE_ROOT={cfg.layout.state_root.parent}")
        return 1
    if parity_stack.enabled():
        for item in _exited_prod_parity_processes(cfg):
            print(f"warning: {item}")
    if _current_scenario_manifest(cfg) is None:
        try:
            memory_scenarios.seed_scenario("happy_path", cfg)
            print("auto-seeded scenario=happy_path (first run)")
        except Exception as exc:  # noqa: BLE001
            print(f"warning: auto-seed happy_path failed: {exc}")
    print("\nLocal dev harness is up.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = config.load_config(_repo_root(), create_layout=False)
    print("Omi local dev harness status")
    print_config(cfg)
    provider_report = print_provider_status(cfg)
    if cfg.provider_mode == "offline":
        print(
            "offline_hint: PROVIDER_MODE=offline active; external provider credentials are stripped from child processes"
        )
    else:
        print(
            "offline_hint: run with PROVIDER_MODE=offline for hermetic fake providers and no external provider credentials"
        )
    if not cfg.layout.sentinel_path.is_file():
        print("sentinel: missing (run make dev-up or make dev-reset to initialize harness-owned state)")
    else:
        safety.read_and_validate_sentinel(cfg.layout.state_root, repo_root=cfg.repo_root, instance=cfg.instance)
        print("sentinel: ok")
    scenario = _current_scenario_manifest(cfg)
    print("\nMemory manual-QA state:")
    if scenario:
        print(f"  scenario_id: {scenario.get('scenario_id')}")
        print(f"  scenario_digest: {scenario.get('scenario_digest')}")
        print(f"  selected_user: {scenario.get('selected_user')}")
        users = _scenario_users_from_seed_manifest(cfg)
        print(f"  seeded_users: {', '.join(users) if users else 'unknown'}")
    else:
        print(
            "  scenario_id: none (run make dev-up to auto-seed happy_path, or make seed-memory-scenario SCENARIO=happy_path)"
        )
        print("  seeded_users: none")
    print(f"  session_summary_path: {_summary_path(cfg)}")
    if getattr(args, "write_summary", False):
        path = write_session_summary(cfg, provider_report)
        print(f"  session_summary_written: {path}")
    print("\nProcesses:")
    records = _process_records(cfg)
    if not records:
        print("  - none recorded")
    for record in records:
        pid = int(record.get("pid", -1))
        alive = safety.process_exists(pid)
        service = str(record.get("service"))
        port = int(record.get("port", 0) or 0)
        health = _status_health_label(cfg, service, alive=alive, port=port)
        print(f"  - {service}: pid={pid} alive={alive} {health} log={record.get('log')}")
    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    cfg = config.load_config(_repo_root(), create_layout=False)
    provider_report = providers.provider_preflight(
        cfg.repo_root, env=config.preflight_env(cfg), required_credentials=_required_credentials()
    )
    if not cfg.layout.sentinel_path.is_file():
        print("Cannot write session summary: harness sentinel is missing (run make dev-up or make dev-reset first)")
        return 1
    safety.read_and_validate_sentinel(cfg.layout.state_root, repo_root=cfg.repo_root, instance=cfg.instance)
    path = write_session_summary(cfg, provider_report)
    print(path)
    return 0


def _signal_owned_process_group(pid: int, service: str) -> None:
    try:
        os.killpg(pid, signal.SIGINT)
        print(f"{service}: sent SIGINT to process group {pid}")
    except ProcessLookupError:
        return
    except PermissionError as exc:
        raise safety.SafetyError(f"Cannot signal process group {pid}: {exc}") from exc


def _reap_detached_port_holders(record: dict[str, object], descendants: tuple[int, ...]) -> None:
    """Stop a detached child that survived the group signal and still owns the service port.

    Ownership is proven twice over: the PID was a descendant of the manifest-validated
    supervisor before any signal was sent, and it is still holding the port this service
    recorded. Anything else on the port is left alone.
    """

    service = str(record.get("service"))
    port = int(record.get("port", 0) or 0)
    if port <= 0 or not descendants:
        return
    try:
        holders = safety.listening_pids(port)
    except safety.SafetyError as exc:
        print(f"{service}: cannot inspect port {port} after stop: {exc}")
        return
    owned = [pid for pid in holders if pid in descendants]
    for pid in holders:
        if pid not in descendants:
            print(f"{service}: port {port} held by unowned pid {pid}; leaving it for safety inspection")
    for pid in owned:
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"{service}: sent SIGTERM to detached child {pid} still holding port {port}")
        except (ProcessLookupError, PermissionError) as exc:
            print(f"{service}: cannot stop detached child {pid} on port {port}: {exc}")
    deadline = time.time() + 5
    while time.time() < deadline and any(safety.process_exists(pid) for pid in owned):
        time.sleep(0.25)
    for pid in owned:
        if not safety.process_exists(pid):
            continue
        try:
            os.kill(pid, signal.SIGKILL)
            print(f"{service}: sent SIGKILL to detached child {pid} still holding port {port}")
        except (ProcessLookupError, PermissionError) as exc:
            print(f"{service}: detached child {pid} still holds port {port}: {exc}")


# What holds the stack's data. `restart` does not stop these (`up` still replaces the
# Typesense container, which keeps its data folder).
INFRASTRUCTURE_SERVICES = frozenset({"firestore", "redis", "typesense"})


def _stop_owned(cfg: config.HarnessConfig, *, keep: frozenset[str] = frozenset()) -> None:
    kept = [record for record in _process_records(cfg) if str(record.get("service")) in keep]
    records = [record for record in _process_records(cfg) if str(record.get("service")) not in keep]
    # Capture the tree while the supervisors are alive; detached children (the
    # Firestore emulator JVM) are unreachable through the process group.
    descendants = {int(record.get("pid", -1)): safety.descendant_pids(int(record.get("pid", -1))) for record in records}
    for record in records:
        pid = int(record.get("pid", -1))
        service = str(record.get("service"))
        if not safety.process_exists(pid):
            continue
        try:
            safety.validate_owned_pid(pid, process_manifest=cfg.layout.process_manifest, service=service)
            _signal_owned_process_group(pid, service)
        except safety.SafetyError as exc:
            print(f"{service}: not stopped: {exc}")
    deadline = time.time() + 8
    while time.time() < deadline and any(safety.process_exists(int(r.get("pid", -1))) for r in records):
        time.sleep(0.25)
    for record in records:
        pid = int(record.get("pid", -1))
        service = str(record.get("service"))
        if safety.process_exists(pid):
            try:
                safety.validate_owned_pid(pid, process_manifest=cfg.layout.process_manifest, service=service)
                os.killpg(pid, signal.SIGTERM)
                print(f"{service}: sent SIGTERM to process group {pid}")
            except (ProcessLookupError, safety.SafetyError) as exc:
                print(f"{service}: still running pid={pid}; leaving it for safety inspection: {exc}")
    deadline = time.time() + 5
    while time.time() < deadline and any(safety.process_exists(int(r.get("pid", -1))) for r in records):
        time.sleep(0.25)
    for record in records:
        pid = int(record.get("pid", -1))
        if safety.process_exists(pid):
            print(f"{record.get('service')}: still running pid={pid}; leaving it for safety inspection")
        _reap_detached_port_holders(record, descendants.get(pid, ()))
    _save_manifests(cfg, [*kept, *records])


def cmd_restart(args: argparse.Namespace) -> int:
    """Stop the application services and start them again; the emulators and Redis keep running, so data stays."""
    cfg = config.load_config(_repo_root(), create_layout=False)
    if cfg.layout.sentinel_path.is_file():
        safety.read_and_validate_sentinel(cfg.layout.state_root, repo_root=cfg.repo_root, instance=cfg.instance)
        _stop_owned(cfg, keep=INFRASTRUCTURE_SERVICES)
    return cmd_up(args)


def cmd_down(args: argparse.Namespace) -> int:
    cfg = config.load_config(_repo_root(), create_layout=False)
    if not cfg.layout.sentinel_path.is_file():
        print("No harness-owned state exists; nothing to stop.")
        return 0
    safety.read_and_validate_sentinel(cfg.layout.state_root, repo_root=cfg.repo_root, instance=cfg.instance)
    _stop_owned(cfg)
    return 0


def _clear_state(cfg: config.HarnessConfig) -> None:
    safety.read_and_validate_sentinel(cfg.layout.state_root, repo_root=cfg.repo_root, instance=cfg.instance)
    for child in ("manifests", "logs", "reports", "services", "files"):
        target = cfg.layout.state_root / child
        if target.exists():
            safety.validate_destructive_target(target, state_root=cfg.layout.state_root, repo_root=cfg.repo_root)
            shutil.rmtree(target)
    safety.create_state_layout(cfg.repo_root, cfg.instance, {"OMI_LOCAL_STATE_ROOT": str(cfg.layout.state_root.parent)})


def cmd_reset(args: argparse.Namespace) -> int:
    cfg = config.load_config(_repo_root(), create_layout=True)
    print(f"Resetting harness-owned state only: {cfg.layout.state_root}")
    safety.read_and_validate_sentinel(cfg.layout.state_root, repo_root=cfg.repo_root, instance=cfg.instance)
    _stop_owned(cfg)
    _clear_state(cfg)
    print("Reset complete.")
    return 0


# The app's own local-development sign-in uses this uid (app/lib/services/auth_service.dart).
LOCAL_DEV_SIGN_IN_UID = "local-dev-user"


def _firestore_document_url(cfg: config.HarnessConfig, path: str, query: str = "") -> str:
    url = f"http://{cfg.firestore_host}/v1/projects/{cfg.project_id}/databases/{cfg.database_id}/documents/{path}"
    return f"{url}?{query}" if query else url


def _firestore_emulator_request(url: str, method: str, body: bytes | None = None) -> int:
    """One admin request to the local Firestore emulator; returns the HTTP status."""
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        # The emulator treats `Bearer owner` as an admin, bypassing security rules.
        headers={"Authorization": "Bearer owner", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def cmd_reset_onboarding(args: argparse.Namespace) -> int:
    """Make one local account go through first-run onboarding again.

    Onboarding completion is stored server-side (`users/<uid>.onboarding`, plus a pending
    admission document), so reinstalling the app alone signs straight back into Home. This
    clears just those for one uid in the local Firestore emulator; all other data stays.
    """
    cfg = config.load_config(_repo_root(), create_layout=False)
    if not cfg.layout.state_root.exists():
        print(f"No local stack at {cfg.layout.state_root}; run `make dev-up` first.")
        return 1
    safety.read_and_validate_sentinel(cfg.layout.state_root, repo_root=cfg.repo_root, instance=cfg.instance)
    uid = args.uid.strip()
    if not uid or "/" in uid:
        print(f"invalid uid: {uid!r}")
        return 2
    user_path = f"users/{urllib.parse.quote(uid, safe='')}"
    ok, detail = _http_ok(f"http://{cfg.firestore_host}/")
    if not ok:
        print(f"Firestore emulator is not reachable at {cfg.firestore_host} ({detail}); run `make dev-up` first.")
        return 1
    field = _firestore_emulator_request(
        _firestore_document_url(cfg, user_path, "updateMask.fieldPaths=onboarding&currentDocument.exists=true"),
        "PATCH",
        b'{"fields": {}}',
    )
    admission = _firestore_emulator_request(
        _firestore_document_url(cfg, f"{user_path}/onboarding_admission/current"), "DELETE"
    )
    if field == 404:
        print(f"No local account {uid!r} yet; it will see onboarding on first sign-in.")
        return 0
    if field >= 300 or (admission >= 300 and admission != 404):
        print(f"Could not reset onboarding for {uid!r} (user HTTP {field}, admission HTTP {admission}).")
        return 1
    print(f"Onboarding reset for {uid!r}. Delete the app from the phone (or clear its data) before signing in again.")
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    cfg = config.load_config(_repo_root(), create_layout=False)
    print(f"logs_dir: {cfg.layout.logs_dir}")
    for path in sorted(cfg.layout.logs_dir.glob("*.log")) if cfg.layout.logs_dir.is_dir() else []:
        print(f"\n==> {path} <==")
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]
        for line in lines:
            print(line)
    return 0


def cmd_parity(args: argparse.Namespace) -> int:
    from . import parity_report, prod_snapshot

    if args.action == "snapshot":
        if not args.out:
            print("parity snapshot needs --out DIR (keep snapshots outside the repository)")
            return 2
        return prod_snapshot.capture_command(Path(args.out).expanduser(), args.configuration)
    if args.action == "drift":
        if len(args.paths) != 2:
            print("parity drift needs OLD_DIR NEW_DIR")
            return 2
        return prod_snapshot.drift_command(*(Path(item).expanduser() for item in args.paths))
    report, findings = parity_report.build(config.load_config(_repo_root(), create_layout=False))
    print(report)
    return 0 if findings == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dev-harness")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in {
        "check": cmd_check,
        "up": cmd_up,
        "status": cmd_status,
        "summary": cmd_summary,
        "down": cmd_down,
        "restart": cmd_restart,
        "reset": cmd_reset,
        "logs": cmd_logs,
    }.items():
        command = sub.add_parser(name)
        if name == "status":
            command.add_argument("--write-summary", action="store_true", default=False)
        command.set_defaults(func=func)
    reset_onboarding = sub.add_parser(
        "reset-onboarding", help="make one local account go through first-run onboarding again"
    )
    reset_onboarding.add_argument(
        "--uid", default=LOCAL_DEV_SIGN_IN_UID, help=f"local account uid (default: {LOCAL_DEV_SIGN_IN_UID})"
    )
    reset_onboarding.set_defaults(func=cmd_reset_onboarding)
    prices = sub.add_parser("stripe-prices", help="read production's plan prices from Stripe into the local cache")
    prices.add_argument(
        "--key-stdin", action="store_true", help=f"read the key from stdin (else ${local_stripe_prices.READ_KEY_ENV})"
    )
    prices.set_defaults(func=cmd_stripe_prices)
    parity = sub.add_parser("parity", help="prod-parity profile: report, production snapshot, drift")
    parity.add_argument("action", nargs="?", choices=("report", "snapshot", "drift"), default="report")
    parity.add_argument("paths", nargs="*", help="drift: OLD_DIR NEW_DIR")
    parity.add_argument("--out", help="snapshot: directory to write, outside the repository")
    parity.add_argument("--configuration", help="snapshot: gcloud configuration to read with (default: the active one)")
    parity.set_defaults(func=cmd_parity)
    return parser


def cmd_stripe_prices(args: argparse.Namespace) -> int:
    """Read production's plan prices from Stripe into the local price cache (``make dev-stripe-prices``)."""
    key = local_stripe_prices.read_key_from(sys.stdin) if args.key_stdin else args.read_key
    try:
        return local_stripe_prices.run(_repo_root(), key)
    finally:
        key = None
        args.read_key = None


def main(argv: Iterable[str] | None = None) -> int:
    # The Stripe read key never stays in this process's environment, so no child the harness starts can inherit it.
    read_key = os.environ.pop(local_stripe_prices.READ_KEY_ENV, None)
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    args.read_key = read_key if args.func is cmd_stripe_prices else None
    del read_key
    try:
        return int(args.func(args))
    except safety.SafetyError as exc:
        print(f"Safety check failed: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
