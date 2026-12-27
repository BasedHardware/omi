#!/usr/bin/env python3
"""Start one Codemagic `mobile-daily-train` run on main.

The GitHub workflow in .github/workflows/mobile_daily_train.yml dispatches via
the builds API. A scoped live dispatch carries one exact candidate pin
(X.Y.Z/build) per selected platform, and the train parks a platform whose
store candidate no longer matches.
"""

from __future__ import annotations

import argparse
import http.client
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

from dispatch_mobile_internal_builds import BUILDS_API, DispatchError, _api_get, _api_post

WORKFLOW_ID = "mobile-daily-train"
PIN_RE = re.compile(r"^\s*((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))\s*/\s*([1-9][0-9]*)\s*$")
PLATFORMS = ("ios", "android")
SKIP_PIN = "skip"


TRAIN_STEP = "Release the newest internal builds through the stores"
TERMINAL_STATUSES = frozenset({"finished", "failed", "canceled", "timeout", "skipped"})
POLL_SECONDS = 15
MAX_LOG_BYTES = 4 * 1024 * 1024
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
LOG_CREDENTIAL_RE = re.compile(
    r"((?i:\bauthorization\s*[:=]\s*(?:bearer\s+)?|\bbearer\s+|"
    r"\b(?:[\w-]*(?:token|key|secret|password|signature|credential))\s*[:=]\s*)"
    r"""|\b[A-Z][A-Z0-9_]+\s*=\s*)(?:"[^"]*"|'[^']*'|[^\s&#]+)"""
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _script_log_url(build: dict[str, Any], build_url: str, step_name: str) -> str | None:
    # Accept log metadata only for this build, on the authenticated API origin.
    allowed = re.compile(re.escape(build_url) + r"/(?:step/[0-9a-f]{24}|logs/[0-9]+)")
    actions = build.get("buildActions")
    for action in reversed(actions if isinstance(actions, list) else []):
        if not isinstance(action, dict):
            continue
        children = action.get("subactions")
        steps = children if isinstance(children, list) else []
        for step in [*reversed(steps), action]:
            if not isinstance(step, dict) or step.get("name", action.get("name")) != step_name:
                continue
            url = step.get("logUrl")
            if isinstance(url, str) and allowed.fullmatch(url):
                return url
    return None


def _print_script_log(build: dict[str, Any], build_url: str, token: str, step_name: str) -> None:
    url = _script_log_url(build, build_url, step_name)
    if url is None:
        print("Codemagic script log unavailable")
        return
    request = urllib.request.Request(url, headers={"x-auth-token": token})
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=15) as response:
            raw = response.read(MAX_LOG_BYTES + 1)
    except (OSError, http.client.HTTPException):
        print("Codemagic script log unavailable")
        return
    if len(raw) > MAX_LOG_BYTES:
        print("Codemagic script log exceeds the display limit")
        return

    lines = [ANSI_RE.sub("", line) for line in raw.decode("utf-8", errors="replace").splitlines()]
    if any("PRIVATE KEY-----" in line for line in lines):
        print("Codemagic script log withheld because it contains key material")
        return
    print("Codemagic script log (train summaries and last 25 lines)")
    for index, line in enumerate(lines):
        if index >= len(lines) - 25 or line.lstrip().startswith("TRAIN SUMMARY:"):
            # GitHub Actions also recognizes legacy commands anywhere in a line.
            cleaned = LOG_CREDENTIAL_RE.sub(r"\1<redacted>", line.replace(token, "<redacted>"))
            print(f"| {cleaned.replace('##[', '## [')[:2000]}")


def wait_for_build(build_id: str, token: str, *, step_name: str, timeout_minutes: int) -> int:
    """Wait on the dispatched build and make its terminal status the job result."""
    if not re.fullmatch(r"[0-9a-f]{24}", build_id):
        raise DispatchError("Codemagic returned an invalid buildId")
    build_url = f"{BUILDS_API}/{build_id}"
    deadline = time.monotonic() + timeout_minutes * 60
    last_status = "unavailable"
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            payload = _api_get(build_url, token, timeout=min(15, remaining))
        except DispatchError as error:
            cause = error.__cause__
            if isinstance(cause, urllib.error.HTTPError) and cause.code not in {404, 429} and cause.code < 500:
                raise
            print("Codemagic build status temporarily unavailable; retrying", flush=True)
        else:
            build = payload.get("build", payload)
            status = build.get("status") if isinstance(build, dict) else None
            if isinstance(status, str):
                last_status = status
                if status in TERMINAL_STATUSES:
                    print(f"Codemagic build {build_id} status={status}", flush=True)
                    _print_script_log(build, build_url, token, step_name)
                    return 0 if status == "finished" else 1
        time.sleep(max(0, min(POLL_SECONDS, deadline - time.monotonic())))
    raise DispatchError(
        f"timed out after {timeout_minutes} minutes waiting for Codemagic build {build_id} "
        f"(last status: {last_status})"
    )


def _validate_pin(name: str, value: str) -> str:
    """Reject a malformed pin at dispatch time (the train fails closed too, but early is kinder)."""
    if not value or value.strip().lower() == "none" or PIN_RE.fullmatch(value):
        return value
    raise DispatchError(f"{name} must be X.Y.Z/build, none, or empty (got {value!r})")


MODES = ("train", "promote-beta", "ios-cycle")


def rollout_settings() -> dict[str, str]:
    # Codemagic drops a variables map containing an empty value.
    return {key: os.environ[key] for key in (
        "IOS_PHASED_JUMP_HOURS", "ANDROID_THIN_LIMIT_HOURS", "ANDROID_HOLD_DECISION", "IOS_SUBMIT_IMMEDIATELY",
        "CRASHLYTICS_BQ_PROJECT", "IOS_SUBMIT_ALLOWED_BUILD", "ANDROID_SUBMIT_ALLOWED_BUILD",
    ) if os.environ.get(key)}


def build_payload(
    app_id: str,
    *,
    dry_run: bool,
    branch: str = "main",
    mode: str = "train",
    platform: str = "",
    pin_ios: str = "",
    pin_android: str = "",
    capture_health_override: str = "",
    ios_replacement_reason: str = "",
) -> dict[str, Any]:
    """Codemagic drops the whole variables object on an empty string, so every value is non-empty."""
    if not app_id:
        raise DispatchError("Codemagic app id is required")
    if mode not in MODES:
        raise DispatchError(f"mode must be one of {MODES} (got {mode!r})")
    variables: dict[str, str] = {"TRAIN_DRY_RUN": "true" if dry_run else "false"}
    variables.update(rollout_settings())
    urgent = os.environ.get("TRAIN_IOS_URGENT", "")
    if urgent:
        if (urgent not in ("production-incident", "customer-blocking") or mode != "train"
                or platform != "ios" or not PIN_RE.fullmatch(pin_ios)):
            raise DispatchError("urgent fix requires train mode, ios scope and exact iOS pin")
        variables["TRAIN_IOS_URGENT"] = urgent
    if mode == "ios-cycle":
        if platform or pin_ios or pin_android or capture_health_override or ios_replacement_reason:
            raise DispatchError("ios-cycle does not accept scope, pins or overrides")
        variables.update(TRAIN_MODE=mode, TRAIN_PIN_ANDROID=SKIP_PIN)
    if mode == "promote-beta":
        variables["TRAIN_PROMOTE_BETA"] = "true"
        return {
            "appId": app_id,
            "workflowId": WORKFLOW_ID,
            "branch": branch,
            "environment": {"variables": variables},
        }
    hold = os.environ.get("IOS_PENDING_RELEASE_HOLD", "").strip()
    if hold and platform != "android":
        variables["IOS_PENDING_RELEASE_HOLD"] = hold
    during_phase = os.environ.get("IOS_SUBMIT_DURING_PHASE", "").strip()
    if during_phase and platform in ("ios", "both") and PIN_RE.fullmatch(pin_ios):
        variables["IOS_SUBMIT_DURING_PHASE"] = during_phase
    if platform:
        if platform not in (*PLATFORMS, "both"):
            raise DispatchError("platform must be ios, android, both, or empty")
        variables["TRAIN_PLATFORM"] = platform
    for name, pin in (("ios", pin_ios), ("android", pin_android)):
        key = f"TRAIN_PIN_{name.upper()}"
        if platform and platform not in (name, "both"):
            if pin:
                raise DispatchError(f"pin_{name} supplied for an excluded platform")
            # Older Codemagic recipes can fall back to --platform both. Their
            # pin parser rejects this sentinel before reaching any store write.
            variables[key] = SKIP_PIN
            continue
        if platform and (pin or not dry_run) and not PIN_RE.fullmatch(pin):
            raise DispatchError(f"scoped dispatch requires an exact {name} pin (X.Y.Z/build)")
        if pin:
            variables[key] = _validate_pin(f"pin_{name}", pin)
    if ios_replacement_reason.strip():
        if platform not in ("ios", "both") or not PIN_RE.fullmatch(pin_ios):
            raise DispatchError("an iOS replacement requires a scoped exact iOS pin")
        variables["TRAIN_IOS_REPLACEMENT_REASON"] = ios_replacement_reason.strip()
    if capture_health_override.strip():
        # One-shot: lets this run's rollout hops past a health HOLD.
        variables["TRAIN_CAPTURE_HEALTH_OVERRIDE"] = capture_health_override.strip()
    if mode == "train" and platform != "ios":
        for key in ("ANDROID_WEEKLY_EXCEPTION", "ANDROID_RELEASE_STARTED"):
            if os.environ.get(key, "").strip():
                variables[key] = os.environ[key].strip()
    return {
        "appId": app_id,
        "workflowId": WORKFLOW_ID,
        "branch": branch,
        "environment": {"variables": variables},
    }


def dispatch(
    app_id: str,
    token: str,
    *,
    dry_run: bool,
    mode: str = "train",
    platform: str = "",
    pin_ios: str = "",
    pin_android: str = "",
    capture_health_override: str = "",
    ios_replacement_reason: str = "",
) -> str:
    payload = build_payload(
        app_id,
        dry_run=dry_run,
        mode=mode,
        platform=platform,
        pin_ios=pin_ios,
        pin_android=pin_android,
        capture_health_override=capture_health_override,
        ios_replacement_reason=ios_replacement_reason,
    )
    response = _api_post(BUILDS_API, token, payload)
    build_id = response.get("buildId")
    if not isinstance(build_id, str) or not build_id:
        raise DispatchError("Codemagic did not return a buildId")
    return build_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--dry-run", choices=("true", "false"), default="false")
    parser.add_argument("--mode", choices=MODES, default="train", help="train (prod release) or promote-beta (daily iOS TestFlight Everyone)")
    parser.add_argument("--platform", default="", help="admitted platform scope (ios, android, both; empty = self-gated both)")
    parser.add_argument(
        "--pin-ios",
        default="",
        help="optional audited iOS candidate (X.Y.Z/build, or none); fails closed on drift",
    )
    parser.add_argument(
        "--pin-android",
        default="",
        help="optional audited Android candidate (X.Y.Z/build, or none); fails closed on drift",
    )
    parser.add_argument(
        "--capture-health-override",
        default="",
        help="reason to advance rollouts past a health HOLD for this run only (empty = no override)",
    )
    parser.add_argument("--ios-replacement-reason", default="")
    args = parser.parse_args(argv)
    token = os.environ.get("CODEMAGIC_API_TOKEN", "")
    if not token:
        print("CODEMAGIC_API_TOKEN is required", file=sys.stderr)
        return 1
    try:
        build_id = dispatch(
            args.app_id,
            token,
            dry_run=args.dry_run == "true",
            mode=args.mode,
            platform=args.platform,
            pin_ios=args.pin_ios,
            pin_android=args.pin_android,
            capture_health_override=args.capture_health_override,
            ios_replacement_reason=args.ios_replacement_reason,
        )
        print(f"mobile-daily-train mode={args.mode} dry_run={args.dry_run} build={build_id}")
        print(f"https://codemagic.io/app/{args.app_id}/build/{build_id}", flush=True)
        return wait_for_build(build_id, token, step_name=TRAIN_STEP, timeout_minutes=120)
    except DispatchError as error:
        print(f"mobile-daily-train failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
